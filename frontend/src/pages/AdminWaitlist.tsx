import { ApiError } from "@/api/client";
import {
  useDeleteWaitlistEntry,
  useLaunchNoticeInFlight,
  useMintWaitlistInvite,
  useSendLaunchNotice,
  useWaitlistEntries,
  waitlistRows,
} from "@/api/waitlist-admin";
import type { LaunchNoticeResult, WaitlistEntry } from "@/api/types";
import { InviteCopyLink } from "@/components/admin/InviteCopyLink";
import { useInviteCopyState } from "@/components/admin/use-invite-copy-state";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { detailOf } from "@/lib/api-errors";
import { formatEventDate } from "@/lib/format";

type CopyState = ReturnType<typeof useInviteCopyState>;

function countSentence(total: number): string {
  return total === 1 ? "1 person is waiting." : `${total} people are waiting.`;
}

/** Mint, or Copy for the invite already minted, or nothing for an entry held by an account,
 *  which has no use for an invite (WL-21). Minting leaves the entry as it is. */
function InviteAction({ entry, copyState }: { entry: WaitlistEntry; copyState: CopyState }) {
  const mint = useMintWaitlistInvite();

  if (entry.user_id !== null) return null;
  if (entry.outstanding_invite_code !== null) {
    return (
      <InviteCopyLink
        invite={{ code: entry.outstanding_invite_code, email_hint: entry.email }}
        {...copyState}
      />
    );
  }
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={mint.isPending}
      aria-label={`Mint invite for ${entry.email}`}
      onClick={() => mint.mutate({ entry })}
    >
      Mint invite
    </Button>
  );
}

/** Delete goes through a confirm: it is the one action here the page cannot undo (WL-20). */
function DeleteAction({ entry }: { entry: WaitlistEntry }) {
  const remove = useDeleteWaitlistEntry();
  return (
    <ConfirmDialog
      trigger={
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={remove.isPending}
          aria-label={`Delete ${entry.email}`}
        >
          Delete
        </Button>
      }
      title={`Remove ${entry.email} from the waitlist?`}
      description="The entry is deleted and gets no launch notice. An account that held it is left as it is."
      confirmLabel="Delete"
      onConfirm={() => remove.mutate({ entry })}
    />
  );
}

function unsentSentence(unsent: number): string {
  return unsent === 1
    ? "1 entry has not been sent the launch notice."
    : `${unsent} entries have not been sent the launch notice.`;
}

function resultSentence({ sent, skipped, failed }: LaunchNoticeResult): string {
  if (failed === 0) return `${sent} sent, ${skipped} skipped.`;
  return `${sent} sent, ${skipped} skipped, ${failed} failed. Those that failed are still owed the notice: send it again to retry them.`;
}

/** A 4xx was refused before any mail. Anything else may have stopped partway, or finished with
 *  only its answer lost. */
function sendErrorSentence(err: Error): string {
  if (err instanceof ApiError && err.status < 500) {
    return detailOf(err) === "billing_disabled"
      ? "Nothing was sent: subscriptions are not on sale yet."
      : `Nothing was sent: ${err.message}.`;
  }
  return `The send did not report back (${err.message}). Some entries may have been mailed. Sending again mails only those that were not.`;
}

/** The launch notice to everyone still owed it, behind a confirm: the mail cannot be recalled
 *  (SB-17). People may have joined since the list was read, so opening the confirm rereads it, and
 *  Send waits for the count. */
function LaunchNoticeAction({
  unsent,
  counting,
  onRecount,
}: {
  unsent: number;
  counting: boolean;
  onRecount: () => void;
}) {
  const send = useSendLaunchNotice();
  const inFlight = useLaunchNoticeInFlight();
  return (
    <div className="mt-6">
      <ConfirmDialog
        trigger={
          <Button type="button" disabled={inFlight}>
            {inFlight ? "Sending…" : "Send launch notice"}
          </Button>
        }
        title="Send the launch notice?"
        description={`${unsentSentence(unsent)} Each is mailed once, except accounts that are entitled or pending deletion, which are skipped. The mail cannot be recalled.`}
        confirmLabel="Send"
        confirmDisabled={counting || unsent === 0}
        onOpenChange={(open) => {
          if (open) onRecount();
        }}
        onConfirm={() => send.mutate()}
      />
      {send.data && (
        <p role="status" className="mt-2 text-sm">
          {resultSentence(send.data)}
        </p>
      )}
      {send.error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {sendErrorSentence(send.error)}
        </p>
      )}
    </div>
  );
}

export function AdminWaitlist() {
  const {
    data,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
    hasNextPage,
    fetchNextPage,
    isFetchingNextPage,
  } = useWaitlistEntries();
  // One "Copied." (or one clipboard refusal) across the table, moved by each row's Copy.
  const copyState = useInviteCopyState();

  const rows = waitlistRows(data);
  const total = data?.pages.at(-1)?.total ?? 0;
  const unsent = data?.pages.at(-1)?.launch_notice_unsent ?? 0;

  return (
    <div className="mx-auto max-w-5xl p-8">
      <h1 className="text-2xl font-semibold">Waitlist</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        People who asked for one email when subscriptions launch. Mint an invite for someone to give
        them an account now; they stay on the list either way.
      </p>

      {isLoading && <p className="mt-6 text-muted-foreground">Loading the waitlist…</p>}

      {isError && (
        <p className="mt-6 text-red-600">
          Failed to load the waitlist{error instanceof Error ? `: ${error.message}` : ""}.
        </p>
      )}

      {data &&
        (total === 0 ? (
          <p className="mt-6 text-muted-foreground">Nobody is waiting yet.</p>
        ) : (
          <>
            <LaunchNoticeAction
              unsent={unsent}
              counting={isFetching}
              onRecount={() => void refetch()}
            />
            <p className="mt-6">{countSentence(total)}</p>
            <table className="mt-2 w-full text-left text-sm">
              <thead>
                <tr className="border-b">
                  <th className="py-2 pr-4 font-medium">Address</th>
                  <th className="py-2 pr-4 font-medium">Joined</th>
                  <th className="py-2 pr-4 font-medium">Account</th>
                  <th className="py-2 pr-4 font-medium">Notice sent</th>
                  <th className="py-2 font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((entry) => (
                  <tr key={entry.id} className="border-b align-top">
                    <td className="py-2 pr-4">{entry.email}</td>
                    <td className="py-2 pr-4">{formatEventDate(entry.joined_at)}</td>
                    <td className="py-2 pr-4">{entry.user_id !== null ? "Has an account" : ""}</td>
                    <td className="py-2 pr-4">
                      {entry.launch_notice_sent_at && formatEventDate(entry.launch_notice_sent_at)}
                    </td>
                    <td className="py-2">
                      <div className="flex flex-wrap items-start gap-2">
                        <div>
                          <InviteAction entry={entry} copyState={copyState} />
                        </div>
                        <DeleteAction entry={entry} />
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {hasNextPage && (
              <Button
                type="button"
                variant="outline"
                className="mt-4"
                disabled={isFetchingNextPage}
                onClick={() => void fetchNextPage()}
              >
                {isFetchingNextPage ? "Loading…" : "Show more"}
              </Button>
            )}
          </>
        ))}
    </div>
  );
}

export default AdminWaitlist;
