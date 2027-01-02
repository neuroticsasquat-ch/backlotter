import { useId, useState } from "react";

import { useRotateIcalToken, useSettings } from "@/api/me";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { calendarFeedUrls } from "@/lib/ical-url";
import { LockedCalendarSection } from "./LockedCalendarSection";
import { linkClass, sectionClass, sectionHeadingClass } from "./styles";

/**
 * The calendar subscription (D-34, NEU-1384): the user's tokenised feed URL, a way to copy it,
 * a `webcal:` link that hands it to the calendar app, and the rotate that breaks every
 * subscription made from the old one.
 *
 * The token is the whole credential — `/calendar/{token}.ics` takes no cookie — so the URL is
 * treated as a secret in the copy that surrounds it, and rotation is behind a confirm.
 *
 * For an entitled account only: `LockedCalendarSection` is what the others get. It is also what
 * this renders when the settings answer with no token, which is how access that ended while the
 * page was open shows up before the account is read again.
 */
export function CalendarSection() {
  const headingId = useId();
  const urlId = useId();
  const { data, isLoading, isError } = useSettings();
  const rotate = useRotateIcalToken();
  // The URL that was copied, not a boolean: a rotate makes the clipboard's contents dead, and
  // comparing against the current token is what takes "Copied." back down when that happens.
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);
  const [copyFailed, setCopyFailed] = useState(false);

  const urls = data?.ical_token ? calendarFeedUrls(data.ical_token) : null;

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedUrl(url);
      setCopyFailed(false);
    } catch {
      // No clipboard access (an insecure origin, or a browser that asks and was refused). The
      // URL is on screen in a field the user can select, so say that rather than fail silently.
      setCopiedUrl(null);
      setCopyFailed(true);
    }
  }

  if (data?.ical_token === null) return <LockedCalendarSection />;

  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Calendar
      </h3>
      {/* The feed is US-only (docs/adr/0024-the-product-is-us-market.md). */}
      <p className="mt-1 text-sm text-muted-foreground">
        Subscribe your calendar to the US release dates of the films you follow — in theaters and at
        home, each as an all-day event that moves when the date does.
      </p>

      {isLoading && <p className="mt-3 text-sm text-muted-foreground">Loading…</p>}
      {isError && <p className="mt-3 text-sm text-red-600">We could not load your settings.</p>}

      {urls && (
        <>
          <div className="mt-4">
            <Label htmlFor={urlId}>Your calendar link</Label>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <Input id={urlId} readOnly value={urls.webcal} className="min-w-0 flex-1 font-mono" />
              <Button type="button" variant="outline" onClick={() => copy(urls.webcal)}>
                Copy
              </Button>
              <Button asChild>
                <a href={urls.webcal}>Subscribe</a>
              </Button>
            </div>
            <p role="status" aria-live="polite" className="mt-2 text-xs text-muted-foreground">
              {copiedUrl === urls.webcal ? "Copied." : ""}
            </p>
            {copyFailed && (
              <p role="alert" className="mt-1 text-xs text-red-600">
                We could not reach your clipboard. Select the link above and copy it yourself.
              </p>
            )}
          </div>

          <div className="mt-4 text-xs text-muted-foreground">
            <p>
              <strong className="font-medium text-foreground">Apple Calendar</strong> — Subscribe
              opens it directly. Or File → New Calendar Subscription, and paste the link.
            </p>
            <p className="mt-1">
              <strong className="font-medium text-foreground">Google Calendar</strong> — Other
              calendars → From URL, and paste{" "}
              <a href={urls.https} className={linkClass}>
                the https version
              </a>{" "}
              of the same link.
            </p>
            <p className="mt-2">
              Anyone with this link can read the dates of the films you follow, so keep it to
              yourself.
            </p>
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-3">
            <ConfirmDialog
              trigger={
                <Button type="button" variant="destructive" size="sm" disabled={rotate.isPending}>
                  Rotate link
                </Button>
              }
              title="Rotate your calendar link?"
              description="Every calendar already subscribed to the old link stops updating, and you will need to subscribe again with the new one. There is no way back to the old link."
              confirmLabel="Rotate"
              onConfirm={() => rotate.mutate()}
            />
            {rotate.isPending && <span className="text-xs text-muted-foreground">Rotating…</span>}
            {rotate.isSuccess && !rotate.isPending && (
              <span role="status" className="text-xs text-muted-foreground">
                New link ready. Subscribe again to keep getting dates.
              </span>
            )}
          </div>
        </>
      )}
    </section>
  );
}
