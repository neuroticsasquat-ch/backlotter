import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthProvider, useAuth } from "@/components/AuthContext";
import { env } from "@/env";
import { invalidTokenResponse } from "@/test/msw/handlers";
import { makeAuthedUser, unauthMeHandler } from "@/test/msw/me";
import { server } from "@/test/msw/server";
import { SetPassword } from "./SetPassword";

function Onboarding() {
  return <div>onboarding for {useAuth().user?.email}</div>;
}

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    { path: "/set-password", Component: SetPassword },
    { path: "/welcome", Component: Onboarding },
    { path: "/forgot", Component: () => <div>forgot page</div> },
  ]);
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[path]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

async function fillAndSubmit(password: string) {
  await userEvent.type(screen.getByLabelText(/^new password$/i), password);
  await userEvent.type(screen.getByLabelText(/confirm new password/i), password);
  await userEvent.click(screen.getByRole("button", { name: /set password and sign in/i }));
}

describe("SetPassword", () => {
  it("spends the link and lands on onboarding, signed in", async () => {
    let body: unknown;
    server.use(
      unauthMeHandler(),
      http.post(`${env.apiBaseUrl}/auth/set-password`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(makeAuthedUser({ email: "buyer@example.com", entitled: true }));
      }),
    );
    renderAt("/set-password?token=tok-123");
    await fillAndSubmit("hunter2hunter2");

    expect(await screen.findByText("onboarding for buyer@example.com")).toBeInTheDocument();
    expect(body).toEqual({ token: "tok-123", new_password: "hunter2hunter2" });
  });

  it("sends a reader with a dead link to ask for a new one", async () => {
    server.use(
      unauthMeHandler(),
      http.post(`${env.apiBaseUrl}/auth/set-password`, () => invalidTokenResponse()),
    );
    renderAt("/set-password?token=stale");
    await fillAndSubmit("hunter2hunter2");

    expect(await screen.findByRole("alert")).toHaveTextContent(/already used, or has expired/i);
    expect(screen.getByRole("link", { name: /ask for a new link/i })).toHaveAttribute(
      "href",
      "/forgot",
    );
  });

  it("asks for nothing when the link has no token", () => {
    server.use(unauthMeHandler());
    renderAt("/set-password");

    expect(screen.getByRole("heading", { name: /link is incomplete/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/^new password$/i)).not.toBeInTheDocument();
  });
});
