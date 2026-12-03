# ADR-062: Apple Server-to-Server Notifications

**Status:** Accepted
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Security - OWASP A01, A07, A08 (ASVS 5.0 V10)
**Related:** ADR-059 (deletion, lock order), ADR-060 (Sign in with Apple), ADR-061

---

## Context

Apple tells the app when a user stops or resumes forwarding from their private relay email,
revokes the app's consent or deletes their Apple ID, by POSTing a signed JWT to a URL set in
the Apple portal. App Review expects it handled before the iOS app ships.

## Decision

**The route.** `POST /api/v1/auth/apple/notifications`, JSON `{"payload": "<JWT>"}`. No
session and **CSRF-exempt** (exact path): Apple's signature authenticates it. 300 per
minute per network (Apple may send bursts, retries included, from a few IPs), `payload` up to 8192 characters (the body, 256 KB like any other), 404 while
Apple is off. Always **200** `{"status": "ok"}` for a valid notification, whatever it did.
To register after the release: `https://api.comebackgolf.com/api/v1/auth/apple/notifications`.

**The checks.** Apple's JWKS through the **same client as sign-in** (one per process, 24 h
cache; an unknown `kid` refetches at most once every **5 minutes**, so forged tokens cannot
make the API call Apple each time), **RS256 only**, issuer `https://appleid.apple.com`,
audience the bundle id (primary App ID) or the Services ID (also ours; Apple's documentation
is not explicit), `iat` required and not in the future, `exp` if present, 60 s margin.
`events` must carry a `sub` (≤ 255) and a `type` (`account-deleted` is read as
`account-delete`: Apple's docs use both). The event time is `event_time` (whole seconds, or
ms above 10^11), or the JWT's `iat` without a valid one. Else 400 `APPLE_NOTIFICATION_INVALID`.
What is temporary (the keys cannot be fetched or read, or the `kid` is unknown and they
cannot be fetched again yet, logged on its own line) is 503 `APPLE_NOTIFICATION_UNAVAILABLE`,
so Apple resends it; a forged `kid` gets the same 503 and does nothing.

**What it does** (owner decisions, 3 Dec 2026), in one transaction with the account then the
link locked (ADR-059 order), the link read again after the locks:

- `consent-revoked`, and `account-delete` of an account with another way in: the link is
  removed, its tokens queued (revoked right after the commit) and every session closed;
  security log `APPLE UNLINKED`, `via` `apple_notification`; an email «Has dejado de usar
  Apple para entrar en Comeback Golf» saying how to get back in (password, Google, or
  «¿Olvidaste tu contraseña?», which sets one). Apple-only accounts stay, without a way in
  until that reset. A security notice: never through Brevo.
- `account-delete` of an account whose **only** way in was Apple (no password, no other
  provider; never an administrator): deleted **exactly like its owner deleting it**
  (ADR-059: anonymized, `deleted_via_apple` in the security log, «Hemos eliminado tu
  cuenta», the mailbox notice, revocations), without the email above. If something still in
  play holds it, the link is removed, sessions closed, no email, and
  `users.apple_deletion_requested_at` set: the Apple revocation job checks ALL of them
  (paged by id) once a day per process (if it or any account fails: again 5 and 30 minutes
  later, then one Sentry warning with the count, retried alone if it fails; after-commit
  steps never stop it), deletes
  each when nothing holds it; one with a password or any link now (even a new Apple ID:
  the old link was removed) or an administrator is kept and unmarked.
- `email-disabled` / `email-enabled`: recorded on the link (`email_relay_disabled_at`,
  `email_relay_event_at`); only an event strictly newer than the last recorded one counts.
- An unknown `type` or `sub`, or an event from before the link's second (`event_time <
  created_at` truncated to the second, as Apple sends whole seconds;
  a replay, or the event of a link already removed and made again): nothing.
- Idempotent; neither the payload, the `sub` nor the email are logged.

## Alternatives Considered

- **Always deleting on `account-delete`**: an account with a password or Google is still
  usable and the owner can delete it.
- **Storing `jti` to drop replays**: the event-time rules and idempotence already cover them.

## Consequences

- Migration `b8e4f2a6c9d1`, additive: the relay columns, the code slot of ADR-061 and the
  pending deletion. Nothing reads the relay flag yet besides ADR-061's unreachable check.
