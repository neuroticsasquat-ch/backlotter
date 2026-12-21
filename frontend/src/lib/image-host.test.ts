import { describe, expect, it } from "vitest";
import {
  IMAGE_HOST,
  IMAGE_STATUS_HEADER,
  type ImageBucket,
  type ImageHostFailure,
  imageHostFingerprint,
  isImageHost,
  serveImage,
  type StoredImageObject,
} from "./image-host";

const ORIGIN = `https://${IMAGE_HOST}`;
const POSTER = "/w185/abc123_-XYZ.jpg";
const BYTES = new Uint8Array([1, 2, 3, 4]);

function request(path: string, init: RequestInit = {}) {
  return new Request(`${ORIGIN}${path}`, init);
}

/** A bucket over a `Map`, as `edge-cache.test.ts` fakes the cache. `failRead` and `failWrite`
 *  make the next call of that kind throw, like an R2 outage would. */
function fakeBucket(options: { failRead?: boolean; failWrite?: boolean } = {}) {
  const files = new Map<string, { bytes: Uint8Array<ArrayBuffer>; contentType?: string }>();
  const calls = { get: 0, put: 0 };
  const bucket: ImageBucket = {
    async get(key) {
      calls.get += 1;
      if (options.failRead) throw new Error("R2 read failed");
      const file = files.get(key);
      if (!file) return null;
      const stored: StoredImageObject = {
        body: new Response(file.bytes).body as ReadableStream,
        httpEtag: `"etag-${key}"`,
        httpMetadata: { contentType: file.contentType },
      };
      return stored;
    },
    async put(key, value, putOptions) {
      calls.put += 1;
      if (options.failWrite) throw new Error("R2 write failed");
      files.set(key, {
        bytes: new Uint8Array(value),
        contentType: putOptions.httpMetadata.contentType,
      });
      return null;
    },
  };
  return { bucket, files, calls };
}

/** A `fetch` that answers every call with `respond()`, and counts them and records their URLs. */
function fakeFetch(respond: () => Response | Promise<Response>) {
  const urls: string[] = [];
  const fetchImpl = async (input: string | URL | Request) => {
    urls.push(String(input));
    return respond();
  };
  return { fetchImpl, urls };
}

const tmdbImage =
  (type = "image/jpeg", init: ResponseInit = {}) =>
  () =>
    new Response(BYTES, {
      status: 200,
      ...init,
      headers: { "Content-Type": type, ...init.headers },
    });

/** Runs one request through `serveImage` and waits for its background store. */
async function serve(
  req: Request,
  deps: {
    bucket: ImageBucket;
    fetchImpl: (input: string) => Promise<Response>;
    failures?: ImageHostFailure[];
  },
) {
  const pending: Promise<unknown>[] = [];
  const failures = deps.failures ?? [];
  const response = await serveImage(req, {
    bucket: deps.bucket,
    fetch: deps.fetchImpl,
    waitUntil: (promise) => pending.push(promise),
    report: (failure) => failures.push(failure),
  });
  await Promise.all(pending);
  return response;
}

describe("isImageHost", () => {
  it("matches the image host and nothing else", () => {
    expect(isImageHost(new URL("https://images.backlotter.com/w92/a.jpg"))).toBe(true);
    expect(isImageHost(new URL("https://backlotter.com/w92/a.jpg"))).toBe(false);
    expect(isImageHost(new URL("https://app.upmovies.localhost/"))).toBe(false);
  });
});

describe("serveImage: a stored image", () => {
  it("answers 200 from the bucket without asking TMDB", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w185/abc123_-XYZ.jpg", { bytes: BYTES, contentType: "image/jpeg" });
    const { fetchImpl, urls } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER), { bucket, fetchImpl });

    expect(response.status).toBe(200);
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(BYTES);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("STORED");
    expect(response.headers.get("Content-Type")).toBe("image/jpeg");
    expect(response.headers.get("Cache-Control")).toBe("public, max-age=2592000, immutable");
    expect(response.headers.get("ETag")).toBe('"etag-w185/abc123_-XYZ.jpg"');
    expect(response.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(urls).toEqual([]);
  });

  it("answers 304 to a matching If-None-Match, weak or in a list", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w185/abc123_-XYZ.jpg", { bytes: BYTES, contentType: "image/jpeg" });
    const { fetchImpl } = fakeFetch(tmdbImage());
    const etag = '"etag-w185/abc123_-XYZ.jpg"';

    for (const header of [etag, `W/${etag}`, `"other", ${etag}`, "*"]) {
      const response = await serve(request(POSTER, { headers: { "If-None-Match": header } }), {
        bucket,
        fetchImpl,
      });
      expect(response.status).toBe(304);
      expect(response.headers.get("ETag")).toBe(etag);
      expect(response.headers.get("Cache-Control")).toBe("public, max-age=2592000, immutable");
      expect(await response.text()).toBe("");
    }
  });

  it("answers 200 to a non-matching If-None-Match", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w185/abc123_-XYZ.jpg", { bytes: BYTES, contentType: "image/jpeg" });
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER, { headers: { "If-None-Match": '"old"' } }), {
      bucket,
      fetchImpl,
    });

    expect(response.status).toBe(200);
  });

  it("falls back to the file's extension when the object has no content type", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w92/a.png", { bytes: BYTES });
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request("/w92/a.png"), { bucket, fetchImpl });

    expect(response.headers.get("Content-Type")).toBe("image/png");
  });

  it("answers a HEAD with the headers and no body", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w185/abc123_-XYZ.jpg", { bytes: BYTES, contentType: "image/jpeg" });
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER, { method: "HEAD" }), { bucket, fetchImpl });

    expect(response.status).toBe(200);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("STORED");
    expect(await response.text()).toBe("");
  });

  it("ignores the query string", async () => {
    const { bucket, files } = fakeBucket();
    files.set("w185/abc123_-XYZ.jpg", { bytes: BYTES, contentType: "image/jpeg" });
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(`${POSTER}?v=2&utm_source=x`), { bucket, fetchImpl });

    expect(response.status).toBe(200);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("STORED");
  });
});

describe("serveImage: an image the bucket lacks", () => {
  it("fetches it from TMDB, stores it with its content type, and says FETCHED once, STORED after", async () => {
    const { bucket, files } = fakeBucket();
    const { fetchImpl, urls } = fakeFetch(tmdbImage("image/jpeg", { headers: { ETag: '"tmdb"' } }));

    const first = await serve(request(POSTER), { bucket, fetchImpl });

    expect(first.status).toBe(200);
    expect(first.headers.get(IMAGE_STATUS_HEADER)).toBe("FETCHED");
    expect(first.headers.get("Content-Type")).toBe("image/jpeg");
    expect(first.headers.get("Cache-Control")).toBe("public, max-age=2592000, immutable");
    expect(first.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(first.headers.get("ETag")).toBe('"tmdb"');
    expect(new Uint8Array(await first.arrayBuffer())).toEqual(BYTES);
    expect(urls).toEqual(["https://image.tmdb.org/t/p/w185/abc123_-XYZ.jpg"]);
    expect(files.get("w185/abc123_-XYZ.jpg")).toEqual({
      bytes: BYTES,
      contentType: "image/jpeg",
    });

    const second = await serve(request(POSTER), { bucket, fetchImpl });

    expect(second.headers.get(IMAGE_STATUS_HEADER)).toBe("STORED");
    expect(urls).toHaveLength(1);
  });

  it("does not wait for the write: the response is returned before the store settles", async () => {
    const { bucket } = fakeBucket();
    const { fetchImpl } = fakeFetch(tmdbImage());
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const slow: ImageBucket = {
      get: bucket.get,
      put: async (...args) => {
        await gate;
        return bucket.put(...args);
      },
    };
    const pending: Promise<unknown>[] = [];

    const response = await serveImage(request(POSTER), {
      bucket: slow,
      fetch: fetchImpl,
      waitUntil: (promise) => pending.push(promise),
      report: () => undefined,
    });

    expect(response.status).toBe(200);
    expect(pending).toHaveLength(1);
    release();
    await Promise.all(pending);
  });

  it("stores a png under its own key and type", async () => {
    const { bucket, files } = fakeBucket();
    const { fetchImpl, urls } = fakeFetch(tmdbImage("image/png"));

    await serve(request("/w92/logo.png"), { bucket, fetchImpl });

    expect(urls).toEqual(["https://image.tmdb.org/t/p/w92/logo.png"]);
    expect(files.get("w92/logo.png")?.contentType).toBe("image/png");
  });

  it("on a HEAD, still stores the image and answers without a body", async () => {
    const { bucket, files } = fakeBucket();
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER, { method: "HEAD" }), { bucket, fetchImpl });

    expect(response.status).toBe(200);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("FETCHED");
    expect(await response.text()).toBe("");
    expect(files.has("w185/abc123_-XYZ.jpg")).toBe(true);
  });

  it("passes a TMDB 404 through, cached five minutes, stored and reported never", async () => {
    const { bucket, files } = fakeBucket();
    const failures: ImageHostFailure[] = [];
    const { fetchImpl } = fakeFetch(() => new Response("nope", { status: 404 }));

    const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

    expect(response.status).toBe(404);
    expect(response.headers.get("Cache-Control")).toBe("public, max-age=300");
    expect(files.size).toBe(0);
    expect(failures).toEqual([]);
  });

  it.each([500, 429, 403, 503])(
    "answers an uncached 502 for a TMDB %i, stores nothing and reports it",
    async (status) => {
      const { bucket, files } = fakeBucket();
      const failures: ImageHostFailure[] = [];
      const { fetchImpl } = fakeFetch(() => new Response("bad", { status }));

      const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

      expect(response.status).toBe(502);
      expect(response.headers.get("Cache-Control")).toBe("no-store");
      expect(files.size).toBe(0);
      expect(failures.map(({ cause, status: reported }) => [cause, reported])).toEqual([
        ["upstream-status", status],
      ]);
    },
  );

  it("answers an uncached 502 when the request to TMDB throws", async () => {
    const { bucket, files } = fakeBucket();
    const failures: ImageHostFailure[] = [];
    const { fetchImpl } = fakeFetch(() => {
      throw new TypeError("network down");
    });

    const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

    expect(response.status).toBe(502);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(files.size).toBe(0);
    expect(failures.map((failure) => failure.cause)).toEqual(["upstream-network"]);
  });

  it("answers an uncached 502 when TMDB's 200 is not an image", async () => {
    const { bucket, files } = fakeBucket();
    const failures: ImageHostFailure[] = [];
    const { fetchImpl } = fakeFetch(tmdbImage("text/html"));

    const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

    expect(response.status).toBe(502);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(files.size).toBe(0);
    expect(failures.map(({ cause, status }) => [cause, status])).toEqual([["upstream-type", 200]]);
  });

  it("answers an uncached 502 when TMDB's 200 has no content type", async () => {
    const { bucket, files } = fakeBucket();
    const { fetchImpl } = fakeFetch(() => new Response(BYTES, { status: 200 }));
    // A body of bytes gets no type from the constructor; make sure the test means it.
    expect(new Response(BYTES).headers.get("Content-Type")).toBeNull();

    const response = await serve(request(POSTER), { bucket, fetchImpl });

    expect(response.status).toBe(502);
    expect(files.size).toBe(0);
  });
});

describe("serveImage: a failing bucket", () => {
  it("treats a failed read as not stored: the image still comes from TMDB, and the failure is reported", async () => {
    const { bucket } = fakeBucket({ failRead: true });
    const failures: ImageHostFailure[] = [];
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

    expect(response.status).toBe(200);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("FETCHED");
    expect(failures.map((failure) => failure.cause)).toEqual(["bucket-read"]);
  });

  it("returns the image although the write fails, and reports the failure", async () => {
    const { bucket, files } = fakeBucket({ failWrite: true });
    const failures: ImageHostFailure[] = [];
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER), { bucket, fetchImpl, failures });

    expect(response.status).toBe(200);
    expect(response.headers.get(IMAGE_STATUS_HEADER)).toBe("FETCHED");
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(BYTES);
    expect(files.size).toBe(0);
    expect(failures.map((failure) => failure.cause)).toEqual(["bucket-write"]);
  });

  it("answers a 404 from TMDB even when the bucket read fails", async () => {
    const { bucket } = fakeBucket({ failRead: true });
    const { fetchImpl } = fakeFetch(() => new Response("nope", { status: 404 }));

    const response = await serve(request(POSTER), { bucket, fetchImpl });

    expect(response.status).toBe(404);
  });
});

describe("serveImage: what is refused before the bucket or TMDB is touched", () => {
  it.each([
    ["a size TMDB has but we do not store", "/w500/abc.jpg"],
    ["the original size", "/original/abc.jpg"],
    ["an svg", "/w185/abc.svg"],
    ["a gif", "/w185/abc.gif"],
    ["no extension", "/w185/abc"],
    ["an uppercase extension", "/w185/abc.JPG"],
    ["a file name with a dot in it", "/w185/a.b.jpg"],
    ["an empty file name", "/w185/.jpg"],
    ["a path one level too deep", "/w185/x/abc.jpg"],
    ["a path one level too shallow", "/abc.jpg"],
    ["the TMDB prefix kept", "/t/p/w185/abc.jpg"],
    ["a page path", "/feed"],
    ["the root", "/"],
    ["the sitemap", "/sitemap.xml"],
    ["a traversal attempt", "/w185/..%2F..%2Fabc.jpg"],
    ["a trailing slash", "/w185/abc.jpg/"],
  ])("answers 404 for %s", async (_name, path) => {
    const { bucket, calls } = fakeBucket();
    const { fetchImpl, urls } = fakeFetch(tmdbImage());

    const response = await serve(request(path), { bucket, fetchImpl });

    expect(response.status).toBe(404);
    expect(calls).toEqual({ get: 0, put: 0 });
    expect(urls).toEqual([]);
  });

  it.each(["POST", "PUT", "DELETE", "PATCH"])("answers 405 to a %s of an image", async (method) => {
    const { bucket, calls } = fakeBucket();
    const { fetchImpl, urls } = fakeFetch(tmdbImage());

    const response = await serve(request(POSTER, { method }), { bucket, fetchImpl });

    expect(response.status).toBe(405);
    expect(response.headers.get("Allow")).toBe("GET, HEAD");
    expect(calls).toEqual({ get: 0, put: 0 });
    expect(urls).toEqual([]);
  });

  it("answers 404, not 405, to another method on a path that is no image", async () => {
    const { bucket } = fakeBucket();
    const { fetchImpl } = fakeFetch(tmdbImage());

    const response = await serve(request("/feed", { method: "POST" }), { bucket, fetchImpl });

    expect(response.status).toBe(404);
  });

  it.each(["w92", "w154", "w185", "w342", "w780"])("accepts the size %s", async (size) => {
    const { bucket } = fakeBucket();
    const { fetchImpl, urls } = fakeFetch(tmdbImage());

    const response = await serve(request(`/${size}/abc.jpg`), { bucket, fetchImpl });

    expect(response.status).toBe(200);
    expect(urls).toEqual([`https://image.tmdb.org/t/p/${size}/abc.jpg`]);
  });
});

describe("imageHostFingerprint", () => {
  it("groups by cause and status, never by file", () => {
    const failure = (cause: ImageHostFailure["cause"], status?: number): ImageHostFailure => ({
      cause,
      status,
      error: new Error(`TMDB answered w185/some-file.jpg with ${status}`),
    });

    expect(imageHostFingerprint(failure("upstream-status", 503))).toEqual([
      "image-host",
      "upstream-status",
      "503",
    ]);
    expect(imageHostFingerprint(failure("upstream-network"))).toEqual([
      "image-host",
      "upstream-network",
      "none",
    ]);
    expect(imageHostFingerprint(failure("bucket-write"))).toEqual([
      "image-host",
      "bucket-write",
      "none",
    ]);
    expect(imageHostFingerprint(failure("upstream-status", 503)).join(" ")).not.toContain("jpg");
  });
});
