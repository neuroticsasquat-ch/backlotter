import { useId } from "react";
import { Link } from "react-router";

import type { AuthedUser } from "@/api/types";
import { linkClass, sectionClass, sectionHeadingClass } from "./styles";

/** The account's address and whether it is verified, with the way to verify it. */
export function AccountSection({ user }: { user: AuthedUser }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Account
      </h3>
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
        <dt className="text-muted-foreground">Email</dt>
        <dd className="text-foreground">{user.email}</dd>
        <dt className="text-muted-foreground">Status</dt>
        <dd className="text-foreground">
          {user.email_verified ? (
            "Verified"
          ) : (
            <>
              Not verified —{" "}
              <Link to="/verify" className={linkClass}>
                confirm it
              </Link>{" "}
              so we can send you mail.
            </>
          )}
        </dd>
      </dl>
    </section>
  );
}
