/** The **fold** of a long list (NEU-3071 D-5): its first few rows, with a "Show all" button
 *  under them that opens the rest in place. One rule for every page type, so the film page and
 *  the studio, franchise and people pages (NEU-3070) cut their lists the same way, and All
 *  updates folds each update group of a day but In the news (NEU-3084).
 *
 *  Folded rows stay in the HTML, marked `hidden` (D-6): search engines see every link, opening
 *  is instant, and a link to a folded row can find it. */

/** How many rows a list shows while folded, unless its page asks for another limit. */
export const FOLD_LIMIT = 5;

/** The fewest rows a fold may hide. A button that reveals one name is not worth its height, and
 *  with a median cast of six a plain "more than five" rule would often do just that. Fixed,
 *  unlike the limit. */
export const FOLD_MIN_HIDDEN = 3;

/** The number of rows a list of `total` shows while folded: `limit` when that hides at least
 *  {@link FOLD_MIN_HIDDEN} rows, otherwise all of them, so the list does not fold. Its answer
 *  is a fixed point: `foldShown(total, foldShown(total, limit))` is the same number. */
export function foldShown(total: number, limit: number = FOLD_LIMIT): number {
  return total - limit >= FOLD_MIN_HIDDEN ? limit : total;
}
