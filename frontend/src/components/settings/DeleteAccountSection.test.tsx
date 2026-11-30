import { describe, expect, it } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { createMemoryRouter } from "react-router";
// The DOM build's provider, as the app's `HydratedRouter` is: only it honours `flushSync`, which
// the section's navigation relies on to leave the guarded page before the tab signs out.
import { RouterProvider } from "react-router/dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "@/components/AuthContext";
import { RequireAuth } from "@/components/RequireAuth";
import { env } from "@/env";
import { ACCOUNT_DELETION_GRACE_DAYS } from "@/lib/account-deletion";
import { readTimelineHint } from "@/lib/timeline-hint";
import { Login } from "@/pages/Login";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { invalidCredentialsResponse } from "@/test/msw/handlers";
import { DeleteAccountSection } from "./DeleteAccountSection";

/** Who the context thinks is signed in: the header reads the same field. */
function WhoAmI() {
  const { user } = useAuth();
  return <output data-testid="who">{user ? user.email : "signed out"}</output>;
}

/** The section behind the guard the real page sits behind, with the real `/login` to land on. */
function renderSection() {
  server.use(meHandler({ entitled: true }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      {
        Component: RequireAuth,
        children: [{ path: "/me/settings", Component: DeleteAccountSection }],
      },
      { path: "/login", Component: Login },
    ],
    { initialEntries: ["/me/settings"] },
  );
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <WhoAmI />
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

async function openDialog() {
  await userEvent.click(await screen.findByRole("button", { name: /delete account/i }));
  return screen.findByRole("dialog", { name: /delete your account/i });
}

describe("DeleteAccountSection", () => {
  it("states what deletion does, with the grace period from the constant", async () => {
    renderSection();

    const section = await screen.findByRole("region", { name: /delete account/i });
    expect(section).toHaveTextContent(/signed out everywhere at once/i);
    expect(section).toHaveTextContent(/nothing is sent to you from then on/i);
    expect(section).toHaveTextContent(
      new RegExp(`${ACCOUNT_DELETION_GRACE_DAYS} days to change your mind, by signing in`, "i"),
    );
    expect(section).toHaveTextContent(/after that, everything is removed/i);
  });

  it("signs the tab out and lands on /login with the date", async () => {
    const seen: unknown[] = [];
    server.use(
      http.delete(`${env.apiBaseUrl}/me`, async ({ request }) => {
        seen.push(await request.json());
        return HttpResponse.json({ purge_after: "2026-12-13T12:00:00Z" });
      }),
    );
    renderSection();
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent("a@b.com"));
    expect(readTimelineHint(document.cookie)).toBe(true);

    const dialog = await openDialog();
    await userEvent.type(within(dialog).getByLabelText(/current password/i), "hunter2hunter2");
    await userEvent.click(within(dialog).getByRole("button", { name: /delete account/i }));

    expect(
      await screen.findByText(
        "Your account is scheduled for deletion on Dec 13, 2026. Sign in before then to keep it.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /log in/i })).toBeInTheDocument();
    expect(screen.getByTestId("who")).toHaveTextContent("signed out");
    expect(readTimelineHint(document.cookie)).toBe(false);
    expect(seen).toEqual([{ password: "hunter2hunter2" }]);
  });

  it("shows a wrong password in the dialog and leaves the reader signed in", async () => {
    server.use(http.delete(`${env.apiBaseUrl}/me`, () => invalidCredentialsResponse()));
    renderSection();

    const dialog = await openDialog();
    await userEvent.type(within(dialog).getByLabelText(/current password/i), "wrong-password");
    await userEvent.click(within(dialog).getByRole("button", { name: /delete account/i }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "That is not your current password.",
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByTestId("who")).toHaveTextContent("a@b.com");
    expect(screen.queryByRole("heading", { name: /log in/i })).not.toBeInTheDocument();
  });

  it("forgets the typed password and the error on Cancel", async () => {
    server.use(http.delete(`${env.apiBaseUrl}/me`, () => invalidCredentialsResponse()));
    renderSection();

    let dialog = await openDialog();
    await userEvent.type(within(dialog).getByLabelText(/current password/i), "wrong-password");
    await userEvent.click(within(dialog).getByRole("button", { name: /delete account/i }));
    await within(dialog).findByRole("alert");
    await userEvent.click(within(dialog).getByRole("button", { name: /cancel/i }));

    dialog = await openDialog();
    expect(within(dialog).getByLabelText(/current password/i)).toHaveValue("");
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });
});
