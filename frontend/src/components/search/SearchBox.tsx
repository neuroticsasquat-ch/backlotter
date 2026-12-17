import { SearchField, SearchResults } from "./SearchCombobox";
import { useSearchCombobox } from "./useSearchCombobox";

/** The wide layout's search: a box under the header with a dropdown of results. Phones get
 *  {@link MobileSearch} instead, from the bottom bar (NEU-3079). */
export function SearchBox() {
  const combobox = useSearchCombobox({
    onEscape: (e) => {
      // Defocus and reset the input (the blur handler also runs reset).
      combobox.reset();
      e.currentTarget.blur();
    },
  });

  function handleBlur(e: React.FocusEvent<HTMLDivElement>) {
    // Focus moving to an option link stays within currentTarget, so selecting a
    // result doesn't trip this — navigation closes the dropdown instead. Clicking
    // anywhere else clears the query and closes the box, like pressing Escape.
    if (!e.currentTarget.contains(e.relatedTarget)) {
      combobox.reset();
    }
  }

  return (
    <div role="search" aria-label="Search" className="relative w-full" onBlur={handleBlur}>
      <SearchField combobox={combobox} />
      <SearchResults
        combobox={combobox}
        className="absolute left-0 right-0 top-full z-50 mt-1 max-h-[70vh] overflow-auto rounded-md border border-border bg-background py-1 shadow-lg"
      />
    </div>
  );
}
