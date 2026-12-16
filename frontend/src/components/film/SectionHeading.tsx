/** The heading over a day's "In the news" or NOT_YET_REPORTED_LABEL section, on the grouped
 *  feed and the film page alike. A filled light bar with dark text, so it reads as the divider
 *  between a day's two halves rather than as one more row of the striped list beneath it. The
 *  tag differs by page (the feed's day heading is an h2, the film page's an h3), so the caller
 *  names it. */
export function SectionHeading({ as: Tag, label }: { as: "h3" | "h4"; label: string }) {
  return (
    <Tag className="mb-1.5 rounded bg-foreground/90 px-2 py-1 text-sm font-bold tracking-wide text-background">
      {label}
    </Tag>
  );
}
