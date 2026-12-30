import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import NotFoundRoute, { loader, meta } from "@/routes/not-found";

// The document's own status, and that nothing is reported: `entry.server.test.tsx`.
describe("catch-all route", () => {
  it("returns a 404 and does not throw it", () => {
    expect(loader()).toMatchObject({ init: { status: 404 } });
  });

  it("sets a title alone: an address nothing serves has no canonical", () => {
    expect(meta()).toEqual([{ title: "Page not found — backlotter" }]);
  });

  it("says there is nothing here, with a way home", async () => {
    const Stub = createRoutesStub([{ path: "*", Component: NotFoundRoute }]);
    render(<Stub initialEntries={["/no-such-page"]} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Page not found" }),
    ).toBeInTheDocument();
    expect(screen.getByText("There is nothing at this address.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to home" })).toHaveAttribute("href", "/");
  });
});
