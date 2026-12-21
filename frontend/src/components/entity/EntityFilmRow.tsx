import type { ReactNode } from "react";
import type { FilmRow } from "@/api/types";
import { FilmTitleLink } from "@/components/entity/FilmTitleLink";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";
import { arcStageLabel } from "@/components/film/labels";
import { formatHeadlineRelease } from "@/lib/format";
import { posterSrcSet, posterUrl } from "@/lib/poster";

/**
 * One film cited on an entity page — a person's, a studio's or a franchise's: poster, title
 * with its title parenthetical (NEU-3050), the one release date the backend chose.
 *
 * That is the whole row for a studio and a franchise, whose relationship to a film has nothing
 * to name. A person's adds a line of credits through `children`, which is the only difference
 * between the three pages — the same split the backend made when it pulled `FilmRowOut` out
 * from under `PersonFilmOut` (NEU-1428). Keeping the poster, the link and the date here means a
 * film cannot render differently depending on whose page it is cited on.
 *
 * **The whole row is one link to the film** (NEU-3088 D-5): the title's link stretches over the
 * poster, the date and the credits, and is still the row's only link. The poster is a plain
 * image. The row takes the feeds' hover background.
 *
 * A film with no date gives its stage where the date would be (NEU-3070 D-2): "Wrapped",
 * "Shooting", "In development", or "Released" for one that came out with no date we list. A row
 * from an API older than the stage says "No date yet", as every row with no date used to.
 */
export function EntityFilmRow({
  film,
  hidden,
  children,
}: {
  film: FilmRow;
  /** Folded away (NEU-3070 D-1). The row stays in the HTML. */
  hidden?: boolean;
  children?: ReactNode;
}) {
  const poster = posterUrl(film.poster_path, "w92");

  return (
    <li className="relative flex gap-3 rounded py-3 hover:bg-muted" hidden={hidden}>
      <div className="flex-none">
        {poster ? (
          <img
            src={poster}
            srcSet={posterSrcSet(film.poster_path) ?? undefined}
            sizes="48px"
            alt=""
            loading="lazy"
            className="h-[72px] w-12 rounded object-cover"
          />
        ) : (
          <div className="h-[72px] w-12 rounded bg-muted" />
        )}
      </div>

      <div className="min-w-0 flex-1">
        <FilmTitleLink filmRef={film.ref} title={film.title} parts={film} stretch />
        <p className="mt-0.5 text-xs text-muted-foreground">
          {film.headline_release === null && film.arc_stage
            ? arcStageLabel(film.arc_stage)
            : formatHeadlineRelease(film.headline_release)}
        </p>
        {children}
      </div>
    </li>
  );
}

/** One of an entity page's film lists (NEU-3070): its heading with a count, its rows, folded to
 *  `limit` when that hides three or more (`foldShown`), and a {@link ShowAllButton} when it folds.
 *  Folded rows stay in the HTML, marked `hidden`. An empty list renders nothing (D-9): the page
 *  says so once, when it has nothing at all.
 *
 *  Takes the items and a `renderRow` rather than mapping them itself, because the three pages
 *  hang different rows off the same section — bare for a studio and a franchise, credit-bearing
 *  for a person. `renderRow` sets each row's key. */
export function EntityFilmSection<T>({
  heading,
  items,
  limit,
  renderRow,
}: {
  heading: string;
  items: T[];
  limit?: number;
  renderRow: (item: T, hidden: boolean) => ReactNode;
}) {
  const fold = useFold(items.length, limit);
  if (items.length === 0) return null;
  return (
    <section className="mt-8">
      <h2 className="text-sm font-semibold text-foreground">
        {heading} <span className="font-normal text-muted-foreground">({items.length})</span>
      </h2>
      <ul id={fold.listId} className="mt-1 divide-y divide-border">
        {items.map((item, i) => renderRow(item, fold.isFolded(i)))}
      </ul>
      {fold.folds && (
        <ShowAllButton
          total={items.length}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
        />
      )}
    </section>
  );
}
