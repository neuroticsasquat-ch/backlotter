import { useState } from "react";
import { requestVerification } from "@/api/auth";

type ResendStatus = "idle" | "sending" | "sent" | "failed";

/**
 * Sends the verification mail again, for the banner and for what waits on the address
 * (`ConfirmEmail.tsx`). `next` is the checked address its link should come back to (FT-19), or null
 * for none.
 *
 * The route answers 202 for every address, so `failed` means the request never landed. Hiding
 * *that* would be a lie about our own availability, not the discretion the uniform 202 exists to
 * provide.
 */
export function useResendVerification(next: string | null) {
  const [status, setStatus] = useState<ResendStatus>("idle");

  async function resend(email: string) {
    setStatus("sending");
    try {
      await requestVerification({ email, ...(next ? { next } : {}) });
      setStatus("sent");
    } catch {
      setStatus("failed");
    }
  }

  return { status, resend };
}
