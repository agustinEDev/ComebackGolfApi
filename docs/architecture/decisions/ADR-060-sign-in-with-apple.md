# ADR-060: Sign in with Apple

**Status:** Accepted
**Date:** December 2, 2026
**Version:** Unreleased (API core; routes in the next PR)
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
Apple POSTs to the API (`/api/v1/auth/apple/callback`, or `/apple/app-callback` for the
Android app), which seals the code in a **return ticket** and answers 303 to the front of
that site. The front posts the ticket and its raw nonce back. The iOS app uses the native
sheet and posts the authorization code with the bundle id as client.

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
- No body, code, token, email, name or `sub` goes to the log or to error messages.

**What is stored.** `user_oauth_accounts` gains `refresh_token_cifrado`, `client_id` and
`is_private_email` (nullable; NULL for providers that do not say, like Google). The resolver
stores the encrypted refresh token on sign-up, auto-link and every login (the latest is the
one to revoke); with a token and no cipher configured it fails before writing. Every link
removed with a token (account claim, reset of a verified account, deletion) is enqueued in
`apple_revocations_pending` (encrypted token, client id, attempts, last error) **in the same
transaction**, then revoked (`POST /auth/revoke`) and dequeued; failures are retried (owner
decision), rows taken with `FOR UPDATE SKIP LOCKED`. No foreign key to `users`.

**Encryption.** AES-256-GCM (`cryptography`) with `APPLE_TOKEN_KEY` (base64 of 32 bytes).
Output `<key id>.<base64url(nonce‖ciphertext‖tag)>`; the key id is 8 hex of the key's
SHA-256. Several comma-separated keys rotate: the first encrypts, all decrypt. The
associated data is a per-use context plus the key id: a stored refresh token cannot be
opened as a ticket, nor a ticket as a token. The **return ticket** is
`{code, from_app, iat, name?}` under that cipher, valid 5 minutes (60 s for clock skew).
Size caps: code 512 and names 100 characters, sealed content 1536 UTF-8 bytes (so every
ticket sealed opens; ticket cap 2095), any ciphertext 4096, checked before decoding; base64url decoding is strict and duplicate keys are refused.

**Configuration.** `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY` (PEM; literal `\n`
normalised), `APPLE_SERVICES_ID`, `APPLE_BUNDLE_ID`, `APPLE_REDIRECT_URI` (one per API
host, fixed path) and `APPLE_TOKEN_KEY`. Apple is on only with all seven. Outside
development a partial or malformed set does not start (`configuracion_de_apple.py`, run
by `arranque_seguro`), and the message names the variable, never its value.
`settings.apple_habilitado` uses the same checks: in development a malformed set leaves
Apple off (logged once) instead of breaking every request, Google included.

**Shared with Google.** Every `OAuthProvider` member must have its audit events
(`APPLE LINKED` / `APPLE UNLINKED`) and its link-notice email; tests enforce both. The
claim audit field `google_unlinked` is now `links_removed` and `via` has no Google
default. The password-changed email lists the providers removed by a reset.

## Security

- The code never travels in clear through the front: only inside the ticket.
- The nonce binds the `id_token` to the browser or app that started the sign-in.
- The refresh token is never stored in clear; losing `APPLE_TOKEN_KEY` only loses the
  ability to revoke, not access to accounts.

## Alternatives Considered

- **Front-only flow (`response_mode=fragment`)**: Apple requires `form_post` when name or
  email are requested.
- **Not storing the refresh token**: then deleting the account could not revoke it.
- **Signing the ticket instead of encrypting it**: the code would be readable in the URL.
- **A key id setting next to the key**: derived from the key, one variable less.

## Consequences

- One migration (`e3a9c7b5d1f2`), additive. Rolling back below this version once Apple
  links exist breaks reading them: the older code does not know `provider = 'apple'`.
- Apple portal set-up (App ID, Services ID with both API domains and both return paths,
  key) and the email relay for `comebackgolf.com` senders must be done before release.
- Routes, use cases, revoke on unlink/deletion and server-to-server notifications come in
  the following PRs.
