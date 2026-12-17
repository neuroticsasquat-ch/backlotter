import { useEffect, useId, useState, useSyncExternalStore } from "react";
import { useLocation, useNavigate } from "react-router";
import { env } from "@/env";
import { useDebouncedSearch, type SearchGroup, type SearchHit } from "./useDebouncedSearch";

// SSR-safe hydration flag: returns false during server render, true on the client,
// without triggering the react-hooks/set-state-in-effect lint rule.
const emptySubscribe = () => () => {};
function useMounted() {
  return useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );
}

export interface SearchCombobox {
  /** False in the server render and the first client paint; the combobox wiring waits for it. */
  mounted: boolean;
  inputId: string;
  listboxId: string;
  optionId: (index: number) => string;
  /** A prefix for the group headings' ids. */
  headingId: string;
  query: string;
  groups: SearchGroup[] | null;
  status: ReturnType<typeof useDebouncedSearch>["status"];
  /** Every hit in every group, in the order they render. */
  options: SearchHit[];
  /** The index each group's first hit occupies in `options`. */
  groupOffsets: number[];
  activeIndex: number;
  showResults: boolean;
  announcement: string;
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  /** Clears the query and closes the results. */
  reset: () => void;
}

/**
 * What search does, apart from how it is laid out (NEU-3079): the query, the four groups, the
 * highlighted option, the keyboard and the announcement. The wide box under the header and the
 * phone's full-screen search share it; each owns its own layout, and its own answer to Escape
 * and to blur.
 *
 * Both are in the document at once, so every id comes from `useId`, never a fixed string.
 */
export function useSearchCombobox({
  onEscape,
  onChoose,
}: {
  /** Escape in the field. The box clears and blurs; the full-screen search closes. */
  onEscape: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  /** Called after Enter navigates to a result. */
  onChoose?: () => void;
}): SearchCombobox {
  const mounted = useMounted();
  const baseId = useId();
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);
  const [dismissed, setDismissed] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();

  const { groups, status } = useDebouncedSearch(query, env.apiBaseUrl);

  // Close the results on any navigation (picking a result, Enter). The search persists across
  // route changes, so without this an open listbox would linger over the destination page.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing dropdown state to router navigation
    setDismissed(true);
    setActiveIndex(-1);
  }, [location.key]);

  // Keyboard navigation runs over every hit in every group, in the order they render, so
  // ArrowDown walks from the last film into the first person without a second key.
  const options: SearchHit[] = groups?.flatMap((group) => group.items) ?? [];

  // Summed per group rather than accumulated in a `let`: there are only a handful of groups,
  // and a reassigned local trips oxlint's react/immutability.
  const groupOffsets = (groups ?? []).map((_, g, all) =>
    all.slice(0, g).reduce((sum, group) => sum + group.items.length, 0),
  );

  // Opens on an answer, never on `loading` alone: before the first answer there is nothing to
  // show, and an open empty box reads as a broken one. A re-query keeps the held groups open
  // under the input's spinner until the new answer replaces them (NEU-1469 D-1469.6).
  const showResults = mounted && groups !== null && !dismissed && status !== "error";

  // Screen-reader announcement for the searching / result count / no-results state. Driven
  // off the live results so the persistent status region mutates in place — a region that only
  // mounts together with its text doesn't reliably announce. A re-query over held groups keeps
  // the count it already announced: "Searching…" on every debounce over a list that is still on
  // screen would be noise.
  const announcement =
    status === "loading" && groups === null
      ? "Searching…"
      : showResults && groups !== null
        ? options.length === 0
          ? "No results found."
          : `${options.length} result${options.length === 1 ? "" : "s"} found.`
        : "";

  function onChange(e: React.ChangeEvent<HTMLInputElement>) {
    setQuery(e.target.value);
    // Reset dropdown state whenever the user changes the query
    setDismissed(false);
    setActiveIndex(-1);
  }

  function reset() {
    setQuery("");
    setDismissed(true);
    setActiveIndex(-1);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setActiveIndex((i) => Math.min(i + 1, options.length - 1));
        break;
      case "ArrowUp":
        e.preventDefault();
        setActiveIndex((i) => Math.max(i - 1, 0));
        break;
      case "Escape":
        onEscape(e);
        break;
      case "Enter": {
        // No results page: Enter goes to the highlighted result, or the top match — which,
        // with no cross-type ranking, is the first hit of the first group that found anything.
        if (options.length === 0) break;
        e.preventDefault();
        const idx = activeIndex >= 0 && activeIndex < options.length ? activeIndex : 0;
        void navigate(options[idx].to);
        onChoose?.();
        break;
      }
    }
  }

  return {
    mounted,
    inputId: `${baseId}-q`,
    listboxId: `${baseId}-listbox`,
    optionId: (index) => `${baseId}-opt-${index}`,
    headingId: `${baseId}-group`,
    query,
    groups,
    status,
    options,
    groupOffsets,
    activeIndex,
    showResults,
    announcement,
    onChange,
    onKeyDown,
    reset,
  };
}
