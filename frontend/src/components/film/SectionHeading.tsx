/** The heading over an update group, on All updates and My feed, the surfaces that lay a day
 *  out in them (`UpdateGroupList`, NEU-3082). A filled light bar with dark text, so it reads as
 *  the divider between a day's groups rather than as one more row of the striped list beneath
 *  it. The tag differs by surface (an h3 under the feed's day, an h4 under My feed's follow
 *  block), so the caller names it. */
export function SectionHeading({ as: Tag, label }: { as: "h3" | "h4"; label: string }) {
  return (
    <Tag className="mb-1.5 rounded bg-foreground/90 px-2 py-1 text-sm font-bold tracking-wide text-background">
      {label}
    </Tag>
  );
}
