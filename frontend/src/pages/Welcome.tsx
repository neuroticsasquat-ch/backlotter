import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { completeOnboarding } from "@/api/auth";
import { useImportJob } from "@/api/imports";
import { useFollows } from "@/api/me";
import { useBillingEnabled } from "@/api/signup-policy";
import { useAuth } from "@/components/AuthContext";
import { LockedPanel, useFollowAccess } from "@/components/follow/access";
import { ImportProgress } from "@/components/onboarding/ImportProgress";
import { ImportStep } from "@/components/onboarding/ImportStep";
import { useOpenImport, useTmdbReturn } from "@/components/onboarding/import-session";
import { PeopleStep } from "@/components/onboarding/PeopleStep";
import { Button } from "@/components/ui/button";

const STEPS = ["Import", "People", "Done"] as const;

type Step = 0 | 1 | 2;

/**
 * `/welcome` — the three steps between a new account and a timeline worth reading (D-17).
 *
 * Progress through the steps is component state, and re-entering the route starts at step 1
 * again. What the server keeps is only whether the account has ever reached the last step: its
 * `onboarded` record (IO-7), which `DoneStep` sets (IO-12) and which decides whether sign-in
 * lands here (IO-10). The route stays open to an account that has finished (IO-11) — nothing
 * redirects it — because the two steps are an import and a set of follows, both idempotent,
 * and walking them again is harmless.
 *
 * Every step is skippable on its own, so the flow never holds an account hostage to a file it
 * does not have (D-17). Skipping and continuing differ only in the copy on the control; both
 * go to the next step, because a user who has followed six people and one who has followed
 * none are in the same place afterwards.
 */
export function Welcome() {
  const access = useFollowAccess();
  const [step, setStep] = useState<Step>(0);
  // Held here rather than inside step 1 so the poll outlives that step's unmount: a large
  // library is minutes of TMDB lookups (D-15) and the user is explicitly invited to carry on
  // to step 2 while it runs. The job's progress follows them there.
  const [jobId, setJobId] = useState<string | null>(null);
  const { data: job, error: jobError } = useImportJob(jobId);
  useOpenImport(access === "ready", jobId, setJobId);
  // Deliberately run even for a locked account. A user whose grant lapsed between approving at
  // TMDB and landing back here is holding a live TMDB session, and posting the callback is what
  // makes the backend delete it — refusing to call it from a locked screen would leave the one
  // credential the one-shot design has no other way to clean up (NEU-1357, D-39).
  const tmdb = useTmdbReturn(setJobId);

  if (access === "locked") return <LockedWelcome tmdbError={tmdb.error} />;

  const next = () => setStep((current) => (current === 2 ? current : ((current + 1) as Step)));

  return (
    <div className="mx-auto max-w-3xl p-8">
      <h1 className="text-2xl font-semibold">Welcome to backlotter</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Two quick steps and your timeline will have something on it.
      </p>

      <StepIndicator current={step} />

      <div className="mt-6">
        {step === 0 && (
          <ImportStep job={job ?? null} onStarted={setJobId} onContinue={next} onSkip={next} />
        )}
        {step === 1 && <PeopleStep onContinue={next} onSkip={next} />}
        {step === 2 && <DoneStep />}
      </div>

      {/* The import's progress rides along on the later steps, where step 1 is no longer
          rendering it. Without this the bar the user was watching disappears when they
          continue, which reads as the import having been cancelled by moving on. */}
      {step !== 0 && job && <ImportProgress job={job} />}

      {/* The poll does not retry, because both failures it can see are permanent (`api/imports`).
          Saying so matters more than it looks: the user has just handed over a file, and a
          progress panel that never appears is indistinguishable from an import that was never
          started. */}
      {jobError && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          We lost track of that import. It may still be running — check your follows in a few
          minutes.
        </p>
      )}

      {/* Rendered at the flow level rather than inside step 1, so a refusal survives the user
          carrying on to step 2 — the approval is gone either way and the message is the only
          record they get of why nothing is importing. */}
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
    </div>
  );
}

function StepIndicator({ current }: { current: Step }) {
  return (
    <ol className="mt-6 flex gap-2" aria-label="Setup progress">
      {STEPS.map((label, index) => (
        <li
          key={label}
          aria-current={index === current ? "step" : undefined}
          className={`flex-1 rounded-full px-3 py-1 text-center text-xs font-medium ${
            index === current
              ? "bg-primary text-primary-foreground"
              : index < current
                ? "bg-muted text-foreground"
                : "bg-muted/50 text-muted-foreground"
          }`}
        >
          {index + 1}. {label}
        </li>
      ))}
    </ol>
  );
}

/** Step 3: what the account now has, and the way out of the flow. Not an automatic redirect —
 *  landing on the timeline without being told an import is still filling it in would read as
 *  the import having done nothing. */
function DoneStep() {
  const { data } = useFollows();
  const count = data?.items.length ?? 0;
  useMarkOnboarded();

  return (
    <section aria-labelledby="done-step-heading">
      <h2 id="done-step-heading" className="text-xl font-semibold text-foreground">
        That is everything
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {count > 0
          ? `You follow ${count} ${count === 1 ? "thing" : "things"}. Your timeline covers every film they touch, from the first announcement to the day you can watch it at home.`
          : "You have not followed anything yet, so your timeline is empty for now. Follow buttons live on every film page, and you can import a watchlist from Settings whenever you like."}
      </p>
      <Button asChild className="mt-6">
        <Link to="/">Go to my timeline</Link>
      </Button>
    </section>
  );
}

/**
 * Reaching the last step, by continuing or by skipping, is finishing (IO-6), so arriving here
 * marks the account (IO-12): once, and only while it is not yet marked, since an account that
 * has finished may walk the steps again (IO-11) and a second mark would change nothing. The
 * reply is the account, written into `["me"]` so the change is seen without a refetch.
 *
 * A failure says nothing and is not retried: the steps are done either way, and the account
 * simply stays unmarked, so its next sign-in offers them again. The ref holds the one attempt
 * across StrictMode's replayed effect, which would otherwise post twice.
 */
function useMarkOnboarded() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const attempted = useRef(false);
  const pending = Boolean(user && !user.onboarded);

  useEffect(() => {
    if (!pending || attempted.current) return;
    attempted.current = true;
    completeOnboarding().then(
      (account) => qc.setQueryData(["me"], account),
      () => {},
    );
  }, [pending, qc]);
}

/** D-41: a signed-in account without a grant is told what it is missing rather than walked
 *  into three steps whose first request would 403. The copy is the onboarding route's own —
 *  this user came here to set something up, so saying when the steps will come is the honest
 *  answer, not the follows page's "your follows are not open yet". */
function LockedWelcome({ tmdbError }: { tmdbError: string | null }) {
  const onSale = useBillingEnabled();
  return (
    <LockedPanel
      heading={onSale ? "Your timeline needs a subscription" : "We are not open to everyone yet"}
    >
      {/* An account whose grant lapsed between approving at TMDB and landing back here has just
          had an approval refused, and the panel's own copy does not account for it. Saying so is
          what keeps the locked state honest (D-41): the user did something, and it did not
          work. */}
      {tmdbError && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {tmdbError}
        </p>
      )}
      <p className="mt-2 text-sm text-muted-foreground">
        {onSale
          ? "Following people and importing a watchlist are part of the subscription. Your account is ready: subscribe to start."
          : "Following people and importing a watchlist are part of the subscription, and access is limited while we build that tier. There is nothing to buy yet — your account is ready and waiting for a grant."}
      </p>
      <p className="mt-2 text-sm text-muted-foreground">
        {onSale ? "Once you subscribe" : "When your access arrives"}, your next sign-in starts with
        two quick steps to set your timeline up. Everything you have followed before is kept in the
        meantime.
      </p>
    </LockedPanel>
  );
}

export default Welcome;
