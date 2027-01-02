import { useId } from "react";
import { Link } from "react-router";

import { linkClass, sectionClass, sectionHeadingClass } from "./styles";

/** The two pages this one is the way back to, for every account: the follows list, and the page
 *  that imports a watchlist into it (IO-13), which tells a free account that imports are locked.
 *  Imports start from here rather than from the account
 *  menu. The TMDB connect control lives on `/me/import` alone, the one page that finishes its
 *  return and reports the import's progress. */
export function FollowsSection() {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Your follows
      </h3>
      <ul className="mt-3 space-y-2 text-sm">
        <li>
          <Link to="/me/follows" className={linkClass}>
            Follows
          </Link>
          <span className="text-muted-foreground">
            {" "}
            — the films, people, studios and franchises you track.
          </span>
        </li>
        <li>
          <Link to="/me/import" className={linkClass}>
            Import a watchlist
          </Link>
          <span className="text-muted-foreground"> — from Letterboxd or TMDB.</span>
        </li>
      </ul>
    </section>
  );
}
