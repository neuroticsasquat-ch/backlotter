import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { Invite, WaitlistEntry, WaitlistEntryPage } from "@/api/types";
import { makeInvite } from "./invites";

const base = env.apiBaseUrl;

/** One bare entry with no invite minted. Override anything a test cares about. */
export function makeWaitlistEntry(overrides: Partial<WaitlistEntry> = {}): WaitlistEntry {
  return {
    id: "entry-1",
    email: "alice@example.com",
    user_id: null,
    joined_at: "2026-11-30T12:00:00Z",
    outstanding_invite_code: null,
    ...overrides,
  };
}

/**
 * `GET` and `DELETE /admin/waitlist`, and `POST /admin/invites`, over a list, newest first, that
 * the writes really change: a delete drops the entry, and a hinted mint becomes the
 * `outstanding_invite_code` of the entry with that address, as the backend derives it. The GET
 * slices by `limit` and `offset` as the backend does. `calls` records each GET's `offset`, each
 * deleted id and each mint's body, so a test can check what was asked for. `mintCode` is the
 * code the next mint answers with.
 */
export function waitlistAdminHandlers(entries: WaitlistEntry[], mintCode = "fresh") {
  let list = [...entries];
  const calls = { offsets: [] as number[], deleted: [] as string[], minted: [] as unknown[] };
  const handlers = [
    http.get(`${base}/admin/waitlist`, ({ request }) => {
      const params = new URL(request.url).searchParams;
      const limit = Number(params.get("limit") ?? 100);
      const offset = Number(params.get("offset") ?? 0);
      calls.offsets.push(offset);
      return HttpResponse.json<WaitlistEntryPage>({
        total: list.length,
        items: list.slice(offset, offset + limit),
      });
    }),
    http.delete(`${base}/admin/waitlist/:id`, ({ params }) => {
      const id = String(params.id);
      calls.deleted.push(id);
      list = list.filter((e) => e.id !== id);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post(`${base}/admin/invites`, async ({ request }) => {
      const body = (await request.json()) as { email_hint?: string };
      calls.minted.push(body);
      const hint = body.email_hint ?? null;
      list = list.map((e) =>
        hint !== null && e.email === hint ? { ...e, outstanding_invite_code: mintCode } : e,
      );
      return HttpResponse.json<Invite>(makeInvite({ code: mintCode, email_hint: hint }), {
        status: 201,
      });
    }),
  ];
  return { handlers, calls };
}
