# ADR-060: Sign in with Apple

**Status:** Accepted
**Date:** December 2, 2026
**Version:** Unreleased
**Context:** Security - OWASP A02, A07 (ASVS 5.0 V10, V11)
**Related:** ADR-055/056 (one address per site), ADR-058, ADR-059, ADR-061, ADR-062

---

## Context

The iOS app must offer «Sign in with Apple» next to Google (guideline 4.8), and Apple
requires revoking the user's token when the account is deleted. The OAuth sign-in was made
provider-agnostic first (`IdentidadExterna`, `ResuelveLaCuentaExterna`, `EmiteLaSesion`).

## Decision

**Same rules as Google, Apple as a second `OAuthProvider`.** Link by provider and `sub`;
without a link, only a *verified* email auto-links (claiming an unverified account like
Google) or creates one. Owner decisions (2 Dec 2026): native sheet on iOS, auto-link by
verified email, the Apple button above Google and the same size.

**Flows.** Web, PWA and the Android app use the Services ID with `response_mode=form_post`:
Apple POSTs to `/api/v1/auth/apple/callback` (or `/apple/app-callback`), CSRF-exempt, which
checks the state shape (`(login|link):<32 hex>`, `.app` only and always on the app return),
caps every field, seals the code (and the name, first time) in a **return ticket** and
always answers 303 (no-store, no-referrer) to the front of that site, with the ticket or an
`error` (`user_cancelled_authorize` or `generic`). The front posts the ticket and its raw
nonce to `/apple` or `/apple/link`; the iOS sheet posts its code to `/apple/native` or
`/apple/native/link` (bundle id as client). Unlink is `DELETE /apple/unlink`. Link and
unlink spend the 5-minute mark of `/auth/reauthenticate` (the password, or without one the
emailed code: ADR-061; path `/api/v1/auth`; any valid one among duplicate cookies; `aud`
still `google-link`); unlink needs another way in. Apple off: 404 for a well-formed request (malformed may get 422). The name only counts at
sign-up and only if valid; without one the answer says `name_missing`. The return is a
public sealing service, harmless: redeeming a ticket needs Apple and the nonce.

**Exchange and checks** (`AppleSignInService`):

- Client secret: JWT ES256 with the `.p8` key (`kid` key id, `iss` team id, `aud` Apple,
  `sub` client id), one hour at most, reused until 5 minutes before it expires.
- `id_token`: Apple's JWKS, cached 24 hours, refetched once for an unknown `kid` (one
  client per process, shared with ADR-062, 5 min apart); **RS256 only**; issuer Apple; audience the client id of the exchange
  (Services ID or bundle id); `exp`/`iat` with 60 s leeway; `nonce` == SHA-256 hex of the
  raw nonce the front kept (constant-time compare). On iOS, if the exchange's `id_token`
  has no nonce, the sheet's `identity_token` must carry it: same checks (`aud` the bundle id
  on both), same `sub` (a stolen code with one's own token fails), `iat` ≤ 10 min + 60 s.
  `email_verified`/`is_private_email` count only as `true` or `"true"`. The email is
  optional: a link signs in by `sub`; without one, no email → `APPLE_EMAIL_MISSING`.
- No body, code, ticket, state, token, email, name or `sub` goes to the log or to errors.

**What is stored.** `user_oauth_accounts` gains `refresh_token_cifrado`, `client_id`,
`is_private_email`, `otro_refresh_token_cifrado`, `otro_client_id`: the latest token of EACH
client, encrypted, written with the account then the link locked; none revoked while linked. A deactivated account's login
stores a token only for a client with none (revoking the stored one cuts the grant anyway).
Removing a link (unlink, claim, reset, deletion) enqueues all its tokens with their `sub`
**in the same transaction**, due 2 min later; as their last step, in their own session,
they revoke and dequeue them. A job (Apple on, not tests), every minute: purge and daily
count first (each may fail alone), then claims 10 due rows (lock `3012_2026` only for that,
`SKIP LOCKED`, a 10-min lease, committed), calls Apple with nothing locked and records each
outcome in a short transaction (`attempts + 1` in SQL). Waits 1 min, 5 min, 30 min, 2 h,
then 12 h; after 20 it gives up (Sentry error), purges 30 days later, and warns Sentry of
the count daily per process. Apple answers 200 for an already-invalid token (RFC 7009);
any other answer is retried, but a revoke that can never succeed (unknown client id,
unusable secret, token no key opens) gives up at once. A row whose `sub` is linked again
is dropped unrevoked (check and revoke are not atomic: narrow, harmless race), and a
rejected sign-in or link never revokes a linked `sub`'s fresh token (trade-off).

**Encryption.** AES-256-GCM with `APPLE_TOKEN_KEY` (base64 of 32 bytes): `<key id>.<base64url
(nonce‖ciphertext‖tag)>`, key id = 8 hex of its SHA-256. Comma-separated keys rotate (the
first encrypts, all decrypt); old ones are never removed (a token re-encrypts only when its
owner signs in again). Associated data = per-use context + key id: a refresh token cannot
be opened as a ticket, nor a ticket as a token. The **return ticket** is
`{code, from_app, iat, name?}`, valid 5 minutes (60 s skew). Caps: code 512, names 100,
sealed content 1536 bytes (ticket 2095), ciphertext 4096; strict base64url, no duplicate keys.

**Configuration.** `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY` (PEM),
`APPLE_SERVICES_ID`, `APPLE_BUNDLE_ID`, `APPLE_REDIRECT_URI` (one per API host) and
`APPLE_TOKEN_KEY`: Apple is on only with all seven; outside development a partial or
malformed set does not start, naming the variable, never its value.

**Shared with Google.** Every `OAuthProvider` has its audit events and link-notice email.

## Security

- The code never travels in clear through the front; the nonce binds the sign-in to its start.
- The refresh token is never stored in clear; losing `APPLE_TOKEN_KEY` only loses revoking.

## Alternatives Considered

- **Front-only flow (`response_mode=fragment`)**: Apple requires `form_post`; and without
  storing the refresh token, deleting the account could not revoke it.
- **Signing the ticket** (code readable in the URL); **revoking the old token when another
  client's replaces it** (it could cut the new one).

## Consequences

- Additive migrations `e3a9c7b5d1f2`, `f6c2a8d4b1e3`, `a7d3e9f1c5b2`; rollback with links breaks.
- Before release: Apple portal set-up and the email relay. Notifications: ADR-062.
