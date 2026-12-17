import { Button } from "@/components/ui/button";

/** The control under a folded list (NEU-3071 D-5): "Show all N" while folded, "Show fewer" once
 *  open. With no `total`, for a list whose length is not known yet (NEU-3070 D-6), it reads
 *  "Show all". A real `<button>`, so it works by keyboard, and it reports its state through
 *  `aria-expanded` and names the rows it opens through `aria-controls`. The caller decides
 *  whether the list folds at all (`foldShown`) and renders this only when it does. */
export function ShowAllButton({
  total,
  open,
  controls,
  onToggle,
}: {
  total?: number;
  open: boolean;
  /** The id of the element holding the list's rows. */
  controls: string;
  onToggle: () => void;
}) {
  return (
    <Button
      type="button"
      variant="link"
      className="h-auto px-0 py-1 text-blue-400"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onToggle}
    >
      {open ? "Show fewer" : total === undefined ? "Show all" : `Show all ${total}`}
    </Button>
  );
}
