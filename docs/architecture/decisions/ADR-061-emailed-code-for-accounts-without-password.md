# ADR-061: Emailed Code for Accounts Without a Password

**Status:** Accepted
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Security - OWASP A07 (ASVS 5.0 V6.4, V7.5 reauthentication)
**Related:** ADR-059 (deletion code), ADR-060 (Sign in with Apple), ADR-062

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
  `POST /auth/reauthenticate` with `{"code"}` instead of `{"password"}` (exactly one; ASCII
  digits only) issues **the same mark**. The link and unlink routes only check the mark.
- **The deletion code mechanism (ADR-059), in its own slot** (`users.reauth_code_*`,
  migration `b8e4f2a6c9d1`): the bcrypt of the code (never the code), five failures void
  it, single use spent with the row locked after bcrypt ran outside the transaction, the
  same email layout, every attempt in the security counter of `PATCH /users/security`. It
  lasts **10 minutes**. Asking for, failing or spending one never touches a pending
  deletion code, and vice versa; what is hashed also carries its purpose
  (`reauthenticate:123456`; the deletion one stays the bare code, as in 2.85.0).
- **The email goes first, with the row locked**: the new code is sent and stored in one
  transaction holding the account row (concurrent requests queue: the last code stored is
  the last one sent), and only once the provider accepted it; if sending fails
  (`REAUTHENTICATION_CODE_NOT_SENT`, 502) the transaction rolls back and the previous code
  keeps working.
- Refusals: a password (`ACCOUNT_HAS_PASSWORD`, 409); an unverified email
  (`REAUTHENTICATION_NEEDS_VERIFIED_EMAIL`, 403); an account email that is the Apple relay
  address of a link whose forwarding Apple reported disabled (ADR-062): the code would never
  arrive (`REAUTHENTICATION_EMAIL_UNREACHABLE`, 409). A wrong, expired, used, replaced or
  voided code is `INVALID_REAUTHENTICATION_CODE` (400) and goes to the security log; a
  password set between the check and the lock refuses without spending the code; an account
  gone meanwhile is 401.
- The email (ES/EN, «Tu código de confirmación») never goes through Brevo: it is a secret.
  The code is never in the subject, the response or the logs.
- **Unlinking Google** follows Apple's rule: refused only when it is the only way in (no
  password and no other provider); before, an account without a password could never
  unlink it.
- **Apple-only accounts delete themselves** with the deletion code (ADR-059), which already
  served any account without a password; their Apple tokens are revoked after the deletion.

## Alternatives Considered

- **Sharing the deletion code's slot** (first version of this ADR): asking for one voided
  the other and a wrong-purpose attempt counted against it.
- **The same hash for both purposes**: a code asked for linking would delete the account.
- **Skipping the mark without a password** (the previous rule): the stolen-session gap above.

## Consequences

- This API ships together with the web's code flow: without it, accounts without a
  password can no longer link or unlink.
- An Apple-only account's email is often an Apple relay address: the code reaches it only
  once the sender domains are registered with Apple (ADR-060, before release).
