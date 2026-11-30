import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError, apiFetch } from "./client";
import { sessionsKey } from "./query-keys";
import type { SessionListResponse } from "./types";

/** The account's live sessions (AM-6). Open to every signed-in account, entitled or not
 *  (AM-3), so unlike the follow graph this is not gated on `entitled`. */
export const fetchSessions = () => apiFetch<SessionListResponse>("/me/sessions");

/** End one session other than the caller's (AM-7). */
export const endSession = (id: string) =>
  apiFetch<void>(`/me/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });

/** End every session of the account except the caller's (AM-7). */
export const endOtherSessions = () => apiFetch<void>("/me/sessions", { method: "DELETE" });

export function useSessions() {
  return useQuery({ queryKey: sessionsKey, queryFn: fetchSessions });
}

/** A 404 `session_not_found` means the session is already gone: it expired, or another tab
 *  ended it first. The reader wanted it gone, so that is not a failure to report; the refetch
 *  takes the row away either way. */
function isAlreadyEnded(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/** Both mutations re-read the list when they settle, success or not: the list is the record of
 *  what is still signed in, and a failure is exactly when the cached one may be wrong. */
export function useEndSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: endSession,
    onError: (error) => {
      if (isAlreadyEnded(error)) return;
      toast.error("We could not sign that session out. Please try again.");
    },
    onSettled: () => qc.invalidateQueries({ queryKey: sessionsKey }),
  });
}

export function useEndOtherSessions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: endOtherSessions,
    onError: () => {
      toast.error("We could not sign your other sessions out. Please try again.");
    },
    onSettled: () => qc.invalidateQueries({ queryKey: sessionsKey }),
  });
}
