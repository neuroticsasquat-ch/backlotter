import { useId } from "react";
import type { CastMember } from "@/api/types";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";
import { PersonName } from "./PersonName";

/** Cast section: an open list of cast members, each a single line with the actor name and the
 *  character they play, folded to the first five when that hides three or more (NEU-3071 D-5).
 *  The whole cast is in the HTML, the folded rows marked `hidden` (D-6), now that the backend
 *  no longer caps it at twelve (D-1416.7). Absent when there is no cast (D-9).
 *
 *  Every row's name links to that person's page and no row carries a follow button (EF-16).
 *  The buttons were on the top-billed rows only, on D-11's seed grade, which made the page
 *  quietly assert that an 8th-billed actor was not worth following — a claim the person page
 *  disagrees with. Following happens there now, where the reader can see what the follow
 *  would actually deliver (EF-18), and this list's job is to get them there.
 *
 *  The page keys this on the film, so a move to another film starts folded. */
export function FilmCredits({ cast }: { cast: CastMember[] }) {
  const headingId = useId();
  const fold = useFold(cast.length);
  if (cast.length === 0) return null;

  return (
    <section aria-labelledby={headingId} className="border-t border-border pb-4">
      <div className="flex items-baseline gap-2 py-3">
        <h2 id={headingId} className="text-lg font-semibold text-foreground">
          Cast
        </h2>
        <span className="text-sm font-normal text-muted-foreground">({cast.length})</span>
      </div>
      <ul id={fold.listId}>
        {cast.map((member, i) => (
          <li
            key={`${member.name}-${i}`}
            hidden={fold.isFolded(i)}
            className="flex items-center gap-2 rounded px-2 text-sm odd:bg-muted/40"
          >
            <span className="min-w-0 flex-1">
              <PersonName person={member} className="inline-block py-0.5 font-medium" />
              {member.character && (
                <span className="text-muted-foreground"> · {member.character}</span>
              )}
            </span>
          </li>
        ))}
      </ul>
      {fold.folds && (
        <ShowAllButton
          total={cast.length}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
        />
      )}
    </section>
  );
}
