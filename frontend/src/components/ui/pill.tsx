import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** A pill's colours. `unconfirmed` is the confidence badge's, and only an unconfirmed update
 *  carries one (NEU-3074); every other pill is `muted`. */
const TONES = {
  muted: "bg-muted text-muted-foreground",
  unconfirmed: "bg-amber-100 text-amber-800",
} as const;

/**
 * A label badge on an update: its beat, "unconfirmed" or "edited", and the beat badges of a feed
 * row that arrived with no events. Label size, 12 pixels (NEU-3088 D-1), wherever it is drawn:
 * the feeds and the film, studio and people pages once each kept a copy, at different sizes.
 *
 * `className` places it (its margin, and `indent-0` inside a hanging indent).
 */
export function Pill({
  tone = "muted",
  className,
  children,
}: {
  tone?: keyof typeof TONES;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-block rounded px-1.5 py-0.5 align-middle text-xs font-medium uppercase leading-none tracking-wide",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
