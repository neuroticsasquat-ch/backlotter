import { Link, useSearchParams } from "react-router";

import { useSignupPolicy } from "@/api/signup-policy";
import { WaitlistForm } from "@/components/waitlist/WaitlistForm";

/**
 * `/waitlist` (WL-19): the visitor form on a page of its own, and where the remove link lands
 * (`?removed=1`, WL-13). The form below the removal line is how someone taken off by a link
 * scanner gets back on.
 *
 * Only a policy that says the waitlist is closed hides the form. While the read is pending
 * the page waits; if it failed, the form shows and the API's `403 waitlist_closed` is the
 * backstop, because a failed policy read never hides the way in (WL-17).
 *
 * Not in `robots.txt`'s disallow list and not in the sitemap (WL-19).
 */
export function Waitlist() {
  const [params] = useSearchParams();
  const policy = useSignupPolicy();
  const removed = params.get("removed") === "1";

  let body: React.ReactNode;
  if (policy.isPending) {
    body = (
      <p role="status" className="text-muted-foreground">
        Loading…
      </p>
    );
  } else if (policy.data?.waitlist_open === false) {
    body = (
      <>
        <p className="text-sm">The waitlist is closed.</p>
        <p className="mt-4 text-sm">
          <Link to="/login" className="underline">
            Log in
          </Link>
        </p>
      </>
    );
  } else {
    // M3 (WL-19): a signed-in account gets the account control here instead of the form.
    // Until then it gets the form, and `POST /waitlist` adopts its own entry (WL-8).
    body = <WaitlistForm />;
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      {removed && (
        <p role="status" className="mb-6 text-sm">
          You're off the waitlist. You won't get the email.
        </p>
      )}
      <h1 className="text-2xl font-semibold mb-6">Get told when subscriptions open</h1>
      {body}
    </div>
  );
}

export default Waitlist;
