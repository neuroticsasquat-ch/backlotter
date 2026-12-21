import { useId } from "react";
import type { FilmDayGroup } from "@/api/types";
import { LINKED_OUTLET_LABEL, UpdateSourcesInfo } from "@/components/feed/UpdateSourcesInfo";
import { filmUpdatesInOrder } from "@/lib/update-order";
import { UpdateList } from "./UpdateList";

/** The film page's Latest updates: an open section with its count in the heading (NEU-3071
 *  D-7), then the film's updates as one flat list, newest first by the day each happened
 *  (NEU-3085 D-1, D-2). The rows carry no film title: the page is the film's.
 *
 *  The list folds to the five newest updates, and a link to one update opens it
 *  ({@link UpdateList}). A film with no updates gets no section at all (NEU-3071 D-9). The page
 *  keys this on the film, so a move to another film starts folded. */
export function EventTimeline({ dayGroups }: { dayGroups: FilmDayGroup[] }) {
  const headingId = useId();
  const rows = filmUpdatesInOrder(dayGroups);

  if (rows.length === 0) return null;

  return (
    <section aria-labelledby={headingId} className="border-t border-border pb-4">
      <div className="flex items-baseline gap-2 py-3">
        <h2 id={headingId} className="text-lg font-semibold text-foreground">
          Latest updates
        </h2>
        <span className="text-sm font-normal text-muted-foreground">({rows.length})</span>
        {/* After the count, outside the heading so its name stays "Latest updates" (NEU-3086). */}
        <UpdateSourcesInfo newsLabel={LINKED_OUTLET_LABEL} />
      </div>
      <UpdateList rows={rows} total={rows.length} />
    </section>
  );
}
