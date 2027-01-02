import type { RouteConfigEntry } from "@react-router/dev/routes";
import { matchRoutes, type RouteObject } from "react-router";
import { describe, expect, it } from "vitest";
import routes from "@/routes";

const toRouteObject = (entry: RouteConfigEntry): RouteObject =>
  entry.index
    ? { id: entry.file, index: true }
    : { id: entry.file, path: entry.path, children: entry.children?.map(toRouteObject) };

/** The route modules that serve `path`, outermost first. */
const modulesFor = (path: string) =>
  matchRoutes((routes as RouteConfigEntry[]).map(toRouteObject), path)?.map((m) => m.route.id);

describe("the route tree (NEU-3406)", () => {
  it("serves /support in the public layout", () => {
    expect(modulesFor("/support")).toEqual(["routes/public-layout.tsx", "routes/support.tsx"]);
  });

  it.each(["/no-such-page", "/film/a/b", "/me/no-such-page", "/admin/no-such-page"])(
    "answers %s with the 404 page in the public layout",
    (path) => {
      expect(modulesFor(path)).toEqual(["routes/public-layout.tsx", "routes/not-found.tsx"]);
    },
  );

  // Any account may read its follows; importing is a feature of the subscription (NEU-3481).
  it("gates imports on the subscription, and the follows page on an account alone", () => {
    const gate = "components/follow/RequireEntitled.tsx";
    expect(modulesFor("/me/import")).toContain(gate);
    expect(modulesFor("/me/follows")).not.toContain(gate);
    expect(modulesFor("/me/follows")).toContain("components/RequireAuth.tsx");
  });

  it.each([
    ["/login", "pages/Login.tsx"],
    ["/me/settings", "pages/Settings.tsx"],
    ["/admin/ingest", "pages/AdminIngest.tsx"],
  ])("leaves %s to its own page", (path, page) => {
    expect(modulesFor(path)?.at(-1)).toBe(page);
  });
});
