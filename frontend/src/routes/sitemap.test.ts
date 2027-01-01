import { RouterContextProvider } from "react-router";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "@/test/msw/server";
import { cloudflareContext } from "@/lib/load-context";
import { loader } from "@/routes/sitemap";
import type { Route } from "./+types/sitemap";

const BACKEND = "https://api.upmovies.localhost";

function contextWithEnv() {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: BACKEND } });
  return context;
}

function load(url: string) {
  return loader({
    request: new Request(url),
    context: contextWithEnv(),
    params: {},
  } as unknown as Route.LoaderArgs);
}

describe("sitemap.xml", () => {
  it("passes the backend's index through unchanged", async () => {
    const xml = [
      '<?xml version="1.0" encoding="UTF-8"?>',
      '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
      "  <sitemap><loc>https://upmovies.example/sitemap.xml?file=pages-1</loc></sitemap>",
      "  <sitemap><loc>https://upmovies.example/sitemap.xml?file=films-1</loc></sitemap>",
      "</sitemapindex>",
      "",
    ].join("\n");
    let search: string | undefined;
    server.use(
      http.get(`${BACKEND}/sitemap.xml`, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.xml(xml);
      }),
    );

    const res = await load("https://upmovies.example/sitemap.xml");

    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("application/xml; charset=utf-8");
    expect(res.headers.get("cache-control")).toBe("public, max-age=3600");
    expect(await res.text()).toBe(xml);
    expect(search).toBe("");
  });

  it.each([
    ["?file=people-2", "?file=people-2"],
    ["?utm_source=x&file=people-2&page=3", "?file=people-2"],
    ["?utm_source=x", ""],
    // An empty name is still a name the backend refuses, not a request for the index.
    ["?file=", "?file="],
  ])("asks the backend for the file and nothing else: %s", async (query, forwarded) => {
    let search: string | undefined;
    server.use(
      http.get(`${BACKEND}/sitemap.xml`, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.xml("<urlset/>");
      }),
    );

    const res = await load(`https://upmovies.example/sitemap.xml${query}`);

    expect(res.status).toBe(200);
    expect(search).toBe(forwarded);
  });

  it.each([404, 500])(
    "answers the backend's %i as itself, uncached and not XML",
    async (status) => {
      server.use(
        http.get(`${BACKEND}/sitemap.xml`, () => HttpResponse.json({ detail: "no" }, { status })),
      );

      const res = await load("https://upmovies.example/sitemap.xml?file=nope-1");

      expect(res.status).toBe(status);
      expect(res.headers.get("content-type")).toContain("text/plain");
      expect(res.headers.get("cache-control")).toBeNull();
      expect(await res.text()).not.toContain("detail");
    },
  );

  it("returns 503 with an empty sitemap when the backend is unreachable", async () => {
    server.use(http.get(`${BACKEND}/sitemap.xml`, () => HttpResponse.error()));

    const res = await load("https://upmovies.example/sitemap.xml");

    expect(res.status).toBe(503);
    expect(res.headers.get("content-type")).toContain("application/xml");
  });
});
