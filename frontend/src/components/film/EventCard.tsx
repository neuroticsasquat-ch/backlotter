import { useState } from "react";
import { Link, useLocation, useRevalidator } from "react-router";
import { toast } from "sonner";
import type { FilmEvent } from "@/api/types";
import { useAuth } from "@/components/AuthContext";
import { deleteEvent, delinkSource, editSummary, resetSummary } from "@/api/moderation";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { dayKey, formatEventDate } from "@/lib/format";
import { RETRACTED_LABEL, confidenceLabel, eventAnchorId, eventTypeLabel } from "./labels";
import { JustWatchAttribution } from "./JustWatchAttribution";
import { SourceLinks } from "./SourceLinks";
import { TrailerEmbed } from "./TrailerEmbed";
import { EditSummaryDialog } from "./EditSummaryDialog";

const PILL =
  "inline-block rounded px-1.5 py-0.5 align-middle text-[11px] font-medium uppercase leading-none tracking-wide";

/** The confidence badge's colour. Only an unconfirmed event carries one (NEU-3074). */
const UNCONFIRMED_PILL = "bg-amber-100 text-amber-800";

/** One event on the film page's timeline.
 *  `day` is the "YYYY-MM-DD" heading the card sits under. When the beat's `occurred_at` falls
 *  outside it the card discloses "first seen <date>" (D-9, the ADR-0016 residual) — a backdated
 *  beat otherwise carries no hint of the gap. Omitted, nothing is disclosed.
 *  Only an unconfirmed event carries a confidence badge (NEU-3074): nearly every In the news
 *  event is confirmed, so a label on each would bury the few that are not.
 *  The two pills follow the update group the card sits in (D-6, `showsBeat` /
 *  `showsConfidence`): both under In the news; under Other updates the beat pill alone, since
 *  its heading names nothing; neither under the other groups, whose heading and trust note say
 *  it. The film page and an entity page draw the same rule. */
export function EventCard({
  event,
  day,
  showBeat = true,
  showConfidence = true,
}: {
  event: FilmEvent;
  day?: string;
  showBeat?: boolean;
  showConfidence?: boolean;
}) {
  const { user } = useAuth();
  const revalidator = useRevalidator();
  const { search } = useLocation();
  const [busy, setBusy] = useState(false);
  const [summaryOverride, setSummaryOverride] = useState<string | null>(null);
  const isAdmin = Boolean(user?.is_admin);
  const displaySummary = summaryOverride ?? event.summary;
  const isEdited = event.summary_edited || summaryOverride !== null;
  const unconfirmed = confidenceLabel(event.confidence) === "unconfirmed";
  const showFirstSeen = day !== undefined && dayKey(event.occurred_at) !== day;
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
      <p className="text-[15px] leading-relaxed text-foreground">
        {showBeat && (
          <span className={`mr-2 bg-muted text-muted-foreground ${PILL}`}>
            {eventTypeLabel(event.event_type)}
          </span>
        )}
        {showConfidence && unconfirmed && (
          <span className={`mr-2 ${UNCONFIRMED_PILL} ${PILL}`}>unconfirmed</span>
        )}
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
      {showFirstSeen ? (
        <p className="mt-0.5 text-xs text-muted-foreground">
          first seen <time dateTime={event.occurred_at}>{formatEventDate(event.occurred_at)}</time>
        </p>
      ) : null}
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
