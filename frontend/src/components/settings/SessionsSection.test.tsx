import { describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { server } from "@/test/msw/server";
import { renderSettingsSection } from "@/test/render-settings-section";
import {
  UA_FIREFOX_WINDOWS,
  UA_SAFARI_IPHONE,
  makeSession,
  sessionsHandlers,
} from "@/test/msw/sessions";
import { SessionsSection } from "./SessionsSection";

const mine = makeSession({ id: "s-mine", ip: "203.0.113.7" });
const phone = makeSession({
  id: "s-phone",
  current: false,
  user_agent: UA_SAFARI_IPHONE,
  ip: "198.51.100.23",
  created_at: "2026-10-04T08:00:00Z",
  last_seen_at: "2026-11-20T08:00:00Z",
});
const laptop = makeSession({
  id: "s-laptop",
  current: false,
  user_agent: UA_FIREFOX_WINDOWS,
  ip: null,
});

function renderWith(items: Parameters<typeof sessionsHandlers>[0], me = { entitled: true }) {
  const sessions = sessionsHandlers(items);
  server.use(...sessions.handlers);
  renderSettingsSection(<SessionsSection />, { me });
  return sessions;
}

const rows = async () => within(await screen.findByRole("list", { name: /your sessions/i }));
const rowNamed = async (label: string) =>
  (await screen.findByText(label)).closest("li") as HTMLElement;

describe("SessionsSection (AM-9)", () => {
  it("lists one row per session, with its label, IP and both dates", async () => {
    renderWith([mine, phone, laptop]);

    expect((await rows()).getAllByRole("listitem")).toHaveLength(3);
    const row = within(await rowNamed("Safari on iOS"));
    expect(row.getByText("198.51.100.23")).toBeInTheDocument();
    expect(row.getByText("Signed in Oct 4, 2026")).toBeInTheDocument();
    expect(row.getByText("Last active Nov 20, 2026")).toBeInTheDocument();
    // A session that signed in with no address recorded still says so.
    expect(within(await rowNamed("Firefox on Windows")).getByText(/unknown ip/i)).toBeVisible();
  });

  it("keeps the raw user agent on the label, as its title", async () => {
    renderWith([mine, phone]);

    expect(await screen.findByText("Safari on iOS")).toHaveAttribute("title", UA_SAFARI_IPHONE);
  });

  it("says once that the IP is where the session signed in", async () => {
    renderWith([mine, phone, laptop]);

    expect(
      await screen.findAllByText(/where that session signed in, not where it is now/i),
    ).toHaveLength(1);
  });

  it("marks the caller's own row 'This device', with no Sign out on it", async () => {
    renderWith([mine, phone]);

    const row = within(await rowNamed("Chrome on macOS"));
    expect(row.getByText("This device")).toBeInTheDocument();
    expect(row.queryByRole("button")).not.toBeInTheDocument();
    expect(
      within(await rowNamed("Safari on iOS")).getByRole("button", { name: /sign out/i }),
    ).toBeVisible();
  });

  it("ends another session and takes its row away", async () => {
    const sessions = renderWith([mine, phone, laptop]);

    await userEvent.click(
      within(await rowNamed("Safari on iOS")).getByRole("button", { name: /sign out/i }),
    );

    await waitFor(() => expect(screen.queryByText("Safari on iOS")).not.toBeInTheDocument());
    expect(sessions.ended).toEqual(["s-phone"]);
    expect((await rows()).getAllByRole("listitem")).toHaveLength(2);
  });

  it("offers no 'Sign out everywhere else' when the caller's is the only session", async () => {
    renderWith([mine]);

    expect(await screen.findByText("This device")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /sign out everywhere else/i }),
    ).not.toBeInTheDocument();
  });

  it("signs out everywhere else behind a confirm, leaving only this device", async () => {
    const sessions = renderWith([mine, phone, laptop]);

    await userEvent.click(await screen.findByRole("button", { name: /sign out everywhere else/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Sign out" }));

    await waitFor(() => expect(sessions.endedOthers()).toBe(1));
    await waitFor(async () => expect((await rows()).getAllByRole("listitem")).toHaveLength(1));
    expect(screen.getByText("This device")).toBeInTheDocument();
    // With nothing else left, the button goes with them.
    expect(
      screen.queryByRole("button", { name: /sign out everywhere else/i }),
    ).not.toBeInTheDocument();
  });

  it("ends nothing when the confirm is cancelled", async () => {
    const sessions = renderWith([mine, phone]);

    await userEvent.click(await screen.findByRole("button", { name: /sign out everywhere else/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(sessions.endedOthers()).toBe(0);
    expect(screen.getByText("Safari on iOS")).toBeInTheDocument();
  });

  it("renders for an account without a grant (AM-3)", async () => {
    renderWith([mine, phone], { entitled: false });

    expect(await screen.findByText("This device")).toBeInTheDocument();
    expect(screen.getByText("Safari on iOS")).toBeInTheDocument();
  });
});
