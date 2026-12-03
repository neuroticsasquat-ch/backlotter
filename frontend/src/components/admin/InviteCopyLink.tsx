import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inviteSignupUrl, type InviteLinkFields } from "@/lib/invite-url";

/**
 * The Copy control for one invite's signup link (D-1408.4), shared by `/admin/invites` and
 * `/admin/waitlist` (WL-21) so the two behave the same.
 *
 * The page tracks *which* code was copied, and which one the clipboard refused, rather than a
 * boolean, so only that row reads "Copied." (mirrors `Settings.tsx`'s calendar link). A refused
 * copy shows the URL in a read-only field the admin can select, with an alert saying why.
 */
export function InviteCopyLink({
  invite,
  copiedCode,
  failedCode,
  onCopied,
  onFailed,
}: {
  invite: InviteLinkFields;
  copiedCode: string | null;
  failedCode: string | null;
  onCopied: (code: string) => void;
  onFailed: (code: string) => void;
}) {
  const url = inviteSignupUrl(invite, window.location.origin);

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      onCopied(invite.code);
    } catch {
      // No clipboard access (an insecure origin, or a browser that asks and was refused). Show
      // the URL in a field the admin can select, and say so, rather than fail silently.
      onFailed(invite.code);
    }
  }

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          aria-label={`Copy link for ${invite.code}`}
          onClick={copy}
        >
          Copy link
        </Button>
        <span role="status" aria-live="polite" className="text-xs text-muted-foreground">
          {copiedCode === invite.code ? "Copied." : ""}
        </span>
      </div>
      {failedCode === invite.code && (
        <div className="mt-2">
          <Input
            readOnly
            aria-label={`Link for ${invite.code}`}
            value={url}
            className="font-mono text-xs"
          />
          <p role="alert" className="mt-1 text-xs text-red-600">
            We could not reach your clipboard. Select the link and copy it yourself.
          </p>
        </div>
      )}
    </>
  );
}
