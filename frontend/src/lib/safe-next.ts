/** The backend's limit (`verification_service.MAX_NEXT_LENGTH`). */
const MAX_NEXT_LENGTH = 2048;

/** Control characters, and surrogates with no partner: with the `u` flag a pair is one
 *  character, so `\p{Cs}` matches only a lone one. */
const UNUSABLE_CHARACTER = /[\p{Cc}\p{Cs}]/u;

/**
 * `value` if it is a path on this site, else null (FT-19): the one check every page makes
 * before it follows or passes on a `?next=`.
 *
 * The same rule as the backend's `verification_service.safe_next`, so change both together. `//`
 * is refused anywhere, not only at the start, because a browser resolves `/.//evil` to `//evil`.
 * Backslashes and control characters go for the same reason: a browser reads `\` as `/` and
 * strips tabs and newlines. A scheme needs no check of its own, since a value that starts with
 * `/` has none.
 */
export function safeNext(value: string | null): string | null {
  if (
    value === null ||
    value.length > MAX_NEXT_LENGTH ||
    !value.startsWith("/") ||
    value.includes("//") ||
    value.includes("\\") ||
    UNUSABLE_CHARACTER.test(value)
  ) {
    return null;
  }
  return value;
}

/** `path` carrying `next`, an address {@link safeNext} has passed, when there is one. */
export function withNext(path: string, next: string | null): string {
  return next === null ? path : `${path}?next=${encodeURIComponent(next)}`;
}
