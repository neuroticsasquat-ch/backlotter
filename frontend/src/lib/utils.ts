import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/** `tailwind-merge` knows only Tailwind's own sizes, and takes an unknown `text-*` for a colour:
 *  beside `text-foreground` it would drop `text-update` (NEU-3088). Registering the theme size
 *  makes the two different groups, so both survive. */
const twMerge = extendTailwindMerge({
  extend: { classGroups: { "font-size": [{ text: ["update"] }] } },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
