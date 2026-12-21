import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { createRoutesStub } from "react-router";
import { server } from "@/test/msw/server";
import { unauthMeHandler } from "@/test/msw/me";
import SpaLayout from "@/routes/spa-layout";

/** The SPA pages that have the bottom bar on a phone, and those that do not (NEU-3079, D-5). */
function renderAt(path: string) {
  server.use(unauthMeHandler());
  const page = () => <p>page body</p>;
  const Stub = createRoutesStub([
    {
      Component: SpaLayout,
      children: [
        "me/follows",
        "me/import",
        "me/settings",
        "login",
        "signup",
        "waitlist",
        "forgot",
        "reset",
        "verify",
        "email-change",
        "welcome",
        "debug/error",
        "admin/ingest",
        "admin/users",
      ].map((path) => ({ path, Component: page })),
    },
  ]);
  render(<Stub initialEntries={[path]} />);
}

const navs = () => screen.getAllByRole("navigation", { name: /mobile navigation/i });

describe("SpaLayout — the bottom bar", () => {
  it.each(["/me/follows", "/me/import", "/me/settings"])(
    "is on %s, and the menu has no nav links",
    async (path) => {
      renderAt(path);
      await screen.findByText("page body");
      expect(navs()).toHaveLength(1);
      expect(within(navs()[0]).getByRole("button", { name: /^search$/i })).toBeInTheDocument();
    },
  );

  it.each([
    "/login",
    "/signup",
    "/waitlist",
    "/forgot",
    "/reset",
    "/verify",
    "/email-change",
    "/welcome",
    "/debug/error",
    "/admin/ingest",
    "/admin/users",
  ])("is not on %s, where the menu keeps the nav links", async (path) => {
    renderAt(path);
    await screen.findByText("page body");
    expect(screen.queryByRole("button", { name: /^search$/i })).toBeNull();
    // The one "Mobile navigation" is the menu's, with the pages in it.
    expect(navs()).toHaveLength(1);
    expect(within(navs()[0]).getByRole("link", { name: /^updates$/i })).toBeInTheDocument();
  });
});
