import { Link } from "react-router";
import type { FilmDetail } from "@/api/types";
import { formatRuntime, pickRating } from "@/lib/format";
import {
  collectionTarget,
  companyTarget,
  filmCompanies,
  franchisePath,
  studioPath,
} from "@/lib/film-entities";
import { CollapsibleSection } from "./CollapsibleSection";
import { ExternalLinks } from "./ExternalLinks";

/** The film's record, in one closed section at the foot of the page (NEU-3071 D-4): country,
 *  collection, runtime, rating, genres, companies, and the IMDb and TMDB links. It caps nothing.
 *  The director and writers are not here: they sit beside the poster, so it takes one look, not
 *  two taps, to learn who made the film (D-3).
 *
 *  The collection and each company link to their franchise and studio pages, where they are
 *  followed (EF-16, EF-18). One with no id in the payload renders as plain text rather than a
 *  link to `/franchise/undefined` or `/studio/undefined` (NEU-1429): `collectionTarget` and
 *  `companyTarget` make that call, once. Always shown, since the TMDB link always is (D-9). */
export function FilmDetails({ film }: { film: FilmDetail }) {
  const runtime = film.runtime != null && film.runtime > 0 ? formatRuntime(film.runtime) : null;
  const rating = pickRating(film.release_dates);
  const collection = collectionTarget(film.collection);
  const companies = filmCompanies(film);

  return (
    <CollapsibleSection title="Details">
      <dl className="grid grid-cols-[max-content_1fr] items-center gap-x-4 gap-y-2 text-sm text-foreground">
        {film.production_countries.length > 0 && (
          <>
            <dt className="text-muted-foreground">
              {film.production_countries.length === 1 ? "Country" : "Countries"}
            </dt>
            <dd>
              {film.production_countries.map((country) => (
                <div key={country}>{country}</div>
              ))}
            </dd>
          </>
        )}
        {film.collection && (
          <>
            <dt className="text-muted-foreground">Collection</dt>
            <dd>
              {collection ? (
                <Link
                  to={franchisePath(collection.entityId, collection.label)}
                  className="inline-block py-0.5 hover:underline"
                >
                  {film.collection.name}
                </Link>
              ) : (
                <span>{film.collection.name}</span>
              )}
            </dd>
          </>
        )}
        {runtime && (
          <>
            <dt className="text-muted-foreground">Runtime</dt>
            <dd>{runtime}</dd>
          </>
        )}
        {rating && (
          <>
            <dt className="text-muted-foreground">Rating</dt>
            <dd className="flex items-center gap-1.5">
              <span className="inline-flex items-center rounded border border-border px-1.5 py-0.5 text-xs font-semibold">
                {rating.certification}
              </span>
              {rating.country !== "US" && (
                <span className="text-xs text-muted-foreground">{rating.country}</span>
              )}
            </dd>
          </>
        )}
        {film.genres.length > 0 && (
          <>
            <dt className="text-muted-foreground">Genres</dt>
            <dd>
              <ul className="flex flex-wrap gap-1.5">
                {film.genres.map((genre) => (
                  <li
                    key={genre}
                    className="rounded-full border border-blue-500/20 bg-blue-500/10 px-2.5 py-0.5 text-xs font-medium text-blue-300"
                  >
                    {genre}
                  </li>
                ))}
              </ul>
            </dd>
          </>
        )}
        {companies.length > 0 && (
          <>
            <dt className="self-start text-muted-foreground">
              {companies.length === 1 ? "Company" : "Companies"}
            </dt>
            <dd>
              {companies.map((company, i) => {
                const target = companyTarget(company);
                return (
                  <div key={`${company.name}-${i}`}>
                    {target ? (
                      <Link
                        to={studioPath(target.entityId, target.label)}
                        className="inline-block py-0.5 hover:underline"
                      >
                        {company.name}
                      </Link>
                    ) : (
                      company.name
                    )}
                  </div>
                );
              })}
            </dd>
          </>
        )}
        <dt className="text-muted-foreground">Links</dt>
        <dd>
          <ExternalLinks tmdbId={film.tmdb_id} imdbId={film.imdb_id} />
        </dd>
      </dl>
    </CollapsibleSection>
  );
}
