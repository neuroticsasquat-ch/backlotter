import { useId, useState } from "react";
import { Link } from "react-router";
import { useImportJob } from "@/api/imports";
import { ImportProgress } from "@/components/onboarding/ImportProgress";
import { LetterboxdUpload } from "@/components/onboarding/LetterboxdUpload";
import { TmdbConnect } from "@/components/onboarding/TmdbConnect";
import { useOpenImport, useTmdbReturn } from "@/components/onboarding/import-session";
import { Button } from "@/components/ui/button";

/**
 * `/me/import` — bring a watchlist in from Letterboxd or TMDB without replaying onboarding (IO-1).
 *
 * The same import `/welcome` step 1 runs, laid out as a page of its own (IO-2): what an import
 * does, the two sources side by side, then the open import — its progress, its review list, and
 * after Confirm its result with the two places to go next. The source blocks stay put through
 * all of it, so another import can be started from the same page.
 *
 * Mounted under `RequireEntitled`, so it only ever renders for an entitled account: the gate
 * shows imports as a locked feature to anyone else, and the open-import read is always allowed here.
 */
export function ImportWatchlist() {
  const letterboxdId = useId();
  const tmdbId = useId();
  const [jobId, setJobId] = useState<string | null>(null);
  const { data: job, error: jobError } = useImportJob(jobId);
  useOpenImport(true, jobId, setJobId);
  const tmdb = useTmdbReturn(setJobId);

  return (
    <div className="mx-auto max-w-3xl p-8">
      <h1 className="text-2xl font-semibold">Import a watchlist</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        An import reads a watchlist you keep on Letterboxd or TMDB, shows you the films on it that
        are still to come, and follows only the ones you confirm.
      </p>

      {/* Equal weight (IO-2): neither source is the "instead" of the other here. */}
      <div className="mt-6 grid gap-4 md:grid-cols-2">
        <section aria-labelledby={letterboxdId} className="rounded-lg border border-border p-4">
          <h2 id={letterboxdId} className="text-base font-semibold text-foreground">
            Letterboxd
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Upload the export Letterboxd emails you and we will read your Letterboxd watchlist.
          </p>
          <LetterboxdUpload onStarted={setJobId} />
        </section>

        <section aria-labelledby={tmdbId} className="rounded-lg border border-border p-4">
          <h2 id={tmdbId} className="text-base font-semibold text-foreground">
            TMDB
          </h2>
          <TmdbConnect job={job ?? null} from="import" />
        </section>
      </div>

      {tmdb.pending && (
        <p className="mt-4 text-sm text-muted-foreground" aria-live="polite">
          Finishing the connection to TMDB…
        </p>
      )}
      {tmdb.error && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          {tmdb.error}
        </p>
      )}

      {job && <ImportProgress job={job} />}

      {/* After Confirm, the two places the import's follows now show up. Only on success: a
          failed or superseded job followed nothing, so neither page has anything new on it. */}
      {job?.status === "succeeded" && (
        <div className="mt-4 flex flex-wrap gap-3">
          <Button asChild>
            <Link to="/">Go to my timeline</Link>
          </Button>
          <Button asChild variant="outline">
            <Link to="/me/follows">See your follows</Link>
          </Button>
        </div>
      )}

      {/* The poll does not retry, because both failures it can see are permanent (`api/imports`).
          Said out loud for the same reason as on `/welcome`: a progress panel that never
          appears is indistinguishable from an import that was never started. */}
      {jobError && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          We lost track of that import. It may still be running — check your follows in a few
          minutes.
        </p>
      )}
    </div>
  );
}

export default ImportWatchlist;
