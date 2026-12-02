import { render, screen } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { expect, it } from "vitest";
import { AdminLayout } from "./AdminLayout";

function renderAt(path: string) {
  const router = createMemoryRouter(
    [
      {
        path: "/admin",
        element: <AdminLayout />,
        children: [
          { path: "ingest", element: <div>Ingestion page</div> },
          { path: "feeds", element: <div>Feeds page</div> },
        ],
      },
    ],
    { initialEntries: [path] },
  );
  render(<RouterProvider router={router} />);
}

it("renders the admin tabs with correct hrefs", () => {
  renderAt("/admin/ingest");
  expect(screen.getByRole("link", { name: "Ingestion" })).toHaveAttribute("href", "/admin/ingest");
  expect(screen.getByRole("link", { name: "Feeds" })).toHaveAttribute("href", "/admin/feeds");
  expect(screen.queryByRole("link", { name: "Sources" })).not.toBeInTheDocument();
});

it("marks the active tab based on the current route", () => {
  renderAt("/admin/feeds");
  expect(screen.getByRole("link", { name: "Feeds" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Ingestion" })).not.toHaveAttribute("aria-current");
});
