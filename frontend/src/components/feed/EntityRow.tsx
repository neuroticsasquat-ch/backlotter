import { Link } from "react-router";
import type { FeedVia } from "@/api/types";
import type { EntityRow as EntityRowGroup } from "@/lib/feed-groups";
import { FEED_ROW, FeedEvent } from "@/components/feed/FeedDayCard";
import { ENTITY_FALLBACK_NAMES, ENTITY_ROUTE_SEGMENTS } from "@/components/film/labels";
import { filmParenthetical } from "@/lib/format";

/**
 * One followed entity's row under a People, Studios or Franchises block (FB-3): the entity's
 * name as the headline, then a line per card it delivered, each opening with the film it is
 * about. The feed row's shape turned inside out — the subject the reader follows leads, and the
 * film (which they may never have heard of) is named on the line.
 *
 * No image and no parenthetical on the headline. The pills follow the caller's update group
 * (D-6): `showBeat` off under a heading that names the kind, `showConfidence` off outside In the
 * news. No JustWatch credit, ever (D-8): `now_available` cannot reach an entity follow (EF-3).
 * Zebra-striped on its parent, as `FeedDayCard` is.
 */
export function EntityRow({
  row,
  showBeat,
  showConfidence,
}: {
  row: EntityRowGroup;
  showBeat: boolean;
  showConfidence: boolean;
}) {
  return (
    <div className={FEED_ROW}>
      <EntityHeadline via={row.via} />
      <div className="mt-1 space-y-1.5 pl-3">
        {row.lines.map(({ item, event }) => (
          <FeedEvent
            key={event.event_id}
            event={event}
            filmRef={item.film_ref}
            showBeat={showBeat}
            showConfidence={showConfidence}
            lead={
              <>
                {/* Title and parenthetical as one link, in the row-title weight: on this row
                    the film is the line's subject, as the entity is the row's. */}
                <Link
                  to={`/film/${item.film_ref}`}
                  className="font-medium text-foreground hover:underline"
                >
                  {item.film_title}
                  <span className="font-normal text-muted-foreground">
                    {" "}
                    ({filmParenthetical(item)})
                  </span>
                </Link>
                {" — "}
              </>
            }
          />
        ))}
      </div>
    </div>
  );
}

/** The entity's name in `FeedRowTitle`'s size and weight, linked to its page; or, for an entity
 *  the catalog can no longer name, its type fallback unlinked — there is no `ref` to link (FB-10).
 *  The row names several films, so the name does not stretch over it as a film row's title does
 *  (NEU-3088 D-4): it is a link of its own, 24 pixels tall, and each film a link in its line. */
function EntityHeadline({ via }: { via: FeedVia }) {
  const className = "block text-update leading-6 font-medium text-foreground";
  if (via.name === null || via.ref === null) {
    return <span className={className}>{via.name ?? ENTITY_FALLBACK_NAMES[via.entity_type]}</span>;
  }
  return (
    <Link
      to={`${ENTITY_ROUTE_SEGMENTS[via.entity_type]}/${via.ref}`}
      className={`${className} hover:text-foreground`}
    >
      {via.name}
    </Link>
  );
}
