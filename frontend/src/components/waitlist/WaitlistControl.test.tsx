import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthProvider } from "@/components/AuthContext";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { signupPolicyFails, signupPolicyHandler } from "@/test/msw/signup-policy";
import { myWaitlistHandlers } from "@/test/msw/waitlist";
import { WaitlistControl } from "./WaitlistControl";

function renderControl() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/",
      Component: () => (
        <>
          <WaitlistControl />
          <p>Account ready</p>
        </>
      ),
    },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const joinButton = () => screen.queryByRole("button", { name: "Tell me when subscriptions open" });
const leaveButton = () => screen.queryByRole("button", { name: "Take me off" });

describe("WaitlistControl", () => {
  describe("render states (WL-19)", () => {
    it("offers to join when not on the list and the waitlist is open", async () => {
      server.use(meHandler(), ...myWaitlistHandlers().handlers);
      renderControl();
      expect(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeInTheDocument();
      expect(leaveButton()).not.toBeInTheDocument();
    });

    it("says the account is on the list, with its address, and offers to leave", async () => {
      server.use(
        meHandler({ email: "locked@example.com" }),
        ...myWaitlistHandlers({ joined: true }).handlers,
      );
      renderControl();
      expect(
        await screen.findByText(
          "You're on the list. We'll email locked@example.com once, when subscriptions open.",
        ),
      ).toBeInTheDocument();
      expect(leaveButton()).toBeInTheDocument();
      expect(joinButton()).not.toBeInTheDocument();
    });

    it("still offers to leave once the waitlist has closed", async () => {
      server.use(
        meHandler(),
        signupPolicyHandler({ waitlist_open: false }),
        ...myWaitlistHandlers({ joined: true }).handlers,
      );
      renderControl();
      expect(await screen.findByRole("button", { name: "Take me off" })).toBeInTheDocument();
    });

    it("renders nothing when not on the list and the waitlist is closed", async () => {
      const waitlist = myWaitlistHandlers();
      server.use(meHandler(), signupPolicyHandler({ waitlist_open: false }), ...waitlist.handlers);
      renderControl();
      await screen.findByText("Account ready");
      await waitForRead(waitlist.calls);
      expect(joinButton()).not.toBeInTheDocument();
      expect(screen.queryByText(/on the list/i)).not.toBeInTheDocument();
    });

    it("renders nothing when not on the list and the policy is unknown", async () => {
      const waitlist = myWaitlistHandlers();
      server.use(meHandler(), signupPolicyFails(), ...waitlist.handlers);
      renderControl();
      await waitForRead(waitlist.calls);
      expect(joinButton()).not.toBeInTheDocument();
    });

    it("renders nothing while the membership read is in flight", async () => {
      let reads = 0;
      server.use(
        meHandler(),
        http.get(`${env.apiBaseUrl}/me/waitlist`, async () => {
          reads += 1;
          await delay("infinite");
          return HttpResponse.json({ joined_at: null });
        }),
      );
      renderControl();
      await screen.findByText("Account ready");
      await expect.poll(() => reads).toBe(1);
      expect(joinButton()).not.toBeInTheDocument();
      expect(leaveButton()).not.toBeInTheDocument();
    });
  });

  describe("joining and leaving", () => {
    it("joins in one click, with the CSRF header, and shows the joined state", async () => {
      const waitlist = myWaitlistHandlers();
      server.use(meHandler({ email: "locked@example.com" }), ...waitlist.handlers);
      renderControl();

      await userEvent.click(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      );

      expect(
        await screen.findByText(/You're on the list. We'll email locked@example.com/),
      ).toBeInTheDocument();
      expect(waitlist.calls.put).toBe(1);
      expect(waitlist.calls.csrf).toEqual(["test-csrf"]);
      // The answer was written into the query, not re-read.
      expect(waitlist.calls.get).toBe(1);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("leaves in one click and offers to join again", async () => {
      const waitlist = myWaitlistHandlers({ joined: true });
      server.use(meHandler(), ...waitlist.handlers);
      renderControl();

      await userEvent.click(await screen.findByRole("button", { name: "Take me off" }));

      expect(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/on the list/i)).not.toBeInTheDocument();
      expect(waitlist.calls.delete).toBe(1);
      expect(waitlist.calls.get).toBe(1);
    });

    it("says the waitlist is closed when a join is refused with waitlist_closed", async () => {
      server.use(
        meHandler(),
        ...myWaitlistHandlers({ joinStatus: 403, detail: "waitlist_closed" }).handlers,
      );
      renderControl();

      await userEvent.click(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      );

      expect(await screen.findByRole("alert")).toHaveTextContent("The waitlist is closed.");
      expect(joinButton()).toBeInTheDocument();
    });

    it("says something went wrong when a leave fails otherwise", async () => {
      server.use(meHandler(), ...myWaitlistHandlers({ joined: true, leaveStatus: 500 }).handlers);
      renderControl();

      await userEvent.click(await screen.findByRole("button", { name: "Take me off" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Something went wrong. Please try again.",
      );
      expect(screen.getByText(/You're on the list/)).toBeInTheDocument();
    });
  });
});

/** Waits until the membership has been read, so "renders nothing" is asserted after the
 *  answer arrived rather than before it was asked for. */
async function waitForRead(calls: { get: number }) {
  await expect.poll(() => calls.get).toBe(1);
  // One more tick for the answer to render.
  await new Promise((r) => setTimeout(r, 0));
}
