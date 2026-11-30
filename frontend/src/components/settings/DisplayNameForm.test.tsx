import { afterEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { env } from "@/env";
import HeaderAccount, { accountQueryClient } from "@/components/layout/HeaderAccount";
import { server } from "@/test/msw/server";
import { invalidCredentialsResponse } from "@/test/msw/handlers";
import { renderSettingsSection } from "@/test/render-settings-section";
import { DisplayNameForm } from "./DisplayNameForm";

/** The real header island beside the form: it keeps its own `["me"]` cache, so this is what
 *  proves the new name reaches the header and not only the page's query. */
function renderForm() {
  renderSettingsSection(
    <>
      <HeaderAccount variant="inline" />
      <DisplayNameForm currentName="Test User" />
    </>,
  );
}

/** The header's account-menu trigger, which is labelled with the display name. */
const headerMenu = (name: string) =>
  screen.findByRole("button", { name: `${name} — account menu` });

async function submit(name: string, password: string) {
  const form = await screen.findByRole("form", { name: /display name/i });
  const nameInput = within(form).getByLabelText(/^name$/i);
  await userEvent.clear(nameInput);
  // Pasted rather than typed, so a control character arrives as itself, not as a keystroke.
  await userEvent.click(nameInput);
  await userEvent.paste(name);
  await userEvent.type(within(form).getByLabelText(/current password/i), password);
  await userEvent.click(within(form).getByRole("button", { name: /save/i }));
  return form;
}

describe("DisplayNameForm", () => {
  // The header island's client is a module singleton that outlives a test.
  afterEach(() => accountQueryClient.clear());

  it("prefills the current name", async () => {
    renderForm();
    const form = await screen.findByRole("form", { name: /display name/i });
    expect(within(form).getByLabelText(/^name$/i)).toHaveValue("Test User");
  });

  it("saves the name and writes the answer into the account the header reads", async () => {
    const seen: unknown[] = [];
    renderForm();
    server.use(
      http.patch(`${env.apiBaseUrl}/me`, async ({ request }) => {
        const body = (await request.json()) as { display_name: string };
        seen.push(body);
        return HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: body.display_name,
          is_admin: false,
          email_verified: true,
          entitled: true,
          created_at: new Date().toISOString(),
          csrf_token: "test-csrf",
        });
      }),
    );
    // `/me` resolves asynchronously; wait for the signed-in header before acting on it.
    expect(await headerMenu("Test User")).toBeInTheDocument();

    const form = await submit("Renamed Reader", "hunter2hunter2");

    expect(await within(form).findByRole("status")).toHaveTextContent(/name saved/i);
    expect(seen).toEqual([{ display_name: "Renamed Reader", current_password: "hunter2hunter2" }]);
    expect(await headerMenu("Renamed Reader")).toBeInTheDocument();
    expect(within(form).getByLabelText(/current password/i)).toHaveValue("");
  });

  it("says so when the current password is wrong, and leaves the account alone", async () => {
    server.use(http.patch(`${env.apiBaseUrl}/me`, () => invalidCredentialsResponse()));
    renderForm();
    // `/me` resolves asynchronously; wait for the signed-in header before acting on it.
    expect(await headerMenu("Test User")).toBeInTheDocument();

    const form = await submit("Renamed Reader", "nope-nope-nope");

    expect(await within(form).findByRole("alert")).toHaveTextContent(/current password/i);
    expect(await headerMenu("Test User")).toBeInTheDocument();
  });

  it("names the rule when the backend refuses the name", async () => {
    server.use(
      http.patch(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: [{ loc: ["body", "display_name"] }] }, { status: 422 }),
      ),
    );
    renderForm();

    // A BEL character: the input keeps it, and the backend's `DisplayName` refuses it.
    const form = await submit("Bad\u0007Name", "hunter2hunter2");

    expect(await within(form).findByRole("alert")).toHaveTextContent(/1 to 100 characters/i);
  });
});
