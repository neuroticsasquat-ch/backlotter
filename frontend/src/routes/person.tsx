/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { isRouteErrorResponse, Link, redirect } from "react-router";
import type { Route } from "./+types/person";
import { EMPTY_ACTIVITY, getEntityEvents, getPerson } from "@/api/public";
import { cloudflareContext } from "@/lib/load-context";
import { busyHeaders, busyOnOverload, isBusy } from "@/lib/overload";
import { BusyPage } from "@/components/BusyPage";
import { ssrOriginHeaders } from "@/lib/ssr-origin";
import { buildMeta } from "@/lib/seo";
import { profileUrl } from "@/lib/poster";
import { formatEventDate } from "@/lib/format";
import type { FollowTarget } from "@/lib/film-entities";
import { PersonFollowControl } from "@/components/follow/PersonFollowControl";
import { EntityPageBody } from "@/components/entity/EntityPageBody";
import { PersonFilmRow } from "@/components/person/PersonFilmRow";
import { filmCounts, undatedDescription } from "@/lib/entity-page";

export async function loader({ params, request, context }: Route.LoaderArgs) {
  return busyOnOverload(async () => {
    const { env } = context.get(cloudflareContext);
    const headers = ssrOriginHeaders(env, request);
    // In parallel, not in sequence: the two routes 404 on identical terms, so the detail fetch
    // still owns that decision and the activity fetch costs nothing but a wasted request on the
    // rare ref that redirects. `?? EMPTY_ACTIVITY` covers only the skew where one resolved and
    // the other did not — a page with no cards is a normal page, not an error.
    const [person, activity] = await Promise.all([
      getPerson(env.API_BASE_URL, params.ref, { headers }),
      getEntityEvents(env.API_BASE_URL, "person", params.ref, { headers }),
    ]);
    if (!person) {
      throw new Response(null, { status: 404, statusText: "Person not found" });
    }
    // The same canonical-ref rule the film page runs, for the same reason: a ref resolves on its
    // leading id, so a bare id and a ref built from a name TMDB has since corrected both reach
    // this person. 301 rather than 302 — these URLs are linked from every film page's credits,
    // and a permanent redirect is what moves the ranking signal onto the one we now emit.
    if (params.ref !== person.ref) {
      const url = new URL(request.url);
      url.pathname = `/person/${person.ref}`;
      throw redirect(url.toString(), 301);
    }
    return { person, activity: activity ?? EMPTY_ACTIVITY };
  });
}

export function headers(args: Route.HeadersArgs) {
  return busyHeaders(args);
}

export function meta({ loaderData, location }: Route.MetaArgs): Route.MetaDescriptors {
  if (!loaderData?.person) {
    return [
      ...buildMeta({ title: "Person not found", pathname: location.pathname }),
      { name: "robots", content: "noindex" },
    ];
  }
  const { person } = loaderData;
  // Counts only the films with a date, as it says "with release dates" (NEU-3070 D-11).
  const counts = filmCounts(person.upcoming, person.recent, (row) => row.film);
  const description = counts.dated
    ? `${counts.dated} upcoming ${counts.dated === 1 ? "film" : "films"} for ${person.name}, with release dates and every credit we track.`
    : (undatedDescription(counts, "for", person.name) ??
      `Release dates and recent credits for ${person.name}.`);
  return buildMeta({
    title: person.name,
    description,
    pathname: location.pathname,
    image: profileUrl(person.profile_path, "w185") ?? undefined,
    type: "article",
  });
}

/** Born/died, as the header's second line. TMDB carries either, both or neither, and a person
 *  with no dates at all gets no line rather than an empty one. */
function lifespan(birthday: string | null, deathday: string | null): string | null {
  const parts: string[] = [];
  if (birthday) parts.push(`Born ${formatEventDate(birthday)}`);
  if (deathday) parts.push(`Died ${formatEventDate(deathday)}`);
  return parts.length > 0 ? parts.join(" · ") : null;
}

export default function PersonPage({ loaderData }: Route.ComponentProps) {
  const { person, activity } = loaderData;
  const photo = profileUrl(person.profile_path, "w185");
  const dates = lifespan(person.birthday, person.deathday);

  const target: FollowTarget = {
    entityType: "person",
    entityId: String(person.id),
    label: person.name,
    imagePath: person.profile_path,
  };

  return (
    <main className="mx-auto max-w-3xl px-4 py-8">
      <header className="flex gap-4">
        {photo ? (
          <img
            src={photo}
            alt=""
            className="h-28 w-20 flex-none rounded object-cover sm:h-36 sm:w-24"
          />
        ) : (
          <div
            aria-hidden="true"
            className="h-28 w-20 flex-none rounded bg-muted sm:h-36 sm:w-24"
          />
        )}
        <div className="min-w-0 flex-1">
          <h1 className="name-heading text-2xl font-semibold text-foreground">{person.name}</h1>
          {person.known_for_department && (
            <p className="mt-0.5 text-sm text-muted-foreground">{person.known_for_department}</p>
          )}
          {dates && <p className="mt-0.5 text-xs text-muted-foreground">{dates}</p>}
          <div className="mt-3">
            <PersonFollowControl target={target} />
          </div>
        </div>
      </header>

      <EntityPageBody
        key={person.ref}
        kind="person"
        entityRef={person.ref}
        activity={activity}
        upcoming={person.upcoming}
        recent={person.recent}
        filmOf={(row) => row.film}
        renderRow={(row, hidden) => <PersonFilmRow key={row.film.id} row={row} hidden={hidden} />}
      />
    </main>
  );
}

export function ErrorBoundary({ error }: { error: unknown }) {
  if (isBusy(error)) return <BusyPage />;
  const isNotFound = isRouteErrorResponse(error) && error.status === 404;
  return (
    <main className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">
        {isNotFound ? "Person not found" : "Something went wrong"}
      </h1>
      <p className="mt-2 text-sm text-muted-foreground">
        {isNotFound
          ? "We couldn't find that person. They may have moved or never existed."
          : "Please try again in a moment."}
      </p>
      <Link to="/" className="mt-6 inline-block text-sm text-blue-600 underline">
        Back to home
      </Link>
    </main>
  );
}
