import { useId, useState } from "react";
import { FOLD_LIMIT, foldShown } from "@/lib/fold";

/** The state of one folded list (NEU-3071 D-5). `isFolded(i)` says whether row `i`, in page
 *  order, is hidden right now; `folds` whether the list folds at all, which is when it needs a
 *  {@link ShowAllButton}; `listId` is for the element holding the rows, which the button names
 *  in `aria-controls`.
 *
 *  `limit` may be a count worked out ahead, such as a feed group's `shown` (NEU-3084): any value
 *  `foldShown` gave back is given back unchanged, so the list folds exactly where that said.
 *
 *  Starts folded on the server and on the first client paint alike, so the two agree. A page
 *  that moves between entities without remounting keys the list on the entity, so the next one
 *  starts folded too. */
export function useFold(total: number, limit: number = FOLD_LIMIT) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const shown = foldShown(total, limit);
  return {
    listId,
    open,
    setOpen,
    toggle: () => setOpen((v) => !v),
    folds: shown < total,
    /** Whether row `i` is in the folded part, open or not. */
    beyondFold: (i: number) => i >= shown,
    isFolded: (i: number) => !open && i >= shown,
  };
}

/** What {@link useFold} returns. */
export type Fold = ReturnType<typeof useFold>;
