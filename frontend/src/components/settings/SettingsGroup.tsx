import { useId, type ReactNode } from "react";

/**
 * One of the settings page's groups (AM-1): an `h2` over the sections in it, whose own
 * headings are `h3`. The page renders a group only once it has a section to put in it.
 */
export function SettingsGroup({ title, children }: { title: string; children: ReactNode }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="mt-10">
      <h2 id={headingId} className="text-xl font-semibold text-foreground">
        {title}
      </h2>
      {children}
    </section>
  );
}
