import type { FollowTarget } from "@/lib/film-entities";
import { FollowButton } from "./FollowButton";

/**
 * The person page's follow control: the ordinary {@link FollowButton}, in the wrapper the
 * header's spacing wants.
 *
 * It used to be the button *and* the tier it followed at, because a person was the one entity
 * whose follow could be narrowed. A follow is binary now (EF-1), so nothing but the button is
 * left, and the access states are the button's own, as they are everywhere else.
 */
export function PersonFollowControl({ target }: { target: FollowTarget }) {
  return (
    <div className="flex flex-col items-start gap-1.5">
      <FollowButton target={target} />
    </div>
  );
}
