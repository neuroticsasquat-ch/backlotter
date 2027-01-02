import { Outlet } from "react-router";
import { useFollowAccess } from "./access";
import { ImportsUnavailable } from "./ImportsUnavailable";

/**
 * The entitlement gate for the import page, as a layout route beside `RequireAuth` and
 * `RequireAdmin` (the repo's guards are routes, not JSX wrappers). Imports are the one page that
 * is wholly a subscription feature (FT-2), so what it renders speaks of imports.
 *
 * It renders rather than redirects: a free account is told what the feature is and how to get
 * it, not bounced to a page that does not explain itself.
 *
 * Nests under `RequireAuth`, so there is always an account here.
 */
export function RequireEntitled() {
  const access = useFollowAccess();
  if (access === "ready") return <Outlet />;
  return (
    <div className="mx-auto max-w-3xl p-8">
      <ImportsUnavailable headingLevel="h1" />
    </div>
  );
}

export default RequireEntitled;
