import { describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { getCsrfToken, setCsrfToken } from "@/api/client";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { invalidCredentialsResponse } from "@/test/msw/handlers";
import { renderSettingsSection } from "@/test/render-settings-section";
import { ChangePasswordForm } from "./ChangePasswordForm";

describe("ChangePasswordForm", () => {
  it("changes the password and installs the rotated CSRF token", async () => {
    const seen: unknown[] = [];
    // The token is module state that outlives a test; start from none, so the wait below
    // knows `/me` has installed the session's own token before the change replaces it.
    setCsrfToken(null);
    renderSettingsSection(<ChangePasswordForm />);
    // Registered after the section's own handlers so this one takes precedence over them.
    server.use(
      http.post(`${env.apiBaseUrl}/auth/password`, async ({ request }) => {
        seen.push(await request.json());
        return HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: "Test User",
          is_admin: false,
          email_verified: true,
          entitled: true,
          created_at: new Date().toISOString(),
          csrf_token: "rotated-csrf",
        });
      }),
    );
    await waitFor(() => expect(getCsrfToken()).toBe("test-csrf"));

    const form = await screen.findByRole("form", { name: /change your password/i });
    await userEvent.type(within(form).getByLabelText(/current password/i), "hunter2hunter2");
    await userEvent.type(within(form).getByLabelText(/new password/i), "correct-horse-battery");
    await userEvent.click(within(form).getByRole("button", { name: /change password/i }));

    expect(await screen.findByText(/password changed/i)).toBeInTheDocument();
    expect(seen).toEqual([
      { current_password: "hunter2hunter2", new_password: "correct-horse-battery" },
    ]);
    // `apiFetch` sends whatever this holds on the next mutation (`api/client.test.ts`), so the
    // one the change handed back is the one the rest of the page now uses.
    expect(getCsrfToken()).toBe("rotated-csrf");
  });

  it("says so when the current password is wrong", async () => {
    server.use(http.post(`${env.apiBaseUrl}/auth/password`, () => invalidCredentialsResponse()));
    renderSettingsSection(<ChangePasswordForm />);

    const form = await screen.findByRole("form", { name: /change your password/i });
    await userEvent.type(within(form).getByLabelText(/current password/i), "nope-nope-nope");
    await userEvent.type(within(form).getByLabelText(/new password/i), "correct-horse-battery");
    await userEvent.click(within(form).getByRole("button", { name: /change password/i }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(/password/i);
  });
});
