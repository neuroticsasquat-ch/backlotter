import { useId } from "react";
import { Link } from "react-router";

import { TmdbConnect } from "@/components/onboarding/TmdbConnect";
import { linkClass, sectionClass, sectionHeadingClass } from "./styles";

/** The subscriber surfaces this page is the way back to, plus the TMDB connect control
 *  NEU-1359 asked to be mounted here as well as in onboarding. This page cannot finish an
 *  approval, so the control sends it to `/me/import`, which can and reports the import's
 *  progress (IO-4). */
export function LibrarySection() {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Your library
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
          <Link to="/welcome" className={linkClass}>
            Redo onboarding
          </Link>
          <span className="text-muted-foreground">
            {" "}
            — import a library and pick people to follow again.
          </span>
        </li>
      </ul>
      <TmdbConnect job={null} from="import" heading="Import from TMDB instead" />
    </section>
  );
}
