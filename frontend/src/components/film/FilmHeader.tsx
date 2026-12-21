import { useState } from "react";
import type { CrewMember, FilmDetail } from "@/api/types";
import { formatEventDate } from "@/lib/format";
import { posterUrl } from "@/lib/poster";
import { titleTarget } from "@/lib/film-entities";
import { latestTrailerKey } from "@/lib/trailers";
import { TitleFollowButton } from "@/components/follow/TitleFollowButton";
import { FOLLOW_CUE, useShowFollowCue } from "@/components/follow/access";
import { PersonName } from "./PersonName";
import { ArcStepper } from "./ArcStepper";
import { buttonVariants } from "@/components/ui/button";
import { ARC_STAGE_LABELS, arcStageLabel } from "./labels";
import { TrailerButton, TrailerPlayer } from "./TrailerEmbed";

/** The top of the film page (NEU-3071): what the film is, when it opens, and what to do about
 *  it, before any section.
 *
 *  - **Title and year**, then the **status line**: the stage, and while the opening is ahead,
 *    "Opens Dec 17, 2027" with the place when it is not a US film opening at home, joined by
 *    " · " (D-1, NEU-3064). The API decides the stage and whether the opening shows; this only
 *    words them. A canceled film's line reads "Canceled". An undated film has no year rather
 *    than its stage in brackets: the status line says it (NEU-1215).
 *  - **One row of buttons** (D-2): Follow, Trailer and Where to watch (TMDB), each only when it
 *    applies, wrapping. An open trailer player takes the full width under the row, and the
 *    follow cue ({@link FOLLOW_CUE}, EF-16) sits under that, only with the Follow button, and
 *    only for people who follow nothing ({@link useShowFollowCue}, NEU-3086). One
 *    follow button on the page: a person, studio or franchise is followed from its own page
 *    (EF-18).
 *  - **The poster**, with the progress steps beside it and the director and writers under them
 *    (D-3), each name linked. A canceled film is not at any step, so a **Canceled** banner takes
 *    the steps' place (UX-8, NEU-3063), in words, not colour alone. The stage shows twice on
 *    purpose: the line answers the question, the steps show how far along the film is.
 *
 *  Country, collection, runtime, rating, genres, companies and the outbound links are in the
 *  closed Details section at the foot of the page (`FilmDetails`, D-4). */
export function FilmHeader({ film, watchable = false }: { film: FilmDetail; watchable?: boolean }) {
  const [trailerOpen, setTrailerOpen] = useState(false);
  const poster = posterUrl(film.poster_path, "w342");
  const followTitle = titleTarget(film);
  // Promoted out of the timeline: the newest trailer is the one thing on this page a visitor
  // is likely to have come for, and it is otherwise buried under however many updates the
  // film has collected since (D-35).
  const trailerKey = latestTrailerKey(film.day_groups);

  // The crew members themselves, not their names: these are the most prominent person names
  // on the page and EF-16 wants every one of them linked, which needs the `person_id` a bare
  // string has already thrown away. `PersonName` decides linked-or-not from the same
  // `personTarget` test the credit lists use, so the header cannot disagree with the block
  // below it about who the catalog can identify.
  const billing: [string, CrewMember[]][] = (
    [
      ["Director", "Director"],
      ["Screenplay", "Screenplay"],
      ["Writer", "Writer"],
      ["Story", "Story"],
    ] as const
  )
    .map(
      ([label, job]) => [label, film.crew.filter((c) => c.job === job)] as [string, CrewMember[]],
    )
    .filter(([, people]) => people.length > 0);

  return (
    <header>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h1 className="name-heading text-2xl font-bold">{film.title}</h1>
        {film.release_year != null && (
          <span className="text-2xl font-normal text-muted-foreground">({film.release_year})</span>
        )}
      </div>
      <p className="mt-1 text-sm font-medium text-foreground">{statusLine(film)}</p>

      {/* A control that does not apply leaves no gap, and a row with none leaves no space. No id
          in the payload means no film to follow, so neither the control nor the cue renders: a
          cue explaining a button that is not there would be worse than silence. */}
      {(followTitle || trailerKey || watchable) && (
        <div className="mt-3">
          <div className="flex flex-wrap items-center gap-2">
            {followTitle && <TitleFollowButton target={followTitle} />}
            {trailerKey && (
              <TrailerButton
                label="Trailer"
                open={trailerOpen}
                onToggle={() => setTrailerOpen((v) => !v)}
              />
            )}
            {watchable && (
              // TMDB's own watch page for the film, once it has a US date behind it (NEU-1542,
              // ADR-0023, D-1542.8). The page hosts no provider data, so no JustWatch credit.
              <a
                href={`https://www.themoviedb.org/movie/${film.tmdb_id}/watch?locale=US`}
                target="_blank"
                rel="noopener noreferrer"
                className={buttonVariants({ variant: "outline", size: "tap" })}
              >
                Where to watch (TMDB)
              </a>
            )}
          </div>
          {trailerKey && trailerOpen && (
            <div className="mt-3">
              <TrailerPlayer videoKey={trailerKey} title={`${film.title} trailer`} />
            </div>
          )}
          {followTitle && <FollowCue />}
        </div>
      )}

      <div className="mt-4 flex items-start gap-4">
        {poster && (
          <img
            src={poster}
            alt={`${film.title} poster`}
            width={128}
            height={192}
            className="shrink-0 rounded-lg shadow-md ring-1 ring-black/10"
          />
        )}
        <div className="min-w-0 flex-1">
          {film.arc_stage === "canceled" ? (
            <p className="inline-block rounded-md border border-red-400/40 bg-red-500/10 px-3 py-1.5 text-sm font-semibold text-red-300">
              <span className="sr-only">Production status: </span>
              <span>{ARC_STAGE_LABELS.canceled}</span>
            </p>
          ) : (
            <ArcStepper current={film.arc_stage} />
          )}
          {billing.length > 0 && (
            <dl className="mt-3 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm text-foreground">
              {billing.map(([label, people]) => (
                <div key={label} className="contents">
                  <dt className="text-muted-foreground">{label}</dt>
                  <dd>
                    {people.map((person, i) => (
                      <div key={`${person.name}-${i}`}>
                        <PersonName person={person} className="inline-block py-0.5" />
                      </div>
                    ))}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>
    </header>
  );
}

/** The {@link FOLLOW_CUE} under the row, for people who follow nothing (NEU-3086, D-7). Its own
 *  component so the account and the follow list are read only where there is a Follow button. */
function FollowCue() {
  if (!useShowFollowCue()) return null;
  return <p className="mt-1.5 text-sm text-muted-foreground">{FOLLOW_CUE}</p>;
}

/** The line under the title (D-1): the stage, then the opening while it is ahead. The opening
 *  only: after a film opens, its digital date is under Release dates. */
function statusLine(film: FilmDetail): string {
  const stage = arcStageLabel(film.arc_stage);
  if (film.arc_stage === "canceled" || !film.opening) return stage;
  const place = film.opening.place ? ` in ${film.opening.place}` : "";
  return `${stage} · Opens ${formatEventDate(film.opening.date)}${place}`;
}
