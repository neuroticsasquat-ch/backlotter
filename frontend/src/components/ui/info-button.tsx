import { useId, type ReactNode } from "react";
import * as Popover from "@radix-ui/react-popover";

/**
 * A small "i" that opens a short **info panel** (NEU-3086, D-1): an explanation a reader opens
 * when they want it, rather than a line printed for every reader on every visit.
 *
 * - **Tap, click, Enter or Space, never hover.** A hover tooltip does nothing on a phone. Radix
 *   gives the rest: Escape, a press outside and a second press close it, and Escape hands focus
 *   back to the button.
 * - **A dialog named by its title.** Radix makes the panel a `dialog`; `aria-labelledby` names it.
 *   The panel holds nothing focusable, so Radix's focus scope lands on the panel itself, which is
 *   what a screen reader should start reading from.
 * - **A 44 × 44 box around a 16-pixel icon.** The negative margin gives the box back to the line,
 *   so a heading with the button is no taller than one without. `self-center` because a button
 *   with no text has no baseline of its own to sit on in a baseline-aligned row.
 * - **Inside the screen.** `collisionPadding` keeps 16 pixels from every edge, the width is
 *   capped to the screen less that, and a panel taller than the room it has scrolls. `z-50` puts
 *   it over the sticky header (`z-40`).
 *
 * Put it **beside** a heading, never inside: inside, its name would join the heading's.
 */
export function InfoButton({
  label,
  title,
  children,
}: {
  /** The button's name: what it explains ("About which dates we show"). */
  label: string;
  /** The panel's title, which also names the panel. */
  title: string;
  children: ReactNode;
}) {
  const titleId = useId();
  return (
    <Popover.Root>
      <Popover.Trigger
        aria-label={label}
        className="-mx-2.5 -my-3 inline-flex size-11 shrink-0 items-center justify-center self-center rounded-full text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <InfoIcon />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          aria-labelledby={titleId}
          align="start"
          sideOffset={4}
          collisionPadding={16}
          className="z-50 max-h-[var(--radix-popover-content-available-height)] w-80 max-w-[calc(100vw-2rem)] overflow-y-auto rounded-md border border-border bg-background p-4 text-sm text-foreground shadow-lg focus-visible:outline-none"
        >
          <p id={titleId} className="font-semibold">
            {title}
          </p>
          <div className="mt-2">{children}</div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/** A circled "i", drawn in the text colour. Hidden from assistive technology: the button's
 *  name says what it is. */
function InfoIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      width={16}
      height={16}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
    >
      <circle cx="8" cy="8" r="6.75" />
      <path d="M8 7.25v4" />
      <circle cx="8" cy="4.75" r="0.5" fill="currentColor" stroke="none" />
    </svg>
  );
}
