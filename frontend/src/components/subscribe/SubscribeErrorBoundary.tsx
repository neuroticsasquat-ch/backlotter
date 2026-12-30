import { isRouteErrorResponse, Link } from "react-router";
import { BusyPage } from "@/components/BusyPage";
import { NotFoundPage } from "@/components/NotFoundPage";
import { isBusy } from "@/lib/overload";

/** What `/subscribe` and `/subscribe/done` render when their loader threw: a 404 while the
 *  subscription is not on sale (SB-16), the busy page, or a plain failure. */
export function SubscribeErrorBoundary({ error }: { error: unknown }) {
  if (isBusy(error)) return <BusyPage />;
  if (isRouteErrorResponse(error) && error.status === 404) return <NotFoundPage />;
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">Something went wrong</h1>
      <p className="mt-2 text-sm text-muted-foreground">Please try again in a moment.</p>
      <Link to="/" className="mt-6 inline-block text-sm text-blue-600 underline">
        Back to home
      </Link>
    </div>
  );
}
