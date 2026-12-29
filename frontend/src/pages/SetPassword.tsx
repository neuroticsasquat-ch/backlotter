import { Link, useNavigate, useSearchParams } from "react-router";

import { useAuth } from "@/components/AuthContext";
import { NewPasswordForm } from "@/components/NewPasswordForm";
import { SITE_NAME } from "@/lib/seo";

/**
 * Land the `/set-password?token=` link from the mail a buyer gets when their purchase created
 * the account (NEU-3414, SB-6).
 *
 * Unlike `/reset`, spending the link signs the reader in, so this ends where a signup does, on
 * onboarding. A link that is spent or expired leads to `/forgot`, which works for an account
 * whose password was never set.
 */
export function SetPassword() {
  const [params] = useSearchParams();
  const { setFirstPassword } = useAuth();
  const navigate = useNavigate();
  const token = params.get("token") ?? "";

  if (!token) {
    return (
      <div className="mx-auto max-w-sm py-12">
        <h1 className="text-2xl font-semibold mb-4">That link is incomplete</h1>
        <p className="text-sm">
          This page needs the link from your email. Open the link again, or{" "}
          <Link to="/forgot" className="underline">
            ask for a new one
          </Link>
          .
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="text-2xl font-semibold mb-6">Set a password for your {SITE_NAME} account</h1>
      <NewPasswordForm
        onSubmit={async (password) => {
          await setFirstPassword(token, password);
          navigate("/welcome");
        }}
        submitLabel="Set password and sign in"
        deadLinkMessage="That link is invalid, already used, or has expired. Ask for a new one below."
      />
      <p className="mt-4 text-sm">
        <Link to="/forgot" className="underline">
          Ask for a new link
        </Link>
      </p>
    </div>
  );
}

export default SetPassword;
