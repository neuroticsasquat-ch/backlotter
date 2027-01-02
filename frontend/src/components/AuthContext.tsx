import { createContext, useCallback, useContext, useMemo } from "react";
import { type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as authApi from "@/api/auth";
import { ApiError, setCsrfToken } from "@/api/client";
import {
  activeImportKey,
  followsKey,
  sessionsKey,
  settingsKey,
  timelineKey,
  waitlistKey,
} from "@/api/query-keys";
import type { AuthedUser } from "@/api/types";
import { clearTimelineHint, writeTimelineHint } from "@/lib/timeline-hint";

/**
 * Named rather than positional because since NEU-1345 two of the five are opaque strings --
 * a Turnstile token and an optional invite code -- and `signup(a, b, c, d, e)` gives a reader
 * no way to tell which is which, or to leave the optional one out without a placeholder.
 */
export type SignupArgs = {
  email: string;
  password: string;
  displayName: string;
  turnstileToken: string;
  /** The admin comp path (D-18); omitted when the user didn't enter one. */
  inviteCode?: string;
  /** Where the verification link should bring the reader back to (FT-19), already checked with
   *  `safeNext`. */
  next?: string;
};

type AuthContextValue = {
  user: AuthedUser | null;
  loading: boolean;
  /** An account read is in flight, cached answer or not. With the timeline hint it is what
   *  makes `useFollowAccess` answer `hinted` rather than `anonymous` (NEU-1468, D-1468.4). */
  resolving: boolean;
  /** An account read has answered, with an account or with a 401. False before the first answer
   *  and after a read that failed with no account cached, when `user` is null and does not mean
   *  signed out: a cached 401 can be from before a sign-in on the other layout's client. */
  known: boolean;
  /** Answers with the account it just signed in, which the `user` field does not yet hold
   *  when the caller's handler resumes — `/login` branches its landing on `entitled` and
   *  `onboarded` (IO-10). */
  login: (email: string, password: string) => Promise<AuthedUser>;
  /** Login's second call for an account pending deletion (AM-21): takes it out of that state
   *  and signs it in, answering as `login` does. */
  restore: (email: string, password: string) => Promise<AuthedUser>;
  signup: (args: SignupArgs) => Promise<void>;
  logout: () => Promise<void>;
  /** Ask for the account to be deleted (AM-20). Once the server accepts, `leave` runs with the
   *  date the account may be purged after, and then this tab is signed out exactly as `logout`
   *  signs it out. In that order so the caller can navigate off its guarded page first:
   *  signed out while still on it, `RequireAuth` would redirect to `/login?next=` instead. */
  deleteAccount: (password: string, leave: (purgeAfter: string) => unknown) => Promise<void>;
  /** Re-reads the account and answers with it, or null when signed out or never read: as with
   *  `login`, the `user` field does not yet hold it when the caller resumes. */
  refresh: () => Promise<AuthedUser | null>;
};

/**
 * Forget the signed-in account on this tab: what logout does once the server has ended the
 * session, and what a deletion request does once the server has ended all of them (AM-20).
 * One function so the two cannot drift apart.
 */
function clearSignedInState(qc: QueryClient): void {
  setCsrfToken(null);
  clearTimelineHint();
  qc.setQueryData(["me"], null);
  // Dropped rather than invalidated: the next render of `/` is the global feed, which the
  // loader already put in `loaderData`, so there is nothing to refetch — and leaving one
  // reader's timeline in the cache would hand it to whoever signs in next on this tab.
  qc.removeQueries({ queryKey: timelineKey });
  // Same reason: `/welcome` would otherwise restore this reader's open import for the next
  // one, and the timeline would announce its list to them (NEU-1452).
  qc.removeQueries({ queryKey: activeImportKey });
  // And the session list, which names this account's IP addresses (AM-6).
  qc.removeQueries({ queryKey: sessionsKey });
  // And the waitlist membership, which is this account's and not the next one's (WL-12).
  qc.removeQueries({ queryKey: waitlistKey });
  // And what the settings page reads: the settings row, which holds the calendar address, and the
  // follow list, which a free account's count is made from (NEU-3484).
  qc.removeQueries({ queryKey: settingsKey });
  qc.removeQueries({ queryKey: followsKey });
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();

  const meQuery = useQuery<AuthedUser | null>({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        const user = await authApi.fetchMe();
        setCsrfToken(user.csrf_token);
        writeTimelineHint(user);
        return user;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          setCsrfToken(null);
          writeTimelineHint(null);
          return null;
        }
        throw e;
      }
    },
    staleTime: 60_000,
    // The verification link opens in another tab, and until this one hears of it every follow
    // control here asks for the address again (FT-20). So while it is unconfirmed, coming back
    // to the tab re-reads the account.
    refetchOnWindowFocus: ({ state }) =>
      state.data && !state.data.email_verified ? "always" : false,
  });

  const refresh = useCallback(async () => {
    await qc.invalidateQueries({ queryKey: ["me"] });
    return qc.getQueryData<AuthedUser | null>(["me"]) ?? null;
  }, [qc]);

  // Synchronously, before `login()` or `restore()` resolves: `/login` navigates to `/` straight
  // after, and the public layout's loader for that navigation reads this cookie (D-1468.2).
  const signedIn = (user: AuthedUser) => {
    setCsrfToken(user.csrf_token);
    writeTimelineHint(user);
    qc.setQueryData(["me"], user);
  };
  const loginMut = useMutation({
    mutationFn: (vars: { email: string; password: string }) => authApi.login(vars),
    onSuccess: signedIn,
  });
  const restoreMut = useMutation({
    mutationFn: (vars: { email: string; password: string }) => authApi.restore(vars),
    onSuccess: signedIn,
  });
  const signupMut = useMutation({
    mutationFn: (vars: {
      email: string;
      password: string;
      display_name: string;
      turnstile_token: string;
      invite_code?: string;
      next?: string;
    }) => authApi.signup(vars),
    onSuccess: (user) => {
      setCsrfToken(user.csrf_token);
      writeTimelineHint(user);
      qc.setQueryData(["me"], user);
    },
  });
  const logoutMut = useMutation({
    mutationFn: () => authApi.logout(),
    onSuccess: () => clearSignedInState(qc),
  });

  const value = useMemo<AuthContextValue>(
    () => ({
      user: meQuery.data ?? null,
      loading: meQuery.isLoading,
      resolving: meQuery.isFetching,
      known: meQuery.data !== undefined && !(meQuery.data === null && meQuery.isError),
      login: (email, password) => loginMut.mutateAsync({ email, password }),
      restore: (email, password) => restoreMut.mutateAsync({ email, password }),
      signup: async ({ email, password, displayName, turnstileToken, inviteCode, next }) => {
        await signupMut.mutateAsync({
          email,
          password,
          display_name: displayName,
          turnstile_token: turnstileToken,
          // Omitted, not sent empty: the backend validates any code it is given, so a
          // blank string would fail a signup the user never meant to gate on an invite.
          ...(inviteCode ? { invite_code: inviteCode } : {}),
          ...(next ? { next } : {}),
        });
      },
      logout: async () => {
        await logoutMut.mutateAsync();
      },
      deleteAccount: async (password, leave) => {
        const { purge_after } = await authApi.requestDeletion({ password });
        // The server has ended every session by now, so the tab is signed out whatever
        // `leave` does.
        try {
          await leave(purge_after);
        } finally {
          clearSignedInState(qc);
        }
      },
      refresh,
    }),
    [
      meQuery.data,
      meQuery.isLoading,
      meQuery.isFetching,
      meQuery.isError,
      loginMut,
      restoreMut,
      signupMut,
      logoutMut,
      qc,
      refresh,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
