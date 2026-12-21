import { useLayoutEffect, useRef } from "react";
import { Button } from "@/components/ui/button";

/** The control under a folded list (NEU-3071 D-5): "Show all N" while folded, "Show fewer" once
 *  open. With no `total`, for a list whose length is not known yet (NEU-3070 D-6), it reads
 *  "Show all". A real `<button>`, so it works by keyboard, and it reports its state through
 *  `aria-expanded` and names the rows it opens through `aria-controls`. The caller decides
 *  whether the list folds at all (`foldShown`) and renders this only when it does.
 *
 *  **"Show fewer" keeps the button in view and focused** (NEU-3084 D-7). The button sits under
 *  the rows, so closing a long list removes screens of rows above it, and a browser that does
 *  not correct for that leaves the reader far down the page. So once it has closed the list, it
 *  focuses itself, and scrolls itself into view only when it is not already in view: a browser
 *  that corrected by itself is left alone.
 *
 *  **`listName` says which list it opens, to screen readers** (D-8): hidden text after the
 *  visible words, for a page where several buttons would otherwise differ only by number. The
 *  accessible name still starts with what the button shows.
 *
 *  A main target: 44 pixels tall below `md`, today's size above (NEU-3088 D-7). */
export function ShowAllButton({
  total,
  open,
  controls,
  onToggle,
  listName,
}: {
  total?: number;
  open: boolean;
  /** The id of the element holding the list's rows. */
  controls: string;
  onToggle: () => void;
  /** Read after the visible words, never shown, e.g. "Film updates, Wednesday, December 16". */
  listName?: string;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  // Set by a click that closes the list, so the effect runs for that and never on mount.
  const closing = useRef(false);

  useLayoutEffect(() => {
    const button = ref.current;
    if (open || !closing.current || !button) return;
    closing.current = false;
    button.focus({ preventScroll: true });
    const { top, bottom } = button.getBoundingClientRect();
    if (top < 0 || bottom > window.innerHeight) button.scrollIntoView({ block: "center" });
  }, [open]);

  return (
    <Button
      ref={ref}
      type="button"
      variant="link"
      className="h-11 px-0 text-blue-400 md:h-auto md:py-1"
      aria-expanded={open}
      aria-controls={controls}
      onClick={() => {
        closing.current = open;
        onToggle();
      }}
    >
      {open ? "Show fewer" : total === undefined ? "Show all" : `Show all ${total}`}
      {listName && <span className="sr-only">, {listName}</span>}
    </Button>
  );
}
