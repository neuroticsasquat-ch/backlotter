import { ApiError } from "@/api/client";
import type { PendingDeletion } from "@/api/types";

/**
 * How long a deleted account waits before it is purged, in days (AM-20). The copy on the
 * settings page renders it; the date the reader is shown always comes from the API.
 *
 * Moves with the backend's `ACCOUNT_DELETION_GRACE_DAYS` Coolify setting: change one, change
 * the other, or the page promises a window the purge does not keep.
 */
export const ACCOUNT_DELETION_GRACE_DAYS = 14;

/** The purge date a sign-in refusal carries, when the refusal is the 409 for an account
 *  pending deletion (AM-15); null for any other error. */
export function pendingDeletionDate(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const body = error.body as Partial<PendingDeletion> | null;
  if (body?.detail !== "account_pending_deletion" || typeof body.purge_after !== "string") {
    return null;
  }
  return body.purge_after;
}
