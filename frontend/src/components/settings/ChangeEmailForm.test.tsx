import { describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { emailInUseResponse, invalidCredentialsResponse } from "@/test/msw/handlers";
import { renderSettingsSection } from "@/test/render-settings-section";
import { ChangeEmailForm } from "./ChangeEmailForm";

describe("ChangeEmailForm", () => {
  it("asks for the new address and the password, then says where the link went", async () => {
    const seen: unknown[] = [];
    server.use(
      http.post(`${env.apiBaseUrl}/auth/email-change/request`, async ({ request }) => {
        seen.push(await request.json());
        return new HttpResponse(null, { status: 202 });
      }),
    );
    renderSettingsSection(<ChangeEmailForm currentEmail="a@b.com" />);

    const form = await screen.findByRole("form", { name: /change your email/i });
    await userEvent.type(within(form).getByLabelText(/new email/i), "new@example.com");
    await userEvent.type(within(form).getByLabelText(/current password/i), "hunter2hunter2");
    await userEvent.click(within(form).getByRole("button", { name: /send confirmation/i }));

    const status = await within(form).findByRole("status");
    expect(status).toHaveTextContent(/check new@example.com/i);
    expect(status).toHaveTextContent(/mail keeps going to a@b.com/i);
    expect(seen).toEqual([{ new_email: "new@example.com", current_password: "hunter2hunter2" }]);
  });

  it("says so when the password is wrong or the address is taken", async () => {
    server.use(
      http.post(`${env.apiBaseUrl}/auth/email-change/request`, async ({ request }) => {
        const body = (await request.json()) as { new_email: string };
        return body.new_email === "taken@example.com"
          ? emailInUseResponse()
          : invalidCredentialsResponse();
      }),
    );
    renderSettingsSection(<ChangeEmailForm currentEmail="a@b.com" />);

    const form = await screen.findByRole("form", { name: /change your email/i });
    const email = within(form).getByLabelText(/new email/i);
    const password = within(form).getByLabelText(/current password/i);
    const submit = within(form).getByRole("button", { name: /send confirmation/i });

    await userEvent.type(email, "new@example.com");
    await userEvent.type(password, "wrong-password");
    await userEvent.click(submit);
    expect(await within(form).findByRole("alert")).toHaveTextContent(/password/i);

    await userEvent.clear(email);
    await userEvent.type(email, "taken@example.com");
    await userEvent.click(submit);
    expect(await within(form).findByRole("alert")).toHaveTextContent(/already/i);
  });
});
