import { useState } from "react";
import type { EntityEvent, EntityEventsPage } from "@/api/types";
import { ENTITY_EVENTS_PAGE_SIZE, getEntityEvents, type EntityEventsKind } from "@/api/public";
import { FilmTitleLink } from "@/components/entity/FilmTitleLink";
import { SectionWrapper } from "@/components/feed/FeedDayGroups";
import { UpdateTypeGroups } from "@/components/feed/UpdateTypeGroups";
import { EventCard } from "@/components/film/EventCard";
import {
  NOT_YET_REPORTED_LABEL,
  NOT_YET_REPORTED_QUALIFIER,
  SECTION_SPLIT_EXPLAINER,
} from "@/components/film/labels";
import { env } from "@/env";
import { layoutEntityActivity } from "@/lib/entity-activity";

/** The line under the heading, in the second person because the section is an argument for the
 *  button above it: this is what the follow would have delivered. */
export const ACTIVITY_EMPTY = "Nothing yet — you'll hear when they join or leave a film";

/**
 * An entity page's **Recent activity**: the attach, detach and `canceled` cards this entity's
 * own follow would deliver (EF-18), newest first.
 *
 * The same {@link EventCard} the film page's timeline draws, over the same event fields — the
 * point of the section is that the reader sees the card they would get, not a preview of one.
 *
 * Laid out as the timeline lays out an entity block (NEU-3051): by day, then In the news
 * before Not yet reported, then, under Not yet reported, by update type (Attached, Detached,
 * Canceled, Other updates). Pills follow the timeline's rule too: both under In the news; no
 * confidence pill under Not yet reported, whose heading says "(unconfirmed)"; and no beat pill
 * under an update-type heading that names the beat, which is all of them but Other updates
 * (NR-5). The layout is `layoutEntityActivity`'s, over every card loaded so far, so a day that
 * straddles two pages is one day after Load more. An earlier version gave each card its own
 * date line and no grouping, on the reasoning that one entity's stream is thin; a studio's is
 * not, and twenty cards read as twenty date lines and forty pills.
 *
 * Each card also gets its film's title above it, linked to the film's page (NEU-3049) and
 * written as the feed writes it, with its title parenthetical (NEU-3050). A summary is written
 * to sit under its film ("… joins the crew.", "The film has been canceled."), and this is the
 * one list whose cards are on different films with no film heading over them. The title is
 * drawn here rather than in `EventCard`, which the film page shares and which must not start
 * naming the film the reader is already on.
 *
 * Paging is keyset, so it appends rather than replacing: the first page is server-rendered by
 * the route's loader and "Load more" fetches the next cursor browser-side (unsigned — the
 * request already carries the visitor's own IP, `lib/ssr-origin.ts`). A page that comes back
 * null means the entity 404'd between the two requests, which ends the list rather than
 * throwing over a card stream.
 */
export function EntityActivitySection({
  kind,
  entityRef,
  initial,
}: {
  kind: EntityEventsKind;
  entityRef: string;
  initial: EntityEventsPage;
}) {
  const [items, setItems] = useState(initial.items);
  const [cursor, setCursor] = useState(initial.next_cursor);
  const [loading, setLoading] = useState(false);

  // Reset when the loader hands over a different page — React's documented "adjusting state
  // when a prop changes", not an effect, so the new entity never paints behind the old one's
  // cards. The header's `SearchBox` is what makes this reachable: searching a second person
  // from a person page is a same-route navigation, so this component stays mounted across it
  // and `useState` alone would keep the first person's stream while `entityRef` moved on —
  // "Load more" would then append the second person's page 2 under the first person's page 1.
  const [synced, setSynced] = useState(initial);
  if (synced !== initial) {
    setSynced(initial);
    setItems(initial.items);
    setCursor(initial.next_cursor);
  }

  async function loadMore() {
    if (loading || !cursor) return;
    setLoading(true);
    try {
      const next = await getEntityEvents(env.apiBaseUrl, kind, entityRef, {
        limit: ENTITY_EVENTS_PAGE_SIZE,
        cursor,
      });
      setItems((prev) => [...prev, ...(next?.items ?? [])]);
      setCursor(next?.next_cursor ?? null);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="mt-8">
      <h2 className="text-sm font-semibold text-foreground">Recent activity</h2>
      {items.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">{ACTIVITY_EMPTY}</p>
      ) : (
        <>
          <p className="mt-1 text-sm text-muted-foreground">{SECTION_SPLIT_EXPLAINER}</p>
          <div className="mt-4 space-y-6">
            {layoutEntityActivity(items).map((day) => (
              <section key={day.dayKey}>
                <h3 className="text-sm font-medium text-muted-foreground">
                  <time dateTime={day.dayKey}>{day.heading}</time>
                </h3>
                <div className="mt-2">
                  {day.news.length > 0 && (
                    <SectionWrapper label="In the news" headingAs="h4">
                      <ActivityCards events={day.news} day={day.dayKey} showBeat showConfidence />
                    </SectionWrapper>
                  )}
                  {day.notYetReported.length > 0 && (
                    <SectionWrapper
                      label={NOT_YET_REPORTED_LABEL}
                      qualifier={NOT_YET_REPORTED_QUALIFIER}
                      headingAs="h4"
                    >
                      <UpdateTypeGroups
                        groups={day.notYetReported}
                        headingAs="h5"
                        renderGroup={(group) => (
                          <ActivityCards
                            events={group.events}
                            day={day.dayKey}
                            showBeat={group.key === "other"}
                            showConfidence={false}
                          />
                        )}
                      />
                    </SectionWrapper>
                  )}
                </div>
              </section>
            ))}
          </div>
          {cursor && (
            <div className="mt-6 text-center">
              <button
                type="button"
                onClick={loadMore}
                disabled={loading}
                className="rounded-md border border-border px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
              >
                {loading ? "Loading…" : "Load more"}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

/**
 * The cards under one heading: an In the news section, or one update type of Not yet reported.
 *
 * `day` is the heading the cards sit under, the UTC day of `created_at`, which is when we
 * published them (ADR-0016). Each card takes it, so a beat that happened on another day
 * discloses "first seen".
 */
function ActivityCards({
  events,
  day,
  showBeat,
  showConfidence,
}: {
  events: EntityEvent[];
  day: string;
  showBeat: boolean;
  showConfidence: boolean;
}) {
  return (
    <ol className="mt-2 space-y-4">
      {events.map((event) => (
        <li key={event.event_id} className="border-l-2 border-border pl-3">
          {/* Both or neither: a card from an API older than NEU-3049 has no film fields at
              all, and a title with no ref would have nowhere to link. */}
          {event.film_ref && event.film_title ? (
            <p>
              <FilmTitleLink filmRef={event.film_ref} title={event.film_title} parts={event} />
            </p>
          ) : null}
          <div className="mt-1">
            <EventCard
              event={event}
              day={day}
              showBeat={showBeat}
              showConfidence={showConfidence}
            />
          </div>
        </li>
      ))}
    </ol>
  );
}
