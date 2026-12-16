# ADR-067: Personal Invite Links (Quick Matches and Tournaments)

**Status:** Accepted
**Date:** December 14, 2026
**Version:** Unreleased
**Context:** WhatsApp integration redesigned after trying it on an iPhone; OWASP A01, A04, A07
**Supersedes:** the quick-match part of ADR-066 (its group link, the `reserved_slots` list
of the preview, «¿Eres Juan?» and `POST /invite-links/{token}/claim`). The rest of ADR-066
(tournament links, token, approval, card, limits, the slot window and offline queue) holds.
**Related:** ADR-066, ADR-059, ADR-038 / BE #466

## Context

The owner tried the group link of a quick match on his iPhone: «too complicated». Whoever
opened it had to pick «am I Juan?» among the slots, and anyone in the group chat could take
anyone's place. Inviting one by one is what people do in WhatsApp anyway.

## Decision

**A quick match has no group link.** Each guest invited by WhatsApp is a reserved slot (guest
`reserved_for_link`, first name enough) with **its own personal link**. Asking for a group link
of a quick match (`POST /invite-links` without `personal_for`) or rotating an old one gives 422
`GROUP_LINK_NOT_FOR_QUICK_MATCH`; the old ones are revoked by migration `c3e5a7b9d1f2`, and the
entity never treats one as live. Friends are still added directly; a guest still by hand.

**Same table, no index swap.** A personal link stores its slot in `target_id` and its match in the
new `parent_target_id` (null for a group link); the entity exposes `target_id` (the match) and
`personal_for` (the slot); a group link of a match is never live. The unique index of ADR-066 (one
live link per `target_id`) means one per target and per slot, and **the old version keeps inserting
with its `ON CONFLICT` during the deploy**. Plus `used_at` / `used_by` (FK `ON DELETE SET NULL`,
partial index). Token, signature, budget, audit and logs: as in ADR-066.

**Creating it.** `POST /invite-links {target_kind: QUICK_MATCH, target_id, personal_for}`, only the
creator, only for a free slot that can still be claimed (pending, in progress or 48 h after
finishing); else the same 404. Asking again gives the same live link, also once used (`used_at`).
**A slot has a tee** (422 without it): its playing handicap counts from the start. Getting or
rotating it rechecks the slot after the target's lock (rotating, also after the live link's),
reading the match without committing; removing the slot takes that lock. A double tap waits for the
link and, spent by the same user still inside, answers `already_in`.

**Single use, atomic.** The link row is locked `FOR UPDATE`, **marked used and flushed before** the
slot is claimed under the match's row lock (ADR-066 rules) with no intermediate commit: one commit
carries both. After that the preview says only `USED` (as `REVOKED`) and join gives 409
`ALREADY_USED`, except for whoever spent it while still inside (`OPEN` / `already_in`); leaving or
being released does not give it back. A slot no longer free: `CLOSED`; a player already in:
`ALREADY_PLAYING` (preview too). **If it was not him**, the creator releases him and rotates the
link of the free slot (creator-only `slot_id`), which stays `released` (creator-only, while
claimable; group-era slots too) until claimed; early claimers self-score. **Removing the slot
revokes its link** in the same transaction (port `IEnlacesDeLosHuecos`). Lock order, everywhere:
the target (advisory), the link row, the match row, then accounts; reads on the way never commit.

**The tee is fixed** (owner, 15 Dec 2026): the creator's, also on joining (no join body); the
preview shows it, the gender to play comes from it, and a released slot gets it back.

**From the wizard, in one tap** (15 Dec 2026). Opening «Add by WhatsApp» saves the match pending
with `POST /quick-matches {quick_match_id, from_wizard: true}` (idempotent even when two cross;
`from_wizard` is set only here, migration `e5b7d9f1a3c6`) and a slot `POST .../participants/slot
{participant_id, team?}` (web id, not an account; 201, a retry 200; a late retry of a removed or
claimed slot changes nothing), then gets its link: the URL is ready before «Add and send» sets
`PATCH .../participants/{id}/slot {first_name, last_name?, tee_color, tee_gender?, team?}`. Slots
only in the wizard's match (else 409 `QUICK_MATCH_NOT_FROM_WIZARD`). Until confirmed the link is
`CLOSED` and the match cannot start (409 `SLOT_NOT_CONFIRMED`); closing the form removes the slot
(link revoked). The wizard's match is not in «My matches» until it starts. «Confirm and start»:
`POST /quick-matches/start` with its id adds the roster (a friend already in by link is skipped; a
friend with a block with someone already in: 409 `PLAYERS_BLOCKED`, generic, as when adding a
friend) and starts it; other course, format, allowance, mode or creator tee: 409
`PENDING_SETTINGS_CHANGED`; another pending match with that id is returned untouched. «Cancel»:
`DELETE /quick-matches/{id}` (the wizard's only): links locked first and revoked, its Activity and
every «joined by WhatsApp» notice of it forgotten (a late one is not published), then deleted (no
notice to who joined: there is no «cancelled» one). Abandoned, the hourly closing deletes it so 24
h after creation; other pending matches keep 7 days.

**Preview and card.** Common to group and personal links: inviter, target name, date, course,
format; a personal one has no free places and never names the slot. Revoked: only kind and
`REVOKED`. A slot from before ADR-067 may have no tee: `tee_color` null, the web asks for none.

**Tournaments.** Besides the group link, a **personal invitation**: `POST
/competitions/{id}/invitations/personal {invitee_name}` (creator only; usual limits, no email nor
quota; `invitee_email` null, migration `d4a6c8e0b2f4`); its link has it as `personal_for`. Unbound,
join checks expiry, state, deadline, enrolled (`ALREADY_PLAYING`), removed after it and profile
(400); then binds and accepts it; any failure (or rejecting him meanwhile) unbinds it. Spent after;
the enrolment keeps it. Bound to another, `ALREADY_USED`. Used and still enrolled: `OPEN`,
`already_in`; gone, `CLOSED`. Preview as accepting an invitation (teams undone if no matches; draft
closes; `NO_ROOM`: `FULL`). Cancelling revokes its link. No tee.

**Notice.** The creator gets `INVITE_LINK_SLOT_CLAIMED` (Activity and ALERT, grouped, usual
budget): «Juan ha aceptado tu invitación por WhatsApp a tu partida en X» (or «a Copa»).

**Kept.** Pairs joiners' teams (old data), slot window, offline queue, release and its notices.

## Consequences

- No impostor race in a group chat; a link per guest; re-entering needs a new one.
- **Deploy and rollback:** the older API runs on the migrated tables (a personal link: 404; an
  invitation without email would give 500, but none exists before the web that creates them).
  Rolling back, downgrade `e5b7d9f1a3c6` (it DELETES the wizard's pending matches and any with a
  prepared slot, which the old API cannot read: links revoked, notices forgotten), `d4a6c8e0b2f4`
  (it DELETES all personal invitations, accepted too) and `c3e5a7b9d1f2` (it revokes live personal
  links); the web goes back with it.
