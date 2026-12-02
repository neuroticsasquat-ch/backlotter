import type { ImportJob } from "@/api/types";
import { Button } from "@/components/ui/button";
import { ImportProgress } from "./ImportProgress";
import { LetterboxdUpload } from "./LetterboxdUpload";
import { TmdbConnect } from "./TmdbConnect";

/**
 * Step 1 of `/welcome`: bring a watchlist in, or don't.
 *
 * The upload answers 202 and the work happens in the background (D-15), so this step's job is
 * to hand the id upwards and then get out of the way — {@link ImportProgress} is rendered from
 * the flow above, which keeps polling after the user has moved on to step 2. Continuing while
 * an import runs is the expected path, not an escape hatch: a thousand-row watchlist is minutes
 * of TMDB lookups and nobody should watch a bar for them.
 */
export function ImportStep({
  job,
  onStarted,
  onContinue,
  onSkip,
}: {
  job: ImportJob | null;
  onStarted: (jobId: string) => void;
  onContinue: () => void;
  onSkip: () => void;
}) {
  return (
    <section aria-labelledby="import-step-heading">
      <h2 id="import-step-heading" className="text-xl font-semibold text-foreground">
        Bring your films with you
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Upload your Letterboxd export and we will read your watchlist, then show you the films on it
        that are still to come or came out in the last year. Nothing is followed until you confirm
        the list, and nothing is guessed at — anything we cannot place we will show you.
      </p>

      <LetterboxdUpload onStarted={onStarted} />

      {job && <ImportProgress job={job} />}

      <TmdbConnect job={job} from="welcome" heading="Import from TMDB instead" />

      <div className="mt-6 flex items-center gap-4">
        <Button type="button" onClick={onContinue}>
          Continue
        </Button>
        <button
          type="button"
          onClick={onSkip}
          className="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground"
        >
          Skip this step
        </button>
      </div>
    </section>
  );
}
