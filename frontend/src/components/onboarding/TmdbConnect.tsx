import { useState } from "react";
import { TMDB_SOURCE, type TmdbReturnPage, tmdbStartUrl, useImportJob } from "@/api/imports";
import type { ImportJob } from "@/api/types";
import { Button } from "@/components/ui/button";
import { formatEventDate } from "@/lib/format";
import { readTmdbImport } from "@/lib/tmdb-import";

/**
 * Connect a TMDB account, or reconnect one (NEU-1359).
 *
 * The control is an anchor, not a button with a handler, because what it does is leave: the
 * API answers the link with a 302 to themoviedb.org, where the user approves a request token
 * (NEU-1357 §2). A link is also what lets the browser do the ordinary things a browser does
 * with one — open it in a new tab, show where it goes — none of which a click handler offers.
 *
 * There is deliberately no "Unlink TMDB" here. The import is one-shot: the callback spends the
 * approved token, the job deletes the TMDB session as its last act, and nothing is stored
 * afterwards (D-16, NEU-1357 §4). There is no link to break, so the affordance that would have
 * broken it is replaced by what the user actually wants to know — that the import happened,
 * which account it read, and how to run it again.
 *
 * Mounted in `/welcome` step 1, on `/me/import` and on the settings page. `from` is the page the
 * approval returns to (IO-4), which has to be one that finishes the return (`useTmdbReturn`).
 *
 * `heading` is the control's own label, in a frame of its own. A page that already puts the
 * control under a heading of its own — `/me/import`'s TMDB block (IO-2) — leaves it out, and
 * the frame goes with it.
 */
export function TmdbConnect({
  job,
  from,
  heading,
}: {
  job: ImportJob | null;
  from: TmdbReturnPage;
  heading?: string;
}) {
  // Read once, at mount. A TMDB import started in *this* session arrives as `job` instead, so
  // the stored id only ever has to answer for previous visits — which makes a lazy initializer
  // both correct and the only render-pure way to touch storage.
  const [rememberedId] = useState(readTmdbImport);
  const { data: remembered } = useImportJob(rememberedId);

  const latest = job?.source === TMDB_SOURCE ? job : remembered;
  // Only a finished import is worth reporting: a running one already has the progress panel
  // below saying so, and a failed one would put "imported from" over an import that produced
  // nothing. The username is the one thing kept about the account (D-16), so no username means
  // nothing to show even on a success.
  const previous =
    latest?.source === TMDB_SOURCE && latest.status === "succeeded" && latest.tmdb_username
      ? latest
      : null;

  return (
    <div className={heading ? "mt-4 rounded-lg border border-border p-4" : "mt-1"}>
      {heading && <p className="text-sm font-medium text-foreground">{heading}</p>}
      <p className="mt-1 text-xs text-muted-foreground">
        Connect your TMDB account and we will read your TMDB watchlist, then show you the films on
        it before anything is followed. You approve it on TMDB — we never see your password, and we
        drop the connection as soon as the import is done.
      </p>

      {previous && (
        <p className="mt-2 text-xs text-muted-foreground">
          Last imported from{" "}
          <span className="font-medium text-foreground">@{previous.tmdb_username}</span>
          {previous.finished_at !== null && <> on {formatEventDate(previous.finished_at)}</>}.
        </p>
      )}

      <Button asChild type="button" variant="outline" size="sm" className="mt-3">
        <a href={tmdbStartUrl(from)}>{previous ? "Import again" : "Connect TMDB"}</a>
      </Button>
    </div>
  );
}
