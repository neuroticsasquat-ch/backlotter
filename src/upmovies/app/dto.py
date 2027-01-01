from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from upmovies.billing.gateway import Plan
from upmovies.catalog.headline_release import HeadlineRelease, HeadlineReleaseKind

# A display name: 1 to 100 characters, no control characters, newlines included (NEU-1341).
# A display name is one line of text by definition — but it is also a value that every
# transactional mail interpolates into its *plain-text* part, where autoescape is deliberately
# off (`mail/templates.py`) because escaping a text body renders `&amp;` to the reader.
# `mail.templates.render` already collapses the subject for this reason; the body cannot be
# collapsed without destroying the template's own layout, so the value is constrained where it
# enters instead. Until NEU-1341 the blast radius was self-inflicted — every mail went to the
# account's own address — and `POST /auth/email-change/request` is the first route that mails
# an address the caller merely names.
#
# One type for both routes that set a name, signup and `PATCH /me` (NEU-2597, AM-4), so the
# two cannot drift: a rename that admitted a newline would reopen exactly what signup closed.
DisplayName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$")]

# A solved Turnstile challenge, as a request body carries it (NEU-1343, D-18). 2048 is the
# ceiling Cloudflare documents for the response value; the bound is here so a megabyte of body is
# refused before it reaches an outbound call. One type for every route that takes one — signup
# and the waitlist join (WL-9) — so the two are validated alike.
TurnstileToken = Annotated[str, Field(min_length=1, max_length=2048)]


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: DisplayName
    # The solved Turnstile challenge, verified server-side before anything is written
    # (NEU-1343, D-18). Required, and required whatever `SIGNUP_OPEN` says: the invite code
    # was never a bot check — it was a *scarcity* check, and it stopped being either the
    # moment signup opened.
    turnstile_token: TurnstileToken
    # Optional since NEU-1343: an invite is the admin comp path, not the gate. Supplied, it
    # is still validated and consumed exactly as before — a code that is unknown, spent or
    # issued to another address fails the signup rather than being ignored, because someone
    # typing a code in is telling us they were given one, and silently opening a plain
    # account instead would hide a mistake worth seeing. Required again when `SIGNUP_OPEN`
    # is off, which is that setting's whole job.
    invite_code: str | None = Field(default=None, min_length=1, max_length=128)
    # The path the visitor came from, for the verification mail's link (FT-19). Deliberately
    # unconstrained here: `verification_service.safe_next` drops a bad value, where a bound on
    # the field would answer the signup with a 422.
    next: str | None = None


class WaitlistJoinRequest(BaseModel):
    """`POST /waitlist`'s body (WL-9): an address and a solved challenge, nothing else (WL-4)."""

    email: EmailStr
    turnstile_token: TurnstileToken


class WaitlistMembershipOut(BaseModel):
    """`/me/waitlist`'s answer (WL-12): when the account joined the waitlist, or null if it is
    not on it."""

    joined_at: datetime | None


class WaitlistEntryOut(BaseModel):
    """One waitlist entry as the admin page sees it (WL-20).

    `email` is the bare entry's address, or the holding account's current one: a held entry
    stores none of its own (WL-7). `user_id` is null for a bare entry. `outstanding_invite_code`
    is the newest unconsumed invite hinted to that address, else null, so the page shows Copy
    for an invite already minted rather than minting a second (WL-21). `launch_notice_sent_at`
    is null while the entry is still owed the launch notice (SB-17)."""

    id: UUID
    email: str
    user_id: UUID | None
    joined_at: datetime
    outstanding_invite_code: str | None
    launch_notice_sent_at: datetime | None


class WaitlistEntryPage(BaseModel):
    """A page of the waitlist plus the number of entries in it, so the page can say how many
    people are waiting and whether there is more to show (WL-20). `launch_notice_unsent` is how
    many of `total` have a null `launch_notice_sent_at`, for the send's confirm step (SB-17)."""

    total: int
    launch_notice_unsent: int
    items: list[WaitlistEntryOut]


class LaunchNoticeOut(BaseModel):
    """What one press of *Send launch notice* did (SB-17). `skipped` entries were not mailed on
    purpose; `failed` ones are still owed the mail, and another press tries them again."""

    sent: int
    skipped: int
    failed: int


class SignupPolicyOut(BaseModel):
    """`GET /auth/signup-policy`'s answer (WL-17): what the signup page has to know before it
    renders, read from the switches in `config.py` rather than learned from a refused
    `POST /auth/signup`. `billing_enabled` is whether the subscription is on sale (SB-16)."""

    invite_required: bool
    waitlist_open: bool
    billing_enabled: bool
    # The follow limit (FT-3), for the signed-out pages that say what a free account is.
    free_follow_limit: int


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class AccountDeleteRequest(BaseModel):
    password: str


class ExportRequest(BaseModel):
    """The password that authorises a data export (AM-10). In a body, which is why the route is
    a POST although it changes nothing."""

    current_password: str


class DeletionRequestedOut(BaseModel):
    """`DELETE /me`'s answer (AM-14): the instant after which the account may be purged, which
    the frontend shows the reader as the date they have until."""

    purge_after: datetime


class PendingDeletionOut(BaseModel):
    """`POST /auth/login`'s 409 for an account pending deletion with the right password
    (AM-15): the date, so the login page can offer to restore it before then."""

    detail: Literal["account_pending_deletion"] = "account_pending_deletion"
    purge_after: datetime


class DisplayNameChangeRequest(BaseModel):
    """A new display name, plus the password that authorises it (AM-4).

    The name is not a credential, but every other edit on the settings page asks for the
    password and the page should not have two rules."""

    display_name: DisplayName
    current_password: str


class VerificationRequest(BaseModel):
    """The address to (re-)send a verification mail to. Unauthenticated: the mail may be opened
    on a device that was never signed in, and the reset flow that follows in M1 has the same
    shape.

    `next` is the path to return to, as on `SignupRequest`. It is stored nowhere, so a re-send
    carries it only if the client passes it again (FT-19)."""

    email: EmailStr
    next: str | None = None


class VerificationConsumeRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class PasswordResetRequest(BaseModel):
    """The address to mail a reset link to. Unauthenticated, and answered identically whether
    or not there is an account behind it."""

    email: EmailStr


class PasswordResetConsumeRequest(BaseModel):
    """A reset link, plus the password to set with it.

    `new_password` carries the same bounds as `SignupRequest.password` and
    `PasswordChangeRequest.new_password`: a reset is one of three ways a password gets set, and
    the weakest of them would be the one that decides the policy."""

    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class EmailChangeRequest(BaseModel):
    """The address to move the account to, plus the password that authorises the move.

    The password is asked for even though the route is already authed and CSRF-guarded, because
    a session left open on a borrowed machine is exactly the way an account gets walked off
    with — and an address change is the one edit that takes the account with it."""

    new_email: EmailStr
    current_password: str


class EmailChangeConfirmRequest(BaseModel):
    """The token from the mail sent to the new address. Nothing else: the address to move to
    was fixed when the token was issued, so accepting it again here would let the holder of a
    link redirect the change somewhere the account owner never nominated."""

    token: str = Field(min_length=1, max_length=256)


class CheckoutRequest(BaseModel):
    plan: Plan


class StripeSessionOut(BaseModel):
    """Where to send the browser: a page of Stripe's, Checkout or the Customer Portal."""

    url: str


class SubscriptionOut(BaseModel):
    """The account's subscription as its owner sees it (SB-14), whatever its status: one that
    has ended is still here, as `canceled`.

    `status` is Stripe's own word, a set Stripe can extend. `grace_until` is when access ends
    unless a retried charge succeeds, and is null unless the subscription is `past_due`."""

    status: str
    plan: str
    current_period_end: datetime
    cancel_at_period_end: bool
    trial_end: datetime | None
    grace_until: datetime | None


class UserOut(BaseModel):
    id: UUID
    email: str
    display_name: str
    is_admin: bool
    # Derived from `email_verified_at` rather than exposing the timestamp: the frontend's
    # AuthContext asks a yes/no question (M1 contract), and the date is not the client's
    # business. Every authed response carries it, not just `GET /me`, so the context is
    # populated from the signup and login replies too.
    email_verified: bool
    # Derived from `entitled_until` on the same terms (D-41): the frontend's AuthContext branches
    # on a yes/no, free account or entitled. Every authed response carries it, so a comp given
    # while the user is signed in takes effect on their next `GET /me` rather than needing a
    # sign-out.
    entitled: bool
    # The date behind it, for the settings page to show a comp's end (SB-14). Null or past
    # for an account without access. Only ever shown: `entitled` is the answer.
    entitled_until: datetime | None
    # Derived from `onboarded_at` on the same terms (IO-7): sign-in lands on `/welcome` only
    # while the account is entitled and not onboarded (IO-10), a yes/no question.
    onboarded: bool
    # Null for an account that has never had one, a comp included. Not a second answer to
    # `entitled`: it says what to show about the subscription, never whether to let someone in.
    subscription: SubscriptionOut | None
    # The follow limit this account is held to (FT-3): the number for a free account, null for
    # an entitled one, which has none. The site reads the limit from here and never types it.
    follow_limit: int | None
    created_at: datetime


class AuthedUserOut(UserOut):
    csrf_token: str


class SessionOut(BaseModel):
    """One live session as its owner sees it (AM-6). `id` is the session's `public_id` (AM-5),
    never the cookie value that is its primary key. `user_agent` is the raw header: naming the
    browser is the frontend's job (AM-8). `ip` is where the session signed in, not where it is
    now."""

    id: UUID
    user_agent: str | None
    ip: str | None
    created_at: datetime
    last_seen_at: datetime
    current: bool


class SessionListResponse(BaseModel):
    items: list[SessionOut]


class InviteCreateRequest(BaseModel):
    email_hint: EmailStr | None = None


class InviteOut(BaseModel):
    """One invite as the admin page sees it (NEU-1408).

    `consumed_by_email` is resolved at read time from the consuming account, because an admin
    looking at a spent code wants to know *who* spent it, and `/admin/users` searches by address,
    not by id. Both consumer fields are null for an outstanding code, and also for one spent by
    an account that has since been deleted (the FK is `ON DELETE SET NULL`)."""

    code: str
    email_hint: str | None
    created_at: datetime
    consumed_at: datetime | None
    consumed_by_user_id: UUID | None
    consumed_by_email: str | None


class AdminUserOut(BaseModel):
    """One account as the admin users page sees it (D-38).

    Distinct from `UserOut`, which is the account holder's view of themselves: this one carries
    the raw `entitled_until` and `email_verified_at` timestamps rather than the booleans derived
    from them, because an admin deciding whether to extend a comp is asking *when*, not
    *whether*. `display_name` and anything resembling a credential are deliberately absent —
    the page lists accounts to give comps to, it is not an account inspector.

    `entitled_until` is the date access runs to, derived from the two beside it (SB-10):
    `comp_until`, the one date an admin sets, and the subscription, of which the page gets the
    status and the plan, both null for an account that never had one.

    `purge_after` is the raw pending-deletion date (AM-23): set while the owner has asked for
    the account to be deleted, null otherwise. The page shows it so an admin asked why an
    account stopped receiving mail has an answer; there is no admin action on it, because
    restoring stays the owner's act."""

    id: UUID
    email: str
    is_admin: bool
    email_verified_at: datetime | None
    entitled_until: datetime | None
    comp_until: datetime | None
    subscription_status: str | None
    subscription_plan: str | None
    created_at: datetime
    purge_after: datetime | None


class AdminUserPage(BaseModel):
    """A page of accounts plus the total it was drawn from, so the caller can page a search
    whose result count it cannot otherwise know."""

    items: list[AdminUserOut]
    total: int
    limit: int
    offset: int


class EntitlementGrantRequest(BaseModel):
    """The date a comp runs to (SB-10). A naive value is read as UTC rather than refused, the way
    `/admin/runs`'s `since` is: an admin page posting a date picker's value should get the day
    it meant, not one shifted by the server's timezone."""

    comp_until: datetime

    @field_validator("comp_until")
    @classmethod
    def _assume_utc(cls, v: datetime) -> datetime:
        return v.replace(tzinfo=UTC) if v.tzinfo is None else v


class DigestTestRequest(BaseModel):
    """Whose digest to mail the calling admin, on which cadence, as of which day (DC-11).
    `today` defaults to the current UTC date, as the preview's does."""

    user_id: UUID
    cadence: Literal["daily", "weekly"]
    today: date | None = None


class DigestTestOut(BaseModel):
    message_id: str


class HeadlineReleaseOut(BaseModel):
    """The one date a film row leads with, and enough context to render it honestly.

    `kind` is the difference between a date this site lists and TMDB's primary date, which it
    does not (`catalog.headline_release`): `upcoming` and `released` come from a displayable
    subject and carry that subject's `country` and `bucket`, while `primary` is the last-resort
    fallback and carries neither, so a client can mark it unconfirmed. The bucket identifiers
    are lowercase `limited`/`wide` — display labels are the frontend's business."""

    date: date
    kind: HeadlineReleaseKind
    country: str | None
    bucket: str | None


def headline_release_out(headline: HeadlineRelease | None) -> HeadlineReleaseOut | None:
    """The catalog's answer as the wire field, passing `None` through.

    Here rather than in one of the two readers — the entity pages' film rows and the follows
    page's title rows — because both spell the same four fields and a second copy is how one of
    them would come to drop `bucket`."""
    return (
        None
        if headline is None
        else HeadlineReleaseOut(
            date=headline.date,
            kind=headline.kind,
            country=headline.country,
            bucket=headline.bucket,
        )
    )


# --- follows (M3, D-10, EF-1) ------------------------------------------------------------------

FollowEntityType = Literal["person", "company", "franchise", "title"]


def normalise_entity_id(entity_type: str, entity_id: str) -> str:
    """The canonical spelling of an entity id, so one entity cannot be followed twice under two
    spellings of the same id (`"12"` / `"012"`, a UUID in either case).

    Person, company and franchise ids are TMDB integers; a title is a `catalog.film` row, whose id
    is our UUID. Raises `ValueError` — which pydantic turns into a 422 — for a value that is not an
    id of the right shape for its type."""
    if entity_type == "title":
        return str(UUID(entity_id))
    value = int(entity_id)
    if value <= 0:
        raise ValueError("entity_id must be a positive integer")
    return str(value)


class FollowCreateRequest(BaseModel):
    """A new follow: the entity, and nothing else (EF-1).

    A `coverage` in the body is **ignored**, not refused, and that is a deliberate two-deploy
    kindness: M2 drops the tier from the backend while the M3 frontend still draws the control
    (EF-1, spec §6), so 422-ing the field would break every follow button in the live client
    for the length of the gap. Pydantic's default `extra="ignore"` is what does it: the field
    is simply not declared here, so an unknown key is dropped on the way in."""

    entity_type: FollowEntityType
    entity_id: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _normalise(self) -> "FollowCreateRequest":
        self.entity_id = normalise_entity_id(self.entity_type, self.entity_id)
        return self


class FollowOut(BaseModel):
    """A follow, with enough of the entity to label the row.

    `name` and `image_path` are nullable and that is load-bearing: a follow can outlive the
    entity it names (a person purged from TMDB, a row written before a backfill), and D-40 says
    nothing here deletes user graph rows. An unresolvable follow is listed with nulls rather
    than filtered out.

    `last_activity_at` is the `created_at` of the newest visible card this follow delivers
    (EF-15) — every beat on the film for a title row, the entity's own attach, detach and
    `canceled` cards for the other three (EF-3) — and it is the follows page's third sort.
    **Null means nothing has happened yet**, not "unknown": a follow taken out this morning on
    a film the site has never carded is a real and common state, and the page reads it as the
    bottom of that sort rather than as a missing value.

    `headline_release` is **title rows only** and null on every other type (EF-14). A followed
    film has one date worth leading with and the follows page shows it; a followed person does
    not have a date of their own, and inventing one — the next release they are credited on,
    say — would be the indirect reach this project has just taken away, smuggled back in as a
    column. It is the same field `public.dto.FilmRowOut` carries, filled from the same batch
    query (`catalog.headline_release`), so a film's date on the follows page and on an entity
    page cannot disagree. Null for a title row too when the film has no displayable release row
    and no primary date.

    `live` says whether the follow delivers (FT-6, FT-8): every follow of an entitled account,
    and a free account's latest `follow_limit` by `live_at`. A **dormant** follow (`live:
    false`) is listed like any other and reaches no card, date or mail. `live_at` is when the
    follow was made or last made live, the one stored thing the answer is worked out from."""

    entity_type: str
    entity_id: str
    name: str | None
    image_path: str | None
    headline_release: HeadlineReleaseOut | None
    source: str
    created_at: datetime
    last_activity_at: datetime | None
    live: bool
    live_at: datetime


class FollowKeyOut(BaseModel):
    """Which follow, and nothing about it: the list it sits beside already carries the row."""

    entity_type: str
    entity_id: str


class FollowListResponse(BaseModel):
    """`limit` is the account's follow limit, null for an entitled account: `UserOut`'s
    `follow_limit`, repeated here so the follows page counts against the limit its rows were
    cut to.

    `next_dormant` is the live follow that a *Make live* would make dormant (FT-7): the one
    that has been live longest. Null when nothing would go dormant, which is an entitled
    account and a free one that holds no more than the limit."""

    items: list[FollowOut]
    limit: int | None
    next_dormant: FollowKeyOut | None


# The imports (D-15, D-16). The job row as the owner polls it — every field of `app.import_job`
# except `user_id`, which the caller is.


class ImportUnmatchedOut(BaseModel):
    """A title the import could not place or declined as too old, and why.

    `name` and `year` are the source's, verbatim, because the user is going to look for them in
    their own export or their own TMDB list. The three kinds are two different failures: a
    Letterboxd row is unmatched because no `/search/movie` rule would place the title it names
    (`watchlist`, `rating`), while a TMDB row is unmatched only when TMDB has since deleted the
    entry its own list still points at (`tmdb_missing`) — there is no resolution step in that
    import to fail, because the ids are authoritative (D-16).

    `rating` is **historical**: the ratings path is deleted (EF-20) and nothing writes it any
    more, but `app.import_job.unmatched` is a JSONB column and jobs that ran before M5 still
    hold rows carrying it. Polling one of those must not 500 on its own report.

    `outside_window` is **live** again (NEU-1505, D-1505.5): the title was matched, or was
    certainly matchable, but falls outside the alert window, so the import declined it without
    fetching it and it is not on the review list. A row of this kind from a NEU-1448-era job
    meant the same thing and is returned as it is."""

    name: str
    year: int | None = None
    kind: Literal["watchlist", "rating", "tmdb_missing", "outside_window"]


class ImportCandidateOut(BaseModel):
    """One film on an import's review list (EF-22), as `app.import_candidate` holds it.

    `selected` is the tick the list opens with. Every row is followable (NEU-1505): a film the
    alert window has closed on is declined before it gets here, and is in `unmatched` as
    `outside_window` instead. `title` is the catalog's, so a wrong Letterboxd match is visible
    before it becomes a follow; `headline_release` is the date the row leads with, as on the
    follows page, snapshotted when the job ran."""

    model_config = ConfigDict(from_attributes=True)

    film_id: UUID
    tmdb_id: int
    title: str
    headline_release: HeadlineReleaseOut | None
    selected: bool


class ImportConfirmIn(BaseModel):
    """The films the user kept from the review list (EF-22). Ids that are not candidates of
    the job are ignored rather than refused, so a stale list costs the user nothing but the
    rows that went stale.

    Capped at the size of the largest list an import can propose — both runners read at most
    5,000 rows — so a body cannot ask the confirm to look up more ids than a job could hold."""

    film_ids: list[UUID] = Field(max_length=5_000)


class TMDBCallbackIn(BaseModel):
    """What the frontend forwards after themoviedb.org sends the user back (D-16).

    TMDB appends `request_token` and `approved` to the page's return address (IO-5, built from
    `PUBLIC_BASE_URL` in `routers/imports_tmdb.py`); the page reads both and posts them here.
    `approved` is carried rather than assumed because TMDB sends the user back
    either way, and a refusal must not be answered by trying to exchange the token."""

    request_token: str = Field(min_length=1, max_length=256)
    approved: bool


class ImportJobStartedOut(BaseModel):
    """The 202 from an upload: the id to poll, and nothing else — the job has not run yet."""

    job_id: UUID


class ImportJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source: str
    status: str
    rows_total: int
    rows_done: int
    # `watchlist_created` is the films the job offered — the ticked rows of its review list —
    # and `follows_created` the rows the user confirmed (EF-22): zero until the confirm, and
    # not every film offered, because the user can untick some.
    watchlist_created: int
    follows_created: int
    # Titles the import could not place or declined as too old. Films it offers are
    # `candidates`.
    unmatched: list[ImportUnmatchedOut]
    # The review list, only while `status` is `awaiting_review` (EF-22) and empty otherwise:
    # the rows are deleted once the list is confirmed or superseded, when the follows — or the
    # next import — are the record. Filled by the route, not read off the job row.
    candidates: list[ImportCandidateOut] = Field(default_factory=list)

    # The TMDB account a `tmdb` job read, for "Imported from @user"; NULL on a Letterboxd job
    # and the only thing kept about that account (D-16).
    tmdb_username: str | None = None
    # Set only on a `failed` job. The runner writes `str(exception)` here, which is why the
    # route is the one place it is rendered: it is a one-line cause for a user to quote back,
    # not a payload anything should branch on — with one exception, `superseded`
    # (`app.models.IMPORT_SUPERSEDED`), which is ours: the list was discarded because the user
    # started another import before confirming it (EF-22).
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


# --- delivery settings (M7, D-33, D-34) -------------------------------------------------------

DigestCadence = Literal["daily", "weekly", "off"]


class UserSettingsOut(BaseModel):
    """The whole of `/me/settings`, which is also the whole of `app.user_settings`.

    `ical_token` is returned rather than only the rendered URL: the calendar panel has to show
    the URL, offer it as a `webcal:` link and let the user copy it, and the base it hangs off is
    the frontend's own knowledge of the API origin. Returning the token to its owner is not a
    disclosure: it is theirs, over an authenticated request. It is `null` for a free account,
    to which the iCal feed is locked (FT-2): the row keeps the token and the answer withholds
    it, so the address is not handed out while it answers 404."""

    model_config = ConfigDict(from_attributes=True)

    digest_cadence: DigestCadence
    ical_token: str | None
    created_at: datetime
    updated_at: datetime


class UserSettingsUpdateRequest(BaseModel):
    """A PATCH of the settings. The digest cadence is the one preference there is (ADR-0021),
    so it is required: an empty body stays a `422`, because it is a client bug and pydantic
    saying so is cheaper than a route that quietly does nothing."""

    digest_cadence: DigestCadence
