import { useId, useState } from "react";
import { ChevronDown } from "lucide-react";
import { usePopularPeople } from "@/api/entities";
import { useFollows } from "@/api/me";
import type { Follow } from "@/api/types";
import { PersonTile } from "@/components/onboarding/PersonTile";

/** The people a follows list already holds, as the ids the popular list keys them by. */
const followedPeople = (items: Follow[]): ReadonlySet<string> =>
  new Set(items.filter((f) => f.entity_type === "person").map((f) => f.entity_id));

/**
 * The open section's grid. A component of its own so that mounting it *is* opening the
 * section: `usePopularPeople()` runs on mount, so no request goes out until the reader asks,
 * and closing unmounts it, so the next opening takes a fresh look at what they follow (IO-16).
 */
function SuggestedPeopleGrid() {
  const popular = usePopularPeople();
  const follows = useFollows();

  // Who was followed *when the section opened*, held for as long as it stays open. Taken from
  // the live list instead, a tile would vanish the moment it was tapped, and the follow could
  // not be undone in place. Set during render rather than in an effect so the grid never
  // paints once unfiltered; it is null only until the follows list first arrives.
  const [excluded, setExcluded] = useState<ReadonlySet<string> | null>(null);
  if (excluded === null && follows.data) setExcluded(followedPeople(follows.data.items));

  const people = (popular.data ?? []).filter((p) => !excluded?.has(p.entityId));
  // Waits on the follows list as `PeopleStep` does, so a tile never lights up a moment late
  // and an already-followed face never shows for a frame before it is filtered out.
  const isLoading = popular.isLoading || excluded === null;
  // The follows list's error only while the grid is still waiting on it: once the snapshot is
  // taken, a failed background refetch (after a tile's toggle) is not this grid's to report.
  const error = popular.error ?? (excluded === null ? follows.error : null);

  return (
    <div aria-busy={popular.isFetching} className="mt-3">
      {isLoading && !error && <p className="text-sm text-muted-foreground">Loading people…</p>}

      {error && (
        <p className="text-sm text-red-600">
          We could not load these{error instanceof Error ? `: ${error.message}` : ""}.
        </p>
      )}

      {!isLoading && !error && people.length === 0 && (
        <p className="text-sm text-muted-foreground">
          {popular.data?.length
            ? "You already follow everyone we would suggest."
            : "No people to show yet."}
        </p>
      )}

      {!isLoading && people.length > 0 && (
        <ul
          aria-label="Suggested people"
          className="grid grid-cols-3 gap-3 sm:grid-cols-4 md:grid-cols-6"
        >
          {people.map((person) => (
            <li key={person.entityId}>
              <PersonTile person={person} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * "Suggested people" on `/me/follows` (IO-16): the onboarding grid's popular faces, for a
 * subscriber who wants ideas rather than a box to type a name they already know into.
 *
 * Collapsed by default and there on every visit, whatever the account follows: open above the
 * list it would push the list down every time, and shown only to an account that follows
 * nothing it would be gone exactly when more suggestions would help. No search of its own —
 * the page's add box sits above it.
 *
 * A disclosure button inside the heading, so the section is reachable by heading navigation
 * and the button says whether it is open through `aria-expanded`.
 */
export function SuggestedPeople() {
  const [open, setOpen] = useState(false);
  const panelId = useId();

  return (
    <section className="mt-10">
      <h2 className="text-lg font-semibold">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((current) => !current)}
          className="flex items-center gap-2 rounded hover:text-foreground/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
        >
          <ChevronDown
            aria-hidden="true"
            className={`size-4 transition-transform ${open ? "" : "-rotate-90"}`}
          />
          Suggested people
        </button>
      </h2>
      <div id={panelId} hidden={!open}>
        {open && <SuggestedPeopleGrid />}
      </div>
    </section>
  );
}
