import { useState } from "react";
import { Link, useLocation, useRevalidator } from "react-router";
import { toast } from "sonner";
import type { FilmEvent } from "@/api/types";
import { useAuth } from "@/components/AuthContext";
import { deleteEvent, delinkSource, editSummary, resetSummary } from "@/api/moderation";
import { FilmTitleLink } from "@/components/entity/FilmTitleLink";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { updateGroupOf } from "@/lib/feed-groups";
import { type FilmParentheticalInput, formatEventDate } from "@/lib/format";
import { RETRACTED_LABEL, TRUST_NOTES, confidenceLabel, eventAnchorId } from "./labels";
import { JustWatchAttribution } from "./JustWatchAttribution";
import { SourceLinks } from "./SourceLinks";
import { TrailerEmbed } from "./TrailerEmbed";
import { EditSummaryDialog } from "./EditSummaryDialog";

const PILL =
  "inline-block rounded px-1.5 py-0.5 align-middle text-[11px] font-medium uppercase leading-none tracking-wide";

/** The confidence badge's colour. Only an unconfirmed event carries one (NEU-3074). */
const UNCONFIRMED_PILL = "bg-amber-100 text-amber-800";

/** The film an update is about, named above it where the page is not that film's own. */
export interface UpdateFilm {
  ref: string;
  title: string;
  /** The title parenthetical's parts (NEU-3050); an API older than that sends none. */
  parts: Partial<FilmParentheticalInput>;
}

/**
 * One row of a page's update list (NEU-3085 D-3, D-8), on a film page and on a studio,
 * franchise or person page alike:
 *
 * 1. `film`'s title with its parenthetical, linked. A film page passes none.
 * 2. The sentence, after an "Unconfirmed" pill on a trade story that is not confirmed (D-7), and
 *    before its "edited" and "later retracted" markers.
 * 3. One small grey line: the day the update happened, with its year (D-4), then its source
 *    (D-5). A trade story names its outlets, each a link; an update with no linked story gives
 *    the trust note of the group its type is in, "From TMDB" or "Listed on TMDB, not verified".
 *    A trade story the API sent no outlets for gives the date alone.
 *
 * Then the JustWatch credit, the trailer player and the admin controls, as before. No type label
 * (D-6): nearly every one repeated the sentence.
 *
 * `newsBacked` says whether a trade story is linked to the update: a film page's `news_events`,
 * an entity page's `news_backed`. The anchor (`#event-<id>`) wraps the whole row, title included,
 * so a link to one update lands on its film's name.
 */
export function EventCard({
  event,
  newsBacked,
  film,
}: {
  event: FilmEvent;
  newsBacked: boolean;
  film?: UpdateFilm;
}) {
  const { user } = useAuth();
  const revalidator = useRevalidator();
  const { search } = useLocation();
  const [busy, setBusy] = useState(false);
  const [summaryOverride, setSummaryOverride] = useState<string | null>(null);
  const isAdmin = Boolean(user?.is_admin);
  const displaySummary = summaryOverride ?? event.summary;
  const isEdited = event.summary_edited || summaryOverride !== null;
  const unconfirmed = newsBacked && confidenceLabel(event.confidence) === "unconfirmed";
  // An update with no linked story is never in In the news, so its note is never null.
  const trustNote = newsBacked ? null : TRUST_NOTES[updateGroupOf(event.event_type)];
  // A now_available body names the providers a poll found the film on (D-28), which makes this
  // card a surface where provider names render — and TMDB's terms want JustWatch credited on
  // every one of them. No link: an event carries no watch-page field (the film page's header
  // links TMDB's watch page itself, NEU-1542).
  const showAttribution = event.event_type === "now_available";

  async function run(action: () => Promise<unknown>, ok: string) {
    setBusy(true);
    try {
      await action();
      toast.success(ok);
      revalidator.revalidate();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleEditSave(text: string) {
    await editSummary(event.event_id, text);
    toast.success("Summary updated");
    setSummaryOverride(text);
    revalidator.revalidate();
  }

  return (
    <article id={eventAnchorId(event.event_id)}>
      {film ? (
        <p className="mb-0.5">
          <FilmTitleLink filmRef={film.ref} title={film.title} parts={film.parts} />
        </p>
      ) : null}
      <p className="text-[15px] leading-relaxed text-foreground">
        {unconfirmed && <span className={`mr-2 ${UNCONFIRMED_PILL} ${PILL}`}>unconfirmed</span>}
        {displaySummary}
        {isEdited ? (
          <span className={`ml-2 bg-muted text-muted-foreground ${PILL}`}>edited</span>
        ) : null}
        {event.status === "superseded" ? (
          event.superseded_by ? (
            // A `Link`, not a bare `<a href="#…">`: each click is then a navigation, which is
            // what opens the film page's fold when the retraction is folded (NEU-3071 D-8). The
            // query string is kept, as the bare anchor kept it, so the move stays on this page.
            <Link
              to={{ search, hash: eventAnchorId(event.superseded_by) }}
              className="ml-2 text-xs italic text-muted-foreground underline-offset-2 hover:underline"
            >
              {RETRACTED_LABEL}
            </Link>
          ) : (
            <span className="ml-2 text-xs italic text-muted-foreground">{RETRACTED_LABEL}</span>
          )
        ) : null}
      </p>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        <time dateTime={event.occurred_at}>{formatEventDate(event.occurred_at)}</time>
        {newsBacked ? (
          event.sources.length > 0 && (
            <>
              {" · "}
              <SourceLinks
                sources={event.sources}
                admin={isAdmin}
                busy={busy}
                onDelink={
                  isAdmin
                    ? (url) => run(() => delinkSource(event.event_id, url), "Source delinked")
                    : undefined
                }
              />
            </>
          )
        ) : (
          <> · {trustNote}</>
        )}
      </p>
      {showAttribution ? <JustWatchAttribution /> : null}
      {/* Truthiness, not `!== null`: nothing validates these payloads at runtime (`api/public.ts`
          casts the JSON straight across), so an API older than NEU-1385 omits `video_key`
          rather than nulling it. A strict null check would let `undefined` through and hang a
          "Watch trailer" button pointed at /embed/undefined on every card on the page. */}
      {event.video_key ? (
        <div className="mt-2">
          <TrailerEmbed videoKey={event.video_key} label="Watch trailer" title={displaySummary} />
        </div>
      ) : null}
      {isAdmin ? (
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <EditSummaryDialog
            initialValue={displaySummary}
            onSave={handleEditSave}
            trigger={
              <button
                type="button"
                disabled={busy}
                className="text-xs text-muted-foreground hover:text-blue-500 disabled:opacity-50"
              >
                Edit
              </button>
            }
          />
          {isEdited ? (
            <ConfirmDialog
              title="Reset to AI summary?"
              description="This deletes the current edited summary and re-queues it for AI regeneration on the next synthesize run. The event drops off the page until it's regenerated."
              confirmLabel="Reset to AI"
              onConfirm={() =>
                run(
                  () => resetSummary(event.event_id),
                  "Reset queued — will regenerate on the next run",
                )
              }
              trigger={
                <button
                  type="button"
                  disabled={busy}
                  className="text-xs text-muted-foreground hover:text-red-500 disabled:opacity-50"
                >
                  Reset to AI
                </button>
              }
            />
          ) : null}
          <ConfirmDialog
            title="Remove this event?"
            description={`This rejects all ${event.sources.length} source(s) and deletes the event.`}
            confirmLabel="Remove event"
            onConfirm={() => run(() => deleteEvent(event.event_id), "Event removed")}
            trigger={
              <button
                type="button"
                disabled={busy}
                className="text-xs text-muted-foreground hover:text-red-500 disabled:opacity-50"
              >
                Remove event
              </button>
            }
          />
        </div>
      ) : null}
    </article>
  );
}
