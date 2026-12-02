import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError, apiFetch } from "./client";
import type { Feed } from "./types";

export const FEEDS_QUERY_KEY = ["admin-feeds"] as const;

/** Every feed, ordered by name as the backend answers it (AF-6). */
export const fetchFeeds = () => apiFetch<Feed[]>("/admin/feeds");

/** Add a feed. The server fetches the URL before it writes (AF-8), so this takes seconds and
 *  can be refused with `feed_check_failed`; the new feed is created enabled. */
export const createFeed = (input: { name: string; url: string }) =>
  apiFetch<Feed>("/admin/feeds", { method: "POST", body: JSON.stringify(input) });

/** The fields a PATCH may carry. Send only what changed: a body that names `url` runs the
 *  save-time check even when the value is the same, and one that does not, runs none. */
export type FeedChanges = Partial<Pick<Feed, "name" | "url" | "enabled">>;

export const updateFeed = (id: string, changes: FeedChanges) =>
  apiFetch<Feed>(`/admin/feeds/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });

/** Refused with `feed_has_stories` when any story cites the feed (AF-7). */
export const deleteFeed = (id: string) =>
  apiFetch<void>(`/admin/feeds/${encodeURIComponent(id)}`, { method: "DELETE" });

/** Where a refused save belongs on the form. `name` and `url` sit beside their fields; `form`
 *  is anything the admin cannot fix by editing one of them. */
export interface FeedFormErrors {
  name?: string;
  url?: string;
  form?: string;
}

/** The `detail` of a refused request: a code string, the check's `{code, reason}` object, or
 *  null for anything else (a request-validation list, a non-JSON body, a network error). */
function feedErrorDetail(err: unknown): string | { code: string; reason: string } | null {
  if (!(err instanceof ApiError) || !err.body || typeof err.body !== "object") return null;
  const detail = "detail" in err.body ? err.body.detail : null;
  if (typeof detail === "string") return detail;
  if (
    detail &&
    typeof detail === "object" &&
    "code" in detail &&
    typeof detail.code === "string" &&
    "reason" in detail &&
    typeof detail.reason === "string"
  ) {
    return { code: detail.code, reason: detail.reason };
  }
  return null;
}

const HAS_STORIES = "This feed has stories, so it cannot be deleted. Disable it instead.";
const NOT_FOUND = "This feed no longer exists. Reload the page.";

/** Turn a refused create or edit into text beside the field it is about. The check's own
 *  `reason` (`HTTP 403`, `timed out`, …) is shown as the server wrote it, because it is written
 *  for a person to act on. */
export function feedFormErrors(err: unknown): FeedFormErrors {
  const detail = feedErrorDetail(err);
  if (typeof detail === "object" && detail?.code === "feed_check_failed") {
    return { url: detail.reason };
  }
  switch (detail) {
    case "feed_name_taken":
      return { name: "Another feed already has this name." };
    case "feed_url_taken":
      return { url: "Another feed already has this URL." };
    case "feed_url_invalid":
      return { url: "Use a public https URL." };
    case "feed_not_found":
      return { form: NOT_FOUND };
  }
  // A 422 from request validation (a name over 80 characters slipping past the field's own
  // limit) carries a list, not a code.
  return { form: err instanceof Error ? err.message : "Failed to save the feed" };
}

/** Toast text for a refused toggle or delete, which have no field to show it beside. */
function feedToastMessage(err: unknown, fallback: string): string {
  const detail = feedErrorDetail(err);
  if (detail === "feed_not_found") return NOT_FOUND;
  if (detail === "feed_has_stories") return HAS_STORIES;
  return err instanceof Error ? err.message : fallback;
}

function byName(a: Feed, b: Feed): number {
  return a.name.localeCompare(b.name);
}

/** Write one server row into the cached list, keeping it in name order as the server does. */
function putFeed(old: Feed[] | undefined, feed: Feed): Feed[] {
  const rest = (old ?? []).filter((f) => f.id !== feed.id);
  return [...rest, feed].sort(byName);
}

/** The feed list for the admin Feeds page. It changes only through this page's own mutations
 *  and the scheduled runs' health columns, so there is no polling. */
export function useFeeds() {
  return useQuery({ queryKey: FEEDS_QUERY_KEY, queryFn: fetchFeeds });
}

/** Add a feed. Not optimistic: the server's check decides whether there is a row at all.
 *  Refusals are the form's to show (`feedFormErrors`), so this toasts only on success. */
export function useCreateFeed() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createFeed,
    onSuccess: (created) => {
      qc.setQueryData<Feed[]>(FEEDS_QUERY_KEY, (old) => putFeed(old, created));
      toast.success(`Added ${created.name}`);
    },
  });
}

/** Rename a feed or change its URL. Not optimistic for the same reason as adding one. */
export function useUpdateFeed() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: FeedChanges }) => updateFeed(id, changes),
    onSuccess: (updated) => {
      qc.setQueryData<Feed[]>(FEEDS_QUERY_KEY, (old) => putFeed(old, updated));
      toast.success(`Saved ${updated.name}`);
    },
  });
}

/** Turn a feed on or off with an optimistic cache update: the row flips at once, is replaced
 *  by the server's row on success, and is rolled back with a toast on error. Toggling runs no
 *  check (AF-8), so there is nothing to wait for. */
export function useSetFeedEnabled() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => updateFeed(id, { enabled }),
    onMutate: async ({ id, enabled }) => {
      await qc.cancelQueries({ queryKey: FEEDS_QUERY_KEY });
      const previous = qc.getQueryData<Feed[]>(FEEDS_QUERY_KEY);
      qc.setQueryData<Feed[]>(FEEDS_QUERY_KEY, (old) =>
        old?.map((f) => (f.id === id ? { ...f, enabled } : f)),
      );
      return { previous };
    },
    onError: (err, _vars, context) => {
      // Rolls back to the snapshot taken in onMutate. Two rows toggled at once share it, so a
      // failure on one briefly reverts the other until that row's own request settles.
      if (context?.previous) qc.setQueryData(FEEDS_QUERY_KEY, context.previous);
      toast.error(feedToastMessage(err, "Failed to update the feed"));
      // A refusal can mean the list is stale (the feed was deleted elsewhere): reread it.
      void qc.invalidateQueries({ queryKey: FEEDS_QUERY_KEY });
    },
    onSuccess: (updated) => {
      qc.setQueryData<Feed[]>(FEEDS_QUERY_KEY, (old) => putFeed(old, updated));
    },
  });
}

/** Delete an empty feed. The page offers it only at `story_count: 0`; a story arriving in
 *  between is refused by the server with `feed_has_stories`, which is toasted. */
export function useDeleteFeed() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: string; name: string }) => deleteFeed(id),
    onSuccess: (_void, { id, name }) => {
      qc.setQueryData<Feed[]>(FEEDS_QUERY_KEY, (old) => old?.filter((f) => f.id !== id));
      toast.success(`Deleted ${name}`);
    },
    onError: (err) => {
      toast.error(feedToastMessage(err, "Failed to delete the feed"));
      // A refused delete means the row we hold is stale (stories arrived, or the feed is
      // gone): reread the list so the row shows the disabled Delete or disappears.
      void qc.invalidateQueries({ queryKey: FEEDS_QUERY_KEY });
    },
  });
}
