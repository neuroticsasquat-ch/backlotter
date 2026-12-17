/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { isRouteErrorResponse, redirect } from "react-router";
import type { Route } from "./+types/franchise";
import { EMPTY_ACTIVITY, getCollection, getEntityEvents } from "@/api/public";
import { cloudflareContext } from "@/lib/load-context";
import { busyHeaders, busyOnOverload, isBusy } from "@/lib/overload";
import { BusyPage } from "@/components/BusyPage";
import { ssrOriginHeaders } from "@/lib/ssr-origin";
import { buildMeta } from "@/lib/seo";
import { posterUrl } from "@/lib/poster";
import { entityPageDescription, filmCounts } from "@/lib/entity-page";
import { EntityNotFound, EntityPage } from "@/components/entity/EntityPage";

export async function loader({ params, request, context }: Route.LoaderArgs) {
  return busyOnOverload(async () => {
    const { env } = context.get(cloudflareContext);
    const headers = ssrOriginHeaders(env, request);
    // `/collections/{ref}` upstream, `/franchise/:ref` here: the backend keeps TMDB's word for
    // the thing and the reader never sees it (EF-19).
    //
    // Parallel, for the person page's reason: the two routes 404 on identical terms, so the
    // detail fetch still owns that decision and the activity fetch costs only a wasted request
    // on the rare ref that redirects.
    const [collection, activity] = await Promise.all([
      getCollection(env.API_BASE_URL, params.ref, { headers }),
      getEntityEvents(env.API_BASE_URL, "franchise", params.ref, { headers }),
    ]);
    if (!collection) {
      throw new Response(null, { status: 404, statusText: "Franchise not found" });
    }
    // The studio page's canonical-ref rule, for the same reason — see `routes/studio.tsx`.
    if (params.ref !== collection.ref) {
      const url = new URL(request.url);
      url.pathname = `/franchise/${collection.ref}`;
      throw redirect(url.toString(), 301);
    }
    return { collection, activity: activity ?? EMPTY_ACTIVITY };
  });
}

export function headers(args: Route.HeadersArgs) {
  return busyHeaders(args);
}

export function meta({ loaderData, location }: Route.MetaArgs): Route.MetaDescriptors {
  if (!loaderData?.collection) {
    return [
      ...buildMeta({ title: "Franchise not found", pathname: location.pathname }),
      { name: "robots", content: "noindex" },
    ];
  }
  const { collection } = loaderData;
  return buildMeta({
    title: collection.name,
    description: entityPageDescription(
      "franchise",
      collection.name,
      filmCounts(collection.upcoming, collection.recent, (film) => film),
    ),
    pathname: location.pathname,
    image: posterUrl(collection.poster_path, "w185") ?? undefined,
    type: "article",
  });
}

export default function FranchisePage({ loaderData }: Route.ComponentProps) {
  const { collection, activity } = loaderData;
  return (
    <EntityPage
      kind="franchise"
      activity={activity}
      subject={{
        id: collection.id,
        ref: collection.ref,
        name: collection.name,
        imagePath: collection.poster_path,
        upcoming: collection.upcoming,
        recent: collection.recent,
      }}
    />
  );
}

export function ErrorBoundary({ error }: { error: unknown }) {
  if (isBusy(error)) return <BusyPage />;
  return (
    <EntityNotFound
      kind="franchise"
      isNotFound={isRouteErrorResponse(error) && error.status === 404}
    />
  );
}
