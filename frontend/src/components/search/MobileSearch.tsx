import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
import { Search } from "lucide-react";
import { SearchField, SearchResults } from "./SearchCombobox";
import { useSearchCombobox } from "./useSearchCombobox";

/**
 * The bottom bar's Search: a button that opens search over the whole screen (NEU-3079, D-3).
 *
 * The browser's own `<dialog>` with `showModal()`, not the Radix dialog: Escape, an inert page
 * behind it, and Android's Back closing it (D-4) come with it. Search adds nothing to the
 * history, so on an iPhone a swipe back leaves the page, as it would anyway.
 *
 * The field is focused **inside the tap handler**, because iOS raises the keyboard for a focus
 * that a tap caused and for no other. Unlike the wide box, a blur keeps the query and the
 * results: iOS blurs the field when the keyboard is hidden, and the reader is still reading them.
 */
export function MobileSearch({ className }: { className: string }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const location = useLocation();
  // Set when the close is a result being chosen, or any navigation, so focus stays with the new
  // page rather than going back to the bar.
  const leaving = useRef(false);

  function close() {
    if (dialogRef.current?.open) dialogRef.current.close();
  }

  function leave() {
    leaving.current = true;
    close();
  }

  const combobox = useSearchCombobox({
    // Handled here rather than left to the dialog's own Escape, so every way of closing goes
    // through `close` and the `close` event.
    onEscape: (e) => {
      e.preventDefault();
      close();
    },
    onChoose: leave,
  });

  function openSearch() {
    const dialog = dialogRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    inputRef.current?.focus();
    setOpen(true);
  }

  // Every close ends here: Cancel, Escape, a chosen result, Android's Back. Search opens empty
  // next time. After Cancel, Escape or Back focus goes back to the button: iOS does not focus a
  // tapped button, so the dialog's own focus return would land on the page instead. After a
  // result, focus is left to the new page.
  function handleClose() {
    setOpen(false);
    combobox.reset();
    if (!leaving.current) buttonRef.current?.focus({ preventScroll: true });
    leaving.current = false;
  }

  // A result for the page already open does not always change `location.key`, so a click on any
  // result closes it here as well as on the navigation below.
  function handleResultsClick(e: React.MouseEvent<HTMLDivElement>) {
    if ((e.target as Element).closest("a")) leave();
  }

  // Any navigation closes it, so it never lingers over a new page.
  useEffect(() => {
    if (dialogRef.current?.open) leave();
  }, [location.key]);

  // The bar, and this dialog inside it, are hidden from `md` up. A phone turned sideways past
  // that width would leave an open dialog invisible with the page behind it inert, so it closes,
  // and the wide layout's box is there instead.
  useEffect(() => {
    const wide = window.matchMedia?.("(min-width: 48rem)");
    if (!wide) return;
    const onChange = () => {
      if (wide.matches) close();
    };
    wide.addEventListener("change", onChange);
    return () => wide.removeEventListener("change", onChange);
  }, []);

  // iOS lays the keyboard over the page without resizing it, so a dialog the height of the
  // screen would hide its last results under the keyboard. While it is open the dialog follows
  // the visual viewport, the part of the page the keyboard leaves visible, and every result can
  // be scrolled clear of it (D-3). Android resizes the page itself (`interactive-widget`).
  useEffect(() => {
    const dialog = dialogRef.current;
    const viewport = window.visualViewport;
    if (!open || !dialog || !viewport) return;
    const fit = () => {
      dialog.style.height = `${viewport.height}px`;
      dialog.style.top = `${viewport.offsetTop}px`;
    };
    fit();
    viewport.addEventListener("resize", fit);
    viewport.addEventListener("scroll", fit);
    return () => {
      viewport.removeEventListener("resize", fit);
      viewport.removeEventListener("scroll", fit);
      dialog.style.height = "";
      dialog.style.top = "";
    };
  }, [open]);

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="dialog"
        onClick={openSearch}
        className={className}
      >
        <Search aria-hidden="true" className="h-5 w-5" />
        <span>Search</span>
      </button>
      <dialog
        ref={dialogRef}
        aria-label="Search"
        onClose={handleClose}
        className="mobile-search fixed inset-x-0 top-0 m-0 h-dvh max-h-none w-full max-w-none flex-col border-0 bg-background p-0 pt-[env(safe-area-inset-top)] text-foreground backdrop:bg-background open:flex"
      >
        <div
          role="search"
          aria-label="Search"
          className="flex items-center gap-2 border-b border-border px-4 py-3"
        >
          <SearchField combobox={combobox} inputRef={inputRef} className="flex-1" />
          <button
            type="button"
            onClick={close}
            className="h-11 shrink-0 px-2 text-sm text-muted-foreground hover:text-foreground"
          >
            Cancel
          </button>
        </div>
        {/* A click on a result is a navigation; the handler only closes the dialog behind it.
            The keyboard's way to a result is Enter in the field. */}
        <div
          className="flex-1 overflow-y-auto overscroll-contain pb-[env(safe-area-inset-bottom)]"
          onClick={handleResultsClick}
        >
          <SearchResults combobox={combobox} className="py-1" />
        </div>
      </dialog>
    </>
  );
}
