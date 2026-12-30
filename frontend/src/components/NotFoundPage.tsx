import { Link } from "react-router";

/** The page for an address with nothing at it: the catch-all route, and `/subscribe` while the
 *  subscription is not on sale. A missing film, person, studio or franchise has its own wording. */
export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <p className="mt-2 text-sm text-muted-foreground">There is nothing at this address.</p>
      <Link to="/" className="mt-6 inline-block text-sm text-blue-600 underline">
        Back to home
      </Link>
    </div>
  );
}
