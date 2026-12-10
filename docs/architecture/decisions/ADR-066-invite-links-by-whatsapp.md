# ADR-066: Invite Links Shared by WhatsApp

**Status:** Proposed
**Date:** December 10, 2026
**Version:** Unreleased
**Context:** WhatsApp integration, phase 1 (tournaments and quick matches); OWASP A01, A04, A07
**Related:** ADR-053 (invitations from the signed-in inbox; it still governs email invitations),
ADR-045 / ADR-048 (verification and enumeration), ADR-059 (account deletion), ADR-063 (push),
ADR-055 (main site in links), ADR-038 / BE #466 (client IP)

---

## Context

Golf groups organise themselves in WhatsApp. The owner decided (10 Dec 2026) that the creator invites
with one button and whoever taps the link signs up (or in) and is **inside** at once. ADR-053 («no
token in the link») still holds for email; here **a forwarded link also lets people in**.

## Decision

**One link per target** (module `invite_link`): `InviteLink(id, target_kind ∈ {COMPETITION,
QUICK_MATCH}, target_id, created_by, created_at, revoked_at)`, one live per target (partial unique
index). Only the target's creator gets it (`POST /invite-links`, get or create), rotates it
(`POST /invite-links/{id}/rotate`, a new live link even from a revoked one, only while the target is
still theirs) or revokes it (`POST /invite-links/{id}/revoke`, 204); others get 404
`INVITE_LINK_NOT_FOUND`. Create and rotate lock the creator's account (ADR-059), then the target
(advisory lock). Create, rotate, revoke and join log an audit line (ids only).

**Token without a stored secret.** `<first FRONTEND_URL>/i/{token}` (ADR-055), `token = b64url(id) +
"." + b64url(HMAC-SHA256(HKDF(SECRET_KEY, "invite-links/v1"), id)[:16])`, constant-time, canonical
only. A DB leak gives no tokens; **changing `SECRET_KEY` invalidates every link**.

**Valid while the target is open**, one rule (`abierta_al_enlace`) for preview and join: a
competition `ACTIVE`, within its deadline, without teams formed nor the draft room open (the link
never undoes teams; invitations still do, B3); a quick match `PENDING`. Places follow the invitation
rules (`exigir_sitio`; with tee windows their quota, entering without one); a quick match, its
format's capacity. Decided under the target's row lock with fresh reads.

**Joining.** `POST /invite-links/{token}/join`, session + CSRF, **no verified email**. The link row is
re-read `FOR SHARE` in the joining transaction (rotate/revoke take it `FOR UPDATE`): revoking and
joining are ordered, joins do not wait for each other. Competition: accepting-an-invitation rules
(`entrada_aprobada`); a pending enrolment is approved, a pending invitation accepted, a closed
enrolment reused; already in → 200 `already_in`. Missing gender or handicap → 400 `GENDER_REQUIRED` /
`HANDICAP_REQUIRED`. Quick match: account participant, no friendship; in Fourball/Foursomes **without
a team**, which the creator assigns (`PUT /quick-matches/{id}/participants/{pid}/team`,
`team_pending`); the match cannot start until everyone has one (422 `PARTICIPANTS_WITHOUT_TEAM`).
Not possible → 409 `INVITE_LINK_NOT_AVAILABLE` with `reason`: `FULL`, `REVOKED`, `OWN_LINK` (the
creator's own link; the web opens the target) or `CLOSED`, which also covers, without saying why:
- a block, either way, with the creator; in a quick match, with **any account player already in**,
  checked inside the match's row lock (two players blocked with each other cannot both enter);
- a creator whose account is deactivated (reversible, so not `REVOKED`);
- **whoever the organiser removed or rejected** (`removed_by_organizer`), whose **invitation the
  organiser withdrew** (latest invitation CANCELLED, to their account or verified email), or whom
  the quick match creator removed (`removed_by_creator_ids`). Leaving on one's own does not count;
  only being readmitted (approved, a new invitation accepted, added again) clears it.
The enrolment or participant stores `joined_via_link_id`; the creator sees `joined_via_link`.

**Preview without a session.** `GET /invite-links/{token}`: the inviter's `display_name` (null if
inactive), target name, date (a match's in the inviter's zone), course, format, free places, state
(`OPEN`, `CLOSED`, `FULL`) and the canonical token. **Revoked: only `target_kind` and `REVOKED`.**
Invalid MAC and unknown id: the same 404.

**WhatsApp's card.** A Cloudflare Worker on `www…/i/*` (web repo) sends crawlers to `GET
/invite-links/{token}/card`: Open Graph tags («Ana te invita a Copa de Invierno», «Sáb 20 dic · La
Reserva»), escaped, no script, strict CSP, no cache. Bad or revoked token: the generic card.

**Limits.** Preview and card: the public limiter, per network for visitors (**pending BE #466**,
real client IP). Join and claim: per user. Rotate: 10/minute and 100/day per user. Revoked rows are
kept, so **create and rotate share 100 new rows per user in 24 h**, counted under the account lock
(429 `INVITE_LINK_LIMIT_REACHED`, the old link stays live).
**The token never reaches logs**: a filter on `uvicorn.access` and the Sentry hooks (URL, Referer,
message) replace it with `[token]`; audit lines carry ids only.

**Notice to the creator.** Activity `INVITE_LINK_JOINED` and an ALERT with the player as actor,
grouped per target: «Juan y 3 más». Coming back replaces it without a new alert (a pending one moves,
`traslada_origenes`); the creator's lock makes two at once ring once.

**Reserved slots (quick match).** The creator reserves «Juan» as a guest marked
`reserved_for_link` (first name enough; it takes a place). The preview lists unclaimed ones
(`reserved_slots`) while claimable: pending, in progress or up to 7x24 h after finishing
(ADR-065's window); then `state` is `OPEN` even if full or started. `POST
/invite-links/{token}/claim {participant_id}` (join's gates; a tournament link is `CLOSED`) turns
the guest into the account under the match's row lock: same place, team and tees, its scores move
to the account, a started match keeps its frozen index (pending: his own, else the slot's) and he
scores himself; the guest is kept in `claimed_slot`. 409 `SLOT_TAKEN` / `ALREADY_PLAYING`. After
finishing, his result and achievements go out only for him, dated as the match's publication,
without ALERT. The creator gets `INVITE_LINK_SLOT_CLAIMED` («Juan ha ocupado su hueco…», grouped,
same anti-harassment rules; silent after finishing). The creator **releases** it (`POST
.../participants/{id}/release`, same window): the guest returns with the scores, the claimer is
`removed_by_creator` and his publications are withdrawn. Leaving (or a removal) brings the slot
back too; only a removal marks him.

**Account deletion** revokes all the creator's links in the same transaction (ADR-059).

## Consequences

- Sign-up keeps ADR-048; the web keeps the token in `sessionStorage` until the user is in.
- A leaked link lets strangers take free places (or claim slots) until revoked: accepted by the
  owner; the creator sees and removes (or releases) them. The app (phase 3) claims `/i/*`.
