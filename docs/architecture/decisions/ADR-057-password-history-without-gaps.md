# ADR-057: Password History Without Gaps

**Status:** Accepted
**Date:** November 30, 2026
**Version:** v2.83.0
**Context:** Security - OWASP A07 (ASVS 5.0 V6.2)
**Replaces:** ADR-029 (Password History)

---

## Context

ADR-029 (v1.13.0) stored the bcrypt hash of every new password and rejected a
change of password that matched one of the last 5. The pre-release battery on the
local Kubernetes cluster found two gaps, both already in production (v2.82.2):

1. **Password reset never checked the history.** `ResetPasswordUseCase` only saved
   the new hash, so "forgot password" let a user go back to any old password.
2. **The sign-up password never entered the history.** Only the *new* password of
   each change was stored, so on the first change a user could go back to the
   password chosen at sign-up.

## Decision

One set of rules for both entry points (security settings and password reset),
in `application/services/historial_de_contrasenas.py`:

- **The new password is compared with the current one and with the last 5 in the
  history**, without repeating a hash. The current one is usually the latest entry,
  so it is normally 5 different passwords, and 6 only when the current one is not
  in the history yet. A match is rejected with `PASSWORD_REUSED` (400), the code the
  clients translate. In security settings the current password was just verified,
  so it is compared in plain text, without another bcrypt.
- **On a change, the outgoing password enters the history if it is not already
  among the recent entries**, stored one microsecond before the new one so the
  ordering never puts it in front.
- The yearly purge stays as it was: entries older than a year go, except the 5 most
  recent (DB-F06).
- In password reset the check runs before the token is consumed: a rejected
  password leaves the link valid, so the user can pick another one with it.
- **After 3 rejections the link is spent** (counted in memory per link hash). Without
  a cap, anyone holding a valid link could use it for an hour as an oracle of the
  current and previous passwords, outside the login brake and at up to 6 bcrypt per
  try (security review of this change). Each try reserves its place before the bcrypt
  checks, so requests sent together cannot all get through. The third rejection
  answers `RESET_LINK_LOCKED`, so the client can say why a new link is needed. A try
  with no place left (it may be only tries still running) and the spent link answer
  `RESET_TOKEN_INVALID`.
- If the password changes while the reset is being checked (a security change at the
  same time), the link is spent and the reset is rejected: the new password was not
  compared with the one in place.

**No data migration.** Existing users are covered from their next change, because
their current password is checked directly and then saved as the outgoing one.

## Consequences

### Positive
- The rule holds on both paths, for new and existing accounts.
- No production data is touched; the change ships with a normal release.

### Negative
- Up to two history rows per change instead of one (the outgoing and the new).
- In password reset, one more bcrypt check (~250 ms) when the current password is
  not yet in the history; the duplicate check is skipped when it is.
- The rejection counter lives in memory: a deploy resets it, and it assumes one
  process (as the other in-memory caps).

### Neutral
- The 5-entry window now counts the current password, as it did in practice for
  any account whose current password came from a change.

## Alternatives Considered

- **Save the sign-up password and backfill every account with a migration.**
  Rejected: touches production data and still needs the reset fix.
- **Keep reset outside the rule** (a reset proves mailbox ownership). Rejected: the
  reuse risk is the same, and ASVS applies the rule to every password set.

## References

- Pre-release battery notes, 29 nov 2026 (`notas-del-coordinador.md`)
- ADR-024: Password Reset Security
- ADR-027: Account Lockout
