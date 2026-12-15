# ADR-067: Personal Invite Links for Quick Matches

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

**Same link, one more column.** `invite_links.personal_for` (the slot's `participant_id`; null
for a group link) and `used_at` / `used_by` (FK `ON DELETE SET NULL`). Unique partial indexes:
one live group link per target, one live personal link per (target, slot); `ON CONFLICT`
repeats the predicate. Token, signature, budget (100 new links a day), account and target locks,
audit lines and logs without tokens: as in ADR-066.

**Creating it.** `POST /invite-links {target_kind: QUICK_MATCH, target_id, personal_for}`, only
the match's creator, only for a free slot that can still be claimed (pending, in progress or
48 h after finishing); otherwise the same 404 `INVITE_LINK_NOT_FOUND`. Asking again gives the
same live link, also once used (`used_at`), so the web can tell. **The slot is created with a
tee** (422 without it, also when creating and starting at once): its playing handicap counts
from the start and the creator scores it as any guest until the guest comes in.

**Single use.** The first who enters spends it: the link row is locked `FOR UPDATE`, the slot is
claimed under the match's row lock (ADR-066 rules: blocks with any player, removed by the creator,
window, profile), then the link is marked used. After that, the preview says `state: USED` and
join gives 409 `INVITE_LINK_NOT_AVAILABLE` with `reason: ALREADY_USED`, except for whoever spent
it while still inside (`OPEN` / `already_in`). Leaving or being released does not give it back.
A taken slot also answers `ALREADY_USED`; a player already in the match, `ALREADY_PLAYING`.
**If it was not him**, the creator releases him (ADR-066) and rotates the personal link: the old
one is revoked, the new one belongs to the same slot; other slots' links are untouched.

**Choosing the tee on entering.** The preview of a personal link has `personal: true` and, while
it lets in, the slot's `tee_color` / `tee_gender`, to show it selected. `POST .../join` takes an
optional body `{tee_color, tee_gender}` (together or not at all). None, or the same: the slot's.
Another: checked against the course before locking the match (422 `INVALID_TEE`, nothing spent)
and he plays with it, in any status. Nothing computed is stored: playing handicap, strokes per
hole, nets and standings of the holes already scored follow from the tee on read; a finished
match rewrites the published results as any claim does. The slot remembers the creator's tee
(`claimed_slot.tee_color/tee_gender`) and gets it back if the creator releases him. The gender
needed to play comes from the tee he plays with.

**Preview and card.** Common to group and personal links: inviter, target name, date, course,
format; a personal one has no free places and never names the slot. Revoked: only kind and
`REVOKED` (not even `personal`). The WhatsApp card is unchanged.

**Notice.** The creator gets `INVITE_LINK_SLOT_CLAIMED` (Activity and ALERT, grouped, with the
usual budget): «Juan ha aceptado tu invitación por WhatsApp a tu partida en X».

**Kept.** The team assignment for whoever joined a pairs match without a team (data from
ADR-066's group link); the slot window, the offline queue, release and its notices.

## Consequences

- No more impostor race in a group chat; one more link per guest (budget unchanged).
- Re-entering after leaving needs a new link from the creator.
- **Rollback:** downgrade `c3e5a7b9d1f2` first (it revokes the live personal links and brings
  back the old index, which an older API's `ON CONFLICT` needs); the web goes back with it.
