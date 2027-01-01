import type { Route } from "./+types/sitemap";
import { cloudflareContext } from "@/lib/load-context";

/**
 * The backend's sitemap, passed through: an index at `/sitemap.xml`, and each file it names at
 * `/sitemap.xml?file=<section>-<n>` (NEU-3459). The backend lists every address, the static ones
 * included, so nothing here edits the body.
 */
export async function loader({ request, context }: Route.LoaderArgs) {
  const { env } = context.get(cloudflareContext);
  const url = new URL("/sitemap.xml", env.API_BASE_URL);
  const file = new URL(request.url).searchParams.get("file");
  if (file !== null) url.searchParams.set("file", file);
  let upstream: Response;
  try {
    upstream = await fetch(url);
  } catch {
    return new Response("<?xml version='1.0'?><urlset/>", {
      status: 503,
      headers: { "Content-Type": "application/xml; charset=utf-8" },
    });
  }
  if (upstream.status !== 200) {
    // Not XML and not cacheable: a 404's body is JSON, and a failure must not be kept an hour.
    await upstream.body?.cancel().catch(() => undefined);
    return new Response("Sitemap not available\n", {
      status: upstream.status,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
  return new Response(upstream.body, {
    headers: {
      "Content-Type": "application/xml; charset=utf-8",
      "Cache-Control": "public, max-age=3600",
    },
  });
}
