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

**Same table, no index swap.** A personal link stores its slot in `target_id` and its match in
the new `parent_target_id` (null for a group link); the entity still exposes `target_id` (the
match) and `personal_for` (the slot); a group link of a match (an older version may still
write one while deploying) is never returned as live. So the unique index of ADR-066 (one live link per
`target_id`) means one per target and one per slot, and **the old version keeps inserting with
its `ON CONFLICT` during Render's deploy**: no index to drop later. Plus `used_at` / `used_by`
(FK `ON DELETE SET NULL`, partial index). Token, signature, budget (100 new links a day), audit
lines and logs without tokens: as in ADR-066.

**Creating it.** `POST /invite-links {target_kind: QUICK_MATCH, target_id, personal_for}`, only
the match's creator, only for a free slot that can still be claimed (pending, in progress or
48 h after finishing); otherwise the same 404 `INVITE_LINK_NOT_FOUND`. Asking again gives the
same live link, also once used (`used_at`), so the web can tell. **The slot is created with a
tee** (422 without it, also when creating and starting at once): its playing handicap counts
from the start and the creator scores it as any guest until the guest comes in. Getting or
rotating it checks the slot again after the target's lock (rotating, also after the live
link's: a join in flight has ended), reading the match without committing; removing the slot
takes that same lock. A double tap waits for the link and, spent by the same user still
inside (reread without committing), answers `already_in`.

**Single use, atomic.** A chosen tee is checked first, locking nothing. Then the link row is
locked `FOR UPDATE`, **marked used and flushed before** the slot is claimed under the match's row
lock (ADR-066 rules: blocks with any player, removed by the creator, window, profile) with no
intermediate commit: the claim's commit carries both, and a failure undoes both. After that, the
preview says only `state: USED` (nothing about the match, as `REVOKED`; the card is the generic
one) and join gives 409 `INVITE_LINK_NOT_AVAILABLE` with `reason: ALREADY_USED`, except for
whoever spent it while still inside (`OPEN` / `already_in`). Leaving or being released does not
give it back. A slot no longer free answers `CLOSED`, as the preview; a player already in the
match, `ALREADY_PLAYING` (the preview too, with a session). **If it was not him**, the creator
releases him (ADR-066) and rotates the personal link (only for a free slot, else the same 404,
nothing spent): the old one is revoked, the new one is the same slot's; others are untouched.
**Removing the slot revokes its link** in the same transaction (port `IEnlacesDeLosHuecos`). Lock
order, everywhere: the target (advisory), then the link row, then the match row: removing the slot
(once the requester is checked) locks its link before the match, as joining does; no deadlock.
Reads on the way (the match card, its course) never commit, so no lock is released early.

**Choosing the tee on entering.** The preview of a personal link has `personal: true` and, while
it lets in, the slot's `tee_color` / `tee_gender`, to show it selected. `POST .../join` takes an
optional body `{tee_color, tee_gender}` (together or not at all). None, or the same: the slot's.
Another: **only before the match starts** (owner, 14 Dec 2026; the preview says `tee_editable`);
started or finished, 409 `TEE_LOCKED` and he plays with the slot's. It is checked (its own use
case) before locking the link and again under the match's lock, reading the course without
committing (422 `INVALID_TEE`, nothing spent). A tee with a tournament's group link: 422
`TEE_ONLY_WITH_PERSONAL_LINK`. Nothing computed is stored: his playing handicap and strokes
follow from the tee on read. The slot remembers the creator's tee
(`claimed_slot.tee_color/tee_gender`) and gets it back if the creator releases him. The gender
needed to play comes from the tee he plays with.

**Preview and card.** Common to group and personal links: inviter, target name, date, course,
format; a personal one has no free places and never names the slot. Revoked: only kind and
`REVOKED`. A slot from before ADR-067 may have no tee: `tee_color` null, the web asks for none.

**Tournaments.** Besides their group link, «invite someone by WhatsApp» is a **personal
invitation**: `POST /competitions/{id}/invitations/personal {invitee_name}` (organiser's rules,
deadline, places, hourly limits; no email, nor the email quota; `invitee_email` null and
`invitee_name`, migration `d4a6c8e0b2f4`). Its link is the personal link whose `personal_for` is
the invitation (open while it is pending). Joining binds it to whoever enters and accepts it with
the rules of every invitation; bound to someone else, `ALREADY_USED`. Accepting commits as it
goes, so the link is spent after it (the binding is what keeps others out); a failed acceptance
(no gender) leaves it bound to him and pending. No tee on entering (422). The organiser sees the
name; nothing of the invitee in the preview or the card.

**Notice.** The creator gets `INVITE_LINK_SLOT_CLAIMED` (Activity and ALERT, grouped, usual
budget): «Juan ha aceptado tu invitación por WhatsApp a tu partida en X» (or «a Copa»).
**Kept.** Team assignment for whoever joined a pairs match without a team (old data), the slot
window, the offline queue, release and its notices.

## Consequences

- No more impostor race in a group chat; one more link per guest (budget unchanged).
- Re-entering after leaving needs a new link from the creator.
- **Deploy and rollback:** the older API runs on the migrated table (it sees a personal link as
  a group link to an unknown target: 404). Rolling back, downgrade `c3e5a7b9d1f2` (it revokes
  the live personal links); the web goes back with it.
