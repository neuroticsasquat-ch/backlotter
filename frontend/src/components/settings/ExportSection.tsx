import { useId, useState } from "react";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { accountChangeMessage } from "./account-change-message";
import { sectionClass, sectionHeadingClass } from "./styles";

/** The name to save under when the response names none. The API always sends one; this is for
 *  a header a proxy dropped, so the file still lands as JSON rather than as "download". */
const FALLBACK_FILENAME = "backlotter-export.json";

/**
 * Download the account's data export (AM-10): everything the service records about the
 * account, as one JSON file, against the current password. The first section of Your data,
 * above Delete account, and open to every signed-in account (AM-3), entitled or not.
 *
 * The route is a POST, so the browser cannot save it by following a link: the response is read
 * as a blob and saved through a temporary object URL, under the name the API gave it.
 */
export function ExportSection() {
  const headingId = useId();
  const passwordId = useId();
  const [password, setPassword] = useState("");
  const [downloaded, setDownloaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setDownloaded(false);
    setSubmitting(true);
    try {
      const file = await authApi.exportAccount({ current_password: password });
      saveFile(file.blob, file.filename ?? FALLBACK_FILENAME);
      setDownloaded(true);
      setPassword("");
    } catch (err) {
      setError(exportMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={onSubmit} aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Download your data
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">
        One JSON file of everything we keep about your account: your account details and settings,
        everything you follow, your imports, the emails we have sent you, your sessions and your
        sign-in attempts. It holds no passwords or tokens.
      </p>

      {downloaded && (
        <p role="status" className="mt-3 text-sm text-foreground">
          Your data has been downloaded.
        </p>
      )}

      <div className="mt-4 space-y-4">
        <div>
          <Label htmlFor={passwordId}>Current password</Label>
          <Input
            id={passwordId}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            autoComplete="current-password"
            className="mt-1"
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <Button type="submit" variant="outline" disabled={submitting}>
          {submitting ? "Preparing…" : "Download"}
        </Button>
      </div>
    </form>
  );
}

/** The export's refusals in the user's terms: the wrong password as the other password-checked
 *  sections say it, and the `export` bucket's 429 as a wait rather than a failure. */
function exportMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 429) {
    return "You have downloaded your data several times in a row. Please try again in a few minutes.";
  }
  return accountChangeMessage(error);
}

/** Save `blob` as a file named `filename`, through a link the page never shows. The link is
 *  attached while it is clicked because Firefox ignores a click on a detached one, and the URL
 *  is revoked on the next tick, once the browser has started the download. */
function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
