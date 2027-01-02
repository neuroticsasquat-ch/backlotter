import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError } from "@/api/client";
import { useActiveImport, useSubmitTmdbApproval } from "@/api/imports";
import { importJobKey } from "@/api/query-keys";
import { rememberTmdbImport } from "@/lib/tmdb-import";

/**
 * The two arrivals an import page has to handle, shared by `/welcome` and `/me/import` (IO-2):
 * finishing a TMDB approval the user is returning from, and picking up the import the account
 * already has open. Both pages render the same import, so neither keeps a private copy of how
 * it is found.
 */

/** The query TMDB sends the user back with. `tmdb=callback` is ours — the backend builds it into
 *  the `redirect_to` it hands TMDB, on whichever page started the approval (IO-4, IO-5) — and
 *  `request_token` / `approved` are TMDB's own, appended to it. */
const CALLBACK_MARKER = "callback";

/** The callback's refusals, in the user's terms. The backend's `detail` strings are stable
 *  identifiers for a caller, not sentences for a reader. */
function approvalMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 400 && error.message === "tmdb_token_expired")
      return "That approval sat for too long and expired. Connect TMDB again and we will start over.";
    if (error.status === 400)
      return "You did not approve the connection at TMDB, so nothing was imported.";
    if (error.status === 403 && error.message === "entitlement_required")
      return "Imports are part of the subscription, so nothing was imported.";
    if (error.status === 403)
      return "That approval was not for this account. Connect TMDB again while signed in here.";
    if (error.status === 409)
      return "One of your imports is still running. Wait for it to finish before starting another.";
  }
  return "We could not finish connecting your TMDB account. Please try again.";
}

/**
 * Finish the TMDB approve flow when the user lands back here from themoviedb.org (NEU-1359).
 *
 * An approval returns to the page that started it (IO-4), so both import pages run this. From
 * the 202 on, a TMDB import is just an import job, so the id goes into the same slot the upload
 * fills and the same progress panel reports it.
 *
 * The params are cleared **before** the request goes out, and a ref makes the whole thing
 * fire once. Both matter for the same reason: a request token is spent on first use and
 * deleted server-side, so a re-run — StrictMode's second effect pass, or a refresh of a URL
 * that still carried the token — posts a token that is already gone and turns a successful
 * import into a 403 on the screen.
 */
export function useTmdbReturn(onStarted: (jobId: string) => void) {
  const [params, setParams] = useSearchParams();
  const submit = useSubmitTmdbApproval();
  const handled = useRef(false);

  // Latched at mount rather than read on every render, because the effect below immediately
  // clears the query it comes from: a derived-each-render version would evaluate to "no
  // approval here" the moment the URL is tidied, taking the message about a malformed return
  // with it. An arrival happens once, so it is read once.
  const [arrival] = useState(() => ({
    isReturn: params.get("tmdb") === CALLBACK_MARKER,
    requestToken: params.get("request_token"),
    approved: params.get("approved") === "true",
  }));

  useEffect(() => {
    if (!arrival.isReturn || handled.current) return;
    handled.current = true;
    setParams(new URLSearchParams(), { replace: true });
    // TMDB sends the token on every return, approval or refusal alike, so its absence is not a
    // user saying no — it is a URL that did not come from TMDB, and there is nothing to post.
    if (arrival.requestToken === null) return;

    submit.mutate(
      { requestToken: arrival.requestToken, approved: arrival.approved },
      {
        onSuccess: (started) => {
          rememberTmdbImport(started.job_id);
          onStarted(started.job_id);
        },
      },
    );
  }, [arrival, setParams, submit, onStarted]);

  // Both failures are read where they live rather than copied into state: the mutation already
  // holds its own error, and the malformed case is a property of the URL we arrived on.
  const error = submit.error
    ? approvalMessage(submit.error)
    : arrival.isReturn && arrival.requestToken === null
      ? "That link did not carry an approval from TMDB. Connect TMDB again to retry."
      : null;

  return { error, pending: submit.isPending };
}

/**
 * Pick up the caller's open import on arrival (NEU-1452), so a review list the user walked away
 * from — a reload, another device, Done and then off to the timeline — renders again exactly as
 * if the job had just been started here. Until they confirm it the import follows nothing (EF-22).
 *
 * Restores only into an empty slot. That guard settles the race with the TMDB return leg: if its
 * 202 lands first the new job stands, and an older job this read may still answer with is
 * ignored — superseded server-side anyway. If this read lands first, the callback's later
 * `setJobId` replaces it, correctly, for the same reason.
 *
 * Only an answer read on *this* mount is acted on. The key may still hold an older one — a job
 * since confirmed or failed, or the reader of an earlier session on this tab — and restoring that
 * would seed a stale row over the poll and fill the slot the real open import needed.
 *
 * The answer is written into the poll's cache before the id is set, so the review list is on the
 * first render that has an id rather than after the poll's first answer. A failed read restores
 * nothing and says nothing (TanStack keeps the previous data on an error, hence `isError`): the
 * upload box still works, and a new upload supersedes whatever was open.
 *
 * Only for an entitled account: a free one would be refused (imports are locked for it), and
 * before `/me` resolves there is no account to ask about.
 */
export function useOpenImport(
  enabled: boolean,
  jobId: string | null,
  setJobId: (id: string) => void,
) {
  const qc = useQueryClient();
  const { data: open, isFetchedAfterMount, isError } = useActiveImport(enabled);
  const fresh = isFetchedAfterMount && !isError ? open : undefined;

  useEffect(() => {
    if (!fresh || jobId !== null) return;
    qc.setQueryData(importJobKey(fresh.id), fresh);
    setJobId(fresh.id);
  }, [fresh, jobId, qc, setJobId]);
}
