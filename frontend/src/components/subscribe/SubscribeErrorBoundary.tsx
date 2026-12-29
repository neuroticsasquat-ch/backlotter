import { isRouteErrorResponse, Link } from "react-router";
import { BusyPage } from "@/components/BusyPage";
import { isBusy } from "@/lib/overload";

/** What `/subscribe` and `/subscribe/done` render when their loader threw: a 404 while the
 *  subscription is not on sale (SB-16), the busy page, or a plain failure. */
export function SubscribeErrorBoundary({ error }: { error: unknown }) {
  if (isBusy(error)) return <BusyPage />;
  const notFound = isRouteErrorResponse(error) && error.status === 404;
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">
        {notFound ? "Page not found" : "Something went wrong"}
      </h1>
      <p className="mt-2 text-sm text-muted-foreground">
        {notFound ? "There is nothing at this address." : "Please try again in a moment."}
      </p>
      <Link to="/" className="mt-6 inline-block text-sm text-blue-600 underline">
        Back to home
      </Link>
    </div>
  );
}
