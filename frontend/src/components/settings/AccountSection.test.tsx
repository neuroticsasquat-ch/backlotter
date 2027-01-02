import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import type { AuthedUser } from "@/api/types";
import { renderSettingsSection } from "@/test/render-settings-section";
import { AccountSection } from "./AccountSection";

const user = (overrides: Partial<AuthedUser> = {}): AuthedUser => ({
  id: "u1",
  email: "me@example.com",
  display_name: "Test User",
  is_admin: false,
  email_verified: true,
  entitled: false,
  entitled_until: null,
  onboarded: false,
  follow_limit: null,
  subscription: null,
  created_at: "2026-09-18T00:00:00Z",
  csrf_token: "test-csrf",
  ...overrides,
});

describe("AccountSection", () => {
  it("shows the address and whether it is verified", async () => {
    renderSettingsSection(<AccountSection user={user({ email_verified: false })} />);

    expect(await screen.findByText("me@example.com")).toBeInTheDocument();
    expect(screen.getByText(/not verified/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /confirm it/i })).toHaveAttribute("href", "/verify");
  });

  it("says so when the address is verified", async () => {
    renderSettingsSection(<AccountSection user={user()} />);

    expect(await screen.findByText("Verified")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /confirm it/i })).not.toBeInTheDocument();
  });
});
