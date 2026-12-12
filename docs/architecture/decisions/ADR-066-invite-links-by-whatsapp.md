# ADR-066: Invite Links Shared by WhatsApp

**Status:** Proposed
**Date:** December 10, 2026
**Version:** Unreleased
**Context:** WhatsApp integration, phase 1 (tournaments and quick matches); OWASP A01, A04, A07
**Related:** ADR-053 (email invites), ADR-045/048, ADR-059, ADR-063, ADR-055, ADR-038 / BE #466

## Context

Golf groups live in WhatsApp: the creator invites with one button and whoever taps the link is
**inside** at once (owner, 10 Dec 2026). ADR-053 holds for email; **a forwarded link lets in**.

## Decision

**One link per target** (module `invite_link`): `InviteLink(id, target_kind ∈ {COMPETITION,
QUICK_MATCH}, target_id, created_by, created_at, revoked_at, requires_approval)`, one live per
target (partial unique index). Only its creator gets it (`POST /invite-links`, get or create),
rotates it (`.../{id}/rotate`, even from a revoked one, while the target is theirs) or revokes it
(`.../{id}/revoke`, 204); others get 404 `INVITE_LINK_NOT_FOUND`. Create and rotate lock the account
(ADR-059), then the target (advisory lock). Every change logs an audit line (ids only). **Token
without a stored secret.** `<first FRONTEND_URL>/i/{token}`, `b64url(id).b64url(HMAC-SHA256(
HKDF(SECRET_KEY), id)[:16])`; a DB leak gives no tokens; **changing `SECRET_KEY` voids every link**.

**Approving each entry.** `POST .../{id}/approval` (limited; his tournament). On: live link, private
tournament (422 `INVITE_LINK_APPROVAL_NOT_SUPPORTED`, `reason` `QUICK_MATCH`/`PUBLIC_TOURNAMENT`;
revoked, 409); off: always (a match: no-op). Inherited by new links; ignored while public. On,
joining leaves a `REQUESTED` enrolment with `joined_via_link_id` (the last link it was asked
through), no place: `pending_approval`, `already_in` false. The organiser gets
`INVITE_LINK_ENTRY_REQUESTED` (grouped; the badge counts the request). Invited by him → straight in
(the preview too, with an optional session; expired cookie: 401). **From on to off it approves the
requests of that link only**, by arrival while they fit (open, approve rules); skipped: no profile,
a block with him, inactive. Same transaction, link then tournament locked (later joins wait; a
failure undoes all); audited, `approved_count`; each «accepted», their notice turned
`INVITE_LINK_JOINED` silently (`silent`: never counted as new).

**Valid while the target is open**: a competition `ACTIVE`, in its deadline, no teams nor draft;
a match `PENDING`. Places as invitations, decided under the target's row lock with fresh reads.

**Joining.** `POST /invite-links/{token}/join`, session + CSRF, **no verified email**. Link row
re-read `FOR SHARE` (rotate, revoke, approval: `FOR UPDATE`). Competition: accepting-an-invitation
rules (`entrada_aprobada`); already in → 200 `already_in`; no gender or handicap → 400
`GENDER_REQUIRED` / `HANDICAP_REQUIRED`. Quick match: account participant, no friendship; in
Fourball/Foursomes **without a team**, which the creator assigns (`PUT .../participants/{pid}/team`;
422 `PARTICIPANTS_WITHOUT_TEAM` to start without). Not possible → 409 `INVITE_LINK_NOT_AVAILABLE`
with `reason` `FULL`, `REVOKED`, `OWN_LINK` or `CLOSED`, which also covers, without saying why: a
block either way with the creator (in a quick match, with **any account player in**, checked under
the match's lock); a deactivated creator; **whoever the organiser removed or rejected**, whose
invitation he withdrew, or whom the match's creator removed (leaving on one's own does not count;
readmission, or an invitation sent after the removal (`removed_at`), clears it). **Removing or
rejecting withdraws his open invitations** there (account; email if verified) as the inviter does
(EXPIRED if due, notice, badge); older ones open nothing, leave his list and badge, do not block
a new invitation, and accepting one withdraws it: 409 `INVITATION_SUPERSEDED`. **Notice to the
creator.** `INVITE_LINK_JOINED` + ALERT, grouped («Juan y 3 más»); coming back replaces it silently.

**Preview.** `GET /invite-links/{token}`: inviter's `display_name` (null if inactive), target name,
date, course, format, free places, `state` (`OPEN`, `CLOSED` — also for a removed signed-in viewer
—, `FULL`), `reserved_slots`, canonical token; revoked: only `target_kind`, `REVOKED`; bad id: 404.
**A private tournament by id** (card, schedule, draft...) is only for its organiser, an admin, an
approved or invited enrolment (a request alone: no) or a live invitation (sent after any removal);
others get the 404 of a missing one. **Listings** (`GET /competitions`, mine) apply it once, in
batch; a request alone is `limited: true` (discriminator; name, `organizer_name`, dates, type,
status, `my_enrollment_id` to cancel it). **`/summary`** stays public (expired token: 401; no
token, terms or a DB failure: visitor); of a private one, without that rule, a request or the
friends' key, only `visibility`, `tournament_type`, `has_teams`, `status`. Played results keep
their rule (403, key; inside = APPROVED), enrolment lists their scope: both differ on purpose.
**WhatsApp card.** Crawlers on `www…/i/*` get `GET /invite-links/{token}/card` (escaped, CSP).

**Limits.** Preview, join, claim: public limiter per user (per network for visitors, BE #466);
rotate, approval: 10/min and 100/day per user; card, per token. Token over 64 chars: 404 or generic
card. Create+rotate: 100 rows per user per 24 h (429 `INVITE_LINK_LIMIT_REACHED`). Tokens never
reach logs (`[token]`). Account deletion revokes the creator's links (ADR-059).

**Reserved slots (quick match).** The creator reserves «Juan» as a guest marked `reserved_for_link`
(first name enough; also when creating and starting at once; names cleaned like a tournament's). The
preview lists unclaimed ones as `reserved_slots` («Juan P.») while claimable: pending, in progress
or up to 48 h after finishing (own window; `slots_claimable_until`, null without slots), one clock
read per request. `POST /invite-links/{token}/claim {participant_id}` (join's gates; a tournament
link is `CLOSED`; pending, 400 `HANDICAP_REQUIRED` in a handicap stroke play if neither slot nor
account has one, `GENDER_REQUIRED` if the slot has no tees) turns the guest into the account under
the match's row lock: same place, team and tees, scores moved in one UPDATE, a started match keeps
its frozen index (pending: his own, else the slot's) and he scores only himself (finished: from its
reopening). **Offline queue** (`annotated_at`: zone, 2000–2100; phone vs server clock): a score
to the slot's old id from its scorer, after the previous release and up to `claimed_at`, lands on
him; his own (if he scored) from `claimed_at` to a release, on the slot. Only within 6 h of the
change, not before `started_at`, up to the last scored hole then + 1, **only filling an empty hole**
(else 200: the existing score by proxy, no data to the released); a proxy score to a freed slot from
before its release doesn't overwrite. Logged (ids); «recorded by» may be gone; leaving loses it. 409
`SLOT_TAKEN` / `ALREADY_PLAYING`. After finishing, once committed: his result and achievements only
for him (match's date, no ALERT, if he still holds the slot); the others' results rewritten.
The creator gets `INVITE_LINK_SLOT_CLAIMED` (grouped; rings after finishing too; replaces and is
replaced by `INVITE_LINK_JOINED`). He **releases** it (`.../participants/{id}/release`, same
window): the guest returns with the scores, the claimer is `removed_by_creator`, his publications
withdrawn, the others' results rewritten. Leaving or a removal brings the slot back.

## Consequences

- Sign-up keeps ADR-048; a leaked link lets strangers in until revoked. **Rollback**: an older API
  cannot read a guest without `last_name` (a slot with first name only).
