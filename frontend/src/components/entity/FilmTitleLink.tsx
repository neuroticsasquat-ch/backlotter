import { Link } from "react-router";
import { filmParentheticalIfSent, type FilmParentheticalInput } from "@/lib/format";

/**
 * A film's title as an entity page names it: the title and its title parenthetical, as one
 * link to the film's page (NEU-3050).
 *
 * The feed's entity row draws the same pair the same way (`feed/EntityRow.tsx`), and for the
 * same reason: many of these films are untitled or share a title with an older one, so the
 * bare title often does not say which film is meant. The parenthetical is the feed's own
 * (`filmParenthetical`), so its caps and its arc-stage fallback cannot drift from the feed's.
 *
 * One component for the page's two uses, the Upcoming and Recently released rows and the
 * title atop each Recent activity row (`EventCard`), so a film cannot be named two ways on one
 * page.
 *
 * `parts` from an API older than NEU-3050 carries none of the four fields, and then the title
 * stands alone.
 */
export function FilmTitleLink({
  filmRef,
  title,
  parts,
}: {
  filmRef: string;
  title: string;
  parts: Partial<FilmParentheticalInput>;
}) {
  const parenthetical = filmParentheticalIfSent(parts);

  return (
    <Link to={`/film/${filmRef}`} className="text-sm font-medium text-foreground hover:underline">
      {title}
      {/* The space sits outside the span: an accessible name is built by trimming each
          element's text, so a space inside it would be lost and the link would read
          "Title(…)" to a screen reader. */}
      {parenthetical !== null && (
        <>
          {" "}
          <span className="font-normal text-muted-foreground">({parenthetical})</span>
        </>
      )}
    </Link>
  );
}
