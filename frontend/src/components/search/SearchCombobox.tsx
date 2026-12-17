import type { Ref } from "react";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { SearchResultItem } from "./SearchResultItem";
import type { SearchCombobox } from "./useSearchCombobox";

/** The search field: its label, the input wired as a combobox once mounted, the spinner and
 *  the live region. Shared by the wide box and the phone's full-screen search (NEU-3079). */
export function SearchField({
  combobox: c,
  inputRef,
  className,
}: {
  combobox: SearchCombobox;
  inputRef?: Ref<HTMLInputElement>;
  className?: string;
}) {
  return (
    <div className={`relative ${className ?? ""}`}>
      <label htmlFor={c.inputId} className="sr-only">
        Search films, people, studios and franchises
      </label>
      <Input
        ref={inputRef}
        id={c.inputId}
        type="search"
        name="q"
        placeholder="Search films, people, studios…"
        value={c.query}
        onChange={c.onChange}
        className="w-full pr-9"
        role={c.mounted ? "combobox" : undefined}
        aria-expanded={c.mounted ? c.showResults : undefined}
        aria-controls={c.mounted ? c.listboxId : undefined}
        aria-activedescendant={
          c.mounted && c.activeIndex >= 0 ? c.optionId(c.activeIndex) : undefined
        }
        onKeyDown={c.mounted ? c.onKeyDown : undefined}
      />
      {c.status === "loading" && (
        // Beside the input rather than in the results, so it shows whether they are closed (a
        // first query) or holding the previous query's hits (a re-query).
        <Spinner className="absolute right-3 top-1/2 -translate-y-1/2" />
      )}
      {/* Persistent (post-hydration) live region so result-count / no-results
          announcements fire when its text changes, not when it first mounts. */}
      {c.mounted && (
        <div role="status" aria-live="polite" className="sr-only">
          {c.announcement}
        </div>
      )}
    </div>
  );
}

/** The results: one listbox, one `group` per type. Renders nothing while they are closed. */
export function SearchResults({
  combobox: c,
  className,
}: {
  combobox: SearchCombobox;
  className: string;
}) {
  if (!c.showResults) return null;
  return (
    <ul id={c.listboxId} role="listbox" aria-label="Search results" className={className}>
      {/* One `group` per type rather than four listboxes: a screen reader reads the heading
          as the group's name on entering it, and arrow keys still traverse the whole set.
          A group that was asked and found nothing is absent from `groups` entirely — an
          empty type is silent rather than a row saying so four times over. A group whose
          request failed is kept, and says so below. */}
      {c.groups?.map((group, g) => (
        <li key={group.key} role="group" aria-labelledby={`${c.headingId}-${group.key}`}>
          <div
            id={`${c.headingId}-${group.key}`}
            className="px-3 pb-1 pt-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground"
          >
            {group.label}
          </div>
          <ul role="presentation">
            {group.items.map((item, i) => (
              <SearchResultItem
                key={item.key}
                item={item}
                id={c.optionId(c.groupOffsets[g] + i)}
                isActive={c.activeIndex === c.groupOffsets[g] + i}
              />
            ))}
            {group.failed && (
              // A group we could not ask says so. Silence here would read as "no film
              // matches your query", which is a different and false claim.
              <li role="presentation" className="px-3 py-2 text-sm text-muted-foreground">
                Couldn&apos;t search {group.label.toLowerCase()} just now
              </li>
            )}
          </ul>
        </li>
      ))}
      {c.groups?.length === 0 && (
        // Not a selectable option — a visible status message for sighted users;
        // screen readers are served by the aria-live region above.
        <li role="presentation" className="px-3 py-2 text-sm text-muted-foreground">
          Nothing matches &quot;{c.query}&quot;
        </li>
      )}
    </ul>
  );
}
