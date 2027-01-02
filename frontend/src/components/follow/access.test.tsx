import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { delay, http, HttpResponse } from "msw";
import type { AuthedUser } from "@/api/types";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { AuthProvider, useAuth } from "@/components/AuthContext";
import { useFollowAccess } from "@/components/follow/access";
import { writeTimelineHint } from "@/lib/timeline-hint";

function Probe() {
  const { resolving } = useAuth();
  return (
    <>
      <p>access: {useFollowAccess()}</p>
      <p>{resolving ? "resolving" : "settled"}</p>
    </>
  );
}

type Answer = "entitled" | "free" | "unverified" | "entitled but unverified" | "anonymous";

/** `/me` held open for a real window, then answering with that account or a 401. */
function slowMe(answer: Answer) {
  return http.get(`${env.apiBaseUrl}/me`, async () => {
    await delay(100);
    if (answer === "anonymous") {
      return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
    }
    return HttpResponse.json({
      id: "u1",
      email: "a@b.com",
      display_name: "Test User",
      is_admin: false,
      email_verified: answer === "entitled" || answer === "free",
      entitled: answer === "entitled" || answer === "entitled but unverified",
      created_at: new Date().toISOString(),
      csrf_token: "t",
    });
  });
}

function renderProbe(qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Probe />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const hint = () => writeTimelineHint({ email_verified: true } as AuthedUser);

describe("useFollowAccess (NEU-1468, NEU-3481)", () => {
  it("is hinted while /me is in flight and the hint is present", () => {
    hint();
    server.use(slowMe("entitled"));
    renderProbe();
    expect(screen.getByText("access: hinted")).toBeInTheDocument();
  });

  it("is anonymous while /me is in flight and there is no hint", () => {
    server.use(slowMe("entitled"));
    renderProbe();
    expect(screen.getByText("access: anonymous")).toBeInTheDocument();
  });

  describe.each([true, false])("once /me has answered, with the hint: %s", (hinted) => {
    it.each([
      ["entitled", "ready"],
      ["free", "free"],
      ["unverified", "unverified"],
      // Following needs a verified address, entitled or not (FT-4).
      ["entitled but unverified", "unverified"],
      ["anonymous", "anonymous"],
    ] as const)("resolves %s as %s", async (answer, state) => {
      if (hinted) hint();
      server.use(slowMe(answer));
      renderProbe();
      expect(screen.getByText(`access: ${hinted ? "hinted" : "anonymous"}`)).toBeInTheDocument();
      // The probe above is already up for a 401, so wait for the read itself to settle.
      await waitFor(() => expect(screen.getByText("settled")).toBeInTheDocument());
      expect(screen.getByText(`access: ${state}`)).toBeInTheDocument();
    });
  });

  it("is hinted over a cached null while a refetch is in flight (the post-login landing)", () => {
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false, refetchOnMount: "always" } },
    });
    qc.setQueryData(["me"], null);
    hint();
    server.use(slowMe("entitled"));
    renderProbe(qc);
    expect(screen.getByText("access: hinted")).toBeInTheDocument();
  });

  it("is anonymous when the hint is present but nothing is being read", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["me"], null);
    hint();
    renderProbe(qc);
    expect(screen.getByText("access: anonymous")).toBeInTheDocument();
  });
});
