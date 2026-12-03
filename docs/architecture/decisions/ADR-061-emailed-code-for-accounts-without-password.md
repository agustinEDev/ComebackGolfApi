# ADR-061: Emailed Code for Accounts Without a Password

**Status:** Accepted
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Security - OWASP A07 (ASVS 5.0 V6.4, V7.5 reauthentication)
**Related:** ADR-059 (deletion code), ADR-060 (Sign in with Apple)

---

## Context

Linking or unlinking a provider needs the 5-minute mark of `POST /auth/reauthenticate`, but
only accounts with a password could get it: accounts that sign in only with Google or Apple
linked and unlinked providers with the session alone, so a stolen session could add its own
Google or Apple and keep it after the owner recovered the account. Apple-only accounts also
had to be able to delete themselves (App Store).

## Decision

Owner decisions (3 Dec 2026):

- **Every account needs the mark** to link or unlink Google or Apple. With a password, as
  before. Without one, a 6-digit code sent to the account's verified email:
  `POST /auth/reauthenticate/code` (session, CSRF, 3 per hour per user) sends it, and
  `POST /auth/reauthenticate` with `{"code"}` instead of `{"password"}` (exactly one) issues
  **the same mark**. The link and unlink routes did not change: they only check the mark.
- **The deletion code mechanism (ADR-059), reused**: the same slot in `users`
  (`deletion_code_*`), the bcrypt of the code (never the code), the five-failure void, the
  single use spent with the row locked after bcrypt ran outside the transaction, the same
  email layout, the security counter of `PATCH /users/security` for every attempt. It lasts
  **10 minutes** (deletion: 15). No migration.
- **A code only works for what it was asked for**: what is hashed carries its purpose in
  front (`reauthenticate:123456`); the deletion one stays the bare code, as in 2.85.0, so
  codes already sent keep working. Asking for one voids the other (one slot).
- The account must have no password (`ACCOUNT_HAS_PASSWORD` otherwise, 409) and a verified
  email (`REAUTHENTICATION_NEEDS_VERIFIED_EMAIL`, 403). A wrong, expired, used, replaced or
  voided code is `INVALID_REAUTHENTICATION_CODE` (400) and goes to the security log; a
  password set between the check and the lock refuses without spending the code.
- The email (ES/EN, «Tu código de confirmación») never goes through Brevo: it is a secret.
  The code is never in the subject, the response or the logs.
- **Unlinking Google** follows Apple's rule: refused only when it is the only way in (no
  password and no other provider); before, an account without a password could never
  unlink it.
- **Apple-only accounts delete themselves** with the deletion code (ADR-059), which already
  served any account without a password; their Apple tokens are revoked after the deletion
  (ADR-060).

## Alternatives Considered

- **New columns for a second code**: more migration and duplicated rules for a slot that
  is never needed for both things at once.
- **The same hash for both purposes**: a code asked for linking would delete the account.
- **Skipping the mark without a password** (the previous rule): the stolen-session gap above.

## Consequences

- Clients without a password ask for the code before linking or unlinking; on
  `REAUTHENTICATION_REQUIRED` they confirm again.
- An Apple-only account's email is often an Apple relay address: the code reaches it only
  once the sender domains are registered with Apple (ADR-060, before release).
