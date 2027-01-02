import { useId, type ReactNode } from "react";
import { useLocation, useSearchParams } from "react-router";
import * as Popover from "@radix-ui/react-popover";
import { useAuth } from "@/components/AuthContext";
import { Button } from "@/components/ui/button";
import { useResendVerification } from "@/components/use-resend-verification";
import { safeNext } from "@/lib/safe-next";

const HEADING = "Confirm your email to follow";

/**
 * Following needs a verified address, for every account (FT-4). `children` is the follow control
 * an unverified account sees, and pressing it opens this prompt instead of following (FT-20).
 *
 * A popover and not a tooltip, for the reasons `InfoButton` gives, and because it holds a button.
 */
export function ConfirmEmailPrompt({ children }: { children: ReactNode }) {
  const headingId = useId();
  return (
    <Popover.Root>
      <Popover.Trigger asChild>{children}</Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          aria-labelledby={headingId}
          sideOffset={4}
          collisionPadding={16}
          className="z-50 w-80 max-w-[calc(100vw-2rem)] rounded-md border border-border bg-background p-4 text-sm text-foreground shadow-lg focus-visible:outline-none"
        >
          <p id={headingId} className="font-semibold">
            {HEADING}
          </p>
          <ConfirmEmailBody />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/** The same words as a section of a page, where a whole feature waits on the address. */
export function ConfirmEmailPanel({ headingLevel: Heading }: { headingLevel: "h1" | "h2" }) {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className="rounded-lg border border-border bg-muted/40 p-6 text-sm"
    >
      <Heading id={headingId} className="text-lg font-semibold text-foreground">
        {HEADING}
      </Heading>
      <ConfirmEmailBody />
    </section>
  );
}

/** The explanation and *Send the link again*. The re-sent link comes back to this page, or to the
 *  page's own `?next=` where it has one, as `/welcome` does after a signup (FT-19). */
function ConfirmEmailBody() {
  const { user } = useAuth();
  const { pathname, search } = useLocation();
  const [params] = useSearchParams();
  const { status, resend } = useResendVerification(
    safeNext(params.get("next")) ?? safeNext(pathname + search),
  );
  if (!user) return null;

  return (
    <>
      <p className="mt-2 text-muted-foreground">
        We sent a link to {user.email}. Open it and you can follow films, people, studios and
        franchises.
      </p>
      <div className="mt-3" aria-live="polite">
        {status === "sent" ? (
          <p>Sent. Check {user.email} for the link.</p>
        ) : (
          <Button size="sm" disabled={status === "sending"} onClick={() => void resend(user.email)}>
            {status === "sending" ? "Sending…" : "Send the link again"}
          </Button>
        )}
        {status === "failed" && (
          <p role="alert" className="mt-2 text-red-600">
            Couldn't send just now. Try again.
          </p>
        )}
      </div>
    </>
  );
}
