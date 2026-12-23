# ADR-070: Confirm Your Federation Record (RFEG)

**Status:** Proposed
**Date:** December 23, 2026
**Version:** Unreleased
**Context:** a player the RFEG search returns but the app never matched; OWASP A01, A04
**Related:** ADR-063 (badge: the missing handicap), the RFEG lookup (BE #268, #340)

---

## Context

The handicap of a Spanish player comes from the RFEG search. The app only accepted the record
whose name was **identical** to the account name (accents and case aside). A player whose record
carries a second given name, or whose account writes a hyphenated surname, was never found, even
though the federation returned their record in the same response. Nothing stable was stored:
every lookup depended on the name again.

Relaxing the automatic match was rejected: the matched handicap is stored without anyone
confirming it (sign-in, competition refresh, match generation) and feeds the stroke allocation, so
matching a namesake would silently spread to the matches.

## Decision

Decided by the owner on 23 Dec 2026, with options:

1. **The player confirms their record.** No record is ever assigned without confirmation, except
   the identical-name match that already existed.
2. **Only compatible records are offered**: every word of the account name is in the record name
   (hyphen = space, accents ignored, `ñ` kept, order ignored, counted with repetitions, at least
   two words). The rule lives in the domain (`nombre_federativo.es_compatible`).
3. **The licence is the stable key.** `users.rfeg_licence` (nullable, no unique index: the same
   licence may be on two accounts, e.g. a Google account and an email one). Measured on 23 Dec
   2026: the RFEG search finds a record by its licence, whole or number only, as a single result.
4. **Changing the account name keeps the record.** The player can drop it («Not me»).
5. **One lookup rule for every caller** (`consulta_del_handicap.handicap_federativo`): with a
   confirmed licence, by licence; without it, by identical name. Registration, the sign-in
   refresh, the profile button, the admin bulk update and the competition refresh all use it.

6. **A sticky notice, «Confirm your federation record».** `users.rfeg_notice`: `PENDING` when
   the RFEG **answers** and does not have the player (never when it does not respond), only for
   Spanish accounts. It is cleared when the RFEG finds them or they confirm a record.
   **«I am not federated»** sets `NOT_FEDERATED`: an automatic refresh no longer turns it on (an
   unfederated player would carry it forever); it comes back only if they change their name or
   country, or press «Update from RFEG» themselves and are still not found. The user carries
   `rfeg_record_pending`, and it counts **once** in the badge together with a missing handicap
   (`User.handicap_pide_atencion`, ADR-063). No Activity entry. The competition refresh clears
   it when found but never sets it: that pass must not overwrite the profile from a stale copy,
   and the competition already has its own notice.

   «The RFEG has them» has **three** answers, not two: a confirmed record without a readable
   handicap is *found*, so it does not set the notice. A confirmed record that the RFEG stops
   returning does. When an admin runs the update for someone else, `NOT_FEDERATED` is respected.

**Routes** (session, own account only):

- `GET /api/v1/handicaps/rfeg-candidates` (10/hour) → `{candidates: [{licence, full_name, club,
  federation, handicap}]}`; empty outside Spain.
- `POST /api/v1/handicaps/rfeg-record` `{licence}` (5/hour) → the user. The API **asks the RFEG
  again** and only accepts a licence that is still among the compatible records; the stored
  handicap is the one of that answer, never one sent by the client. Otherwise 400.
- `DELETE /api/v1/handicaps/rfeg-record` → the user, without the record; the handicap stays.
- `POST /api/v1/handicaps/not-federated` → the user, with the notice off.

`rfeg_licence` is part of the user returned to its owner. Deleting the account clears it.

## Consequences

- `POST /handicaps/update` now **stores** the notice before answering 404 «not found» (it used
  to roll everything back): the 404 is raised after the transaction.
- With a confirmed record that the RFEG stops returning, the lookup answers «not found»: it does
  **not** fall back to the name, and the stored handicap and licence stay.
- A record whose handicap cannot be read can still be confirmed; the handicap is left untouched.
- **Accepted risk:** someone can take a name, confirm that record and change the name back; the
  record stays (decision 4). They could already type any handicap by hand, the RFEG search is
  public, and the real owner loses nothing: the same licence can be confirmed by two accounts.
- Leaving Spain turns the notice off but keeps the licence: back in Spain, nothing to confirm.
- Confirming asks the RFEG for **that licence** and checks the name is compatible, instead of
  searching the candidates again: the search returns ten, and a common name may not list theirs.
- What is read before the network call is never written after it: the refresh, the profile
  button, the admin bulk update and the confirmation ask the RFEG outside the transaction,
  re-read the row with a lock and drop the answer if the licence or the name is no longer the
  one asked about. Open: the competition refresh, which also clears the notice without
  sending the badge (it corrects itself at the next count).
- «Not me» keeps the handicap but clears its date, so the next refresh asks again by name.
- Whoever claims an unverified account with a verified identity does not inherit its record.
- `refresh-mine` answers `rfeg_record_pending`: it is the one that turns the notice on and off.
- A handicap outside the domain range (or NaN) is read as unreadable, and a record whose licence
  does not have the shape of one is not offered.
- The licence is personal data: the privacy policy names it (web).
- The licence lookup checks that the returned licence is **exactly** the one asked: the RFEG
  endpoint is a text search.

## Security (OWASP)

- **A01:** the four routes act on the session's own account; there is no user id in the request.
- **A03:** the licence is validated (6 to 20 letters or digits) before it is used as a query.
- **A04:** the client never chooses the handicap; the compatible check runs server side.
- **A09:** logs carry neither names, licences nor handicap values.
