# ADR-059: Self-Service Account Deletion and Player Reports

**Status:** Accepted
**Date:** December 1, 2026
**Version:** Unreleased
**Context:** Privacy (GDPR art. 17) and app-store requirements for in-app account deletion
and for reporting other users
**Related:** ADR-031 (RBAC), privacy policy section 9

---

## Context

Until now an account was closed by writing to the app's mailbox: the owner deactivated it
from the admin panel and removed the rest by hand within a month, as the privacy policy
says. The stores require deleting the account from inside the app and a way to report
other users. The admin panel already had both halves of the rule: `AdminDeleteUserUseCase`
refuses to delete an account with activity others depend on (competitions or quick
matches created, hole scores, tee groups, live drafts, requested courses) and
`AdminSetUserActiveUseCase` deactivates and revokes every session.

## Decision

### Deleting your own account

- `POST /users/me/delete` decides by itself, with **the admin's rule, not a copy of it**:
  the activity check moved to `application/services/actividad_de_la_cuenta.py`, used by
  both paths, together with the purge of quick matches trashed by everyone.
  The rule now also counts an approved enrollment, or a match pairing
  (`team_a_players`/`team_b_players`), in a competition that is not
  `COMPLETED`/`CANCELLED`, even before any hole score: deleting would leave a gap in
  teams or a pairing with a player who does not exist. The admin delete blocks on them too.
  - No such activity: the account is deleted now (`deleted`). If the delete still hits a
    foreign key the rule did not know, the transaction is undone and the account is
    deactivated instead (no 500).
  - With it: deactivated now, sessions revoked and `users.deletion_requested_at` set
    (cleared on reactivation) in one transaction (`deactivated`). The mailbox gets the id
    and the reasons; a failed notice is logged as an ERROR with the id only.
  - The activity is read **with the user's row locked** (`FOR UPDATE`), in the
    transaction that deletes or deactivates; the admin delete too (409 on a late foreign
    key). Pairings are JSONB without a foreign key, so generating or reassigning matches
    takes `FOR KEY SHARE` on its players' accounts first, through the user repository on
    the same session (`lock_for_pairing`; no `users` SQL in competition), and refuses one
    that no longer exists (409 `PLAYER_NO_LONGER_AVAILABLE`, with the ids). A deactivated
    account still pairs: it stays in frozen teams. One waits for the other.
- **Confirmation**: the current password; accounts without one (Google only) ask
  `POST /users/me/deletion-code` for a 6-digit code by email. Only its **bcrypt** is stored
  (a SHA-256 of a million values is reversed at once, and CodeQL flags it), valid 15 minutes,
  voided after 5 failures, single use. bcrypt runs outside the transaction (BE #283) and
  the hash is checked again with the row locked; a password set in between rejects it.
- **Administrators cannot delete themselves** (403): the app would be left without an owner.
- A wrong password answers the usual `CURRENT_PASSWORD_INCORRECT` and counts in the
  per-user security counter shared with `PATCH /users/security`; it goes to the security
  log as a failed security change.
- Session cookies are cleared in the response. Emails (to the user and to the app's
  mailbox) are sent after the database work; if they fail, the deletion stands. The
  mailbox notice of a `deleted` account carries no reply-to: its email is not kept.
- Every closure goes to the security log (`AccountDeletedByOwnerAuditEvent`: CRITICAL if
  deleted, HIGH if deactivated), without email or name.

### Reporting a player

- `POST /users/{user_id}/report` stores the report in `player_reports` and emails the
  app's mailbox in **plain text** (reporter id and email, reported id and public name,
  reason, details without control characters). The reported player is not told anything.
- It lives in the **social** module, not in support: it is a relation between two players,
  like friendship and blocking, and needs the social unit of work (the daily cap is
  counted with the reporter's reports locked) and both players' records. Support had no
  persistence. The mailbox is the only thing shared, and both modules reach it through
  their own port, fulfilled by the contact form's `ContactMailer` in the composition root.
- At most **10 reports per reporter in 24 hours** (429 `REPORT_LIMIT_REACHED`). A report
  of the same pair within 24 hours is stored without a second notice if an earlier one was
  **sent**, or is **pending** (under 5 minutes, neither sent, failed nor skipped: two at
  once send one). A **failed** notice (`notice_failed_at`) or a report **skipped** as a
  duplicate (`notice_skipped`) never suppresses the next. Recording the outcome cannot
  turn a stored report into a 500. Details lose
  control characters (NUL included) before the insert. If either account is deleted just
  before the insert, the named foreign key tells which: 404 or 401, never 500.
- A missing or deactivated reported player, or one who has blocked the reporter, answers
  the same 404 `USER_NOT_FOUND` (it reveals neither). A reporter whose account is gone
  mid-request answers 401, like a session without an account.
- The notice shows the reason in Spanish and flags the reporter's (unverified) address.

## Alternatives Considered

- **Always deactivate and delete by hand**: what we had; the stores want deletion now.
- **Always delete, cascading everything**: would erase other players' competitions.
- **The code as SHA-256 like email links**: links carry 256 bits; 6 digits do not.

## Consequences

- Two migrations: `c4d8e2f6a1b3` (four columns on `users`, `deletion_requested_at`
  included) and `d9f3b7a5c2e1` (`player_reports`, both foreign keys `ON DELETE CASCADE`,
  indexes on `(reporter_id, created_at)` and `reported_id`).
- `AdminDeleteUserUseCase` shares the rule, so it now also refuses accounts enrolled in a
  live competition or paired in a match (409, deactivate instead).
- The manual suppression after a `deactivated` closure is still a task for the owner:
  `SELECT id FROM users WHERE deletion_requested_at IS NOT NULL` lists what is pending.
- Reports have no admin screen yet: mailbox and table only.
