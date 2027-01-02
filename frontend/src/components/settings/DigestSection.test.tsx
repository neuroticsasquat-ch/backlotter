import { describe, expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { settingsHandlers } from "@/test/msw/settings";
import { renderSettingsSection } from "@/test/render-settings-section";
import { DigestSection } from "./DigestSection";

describe("DigestSection", () => {
  it("says what each cadence sends, the slate day included (DC-15)", async () => {
    renderSettingsSection(<DigestSection unsubscribed={false} />);

    expect(await screen.findByRole("radio", { name: /daily/i })).toBeInTheDocument();
    expect(
      screen.getByText(
        "What happened to the films, people, studios and franchises you follow, one entry per film — and on Thursdays, the dates coming up for the films among them.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Every morning there is news on your follows, plus your slate on Thursdays.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Your slate and the week's news, in one mail every Thursday. The default."),
    ).toBeInTheDocument();
    expect(screen.getByText("No mail. Everything is still on your timeline.")).toBeInTheDocument();
  });

  it("shows the saved cadence as the checked option", async () => {
    renderSettingsSection(<DigestSection unsubscribed={false} />, {
      settings: settingsHandlers({ digest_cadence: "daily" }),
    });

    expect(await screen.findByRole("radio", { name: /daily/i })).toBeChecked();
    expect(screen.getByRole("radio", { name: /weekly/i })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /off/i })).not.toBeChecked();
  });

  it("persists a change and reads it back", async () => {
    const settings = renderSettingsSection(<DigestSection unsubscribed={false} />);

    expect(await screen.findByRole("radio", { name: /weekly/i })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: /off/i }));

    await waitFor(() => expect(settings.patches).toEqual([{ digest_cadence: "off" }]));
    expect(settings.current().digest_cadence).toBe("off");
    await waitFor(() => expect(screen.getByRole("radio", { name: /off/i })).toBeChecked());
    expect(await screen.findByText(/saved/i)).toBeInTheDocument();
  });

  it("puts the cadence back when the save is refused", async () => {
    renderSettingsSection(<DigestSection unsubscribed={false} />, {
      settings: settingsHandlers({ digest_cadence: "weekly" }),
    });
    // Registered after the section's own handlers so this one takes precedence over them.
    server.use(
      http.patch(`${env.apiBaseUrl}/me/settings`, () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );

    expect(await screen.findByRole("radio", { name: /weekly/i })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: /daily/i }));

    // The server still says weekly, and the control has to agree with it once the request
    // has failed rather than keep showing a choice that did not land.
    await waitFor(() => expect(screen.getByRole("radio", { name: /weekly/i })).toBeChecked());
    expect(screen.queryByText(/saved/i)).not.toBeInTheDocument();
  });

  describe("for a free account (FT-11)", () => {
    const LOCKED = "Daily is part of the subscription.";
    const free = (digest_cadence: "daily" | "weekly" | "off") => ({
      me: { entitled: false },
      settings: settingsHandlers({ digest_cadence, ical_token: null }),
    });

    it.each([
      ["weekly", "off"],
      ["off", "weekly"],
    ] as const)("moves from %s to %s", async (from, to) => {
      const settings = renderSettingsSection(<DigestSection unsubscribed={false} />, free(from));

      await userEvent.click(await screen.findByRole("radio", { name: new RegExp(to, "i") }));

      await waitFor(() => expect(settings.patches).toEqual([{ digest_cadence: to }]));
      expect(await screen.findByText(/saved/i)).toBeInTheDocument();
      expect(screen.getByRole("radio", { name: new RegExp(to, "i") })).toBeChecked();
    });

    it("shows daily as locked, says why, and does not let it be chosen", async () => {
      const settings = renderSettingsSection(
        <DigestSection unsubscribed={false} />,
        free("weekly"),
      );

      const daily = await screen.findByRole("radio", { name: /daily/i });
      expect(daily).toBeDisabled();
      expect(daily).toHaveAccessibleDescription(LOCKED);
      await userEvent.click(daily);
      expect(screen.getByRole("radio", { name: /weekly/i })).toBeChecked();
      expect(settings.patches).toEqual([]);
    });

    it("shows a stored daily as weekly, which is what it is sent, and leaves it stored", async () => {
      const settings = renderSettingsSection(<DigestSection unsubscribed={false} />, free("daily"));

      expect(await screen.findByRole("radio", { name: /weekly/i })).toBeChecked();
      expect(screen.getByRole("radio", { name: /daily/i })).not.toBeChecked();
      expect(screen.getByText(LOCKED)).toBeInTheDocument();
      expect(settings.current().digest_cadence).toBe("daily");
    });
  });

  it("locks nothing for an entitled account", async () => {
    renderSettingsSection(<DigestSection unsubscribed={false} />);

    expect(await screen.findByRole("radio", { name: /daily/i })).toBeEnabled();
    expect(screen.queryByText("Daily is part of the subscription.")).not.toBeInTheDocument();
  });
});
