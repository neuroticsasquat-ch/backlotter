import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";

/** Plot summary: open text under its heading, cut to three lines by CSS, with a "More"
 *  button when there is more (NEU-3068). The whole overview is always in the HTML, so the
 *  server render and crawlers get all of it; only `line-clamp-3` shortens it.
 *
 *  Whether the text overflows three lines is known only in the browser. The server render and
 *  the first client paint therefore show the cut text with no button, and agree. After mount
 *  the text is measured, and again whenever its width changes, and the button appears only
 *  when the clamped text hides some of it. Hidden entirely when there is no overview. */
export function FilmPlot({ overview }: { overview: string | null }) {
  const headingId = useId();
  const textId = useId();
  const textRef = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);

  useEffect(() => {
    const el = textRef.current;
    // Measured only while clamped: open, the text is never cut, so the measure would always
    // say it fits and take away the "Less" button.
    if (!el || expanded) return;
    const measure = () => setOverflows(el.scrollHeight > el.clientHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [expanded, overview]);

  if (!overview) return null;

  return (
    <section aria-labelledby={headingId} className="border-t border-border pb-4">
      <h2 id={headingId} className="py-3 text-lg font-semibold text-foreground">
        Plot
      </h2>
      <p
        id={textId}
        ref={textRef}
        className={`text-sm leading-relaxed text-foreground ${expanded ? "" : "line-clamp-3"}`}
      >
        {overview}
      </p>
      {overflows && (
        <Button
          type="button"
          variant="link"
          className="h-11 px-0 text-blue-400 md:h-auto md:py-1"
          aria-expanded={expanded}
          aria-controls={textId}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? "Less" : "More"}
        </Button>
      )}
    </section>
  );
}
