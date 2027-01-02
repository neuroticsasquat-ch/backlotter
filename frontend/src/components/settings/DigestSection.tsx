import { useId, useState } from "react";

import { useSettings, useUpdateDigestCadence } from "@/api/me";
import type { DigestCadence } from "@/api/types";
import { useAuth } from "@/components/AuthContext";
import { Label } from "@/components/ui/label";
import { sectionClass, sectionHeadingClass } from "./styles";

/** The day both cadences carry the slate (DC-2). Mirrors the backend `SLATE_WEEKDAY` default,
 *  by hand: the setting is product-wide rather than per-user and no route exposes it, so an
 *  override in Coolify leaves this copy naming the wrong day until it is changed here too. */
const SLATE_WEEKDAY = "Thursday";

const CADENCES: { value: DigestCadence; label: string; help: string }[] = [
  {
    value: "daily",
    label: "Daily",
    help: `Every morning there is news on your follows, plus your slate on ${SLATE_WEEKDAY}s.`,
  },
  {
    value: "weekly",
    label: "Weekly",
    help: `Your slate and the week's news, in one mail every ${SLATE_WEEKDAY}. The default.`,
  },
  { value: "off", label: "Off", help: "No mail. Everything is still on your timeline." },
];

/**
 * The digest cadence (D-33), saved on change rather than behind a button: three radios and one
 * field is not a form worth submitting.
 *
 * `unsubscribed` is the landing from the mail's unsubscribe link. Its notice is shown only while
 * the saved cadence agrees with it, so it never claims an unsubscribe the server did not take,
 * and it goes for good at the first cadence the user picks — once, not again on a return to Off.
 *
 * Daily is **locked** for a free account, which the API refuses it (FT-11). One that stored
 * `daily` while it was entitled is shown Weekly, because weekly is what it is sent, and the
 * stored value is left for the day it is entitled again.
 */
export function DigestSection({ unsubscribed }: { unsubscribed: boolean }) {
  const headingId = useId();
  const { user } = useAuth();
  const { data, isLoading, isError } = useSettings();
  const update = useUpdateDigestCadence();
  const [notice, setNotice] = useState(unsubscribed);
  const dailyLocked = !user?.entitled;
  const cadence = dailyLocked && data?.digest_cadence === "daily" ? "weekly" : data?.digest_cadence;

  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Digest email
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">
        What happened to the films, people, studios and franchises you follow, one entry per film —
        and on {SLATE_WEEKDAY}s, the dates coming up for the films among them.
      </p>

      {isLoading && <p className="mt-3 text-sm text-muted-foreground">Loading…</p>}
      {isError && <p className="mt-3 text-sm text-red-600">We could not load your settings.</p>}

      {notice && cadence === "off" && (
        <p role="status" className="mt-3 text-sm text-foreground">
          Your digest is off.
        </p>
      )}

      {data && (
        <fieldset className="mt-4" disabled={update.isPending}>
          <legend className="sr-only">How often to send the digest</legend>
          <div className="space-y-3">
            {CADENCES.map((option) => (
              <CadenceOption
                key={option.value}
                option={option}
                checked={cadence === option.value}
                locked={dailyLocked && option.value === "daily"}
                onSelect={() => {
                  setNotice(false);
                  update.mutate(option.value);
                }}
              />
            ))}
          </div>
          <p role="status" aria-live="polite" className="mt-3 text-xs text-muted-foreground">
            {update.isSuccess ? "Saved." : ""}
          </p>
        </fieldset>
      )}
    </section>
  );
}

function CadenceOption({
  option,
  checked,
  locked,
  onSelect,
}: {
  option: (typeof CADENCES)[number];
  checked: boolean;
  locked: boolean;
  onSelect: () => void;
}) {
  const id = useId();
  const lockedId = useId();
  return (
    <div className="flex items-start gap-3">
      <input
        id={id}
        type="radio"
        name="digest_cadence"
        value={option.value}
        checked={checked}
        onChange={onSelect}
        disabled={locked}
        aria-describedby={locked ? lockedId : undefined}
        className="mt-1"
      />
      <div>
        <Label htmlFor={id}>{option.label}</Label>
        <p className="mt-0.5 text-xs text-muted-foreground">{option.help}</p>
        {locked && (
          <p id={lockedId} className="mt-0.5 text-xs text-foreground">
            Daily is part of the subscription.
          </p>
        )}
      </div>
    </div>
  );
}
