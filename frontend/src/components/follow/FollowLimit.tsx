import { useState, type RefObject } from "react";
import { Link } from "react-router";
import * as Dialog from "@radix-ui/react-dialog";
import { useFollows, useIsFollowing, useToggleFollow } from "@/api/me";
import { useAuth } from "@/components/AuthContext";
import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";
import { Button } from "@/components/ui/button";
import type { FollowTarget } from "@/lib/film-entities";
import { useFollowAccess } from "./access";

/** The number a **free account** is held to, and null for everybody else: an entitled account has
 *  no limit, and the other states cannot follow at all. */
// eslint-disable-next-line react-refresh/only-export-components -- hook beside its component
export function useFreeFollowLimit(): number | null {
  const { user } = useAuth();
  const access = useFollowAccess();
  return access === "free" ? (user?.follow_limit ?? null) : null;
}

/**
 * What pressing a follow control does, for the controls that follow: {@link FollowButton} and the
 * onboarding grid's `PersonTile`. Spread `prompt` into a {@link FollowLimitPrompt} beside the
 * control.
 *
 * A free account at its limit gets the prompt instead of a follow (FT-23), by the cached follow
 * list. That list can be behind (another tab, another device), in either direction. Too short, and
 * the API's own refusal opens the same prompt. Too long, or the account now entitled, and the
 * re-read that comes with the prompt lets the next press follow. Unfollowing is never held back:
 * it is one of the two ways on from here.
 */
// eslint-disable-next-line react-refresh/only-export-components -- hook beside its component
export function useFollowControl(target: FollowTarget) {
  const { refresh } = useAuth();
  const limit = useFreeFollowLimit();
  const follows = useFollows();
  const following = useIsFollowing(target);
  const [open, setOpen] = useState(false);
  const toggle = useToggleFollow({ onLimitReached: () => setOpen(true) });

  const atLimit = limit !== null && (follows.data?.items.length ?? 0) >= limit;

  const press = () => {
    if (!following && atLimit) {
      setOpen(true);
      void refresh();
      return;
    }
    toggle.mutate({ target, following });
  };

  return { following, pending: toggle.isPending, press, prompt: { open, onOpenChange: setOpen } };
}

/**
 * The **at-limit prompt** (FT-23): why the follow did not happen, and both ways on, which are
 * the subscription and the follows page.
 *
 * A dialog and not a disabled button with a tooltip: a tooltip cannot hold a link, and is barely
 * reachable on a phone. It has no Radix trigger, because most presses of the same button follow
 * something, so `returnFocusTo` is where the focus goes when it closes.
 *
 * Never open for an entitled account, whatever `open` says.
 */
export function FollowLimitPrompt({
  open,
  onOpenChange,
  returnFocusTo,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  returnFocusTo: RefObject<HTMLElement | null>;
}) {
  const limit = useFreeFollowLimit();
  return (
    <Dialog.Root open={open && limit !== null} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Content
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocusTo.current?.focus();
          }}
          className="fixed left-1/2 top-1/2 z-50 w-[90vw] max-w-sm -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-background p-4 text-sm text-foreground shadow-lg"
        >
          <Dialog.Title className="font-semibold">
            You follow {limit} of {limit}.
          </Dialog.Title>
          <Dialog.Description className="mt-2 text-muted-foreground">
            A free account follows up to {limit} things. Subscribe for unlimited follows, or
            unfollow one first.
          </Dialog.Description>
          <SubscribeOffer />
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            {/* Closes as it goes: on the follows page itself the link leads nowhere new. */}
            <Dialog.Close asChild>
              <Link to="/me/follows" className="py-0.5 underline underline-offset-4">
                See what you follow
              </Link>
            </Dialog.Close>
            <Dialog.Close asChild>
              <Button size="sm" variant="outline">
                Close
              </Button>
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
