import { createRoutesStub } from "react-router";
import { render, screen, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { makeAuthedUser, meHandler } from "@/test/msw/me";
import { AuthProviders } from "@/test/auth-providers";
import { writeTimelineHint } from "@/lib/timeline-hint";
import { SMALLER_ROLES_LINK, SmallerRolesLine } from "@/components/feed/SmallerRolesLine";

function renderLine() {
  const Stub = createRoutesStub([
    {
      path: "/",
      Component: () => (
        <AuthProviders>
          <SmallerRolesLine />
        </AuthProviders>
      ),
    },
  ]);
  return render(<Stub initialEntries={["/"]} />);
}

const link = () => screen.getByRole("link", { name: SMALLER_ROLES_LINK });

describe("where 'Follow an actor' links (NEU-3087, UX-22)", () => {
  it("reads as one sentence", () => {
    renderLine();
    expect(link().parentElement).toHaveTextContent(
      "Follow an actor to see every role they take, however small.",
    );
  });

  it("sends a signed-out visitor to sign up, before and after /me answers", async () => {
    let answered = false;
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () => {
        answered = true;
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderLine();
    expect(link()).toHaveAttribute("href", "/signup");
    await waitFor(() => expect(answered).toBe(true));
    // Let the 401 settle into the account before reading the link again.
    await waitFor(() => expect(link()).toHaveAttribute("href", "/signup"));
  });

  it("sends a hinted reader to sign up until the account resolves, then to their follows", async () => {
    writeTimelineHint(makeAuthedUser({ entitled: true }));
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(100);
        return HttpResponse.json(makeAuthedUser({ entitled: true }));
      }),
    );
    renderLine();
    expect(link()).toHaveAttribute("href", "/signup");
    await waitFor(() => expect(link()).toHaveAttribute("href", "/me/follows"));
  });

  it.each([
    ["a free account", true],
    ["an account with an unverified address", false],
  ])("sends %s to its follows page", async (_, email_verified) => {
    server.use(meHandler({ email_verified }));
    renderLine();
    await waitFor(() => expect(link()).toHaveAttribute("href", "/me/follows"));
  });

  it("sends a signed-in reader with access to their follows page", async () => {
    server.use(meHandler({ entitled: true }));
    renderLine();
    await waitFor(() => expect(link()).toHaveAttribute("href", "/me/follows"));
  });
});
