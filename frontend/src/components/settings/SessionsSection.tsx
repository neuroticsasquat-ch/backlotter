import { useId } from "react";

import { useEndOtherSessions, useEndSession, useSessions } from "@/api/sessions";
import type { AccountSession } from "@/api/types";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { formatEventDate } from "@/lib/format";
import { describeUserAgent } from "@/lib/user-agent";
import { sectionClass, sectionHeadingClass } from "./styles";

/**
 * Where the account is signed in (AM-9): one row per live session, each named from its user
 * agent (AM-8), with a way to end any of them but the caller's own. Ending the session in use
 * is Log out, which already exists, so the caller's row has a badge and no button.
 *
 * Open to every signed-in account (AM-3): it renders whether or not the account is entitled.
 */
export function SessionsSection() {
  const headingId = useId();
  const { data, isLoading, isError } = useSessions();
  const endOne = useEndSession();
  const endOthers = useEndOtherSessions();

  const sessions = data?.items ?? [];
  const hasOthers = sessions.some((s) => !s.current);

  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Sessions
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Everywhere your account is signed in. Each IP address is where that session signed in, not
        where it is now.
      </p>

      {isLoading && <p className="mt-3 text-sm text-muted-foreground">Loading…</p>}
      {isError && <p className="mt-3 text-sm text-red-600">We could not load your sessions.</p>}

      {data && (
        <>
          <ul aria-label="Your sessions" className="mt-4 divide-y divide-border">
            {sessions.map((session) => (
              <SessionRow
                key={session.id}
                session={session}
                ending={endOne.isPending && endOne.variables === session.id}
                onEnd={() => endOne.mutate(session.id)}
              />
            ))}
          </ul>

          {hasOthers && (
            <div className="mt-4">
              <ConfirmDialog
                trigger={
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    disabled={endOthers.isPending}
                  >
                    Sign out everywhere else
                  </Button>
                }
                title="Sign out everywhere else?"
                description="Every other browser signed in to your account is signed out, and will need your password to sign in again. This one stays signed in."
                confirmLabel="Sign out"
                onConfirm={() => endOthers.mutate()}
              />
            </div>
          )}
        </>
      )}
    </section>
  );
}

function SessionRow({
  session,
  ending,
  onEnd,
}: {
  session: AccountSession;
  ending: boolean;
  onEnd: () => void;
}) {
  const label = describeUserAgent(session.user_agent);
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-3">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-foreground">
          {/* The raw header on hover: the label is a summary, and this keeps it checkable. */}
          <span title={session.user_agent ?? undefined}>{label}</span>
          {session.current && (
            <span className="rounded-full border border-border px-2 py-0.5 text-xs font-normal text-muted-foreground">
              This device
            </span>
          )}
        </p>
        <p className="mt-1 text-xs text-muted-foreground">
          <span>{session.ip ?? "Unknown IP address"}</span>
          {" · "}
          <span>Signed in {formatEventDate(session.created_at)}</span>
          {" · "}
          <span>Last active {formatEventDate(session.last_seen_at)}</span>
        </p>
      </div>
      {!session.current && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={ending}
          aria-label={`Sign out ${label}`}
          onClick={onEnd}
        >
          Sign out
        </Button>
      )}
    </li>
  );
}
