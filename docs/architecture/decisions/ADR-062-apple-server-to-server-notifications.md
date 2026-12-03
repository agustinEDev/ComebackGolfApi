# ADR-062: Apple Server-to-Server Notifications

**Status:** Accepted
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Security - OWASP A01, A07, A08 (ASVS 5.0 V10)
**Related:** ADR-059 (lock order), ADR-060 (Sign in with Apple), ADR-061

---

## Context

Apple tells the app when a user stops or resumes forwarding from their private relay email,
revokes the app's consent or deletes their Apple ID, by POSTing a signed JWT to a URL set in
the Apple portal. App Review expects it handled before the iOS app ships.

## Decision

**The route.** `POST /api/v1/auth/apple/notifications`, JSON `{"payload": "<JWT>"}`. No
session and **CSRF-exempt** (exact path, like the other Apple returns): what authenticates it
is Apple's signature. 60 per minute per network, `payload` up to 8192 characters (the body,
256 KB like any other), 404 while Apple is off. To register after the release:
`https://api.comebackgolf.com/api/v1/auth/apple/notifications`.

**The checks** (`LectorDeAvisosDeApple`): Apple's JWKS (the cached client of the sign-in),
**RS256 only**, issuer `https://appleid.apple.com`, audience the bundle id (Apple sends them
for the primary App ID) or the Services ID (ours too; its documentation is not explicit),
`iat` required and not in the future, `exp` if present, 60 s margin. `events` (JSON text, or
an object) must carry a `sub` (≤ 255) and a `type`; `event_time` in seconds (or ms, taken as
such above 10^11). Anything else: 400 `APPLE_NOTIFICATION_INVALID`.

**What it does** (owner decisions, 3 Dec 2026):

- `consent-revoked` and `account-delete`: in one transaction, the account then the link
  locked (ADR-059 order), the link removed, its tokens queued for revocation and every
  session of the account closed (devices and refresh tokens). After the commit, the security
  log (`APPLE UNLINKED`, `via` `apple_notification`) and the immediate revoke (Apple answers
  200 for a token already dead). The account is **never deleted**: if Apple was its only way
  in, it stays without one until «Forgot password» sets a password. No email.
- `email-disabled` / `email-enabled`: recorded on the link (`email_relay_disabled_at`, the
  event time; an enable older than the disable does not undo it). No email.
- An unknown `type` or `sub`, or an event older than the link (`event_time < created_at`:
  a replay, or the event of a link already removed and made again): nothing.
- **Idempotent**: the same notification twice leaves the same state; the link is read again
  after the locks, so two at once remove it once.
- Always **200** `{"status": "ok"}` for a valid notification, whatever it did: Apple stops
  retrying and the answer tells nothing about which `sub` exists.
- Neither the payload, the `sub` nor the email are logged; only the type and the outcome.

## Alternatives Considered

- **Deleting the account on `account-delete`**: other players' history and the 409 rules of
  ADR-059 would be skipped; the owner can still delete it.
- **Emailing the user**: the relay address may no longer forward; left out on purpose.
- **Storing `jti` to drop replays**: the event-time rule and idempotence already cover them.

## Consequences

- Migration `b8e4f2a6c9d1` (`user_oauth_accounts.email_relay_disabled_at`), additive.
- Nothing reads the relay flag yet: it is there for a later decision on emails.
