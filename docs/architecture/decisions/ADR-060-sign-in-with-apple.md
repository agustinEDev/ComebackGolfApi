# ADR-060: Sign in with Apple

**Status:** Accepted
**Date:** December 2, 2026
**Version:** Unreleased (API core and routes; notifications in a later PR)
**Context:** Security - OWASP A02, A07 (ASVS 5.0 V10, V11)
**Related:** ADR-055/056 (one address per site), ADR-058 (store app return address),
ADR-059 (account deletion)

---

## Context

The iOS app must offer «Sign in with Apple» next to Google (App Store guideline 4.8), and
Apple requires the app to revoke the user's Apple token when the account is deleted. The
OAuth sign-in was made provider-agnostic first (`IdentidadExterna`,
`ResuelveLaCuentaExterna`, `EmiteLaSesion`).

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
`/apple/native/link` (bundle id as client). Unlink is `DELETE /apple/unlink`. With a
password, link and unlink spend the mark of `/auth/reauthenticate` (path `/api/v1/auth`);
unlink needs another way in (password or another provider). Without Apple configured, a
well-formed request gets 404 (a malformed body may get 422 first). The name only counts at
sign-up and only if valid; without one the answer says `name_missing`. The return is a
public sealing service, harmless: redeeming a ticket needs Apple and the nonce.

**Exchange and checks** (`AppleSignInService`):

- Client secret: a JWT ES256 signed with the `.p8` key (`kid` = key id, `iss` = team id,
  `aud` = `https://appleid.apple.com`, `sub` = client id), valid one hour at most and
  reused until 5 minutes before it expires.
- `id_token`: Apple's JWKS, cached 24 hours, refetched once for an unknown `kid` (PyJWT,
  30 s apart); **RS256 only**; issuer Apple; audience the client id of the exchange
  (Services ID or bundle id); `exp`/`iat` with 60 s leeway; `nonce` == SHA-256 hex of the
  raw nonce the front kept (constant-time compare). `email_verified` and
  `is_private_email` count only as `true` or `"true"`. The email is optional: an existing
  link signs in by `sub`; without a link, no email → `APPLE_EMAIL_MISSING`.
- No body, code, ticket, state, token, email, name or `sub` goes to the log or to errors.

**What is stored.** `user_oauth_accounts` gains `refresh_token_cifrado`, `client_id` and
`is_private_email` (nullable; NULL for providers that do not say, like Google). The resolver
stores the encrypted refresh token on sign-up, auto-link and every login (the latest is the
one to revoke); with a token and no cipher configured it fails before writing. Every link
removed with a token (account claim, reset of a verified account, deletion) is enqueued in
`apple_revocations_pending` (encrypted token, client id, attempts, last error) **in the same
transaction**; as their last step, unlink and account deletion revoke it at once
(`POST /auth/revoke`, own DB session) and dequeue it; failures stay queued for the retry,
rows taken with `FOR UPDATE SKIP LOCKED`. A sign-in or link rejected after the exchange
queues and revokes its fresh token too. No foreign key to `users`.

**Encryption.** AES-256-GCM (`cryptography`) with `APPLE_TOKEN_KEY` (base64 of 32 bytes).
Output `<key id>.<base64url(nonce‖ciphertext‖tag)>`; the key id is 8 hex of the key's
SHA-256. Several comma-separated keys rotate: the first encrypts, all decrypt. The
associated data is a per-use context plus the key id: a stored refresh token cannot be
opened as a ticket, nor a ticket as a token. The **return ticket** is
`{code, from_app, iat, name?}` under that cipher, valid 5 minutes (60 s for clock skew).
Caps: code 512 and names 100 characters, sealed content 1536 UTF-8 bytes (ticket 2095),
any ciphertext 4096, checked before decoding; strict base64url, duplicate keys refused.

**Configuration.** `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY` (PEM; literal `\n`
normalised), `APPLE_SERVICES_ID`, `APPLE_BUNDLE_ID`, `APPLE_REDIRECT_URI` (one per API host)
and `APPLE_TOKEN_KEY`: Apple is on only with all seven. Outside development a partial or
malformed set does not start (`configuracion_de_apple.py`; the message names the variable,
never its value); in development it leaves Apple off (`settings.apple_habilitado`).

**Shared with Google.** Every `OAuthProvider` has its audit events and link-notice email
(tests enforce both); the claim audit says `links_removed`, and the password-changed email
lists the providers a reset removed.

## Security

- The code never travels in clear through the front; the nonce binds the `id_token` to the
  browser or app that started the sign-in.
- The refresh token is never stored in clear; losing `APPLE_TOKEN_KEY` only loses revoking.

## Alternatives Considered

- **Front-only flow (`response_mode=fragment`)**: Apple requires `form_post` for name/email.
- **Not storing the refresh token**: then deleting the account could not revoke it.
- **Signing the ticket instead of encrypting it**: the code would be readable in the URL.

## Consequences

- One additive migration (`e3a9c7b5d1f2`); rolling back once Apple links exist breaks them.
- Before release: Apple portal set-up (App ID, Services ID, key) and the email relay.
- Notifications and the queue's retry job come in a later PR; no release before it.
