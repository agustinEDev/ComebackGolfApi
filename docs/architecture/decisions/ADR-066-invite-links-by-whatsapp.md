# ADR-066: Invite Links Shared by WhatsApp

**Status:** Proposed
**Date:** December 10, 2026
**Version:** Unreleased
**Context:** WhatsApp integration, phase 1 (tournaments and quick matches); OWASP A01, A04, A07
**Related:** ADR-053 (email invitations), ADR-045/048 (verification, enumeration), ADR-059, ADR-063,
ADR-055, ADR-038 / BE #466 (client IP)

## Context

Golf groups organise themselves in WhatsApp. The owner decided (10 Dec 2026) that the creator
invites with one button and whoever taps the link signs up and is **inside** at once. ADR-053 («no
token in the link») holds for email; here **a forwarded link also lets people in**.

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

**Valid while the target is open** (`abierta_al_enlace`, preview and join): a competition `ACTIVE`,
in its deadline, no teams formed nor draft room open (the link never undoes teams); a quick match
`PENDING`. Places as invitations (`exigir_sitio`); a quick match, its format's capacity. Decided
under the target's row lock with fresh reads (two for the last place see each other).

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
readmission, or an invitation sent after the removal (`removed_at`), clears it). **Notice to the
creator.** `INVITE_LINK_JOINED` + ALERT (player as actor), grouped («Juan y 3 más»); coming back
replaces it silently (a pending alert takes the new text); the creator's lock makes two ring once.

**Preview without a session.** `GET /invite-links/{token}`: the inviter's `display_name` (null if
inactive), target name, date, course, format, free places, `state` (`OPEN`, `CLOSED`, `FULL`),
`reserved_slots` and the canonical token. **Revoked: only `target_kind` and `REVOKED`.** Invalid MAC
and unknown id: the same 404. **A private tournament by id** (its card, schedule, courses, draft,
envelopes...) is only for its organiser, an admin, an approved or invited enrolment (a request
alone: no) or a pending invitation; others get the same 404 as a missing one, which hides its data,
not that it exists (the summary is public). Played results keep their rule (403, friends' key).
**WhatsApp's card.** A Worker on `www…/i/*` sends crawlers to `GET /invite-links/{token}/card`: Open
Graph («Ana te invita a Copa de Invierno», «Sáb 20 dic · La Reserva»), escaped, no script, strict
CSP, no cache; never by `state`, never naming slots. Bad or revoked token: the generic card.

**Limits.** Preview, join and claim: the public limiter, per user (per network for visitors,
**pending BE #466**), across all tokens; rotate and approval: 10/minute and 100/day per user across
links (fixed scopes: SlowAPI keys by URL); the card, per token (crawlers). A token over 64
characters: 404, or the generic card, never a 422 echoing it. Revoked rows are kept, so **create and
rotate share 100 new rows per user in 24 h** (account lock; 429 `INVITE_LINK_LIMIT_REACHED`). **The
token never reaches logs**: `uvicorn.access` and Sentry (URL, Referer, message) see `[token]`.
**Account deletion** revokes all the creator's links in the same transaction (ADR-059).

**Reserved slots (quick match).** The creator reserves «Juan» as a guest marked `reserved_for_link`
(first name enough; also when creating and starting at once; names cleaned like a tournament's). The
preview lists unclaimed ones as `reserved_slots` («Juan P.»: first name and initial) while
claimable: pending, in progress or up to 7x24 h after finishing (ADR-065), one clock read per
request. `POST /invite-links/{token}/claim {participant_id}` (join's gates; a tournament link is
`CLOSED`; pending, 400 `HANDICAP_REQUIRED` in a handicap stroke play if neither slot nor account has
one, and `GENDER_REQUIRED` if the slot has no tees) turns the guest into the account under the
match's row lock: same place, team and tees, its scores move in one UPDATE, a started match keeps
its frozen index (pending: his own, else the slot's) and he scores only himself (in a finished one,
from its reopening): the others keep whom they scored, minus him. 409 `SLOT_TAKEN` /
`ALREADY_PLAYING`. After finishing, once committed: his result and achievements only for him
(match's date, no ALERT, only if he still holds the slot); the others' results rewritten in place.
The creator gets `INVITE_LINK_SLOT_CLAIMED` (grouped; it rings also after finishing; it and
`INVITE_LINK_JOINED` replace each other). The creator **releases** it
(`.../participants/{id}/release`, same window): the guest returns with the scores, the claimer is
`removed_by_creator`, what was published for him is withdrawn and the others' results rewritten.
Leaving or a removal brings the slot back; only a removal marks him.

## Consequences

- Sign-up keeps ADR-048 (token in `sessionStorage`). A leaked link lets strangers in until revoked
  (accepted by the owner: the creator removes or releases them). The app (phase 3) claims `/i/*`.
- **Rollback**: an older API cannot read a guest without `last_name` (a slot with first name only).
