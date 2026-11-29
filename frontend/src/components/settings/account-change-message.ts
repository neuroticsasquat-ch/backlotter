import { ApiError } from "@/api/client";

/** The refusals the password-checked account routes give, in the user's terms. Both routes
 *  answer 401 `invalid_credentials` for the wrong password; only the email change can 409. */
export function accountChangeMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "That is not your current password.";
    if (error.status === 409) return "That address already belongs to another account.";
  }
  return "Something went wrong. Please try again.";
}
