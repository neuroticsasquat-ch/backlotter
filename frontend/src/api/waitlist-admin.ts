import {
  useInfiniteQuery,
  useIsMutating,
  useMutation,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { toast } from "sonner";
import { apiFetch } from "./client";
import { createInvite, INVITES_QUERY_KEY } from "./invites";
import { waitlistAdminKey } from "./query-keys";
import type { LaunchNoticeResult, WaitlistEntry, WaitlistEntryPage } from "./types";

/** Rows per page, and per "Show more" (WL-20). */
export const WAITLIST_PAGE_SIZE = 100;

/** One page of the waitlist, newest first, with the size of the whole list (WL-20). */
export const fetchWaitlistPage = (offset: number, limit: number = WAITLIST_PAGE_SIZE) =>
  apiFetch<WaitlistEntryPage>(
    `/admin/waitlist?${new URLSearchParams({ limit: String(limit), offset: String(offset) })}`,
  );

/** Delete one entry, bare or held; a held entry's account is left as it is (WL-20). */
export const deleteWaitlistEntry = (id: string) =>
  apiFetch<void>(`/admin/waitlist/${encodeURIComponent(id)}`, { method: "DELETE" });

/** Mail the launch notice to every entry not yet sent it (SB-17). It cannot be recalled. */
export const sendLaunchNotice = () =>
  apiFetch<LaunchNoticeResult>("/admin/waitlist/launch-notice", { method: "POST" });

type WaitlistData = InfiniteData<WaitlistEntryPage, number>;

/** The rows the loaded pages hold, in order. An entry that joined between two page loads pushes
 *  the list down by one, so the next page repeats the last row of the one before it: kept once. */
export function waitlistRows(data: { pages: WaitlistEntryPage[] } | undefined): WaitlistEntry[] {
  const seen = new Set<string>();
  const rows: WaitlistEntry[] = [];
  for (const page of data?.pages ?? []) {
    for (const entry of page.items) {
      if (seen.has(entry.id)) continue;
      seen.add(entry.id);
      rows.push(entry);
    }
  }
  return rows;
}

/** The waitlist a page of 100 at a time. The next page's offset is the number of rows already
 *  held, read when "Show more" is pressed, so a delete (which drops a row here and on the
 *  server) does not skip the entry that moved up into the gap. */
export function useWaitlistEntries() {
  return useInfiniteQuery({
    queryKey: waitlistAdminKey,
    queryFn: ({ pageParam }) => fetchWaitlistPage(pageParam),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const held = allPages.reduce((n, page) => n + page.items.length, 0);
      return held < lastPage.total ? held : undefined;
    },
  });
}

/** Rewrite every loaded page, keeping the pagination params as they are. */
function updatePages(
  old: WaitlistData | undefined,
  update: (page: WaitlistEntryPage) => WaitlistEntryPage,
): WaitlistData | undefined {
  return old && { ...old, pages: old.pages.map(update) };
}

/** Delete an entry and drop its row from every loaded page, with the total one smaller. */
export function useDeleteWaitlistEntry() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ entry }: { entry: WaitlistEntry }) => deleteWaitlistEntry(entry.id),
    onSuccess: (_void, { entry }) => {
      qc.setQueryData<WaitlistData>(waitlistAdminKey, (old) =>
        updatePages(old, (page) => ({
          total: Math.max(0, page.total - 1),
          launch_notice_unsent: Math.max(
            0,
            page.launch_notice_unsent - (entry.launch_notice_sent_at === null ? 1 : 0),
          ),
          items: page.items.filter((e) => e.id !== entry.id),
        })),
      );
      toast.success(`Removed ${entry.email} from the waitlist`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to remove the entry");
      // The row we hold may be stale (already deleted elsewhere): reread the list.
      void qc.invalidateQueries({ queryKey: waitlistAdminKey });
    },
  });
}

const LAUNCH_NOTICE_KEY = ["send-launch-notice"] as const;

/** Send the launch notice, then reread the list for the dates it set. Also after a failure: the
 *  backend commits entry by entry, so a send whose answer was lost may have mailed some. */
export function useSendLaunchNotice() {
  const qc = useQueryClient();
  return useMutation({
    mutationKey: LAUNCH_NOTICE_KEY,
    mutationFn: sendLaunchNotice,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: waitlistAdminKey });
    },
  });
}

/** Whether a send is in flight, started by this mount of the page or by one since left: a send
 *  to a long list outlasts a look at another admin page. */
export function useLaunchNoticeInFlight(): boolean {
  return useIsMutating({ mutationKey: LAUNCH_NOTICE_KEY }) > 0;
}

/** Mint an invite hinted to the entry's address with the existing `POST /admin/invites`, then
 *  write its code onto the row so the row offers Copy, as a reload would (WL-21). The entry is
 *  neither removed nor marked. A refetch already in flight could land after the write with the
 *  row's code still null and offer "Mint invite" again, so it is cancelled first and the list
 *  reread after. The invites list is refetched rather than written to, since this page may never
 *  have loaded it. */
export function useMintWaitlistInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ entry }: { entry: WaitlistEntry }) => createInvite(entry.email),
    onSuccess: async (created, { entry }) => {
      await qc.cancelQueries({ queryKey: waitlistAdminKey });
      qc.setQueryData<WaitlistData>(waitlistAdminKey, (old) =>
        updatePages(old, (page) => ({
          ...page,
          items: page.items.map((e) =>
            e.id === entry.id ? { ...e, outstanding_invite_code: created.code } : e,
          ),
        })),
      );
      void qc.invalidateQueries({ queryKey: waitlistAdminKey });
      void qc.invalidateQueries({ queryKey: INVITES_QUERY_KEY });
      toast.success("Invite minted");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to mint invite");
    },
  });
}
