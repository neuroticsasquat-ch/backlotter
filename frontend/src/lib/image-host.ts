/**
 * The image host (NEU-3104, ADR-0036, spec §5): `images.backlotter.com` answers
 * `/{size}/{file}`, the shape TMDB uses after `/t/p`, from the `backlotter-images` R2 bucket.
 * A stored image is returned as it is; one the bucket lacks is fetched from TMDB, stored under the
 * same key and returned in the same request.
 *
 * Free of Worker-only globals, like `lib/edge-cache.ts`: `workers/app.ts` hands it the bucket,
 * `fetch`, the execution context's `waitUntil` and a reporter, so it is tested with a `Map`-backed
 * bucket. Another cache layer (`caches.default`) is deliberately not used: it would add another
 * age to the 180 days IM-3 allows.
 */

/** The hostname the Worker serves images on, and nothing else on. */
export const IMAGE_HOST = "images.backlotter.com";

/** Says where a `200` came from: `STORED` (the bucket) or `FETCHED` (TMDB, just now). */
export const IMAGE_STATUS_HEADER = "X-Backlotter-Image";

/** TMDB's image address. Its own constant, never `env.tmdbImageBase`, which after the switch
 *  (IM-10) points at this host. */
const TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p";

/** The sizes stored (spec §3). Anything else is a 404 that touches neither bucket nor TMDB. */
const IMAGE_PATH = /^\/(w92|w154|w185|w342|w780)\/([A-Za-z0-9_-]+\.(jpg|png))$/;

/** A browser keeps an image 30 days. With renewal at 120 days and the bucket's deletion at 150,
 *  that is 180 at most (IM-3), inside the 6 months TMDB's terms allow. */
const IMAGE_CACHE_CONTROL = "public, max-age=2592000, immutable";

/** How long a browser or Cloudflare may remember that TMDB has no such image. */
const NOT_FOUND_CACHE_CONTROL = "public, max-age=300";

const EXTENSION_TYPES: Record<string, string> = { jpg: "image/jpeg", png: "image/png" };

/** The slice of an R2 object read here, so a fake can stand in. `R2ObjectBody` satisfies it. */
export interface StoredImageObject {
  body: ReadableStream | null;
  httpEtag: string;
  httpMetadata?: { contentType?: string };
}

/** The slice of an R2 bucket used here. `R2Bucket` satisfies it. */
export interface ImageBucket {
  get(key: string): Promise<StoredImageObject | null>;
  put(
    key: string,
    value: ArrayBuffer,
    options: { httpMetadata: { contentType: string } },
  ): Promise<unknown>;
}

/** Why a request went wrong, for Bugsink. A TMDB 404 is not one: it is the answer. */
export interface ImageHostFailure {
  cause: "upstream-status" | "upstream-network" | "upstream-type" | "bucket-read" | "bucket-write";
  /** The upstream status, when there was one. */
  status?: number;
  error: Error;
}

/**
 * The Bugsink fingerprint for a failure: the cause and status, never the file. The message names
 * the file, so without it an outage files one issue per image: a handful of issues instead.
 */
export function imageHostFingerprint({ cause, status }: ImageHostFailure): string[] {
  return ["image-host", cause, status === undefined ? "none" : String(status)];
}

/** Whether `url` is on the image host. Checked first in `workers/app.ts`. */
export function isImageHost(url: URL): boolean {
  return url.hostname === IMAGE_HOST;
}

export interface ServeImageOptions {
  bucket: ImageBucket;
  fetch: (input: string) => Promise<Response>;
  /** The execution context's `waitUntil`, so storing does not delay the reader's response. */
  waitUntil: (promise: Promise<unknown>) => void;
  report: (failure: ImageHostFailure) => void;
}

/** Whether an `If-None-Match` names `etag`, weak or strong, alone or in a list, or is `*`. */
function etagMatches(header: string | null, etag: string): boolean {
  if (!header) return false;
  const strip = (value: string) => value.trim().replace(/^W\//, "");
  return header.split(",").some((candidate) => {
    const wanted = strip(candidate);
    return wanted === "*" || wanted === strip(etag);
  });
}

function imageHeaders(contentType: string, status: "STORED" | "FETCHED", etag: string | null) {
  const headers = new Headers({
    "Content-Type": contentType,
    "Cache-Control": IMAGE_CACHE_CONTROL,
    "X-Content-Type-Options": "nosniff",
    [IMAGE_STATUS_HEADER]: status,
  });
  if (etag) headers.set("ETag", etag);
  return headers;
}

function emptyResponse(status: number, headers: Record<string, string> = {}): Response {
  return new Response(null, { status, headers });
}

/** An uncached 502: a failure upstream or here must never be remembered as the image's answer. */
function badGateway(): Response {
  return emptyResponse(502, { "Cache-Control": "no-store" });
}

/**
 * Serves one request on the image host (spec §5.1, §5.2).
 *
 * - Not an image path: 404, bucket and TMDB untouched. An image path with a method other than
 *   `GET` or `HEAD`: 405.
 * - Stored: 200 from the bucket, or 304 for a matching `If-None-Match`.
 * - Not stored, TMDB has it: fetch, store through `waitUntil`, 200.
 * - Not stored, TMDB says 404: 404, remembered five minutes.
 * - Not stored, any other failure or a non-image answer: an uncached 502, nothing stored.
 * - A failed bucket read is "not stored", and a failed write is reported: the image is still
 *   returned if TMDB has it.
 */
export async function serveImage(
  request: Request,
  { bucket, fetch, waitUntil, report }: ServeImageOptions,
): Promise<Response> {
  const match = IMAGE_PATH.exec(new URL(request.url).pathname);
  if (!match) return emptyResponse(404);
  if (request.method !== "GET" && request.method !== "HEAD") {
    return emptyResponse(405, { Allow: "GET, HEAD" });
  }
  const [, size, file, extension] = match;
  const key = `${size}/${file}`;
  const head = request.method === "HEAD";

  let stored: StoredImageObject | null = null;
  try {
    stored = await bucket.get(key);
  } catch (error) {
    report({ cause: "bucket-read", error: asError(error) });
  }
  if (stored) {
    const headers = imageHeaders(
      stored.httpMetadata?.contentType ?? EXTENSION_TYPES[extension],
      "STORED",
      stored.httpEtag,
    );
    if (etagMatches(request.headers.get("If-None-Match"), stored.httpEtag)) {
      await discardBody(stored.body);
      return new Response(null, { status: 304, headers });
    }
    return new Response(head ? null : stored.body, { status: 200, headers });
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${TMDB_IMAGE_BASE}/${key}`);
  } catch (error) {
    report({ cause: "upstream-network", error: asError(error) });
    return badGateway();
  }
  if (upstream.status === 404) {
    await discardBody(upstream.body);
    return emptyResponse(404, { "Cache-Control": NOT_FOUND_CACHE_CONTROL });
  }
  const contentType = upstream.headers.get("Content-Type") ?? "";
  if (upstream.status !== 200 || !contentType.startsWith("image/")) {
    await discardBody(upstream.body);
    const wrongType = upstream.status === 200;
    report({
      cause: wrongType ? "upstream-type" : "upstream-status",
      status: upstream.status,
      error: new Error(
        wrongType
          ? `TMDB answered ${key} with ${contentType || "no content type"}, not an image`
          : `TMDB answered ${key} with ${upstream.status}`,
      ),
    });
    return badGateway();
  }

  let bytes: ArrayBuffer;
  try {
    bytes = await upstream.arrayBuffer();
  } catch (error) {
    report({ cause: "upstream-network", error: asError(error) });
    return badGateway();
  }
  waitUntil(
    bucket
      .put(key, bytes, { httpMetadata: { contentType } })
      .catch((error) => report({ cause: "bucket-write", error: asError(error) })),
  );
  // TMDB's own ETag, when it sends one: the bucket's is not known until the write is done, and
  // the response does not wait for it. A later `STORED` answer names the bucket's, so a browser
  // that revalidates across the two gets one full 200, which is harmless on an immutable file.
  return new Response(head ? null : bytes, {
    status: 200,
    headers: imageHeaders(contentType, "FETCHED", upstream.headers.get("ETag")),
  });
}

/** Releases a body that will not be read, so the connection behind it is not held open. */
async function discardBody(body: ReadableStream | null): Promise<void> {
  await body?.cancel().catch(() => undefined);
}

function asError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error));
}
