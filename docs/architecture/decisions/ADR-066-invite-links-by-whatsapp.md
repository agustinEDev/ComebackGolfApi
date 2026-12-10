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

Golf groups organise themselves in WhatsApp. The owner decided (10 Dec 2026) that the creator of a
tournament or a quick match can invite with one button, and whoever taps the link signs up (or in)
and is **inside** at once. ADR-053 («no token in the link») still holds for email invitations; for
this separate link the owner chose the opposite: **a forwarded link also lets people in**.

## Decision

**One link per target** (module `invite_link`): `InviteLink(id, target_kind ∈ {COMPETITION,
QUICK_MATCH}, target_id, created_by, created_at, revoked_at)`, one live per target (partial unique
index). Only the target's creator gets it (`POST /invite-links`, get or create), rotates it
(`POST /invite-links/{id}/rotate`, a new live link even from a revoked one, only while the target is
still theirs) or revokes it (`POST /invite-links/{id}/revoke`, 204); others get 404
`INVITE_LINK_NOT_FOUND`. Create and rotate lock the creator's account first (the deletion boundary,
ADR-059) and then the target (advisory lock): one at a time per target, and a concurrent deletion
revokes what they create. Create, rotate, revoke and join log an audit line (ids only).

**Token without a stored secret.** URL `<first FRONTEND_URL>/i/{token}` (ADR-055), `token =
b64url(link_id) + "." + b64url(HMAC-SHA256(k, link_id)[:16])`, `k = HKDF(SECRET_KEY,
info="invite-links/v1")`, constant-time compare, canonical encoding only. A DB leak gives no working
tokens; **changing `SECRET_KEY` invalidates every link** (creators get a new one by asking again).

**Valid while the target is open**, one rule (`abierta_al_enlace`) for preview and join: a
competition `ACTIVE`, within its deadline, without teams formed nor the draft room open (the link
never undoes teams; invitations still do, B3); a quick match `PENDING`. Places follow the invitation
rules (`exigir_sitio`): `max_players` counting APPROVED, or with tee windows their quota (the
newcomer enters without a window); a quick match, its format's capacity. Decided under the target's
row lock with fresh reads: what the session read before locking (the card) is forgotten.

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

**Preview without a session.** `GET /invite-links/{token}`: the inviter's `display_name` (null if the
account is not active), target name, date (a quick match's in the inviter's time zone, Madrid by
default), course, format, free places (null with tee windows), state (`OPEN`, `CLOSED`, `FULL`) and
the canonical token. **A revoked link shows only `target_kind` and `REVOKED`.** Invalid MAC and
unknown id: the same 404.

**WhatsApp's card.** PRO's web is a Render Static Site: a Cloudflare Worker on `www…/i/*` (in the web
repo) sends crawlers to `GET /invite-links/{token}/card`, a tiny HTML page with Open Graph tags («Ana
te invita a Copa de Invierno», «Sáb 20 dic · La Reserva», the main site's brand image, the canonical
`og:url`), escaped, no script, strict CSP, no cache. Bad or revoked token: the generic card.

**Limits.** Preview and card: the public limiter, per network for visitors; **pending BE #466** (real
client IP) to count per visitor. Join: per user. Rotate: its own, 10/minute and 100/day per user.
Revoked rows are kept (enrolments and participants say which link brought them in), so **create and
rotate share one budget of new rows**: 100 per user in 24 h, counted under the account lock (429
`INVITE_LINK_LIMIT_REACHED`, the old link stays live). Getting the live link and revoking spend none.
**The token never reaches logs**: a filter on `uvicorn.access` and the Sentry hooks (URL, Referer,
message) replace it with `[token]`; audit lines carry ids only.

**Notice to the creator.** Activity `INVITE_LINK_JOINED` and an ALERT with the player as actor (a
block silences it), grouped per target: «Juan y 3 más». Leaving and coming back replaces the notice
without a new alert; a still pending alert moves to the new notice (`traslada_origenes`). The
creator's scope lock is taken before reading the old notice: two at once ring once. The quick match one opens the match page (`/quick-matches/{id}/scoring`).

**Account deletion.** Anonymising the creator's account revokes all their links in the same
transaction (ADR-059 order: the account first).

## Consequences

- Sign-up keeps ADR-048; the web carries the token in `sessionStorage` across sign-up, sign-in and
  verification.
- A link leaked outside the group lets strangers take free places until the creator revokes it:
  accepted by the owner; the creator sees and removes them.
- The app (phase 3) claims `/i/*`; until then the link opens the web.
