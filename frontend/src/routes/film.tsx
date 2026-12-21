/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { isRouteErrorResponse, Link, redirect } from "react-router";
import type { Route } from "./+types/film";
import { getFilm } from "@/api/public";
import { cloudflareContext } from "@/lib/load-context";
import { busyHeaders, busyOnOverload, isBusy } from "@/lib/overload";
import { BusyPage } from "@/components/BusyPage";
import { ssrOriginHeaders } from "@/lib/ssr-origin";
import { buildMeta } from "@/lib/seo";
import { posterUrl } from "@/lib/poster";
import { truncate } from "@/lib/format";
import { isWatchable, todayUtc } from "@/lib/film-release";
import { FilmHeader } from "@/components/film/FilmHeader";
import { FilmCredits } from "@/components/film/FilmCredits";
import { FilmCrew } from "@/components/film/FilmCrew";
import { FilmPlot } from "@/components/film/FilmPlot";
import { FilmDetails } from "@/components/film/FilmDetails";
import { ReleaseDates } from "@/components/film/ReleaseDates";
import { EventTimeline } from "@/components/film/EventTimeline";
import type { FilmEvent } from "@/api/types";

export async function loader({ params, request, context }: Route.LoaderArgs) {
  return busyOnOverload(async () => {
    const { env } = context.get(cloudflareContext);
    const film = await getFilm(env.API_BASE_URL, params.ref, {
      headers: ssrOriginHeaders(env, request),
    });
    if (!film) {
      throw new Response(null, { status: 404, statusText: "Film not found" });
    }
    // A ref resolves on its leading id, so several URLs reach the same film: one minted before
    // NEU-1143 (a bare legacy slug), a bare id, or a ref whose decorative half was built from a
    // title the film has since outgrown. Send all of them to the canonical form.
    //
    // 301, not 302: the old URLs are in the sitemap and indexed, and a permanent redirect is what
    // moves the ranking signal onto the URL we now emit. A temporary one strands it on a URL that
    // no longer appears anywhere.
    if (params.ref !== film.ref) {
      const url = new URL(request.url);
      url.pathname = `/film/${film.ref}`;
      throw redirect(url.toString(), 301);
    }
    // Decided here rather than in render so the server and the hydrating client agree: "today"
    // is read once, on the side that rendered the document (D-1542.8).
    const watchable = isWatchable(film.release_dates, todayUtc());
    return { film, watchable };
  });
}

export function headers(args: Route.HeadersArgs) {
  return busyHeaders(args);
}

export function meta({ loaderData, location }: Route.MetaArgs): Route.MetaDescriptors {
  if (!loaderData?.film) {
    return [
      ...buildMeta({ title: "Film not found", pathname: location.pathname }),
      { name: "robots", content: "noindex" },
    ];
  }
  const { film } = loaderData;
  const title = film.release_year ? `${film.title} (${film.release_year})` : film.title;
  // Flatten day_groups to find the newest event by created_at for SEO description.
  const allEvents: FilmEvent[] = film.day_groups.flatMap((g) => [
    ...g.news_events,
    ...g.tmdb_events,
  ]);
  const latest = allEvents.sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0]?.summary;
  const description = latest
    ? truncate(latest)
    : `Release dates, casting, trailers, and the full update timeline for ${title}.`;
  return buildMeta({
    title,
    description,
    pathname: location.pathname,
    image: posterUrl(film.poster_path, "w780") ?? undefined,
    type: "article",
  });
}

export default function FilmPage({ loaderData }: Route.ComponentProps) {
  const { film, watchable } = loaderData;
  return (
    <main className="mx-auto max-w-3xl px-4 py-8">
      <FilmHeader film={film} watchable={watchable} />
      {/* The order is the page's answer to a visitor's questions, most asked first: what the
          film is, what changed, when it opens, who is in it, then the record (NEU-3071).
          Keyed on the film, so a client-side move to another film starts the plot cut and the
          lists folded rather than keeping the last film's state. */}
      <div className="mt-6">
        <FilmPlot key={`plot-${film.ref}`} overview={film.overview} />
        <EventTimeline key={`updates-${film.ref}`} dayGroups={film.day_groups} />
        <ReleaseDates dates={film.release_dates} />
        <FilmCredits key={`cast-${film.ref}`} cast={film.cast} />
        <FilmCrew crew={film.crew} />
        <FilmDetails film={film} />
      </div>
    </main>
  );
}

export function ErrorBoundary({ error }: { error: unknown }) {
  if (isBusy(error)) return <BusyPage />;
  const isNotFound = isRouteErrorResponse(error) && error.status === 404;
  return (
    <main className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">
        {isNotFound ? "Film not found" : "Something went wrong"}
      </h1>
      <p className="mt-2 text-sm text-muted-foreground">
        {isNotFound
          ? "We couldn't find that film. It may have moved or never existed."
          : "Please try again in a moment."}
      </p>
      <Link to="/" className="mt-6 inline-block text-sm text-blue-600 underline">
        Back to home
      </Link>
    </main>
  );
}
