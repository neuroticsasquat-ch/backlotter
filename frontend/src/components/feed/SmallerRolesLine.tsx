import { Link } from "react-router";
import { type FollowAccess, useFollowAccess } from "@/components/follow/access";

/** The linked words of {@link SmallerRolesLine}. */
export const SMALLER_ROLES_LINK = "Follow an actor";

/** The rest of the line, after the link. */
export const SMALLER_ROLES_REST = " to see every role they take, however small.";

/**
 * Where "Follow an actor" leads, by follow access (NEU-3087, UX-22). A visitor signs up first,
 * and so does a `hinted` one until the account resolves: the server render and the first client
 * paint see only those two, so both link the same and nothing mismatches on hydration (UX-5). An
 * account goes to its follows page, whose Follow buttons tell an `unverified` one what they need.
 */
function smallerRolesHref(access: FollowAccess): string {
  return access === "anonymous" || access === "hinted" ? "/signup" : "/me/follows";
}

/**
 * One line on All updates saying that following a person brings their smaller roles (NEU-3087,
 * UX-21). The main feed carries directors, writers and the top five billed cast only
 * (`catalog/seed_grade.py`); every other credit is published only for people somebody follows
 * (NEU-1416), and nothing else on the feed says so.
 *
 * `FeedDayGroups` places it, once, under the Cast and crew changes group of the newest loaded
 * day that has one. My feed never shows it: its reader is already following.
 */
export function SmallerRolesLine() {
  const access = useFollowAccess();
  return (
    <p className="mt-2 px-2 text-sm text-muted-foreground">
      <Link
        to={smallerRolesHref(access)}
        className="font-medium text-foreground underline underline-offset-4"
      >
        {SMALLER_ROLES_LINK}
      </Link>
      {SMALLER_ROLES_REST}
    </p>
  );
}
