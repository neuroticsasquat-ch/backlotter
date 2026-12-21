import { Fragment } from "react";
import type { FilmSource } from "@/api/types";

/** The outlets an update's story was reported by, as plain links on the row's date line
 *  (NEU-3085 D-5), separated by " · ". Each opens the story in a new tab, with its title as the
 *  tooltip.
 *
 *  When `admin` and `onDelink` are both provided, each link gets a × button beside it that calls
 *  `onDelink(source.url)`. An update with no outlets renders nothing, and the row's date line is
 *  then the date alone. `EventCard` is the only user: the feed draws its own.
 *
 *  Each link is 24 pixels tall, and each × 24 by 24 (NEU-3088 D-6). */
export function SourceLinks({
  sources,
  admin = false,
  busy = false,
  onDelink,
}: {
  sources: FilmSource[];
  admin?: boolean;
  busy?: boolean;
  onDelink?: (url: string) => void;
}) {
  if (sources.length === 0) {
    return null;
  }
  return (
    <>
      {sources.map((source, i) => (
        <Fragment key={`${source.url}-${i}`}>
          {i > 0 && " · "}
          <a
            href={source.url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            title={source.title}
            className="inline-flex h-6 items-center gap-0.5 text-foreground underline-offset-2 hover:text-blue-500 hover:underline"
          >
            {source.source}
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              className="h-3 w-3"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M7 17 17 7" />
              <path d="M9 7h8v8" />
            </svg>
          </a>
          {admin && onDelink ? (
            <button
              type="button"
              disabled={busy}
              aria-label={`delink ${source.source}`}
              onClick={() => onDelink(source.url)}
              className="ml-0.5 inline-flex h-6 min-w-6 items-center justify-center rounded px-1 text-muted-foreground hover:text-red-500 disabled:opacity-50"
            >
              ×
            </button>
          ) : null}
        </Fragment>
      ))}
    </>
  );
}
