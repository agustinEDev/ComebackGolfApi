# ADR-059: Self-Service Account Deletion and Player Reports

**Status:** Accepted
**Date:** December 1, 2026 (deletion rule revised December 2, 2026)
**Version:** Unreleased
**Context:** Privacy (GDPR art. 17) and app-store requirements for in-app account deletion
and for reporting other users
**Related:** ADR-031 (RBAC), privacy policy section 9

---

## Context

Accounts were closed by writing to the app's mailbox. The stores require deleting the
account from inside the app and a way to report other users. A plain `DELETE FROM users`
cannot work: `competitions.creator_id` and `quick_matches.creator_id` are `ON DELETE
CASCADE` and would wipe other players' history, and hole scores and tee groups block it.

## Decision

### Deleting an account is anonymizing it

- `POST /users/me/delete` and `DELETE /admin/users/{id}` share one rule
  (`AnonimizaLaCuenta`): the row stays, as «Jugador eliminado» (`first_name` "Jugador",
  `last_name` "eliminado"), with a per-account placeholder email
  (`deleted-<id>@deleted.example`, a reserved domain that passes validation and never
  delivers), no password, alias, handicap, country, gender, avatar, pending email, codes or
  links, `share_activity` and `email_verified` off, `is_active` false and
  `users.anonymized_at` set. Nothing is deleted from `users`, so no cascade reaches others.
- In the same transaction, per-module adapters of one port (`IBorradorDeDatosPersonales`)
  delete the personal tables: refresh tokens, devices, Google accounts, password history,
  avatar uploads (user); friendships both ways, activity events and their withdrawn
  notices, player reports made or received, profile photos (social); invitations received,
  by id or by email (competition). They run before the row is anonymized (the email is
  still there). Terms acceptances stay, stamped `user_deleted_at` for the 3-year purge.
- Everything played stays under the anonymous account: hole scores, enrollments, matches,
  drafts, tee groups, envelopes, competitions and quick matches created, courses requested.
- It is refused only while the account is in something still in play: an enrollment that
  is not final (approved, requested, invited) or the organizer, captain or vice-captain
  role in a competition not `COMPLETED`/`CANCELLED`; a match of such a competition; a quick
  match not `COMPLETED`/`CANCELLED` it created or plays. 409
  `ACCOUNT_IN_ACTIVE_COMPETITION` with `blocking: [{type, id, name, role}]` (tournament
  name or quick match date, never other players' names). No email on refusal.
- The rule is read **with the user's row locked** (`FOR UPDATE`), in the transaction that
  anonymizes. An anonymized account is 404 for a second delete and 409 `ACCOUNT_ANONYMIZED`
  for reactivation or admin edits; search, autocomplete and profiles already hide inactive
  accounts.
- Response 200 `{"result": "deleted"}`; session cookies cleared. The user gets «Hemos
  eliminado tu cuenta» (results kept as «Jugador eliminado»); the mailbox gets the id and
  «anonimizada», with no reply-to. Emails go after the commit; if they fail, it stands.

### Pairing only active accounts

Match players are JSONB without a foreign key. Generating or reassigning matches takes `FOR
KEY SHARE` on the players' rows through the user repository on the same session
(`lock_for_pairing`) and accepts only accounts that exist, are active and not anonymized;
any other id is 409 `PLAYER_NO_LONGER_AVAILABLE` (fixed text, ids logged), on every path
(manual, automatic, envelopes, after the draft: the session records that block reason).
Deleting waits for a pairing in progress and vice versa. An admin-deactivated player in a
frozen team therefore blocks regenerating that round until the organizer replaces them.

### Confirmation

- The current password; accounts without one (Google only) ask `POST /users/me/deletion-code`
  for a 6-digit code by email. Only its **bcrypt** is stored, valid 15 minutes, voided after
  5 failures, single use. bcrypt runs outside the transaction (BE #283) and the hash is
  checked again with the row locked. A wrong password answers `CURRENT_PASSWORD_INCORRECT`
  and counts in the security counter shared with `PATCH /users/security`.
- **Administrators cannot delete themselves** (403): the app would be left without an owner.
- Every deletion goes to the security log, without email or name.

### Reporting a player

- `POST /users/{user_id}/report` stores the report in `player_reports` and emails the
  app's mailbox in **plain text** (ids, reported public name, reason, cleaned details). It
  lives in the **social** module, reaching the mailbox through its own port.
- At most **10 reports per reporter in 24 hours** (429 `REPORT_LIMIT_REACHED`). A repeat of
  the same pair within 24 hours is stored without a second notice only if an earlier one
  was sent. A failed notice is recorded (`notice_failed_at`). A missing or deactivated
  reported player, or one who blocked the reporter, answers the same 404 `USER_NOT_FOUND`.

## Alternatives Considered

- **Deactivate and suppress by hand** (first version of this ADR): leaves personal data for
  a month and a manual task; anonymizing does it at once.
- **Always delete, cascading everything**: would erase other players' competitions.
- **The code as SHA-256 like email links**: links carry 256 bits; 6 digits do not.

## Consequences

- Two migrations: `c4d8e2f6a1b3` (four columns on `users`: the deletion code and
  `anonymized_at`) and `d9f3b7a5c2e1` (`player_reports`).
- Anonymized accounts keep a row forever; they are told apart by `anonymized_at`.
- Reports have no admin screen yet: mailbox and table only.
