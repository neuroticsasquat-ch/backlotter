import { Link } from "react-router";
import { WORDMARK } from "@/components/layout/nav-items";
import { PrimaryNav } from "@/components/layout/PrimaryNav";
import { NavMenu } from "@/components/layout/MobileMenu";
import HeaderAccount from "@/components/layout/HeaderAccount";

/**
 * Site-wide header, sticky so it stays put while scrolling: the wordmark lockup on the
 * left, then navigation on the right. Wide viewports show the nav + account inline, and
 * the public layout puts a search box in its own strip below the header. Narrow viewports
 * fold the account into the hamburger NavMenu; the nav and search go to the bottom bar
 * where the page has one, and into the menu, without search, where it does not (NEU-3079).
 *
 * SSR-safe: the account island manages its own client behavior; the server render emits
 * a usable (logged-out, closed-menu) shell.
 */
export function GlobalHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-border bg-background">
      <div className="mx-auto flex max-w-4xl items-center justify-between gap-4 px-4 py-2.5">
        {/* Wordmark lockup — JetBrains Mono "backlotter" (two-tone) over a rule, with a
            spaced "PRODUCTION LOG" tagline beneath. links home. The label is the visible
            words in order (voice control reaches the link by them), kept because the
            two-tone wordmark spans two elements. The {" "} before the tagline gives the
            text itself a space there, which axe needs to read "backlotter production log";
            a flex container renders no whitespace-only text, so nothing visible moves. */}
        <Link
          to="/"
          aria-label={`${WORDMARK} production log`}
          className="flex shrink-0 flex-col font-mono leading-none transition-opacity hover:opacity-80"
        >
          <span className="text-2xl font-bold tracking-tight">
            <span className="text-foreground">backlot</span>
            <span className="font-normal text-muted-foreground">ter</span>
          </span>
          <span aria-hidden="true" className="mt-1.5 h-px w-full bg-border" />{" "}
          <span className="mt-1.5 text-[11px] uppercase tracking-[0.25em] text-muted-foreground">
            production log
          </span>
        </Link>

        <div className="flex items-center gap-4">
          {/* Inline nav + account on wide viewports */}
          <PrimaryNav />
          {/* The avatar menu, wide viewports only — the hamburger below `md` carries its own
              copy of the account links as stacked rows. `flex` rather than `block` so the
              trigger does not pick up inline-layout descender space. */}
          <div className="hidden md:flex">
            <HeaderAccount variant="inline" />
          </div>
          {/* Hamburger on narrow viewports (hidden at md+) */}
          <NavMenu />
        </div>
      </div>
    </header>
  );
}
