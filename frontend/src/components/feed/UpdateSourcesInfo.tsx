import { InfoButton } from "@/components/ui/info-button";
import { TRUST_NOTES, UPDATE_GROUP_LABELS } from "@/components/film/labels";

/** The button's name and the panel's title (NEU-3086, D-1, D-3). */
export const UPDATE_SOURCES_LABEL = "About where updates come from";
export const UPDATE_SOURCES_TITLE = "Where updates come from";

/** The panel explains by source, in the words a reader sees under the headings (D-3). The names
 *  are read from the heading and the **trust notes** rather than written again, so the panel
 *  cannot drift from what it explains. */
const ENTRIES: { name: string; text: string }[] = [
  {
    name: UPDATE_GROUP_LABELS.news,
    text: 'A trade outlet reported it, and the update links to the story. "Unconfirmed" marks a report we are not sure is true.',
  },
  {
    name: TRUST_NOTES.film!,
    text: "Dates, trailers, production changes and where to watch, from The Movie Database. We have seen no outlet report them, and dates can change.",
  },
  {
    name: TRUST_NOTES.cast_crew!,
    text: "Cast, crew, studio and franchise changes. Anyone can edit these on TMDB, nobody has checked them, and some are soon reversed.",
  },
];

/**
 * The "Where updates come from" **info panel**, once per page that lists updates (D-2): beside
 * the title on All updates and My feed, after the count on a film's Latest updates and an entity
 * page's Recent activity. Not one per group heading: All updates would carry about nine identical
 * buttons.
 *
 * It explains the short notes under the headings and never replaces them (D-4): the warning has
 * to be where the update is, for the reader who never opens this.
 */
export function UpdateSourcesInfo() {
  return (
    <InfoButton label={UPDATE_SOURCES_LABEL} title={UPDATE_SOURCES_TITLE}>
      <dl className="space-y-3">
        {ENTRIES.map(({ name, text }) => (
          <div key={name}>
            <dt className="font-medium">{name}</dt>
            <dd className="mt-0.5 text-muted-foreground">{text}</dd>
          </div>
        ))}
      </dl>
    </InfoButton>
  );
}
