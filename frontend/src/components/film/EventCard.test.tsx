import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryRouter } from "react-router";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { env } from "@/env";
import { EventCard, type UpdateFilm } from "./EventCard";
import { eventTypeLabel } from "./labels";
import type { FilmEvent } from "@/api/types";

const event: FilmEvent = {
  event_id: "evt-1",
  event_type: "casting",
  confidence: "confirmed",
  created_at: "2026-06-30T00:00:00Z",
  occurred_at: "2026-06-30T00:00:00Z",
  summary: "Bogus recast.",
  summary_edited: false,
  status: "published",
  superseded_by: null,
  video_key: null,
  provenance: "story",
  sources: [{ url: "https://x.test/a", source: "ScreenRant", title: "t", published_at: null }],
};

/** Renders one row. `newsBacked` defaults to true, as the fixture is a trade story. */
function renderCard(
  overrides: Partial<FilmEvent> = {},
  { newsBacked = true, film }: { newsBacked?: boolean; film?: UpdateFilm } = {},
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const cardEvent = { ...event, ...overrides };
  const router = createMemoryRouter([
    {
      path: "/",
      element: <EventCard event={cardEvent} newsBacked={newsBacked} film={film} />,
    },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

it("badges nothing on a confirmed event (NEU-3074: only the unconfirmed are marked)", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(screen.queryByText("confirmed")).toBeNull();
  expect(screen.queryByText("unconfirmed")).toBeNull();
});

it("badges a rumored event as unconfirmed", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ confidence: "rumored" });
  await screen.findByText("Bogus recast.");
  expect(screen.getByText("unconfirmed")).toBeInTheDocument();
});

it("badges a confidence it does not know as unconfirmed, never as confirmed", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ confidence: "verified" });
  await screen.findByText("Bogus recast.");
  expect(screen.getByText("unconfirmed")).toBeInTheDocument();
});

it("puts the unconfirmed badge before the sentence", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ confidence: "rumored" });
  const sentence = await screen.findByText(/Bogus recast\./);
  expect(sentence.firstElementChild).toHaveTextContent("unconfirmed");
});

it("badges nothing on an update with no linked story, even an unconfirmed one", async () => {
  // NEU-3085 D-7: only a trade story carries it; a TMDB update's trust note speaks for it.
  server.use(meHandler({ is_admin: false }));
  renderCard({ confidence: "rumored", sources: [] }, { newsBacked: false });
  await screen.findByText("Bogus recast.");
  expect(screen.queryByText("unconfirmed")).toBeNull();
});

it.each(["casting", "company_attached", "trailer", "something_new"])(
  "shows no type label on a %s row (NEU-3085 D-6)",
  async (eventType) => {
    server.use(meHandler({ is_admin: false }));
    renderCard({ event_type: eventType });
    await screen.findByText("Bogus recast.");
    expect(screen.queryByText(eventTypeLabel(eventType))).toBeNull();
  },
);

it("dates the row by the day it happened, with its year, and gives no second date", async () => {
  // NEU-3085 D-2, D-4: published four days later, the row still says the day it happened.
  server.use(meHandler({ is_admin: false }));
  renderCard({ occurred_at: "2026-06-23T09:00:00Z", created_at: "2026-06-27T10:00:00Z" });
  await screen.findByText("Bogus recast.");
  const times = document.querySelectorAll("time");
  expect(times).toHaveLength(1);
  expect(times[0]).toHaveAttribute("dateTime", "2026-06-23T09:00:00Z");
  expect(times[0]).toHaveTextContent("Jun 23, 2026");
  expect(screen.queryByText(/Jun 27/)).toBeNull();
  expect(screen.queryByText(/first seen/)).toBeNull();
});

it("names a trade story's outlets after the date, each a link to its story", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({
    sources: [
      { url: "https://x.test/a", source: "Variety", title: "Story A", published_at: null },
      { url: "https://x.test/b", source: "Deadline", title: "Story B", published_at: null },
    ],
  });
  await screen.findByText("Bogus recast.");
  const line = document.querySelector("time")!.parentElement!;
  expect(line).toHaveTextContent("Jun 30, 2026 · Variety · Deadline");
  const variety = within(line).getByRole("link", { name: "Variety" });
  expect(variety).toHaveAttribute("href", "https://x.test/a");
  expect(variety).toHaveAttribute("target", "_blank");
  expect(variety).toHaveAttribute("title", "Story A");
  expect(within(line).getByRole("link", { name: "Deadline" })).toBeInTheDocument();
  expect(screen.queryByText("Sources")).toBeNull();
});

it.each([
  ["release_date", "From TMDB"],
  ["production_wrap", "From TMDB"],
  ["casting", "Listed on TMDB, not verified"],
  ["company_removed", "Listed on TMDB, not verified"],
  ["something_new", "Listed on TMDB, not verified"],
])("gives a %s update with no story its group's trust note", async (eventType, note) => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ event_type: eventType, provenance: "catalog", sources: [] }, { newsBacked: false });
  await screen.findByText("Bogus recast.");
  expect(document.querySelector("time")!.parentElement).toHaveTextContent(`Jun 30, 2026 · ${note}`);
});

it("gives a trade story the API sent no outlets for the date alone", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ sources: [] });
  await screen.findByText("Bogus recast.");
  expect(document.querySelector("time")!.parentElement).toHaveTextContent(/^Jun 30, 2026$/);
});

it("names and links its film above the sentence when given one", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard(
    {},
    {
      film: {
        ref: "1368337-the-odyssey",
        title: "The Odyssey",
        parts: {
          production_countries: ["USA"],
          directors: ["Christopher Nolan"],
          release_year: 2026,
          arc_stage: "shooting",
        },
      },
    },
  );
  await screen.findByText("Bogus recast.");
  const link = screen.getByRole("link", { name: /The Odyssey/ });
  expect(link).toHaveAttribute("href", "/film/1368337-the-odyssey");
  expect(link).toHaveTextContent("The Odyssey (USA, Dir: Christopher Nolan, 2026)");
  // Inside the anchored row, so a link to the update lands on its film's name.
  expect(document.getElementById("event-evt-1")).toContainElement(link);
});

it("names no film when given none", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(document.querySelectorAll("article a[href^='/film/']")).toHaveLength(0);
});

it("anchors every card by event id so a retraction marker can point at it", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(document.getElementById("event-evt-1")?.tagName).toBe("ARTICLE");
});

it("marks a superseded event 'later retracted', linked to the retraction on the page", async () => {
  // D-2: the original stays in place on every surface; the marker is the only change.
  server.use(meHandler({ is_admin: false }));
  renderCard({ status: "superseded", superseded_by: "evt-9" });
  await screen.findByText("Bogus recast.");
  const marker = screen.getByRole("link", { name: /later retracted/i });
  // On the page it sits on: the card is rendered at "/" here.
  expect(marker).toHaveAttribute("href", "/#event-evt-9");
});

it("still marks a superseded event whose retraction id is missing, without a link", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ status: "superseded", superseded_by: null });
  await screen.findByText("Bogus recast.");
  expect(screen.getByText(/later retracted/i)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /later retracted/i })).toBeNull();
});

it("renders no retraction marker on a published event", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(screen.queryByText(/later retracted/i)).toBeNull();
});

it("hides admin controls for non-admins", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  // wait for auth to resolve, then assert no delink control
  await waitFor(() => expect(screen.getByText("Bogus recast.")).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: /delink/i })).toBeNull();
});

it("delinks a source and revalidates for an admin", async () => {
  server.use(meHandler({ is_admin: true }));
  let called = false;
  server.use(
    http.post(`${env.apiBaseUrl}/admin/events/evt-1/delink`, () => {
      called = true;
      return HttpResponse.json({ delinked: 1, event_removed: true, resummarize_queued: false });
    }),
  );
  renderCard();
  const btn = await screen.findByRole("button", { name: /delink ScreenRant/i });
  await userEvent.click(btn);
  await waitFor(() => expect(called).toBe(true));
});

it("hides edit and reset controls for non-admins (edited badge still shows)", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ summary_edited: true });
  await waitFor(() => expect(screen.getByText("Bogus recast.")).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: /^edit$/i })).toBeNull();
  expect(screen.queryByRole("button", { name: /reset to ai/i })).toBeNull();
  expect(screen.getByText("edited")).toBeInTheDocument();
});

it("shows the edited badge and Reset to AI only when summary_edited is true", async () => {
  server.use(meHandler({ is_admin: true }));
  renderCard({ summary_edited: true });
  await screen.findByText("Bogus recast.");
  expect(screen.getByText("edited")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: /reset to ai/i })).toBeInTheDocument();
});

it("hides Reset to AI when the summary has never been edited", async () => {
  server.use(meHandler({ is_admin: true }));
  renderCard({ summary_edited: false });
  await screen.findByText("Bogus recast.");
  expect(screen.queryByText("edited")).toBeNull();
  expect(screen.queryByRole("button", { name: /reset to ai/i })).toBeNull();
});

it("edits the summary and shows the new text and edited badge", async () => {
  server.use(meHandler({ is_admin: true }));
  let receivedBody: unknown = null;
  server.use(
    http.patch(`${env.apiBaseUrl}/admin/events/evt-1/summary`, async ({ request }) => {
      receivedBody = await request.json();
      return HttpResponse.json({
        summary: "Updated summary.",
        edited: true,
        edited_at: "2026-07-06T00:00:00Z",
      });
    }),
  );
  renderCard();
  await screen.findByText("Bogus recast.");
  await userEvent.click(await screen.findByRole("button", { name: /^edit$/i }));
  const textarea = await screen.findByRole("textbox");
  await userEvent.clear(textarea);
  await userEvent.type(textarea, "Updated summary.");
  await userEvent.click(screen.getByRole("button", { name: /^save$/i }));
  expect(receivedBody).toEqual({ summary: "Updated summary." });
  await waitFor(() => expect(screen.getByText("Updated summary.")).toBeInTheDocument());
  expect(screen.getByText("edited")).toBeInTheDocument();
});

it("resets the summary to AI after confirmation", async () => {
  server.use(meHandler({ is_admin: true }));
  let called = false;
  server.use(
    http.delete(`${env.apiBaseUrl}/admin/events/evt-1/summary`, () => {
      called = true;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  renderCard({ summary_edited: true });
  await screen.findByText("Bogus recast.");
  await userEvent.click(await screen.findByRole("button", { name: /reset to ai/i }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: /reset to ai/i }));
  await waitFor(() => expect(called).toBe(true));
});

it("shows the outlets on a catalog event that has gained sources", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ provenance: "catalog" });
  await screen.findByText("Bogus recast.");
  expect(screen.getByRole("link", { name: "ScreenRant" })).toBeInTheDocument();
  expect(screen.queryByText("via TMDB")).toBeNull();
});

// D-28: the body names providers ("Now streaming on Netflix."), so TMDB's terms want the
// JustWatch credit here too — the film page's where-to-watch box is not the only surface that
// names them (NEU-1402).
it("credits JustWatch on a now_available card", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ event_type: "now_available", summary: "Now streaming on Netflix." });
  await screen.findByText("Now streaming on Netflix.");
  expect(screen.getByText(/JustWatch/)).toBeInTheDocument();
});

it("leaves every other beat without the attribution line", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(screen.queryByText(/JustWatch/)).toBeNull();
});

// D-35: a poll-born trailer card carries the YouTube key, so the card itself can play it
// instead of sending the reader off to YouTube (NEU-1386).
it("offers an inline player on a trailer card that carries a video key", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ event_type: "trailer", summary: "A trailer is out.", video_key: "abc123" });
  await screen.findByText("A trailer is out.");

  const watch = screen.getByRole("button", { name: "Watch trailer" });
  expect(document.querySelector("iframe")).toBeNull();
  await userEvent.click(watch);
  expect(document.querySelector("iframe")).toHaveAttribute(
    "src",
    "https://www.youtube-nocookie.com/embed/abc123",
  );
});

// A story-born trailer card is outlets reporting a trailer, with no video behind it — the
// backend nulls `video_key` there, and the card falls back to its sources.
it("offers no player on a trailer card with no video key", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard({ event_type: "trailer", summary: "A trailer is coming.", video_key: null });
  await screen.findByText("A trailer is coming.");
  expect(screen.queryByRole("button", { name: "Watch trailer" })).toBeNull();
});

it("offers no player on an ordinary card", async () => {
  server.use(meHandler({ is_admin: false }));
  renderCard();
  await screen.findByText("Bogus recast.");
  expect(screen.queryByRole("button", { name: "Watch trailer" })).toBeNull();
});

// Nothing validates these payloads at runtime, so a frontend deployed ahead of the backend
// half (NEU-1385) sees the field missing, not null. A strict `!== null` guard would put a
// player pointed at /embed/undefined on every card on the page.
it("offers no player when the API omits video_key entirely", async () => {
  server.use(meHandler({ is_admin: false }));
  // Spread-and-delete, not destructuring: oxlint rejects the unused rest sibling.
  const withoutKey = { ...event } as Partial<FilmEvent>;
  delete withoutKey.video_key;
  renderCard(withoutKey);
  await screen.findByText("Bogus recast.");
  expect(screen.queryByRole("button", { name: "Watch trailer" })).toBeNull();
  expect(document.querySelector("iframe")).toBeNull();
});
