import { useState } from "react";

/** The state both pages keep for their rows' copy controls: the last copied code, and the code
 *  whose copy the clipboard refused. A success clears the refusal and the reverse. Spread the
 *  result into each row's `InviteCopyLink`. */
export function useInviteCopyState() {
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const [failedCode, setFailedCode] = useState<string | null>(null);
  return {
    copiedCode,
    failedCode,
    onCopied: (code: string) => {
      setCopiedCode(code);
      setFailedCode(null);
    },
    onFailed: (code: string) => {
      setCopiedCode(null);
      setFailedCode(code);
    },
  };
}
