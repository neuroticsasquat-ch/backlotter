/* eslint-disable react-refresh/only-export-components -- route files intentionally export meta alongside the component */
import { Link } from "react-router";
import type { Route } from "./+types/support";
import { buildMeta } from "@/lib/seo";
import { PRIVACY_EMAIL, SUPPORT_EMAIL } from "@/lib/support";

export function meta({ location }: Route.MetaArgs): Route.MetaDescriptors {
  return buildMeta({
    title: "Support",
    description: "How to reach a person at Backlotter.",
    pathname: location.pathname,
  });
}

/** `/support` (NEU-3406, SB-19). No loader: it has to render while the API is down. The wording
 *  is approved copy. */
export default function SupportPage() {
  return (
    <article className="prose prose-invert mx-auto max-w-3xl px-4 py-8">
      <h1>Support</h1>
      <p>
        Write to <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a> and a person will answer.
        Please write from the address your account uses, so we can find it.
      </p>
      <p>
        <strong>Cancelling a subscription.</strong> Open <Link to="/me/settings">Settings</Link> and
        choose Manage subscription. If you can&apos;t sign in, write to us and we will cancel it for
        you.
      </p>
      <p>
        <strong>Can&apos;t sign in.</strong> <Link to="/forgot">Ask for a new password link</Link>.
        If the email doesn&apos;t arrive, write to us.
      </p>
      <p>
        <strong>Paid but got no email.</strong> Check your spam folder. If it isn&apos;t there, the
        address typed at checkout may be wrong: write to us with the address you meant to use and
        the date you paid.
      </p>
      <p>
        <strong>Your data.</strong> Requests about your personal data go to{" "}
        <a href={`mailto:${PRIVACY_EMAIL}`}>{PRIVACY_EMAIL}</a>. See the{" "}
        <Link to="/privacy">privacy policy</Link>.
      </p>
    </article>
  );
}
