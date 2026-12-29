import { useRef } from "react";
import { Link, useLocation } from "react-router";
import * as Popover from "@radix-ui/react-popover";
import type { AuthedUser } from "@/api/types";
import { useBillingEnabled, useSignupPolicy } from "@/api/signup-policy";
import { Avatar } from "@/components/ui/avatar";

/** Shared by both states so the control does not shift when the account resolves. */
const triggerClass =
  "flex shrink-0 rounded-full transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background";
const panelClass = "z-50 w-56 rounded-md border border-border bg-background p-1 shadow-lg";

/**
 * The account control in the wide-viewport header: an avatar that opens a menu.
 *
 * It replaces the inline text links — name, Follows, Redo onboarding, Settings, Admin, Log
 * out — that used to sit in the header row at the same weight and spacing as the site
 * navigation beside them. Ten items could not fit the header's `max-w-4xl` measure at
 * *any* desktop width, so they compressed until the labels broke mid-phrase ("Log out"
 * rendered 27px wide, stacked). Folding them behind one control takes the row to four items
 * and leaves room to spare.
 *
 * A **Popover, not a Radix DropdownMenu**: the contents are mostly navigation links, and
 * `role="menu"`/`menuitem` would strip their link semantics — a screen reader would stop
 * announcing them as links and stop offering them in its links list. A popover holding an
 * ordinary `<nav>` keeps that, is Tab-navigable as users expect of links, and still gets
 * focus return, Escape-to-close and outside-click from Radix.
 *
 * Every row is wrapped in `Popover.Close`. Radix closes on outside click and Escape, but a
 * link *inside* the panel navigates without either, which would leave the menu hanging open
 * over the page it just opened. Closing from the click that caused it keeps this component
 * stateless — the alternative, watching the location and calling `setOpen` from an effect,
 * is a cascading render for something the event already tells us.
 */
export function AccountMenu({ user, onLogout }: { user: AuthedUser | null; onLogout: () => void }) {
  const navRef = useRef<HTMLElement>(null);
  const { pathname, search } = useLocation();
  const itemClass =
    "block w-full rounded px-3 py-2 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground";

  // An anonymous visitor gets the same control in the same place, holding what they can do:
  // log in, and subscribe, or join the waitlist until billing is on (WL-19, SB-15). The
  // alternative the header used to take — rendering nothing at all — left no way into the app
  // from the site itself; the admin had to type /login. There is no Sign up item: Subscribe
  // replaces open signup (SB-7).
  if (!user) {
    return (
      <Popover.Root>
        <Popover.Trigger aria-label="Account menu" className={triggerClass}>
          <Avatar />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content align="end" sideOffset={8} className={panelClass}>
            <nav aria-label="Account navigation" className="py-1">
              <ul className="flex flex-col">
                <li>
                  <Popover.Close asChild>
                    {/* `next` so signing in returns the reader to the page they were on,
                        the same contract `SignInToggle` uses on the follow buttons. */}
                    <Link
                      to={`/login?next=${encodeURIComponent(pathname + search)}`}
                      className={itemClass}
                    >
                      Log in
                    </Link>
                  </Popover.Close>
                </li>
                <AnonymousOfferItem itemClass={itemClass} />
              </ul>
            </nav>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
    );
  }

  return (
    <Popover.Root>
      <Popover.Trigger aria-label={`${user.display_name} — account menu`} className={triggerClass}>
        <Avatar displayName={user.display_name} email={user.email} />
      </Popover.Trigger>

      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={8}
          // Left to itself, Radix puts focus on the panel's *last* focusable child — which
          // here is Log out, so opening the menu and pressing Enter signed the user out. The
          // first item is both the conventional place for focus to land and the one that
          // keeps a destructive action out from under the keyboard. Queried rather than
          // ref'd per item because which item comes first depends on the account: an
          // unentitled one has no collections, so its menu starts at Subscribe or Settings.
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            navRef.current?.querySelector<HTMLElement>("a, button")?.focus();
          }}
          className={panelClass}
        >
          {/* Who you are signed in as. The email is here rather than in the trigger because
              it is the thing that disambiguates two accounts, and it is too long for a row
              that has to stay compact. */}
          <div className="border-b border-border px-3 py-2">
            <p className="truncate text-sm font-medium text-foreground">{user.display_name}</p>
            <p className="truncate text-xs text-muted-foreground">{user.email}</p>
          </div>

          <nav ref={navRef} aria-label="Account navigation" className="py-1">
            <ul className="flex flex-col">
              {/* Hidden rather than rendered dead for an account without access (D-41): the
                  follow buttons on a film page are the surface that argues for the
                  subscription, and they do it in context. What such an account gets here is
                  the way to buy one, once it is on sale (SB-15). */}
              {/* No way back into `/welcome` here (IO-13): imports start from Settings. */}
              {user.entitled && (
                <li>
                  <Popover.Close asChild>
                    <Link to="/me/follows" className={itemClass}>
                      Follows
                    </Link>
                  </Popover.Close>
                </li>
              )}
              {!user.entitled && <LockedOfferItem itemClass={itemClass} />}
              {/* Not gated: the address and password on that page belong to every signed-in
                  account, and it is the one place an account without a grant can change them. */}
              <li>
                <Popover.Close asChild>
                  <Link to="/me/settings" className={itemClass}>
                    Settings
                  </Link>
                </Popover.Close>
              </li>
              {user.is_admin && (
                <li>
                  <Popover.Close asChild>
                    <Link to="/admin/ingest" className={itemClass}>
                      Admin
                    </Link>
                  </Popover.Close>
                </li>
              )}
            </ul>
          </nav>

          {/* Separated, because it is the one item here that is not navigation. */}
          <div className="border-t border-border pt-1">
            <Popover.Close asChild>
              <button type="button" onClick={onLogout} className={itemClass}>
                Log out
              </button>
            </Popover.Close>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/**
 * The anonymous popover's second row: *Subscribe* once billing is on (SB-15), else "Join the
 * waitlist" (WL-19). Each shows only once the policy is known to say so: loading or failed shows
 * nothing, as on every policy reader.
 *
 * Its own component, like {@link LockedOfferItem}, so the policy is read only while the panel is
 * open — Radix mounts the content then — which keeps the read out of the server render, where
 * the panel is closed.
 */
function AnonymousOfferItem({ itemClass }: { itemClass: string }) {
  const policy = useSignupPolicy().data;
  if (policy?.billing_enabled) return <SubscribeItem itemClass={itemClass} />;
  if (!policy?.waitlist_open) return null;
  return (
    <li>
      <Popover.Close asChild>
        <Link to="/waitlist" className={itemClass}>
          Join the waitlist
        </Link>
      </Popover.Close>
    </li>
  );
}

/** A locked account's *Subscribe* row (SB-15), and nothing until billing is on: the waitlist is
 *  offered to it on the locked surfaces, not here. */
function LockedOfferItem({ itemClass }: { itemClass: string }) {
  return useBillingEnabled() ? <SubscribeItem itemClass={itemClass} /> : null;
}

function SubscribeItem({ itemClass }: { itemClass: string }) {
  return (
    <li>
      <Popover.Close asChild>
        <Link to="/subscribe" className={itemClass}>
          Subscribe
        </Link>
      </Popover.Close>
    </li>
  );
}
