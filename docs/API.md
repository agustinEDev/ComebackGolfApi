# 🌐 API Reference

| | |
|---|---|
| **Production base URL** | `https://api.comebackgolf.com` |
| **Local base URL** | `http://localhost:8000` |
| **Version** | 2.93.0 (`src/config/version.py`, also returned by `GET /health`) |
| **Operations** | 248 in the OpenAPI schema (`app.openapi()`) |
| **Prefix** | every business route lives under `/api/v1` |

This page is a map of the API: method, path and one line per operation, grouped by
the OpenAPI tags. Request and response schemas, field limits and examples live in
the schema itself, which is the source of truth. The CI generates it with
`app.openapi()` and compares it with the base branch (`api_contract` job, oasdiff),
so the contract cannot change unnoticed.

To generate it locally, without a database or secrets:

```bash
ENVIRONMENT=development python -c 'import json; from main import app; print(json.dumps(app.openapi(), indent=2))' > openapi.json
```

---

## 📖 Interactive documentation

| Path | What it serves |
|------|----------------|
| `/docs` | Swagger UI |
| `/redoc` | ReDoc |
| `/openapi.json` | The OpenAPI schema |

All three are **behind HTTP Basic authentication** (`DOCS_USERNAME` /
`DOCS_PASSWORD`). Without both variables set, they answer `401`. Wrong credentials
count against a per-network limit of 20 per minute; correct ones are not counted.
None of the three appears in the schema.

---

## 🔐 Authentication, CSRF and errors

### Session cookies

The session lives only in cookies (`src/shared/infrastructure/security/cookie_handler.py`):

| Cookie | httpOnly | Lifetime | Purpose |
|--------|----------|----------|---------|
| `access_token` | yes | 15 min | JWT access token (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 15) |
| `refresh_token` | yes | 7 days | Refresh token (`REFRESH_TOKEN_EXPIRE_DAYS`, default 7) |
| `csrf_token` | **no** | 15 min | Double-submit CSRF token, readable by the frontend |

- Cookies are `SameSite=Lax`. Tokens are never returned in the body, and the
  `Authorization: Bearer` header is **not** accepted: the cookie is the only way
  to authenticate.
- `POST /api/v1/auth/refresh-token` issues a new access token (and a new CSRF token)
  from the refresh cookie.
- In the OpenAPI schema the session appears as the `APIKeyCookie` security scheme
  (`access_token` cookie). The **Session** column below comes from that declaration.

### CSRF

`src/shared/infrastructure/middleware/csrf_middleware.py` checks every `POST`, `PUT`,
`PATCH` and `DELETE` (`GET`, `HEAD` and `OPTIONS` are exempt), except on the routes in
`EXEMPT_PATHS` (`src/config/csrf_config.py`): login, register, Google and Apple sign-in
(including Apple's callbacks and server notifications), refresh,
logout, forgot/reset password, email verification and its link, the reset-token check,
the contact form, plus `/health` and the docs.

1. The `X-CSRF-Token` header must match the `csrf_token` cookie.
2. The token is signed (HMAC-SHA256 with a key derived from `SECRET_KEY`) and carries its
   issue time. When the request has a session, it must also belong to that session's
   user; without a session there is no user to check, so only step 1 applies.
3. `SameSite=Lax` on the cookies.

A failure answers `403` with `"error_code": "CSRF_VALIDATION_FAILED"`. The frontend
recovers by refreshing the session and repeating the request once.

### Login brake

On top of the rate limits, `POST /api/v1/auth/login` has a brake per email + origin
(`src/config/freno_del_login.py`, ADR-043): 5 attempts per minute, and 10 failures in
30 minutes lock that origin for that email for 30 minutes. Other origins can still
sign in.

### Error format

Errors answer `{"detail": "..."}`. Those the frontend acts on also carry an
`error_code` at the root, for example:

| Status | `error_code` | When |
|--------|--------------|------|
| 403 | `CSRF_VALIDATION_FAILED` | Missing or invalid CSRF token |
| 403 | `TERMS_NOT_ACCEPTED` | The user has not accepted the current Terms of use (`POST /api/v1/users/me/accept-terms`) |
| 403 | `EMAIL_NOT_VERIFIED` | The action requires a verified email |
| 429 | — | Rate limit exceeded |

Every response carries an `X-Correlation-ID` header (exposed through CORS) to trace
the request in the logs.

---

## ⏱️ Rate limiting

`src/config/rate_limit.py` (ADR-038). Who is counted:

- **Routes with a session**: the user, taken from a verified access token.
- **Anonymous routes**: the network. In production that is the real client IP sent
  by Cloudflare together with its origin secret (ADR-041); an IPv6 address counts
  by its /64.
- **Every session route without its own limit**: 100 per minute per user and route
  (`DEFAULT_LIMIT`). Scoring a quick-match hole gets 300 per minute, because the
  offline queue replays a whole round at once. `/`, `/health`, the documentation,
  avatar presets and countries are exempt.

Limits on the anonymous and sensitive routes (paths relative to `/api/v1`):

| Route | Limit | Counted per |
|-------|-------|-------------|
| `POST /auth/login` | 120/minute | network (ceiling: every login costs a bcrypt hash) |
| `POST /auth/login` | 5/minute | email + origin (login brake) |
| `POST /auth/login` | 30 failed/minute | network, failures only |
| `POST /auth/google` | 30/minute | network |
| `POST /auth/apple/callback`, `/auth/apple/app-callback` | 30/minute each | network |
| `POST /auth/apple`, `/auth/apple/native` | 30/minute each | network |
| `POST /auth/apple/link`, `/auth/apple/native/link` | 10/hour each | user |
| `DELETE /auth/apple/unlink` | 10/hour | user |
| `POST /auth/apple/notifications` | 300/minute (Apple may burst from few IPs) | network |
| `POST /auth/reauthenticate/code` | 3/hour | user |
| `POST /auth/reauthenticate` | counts in the 10/hour of `PATCH /users/security` | user |
| `POST /auth/register` | 30/hour | network |
| `POST /auth/verify-email` | 60/hour | network |
| `POST /auth/forgot-password`, `/auth/resend-verification`, `/auth/resend-verification-link` | 30/hour + 3/hour per email | network + email |
| `POST /auth/reset-password` | 20/hour | network |
| `POST /auth/reset-password` | 3 password-reuse rejections: the first two answer `PASSWORD_REUSED`, the third answers `RESET_LINK_LOCKED` and spends the link | reset link (in memory, ADR-057) |
| `POST /auth/validate-reset-token` | 30/hour | network |
| `POST /auth/refresh-token` | 30/minute | refresh session |
| `PATCH /users/security` | 10/hour (3/hour when asking for a new email) | user |
| `PATCH /users/me/preferences` | 20/minute | user |
| `POST /users/me/delete` | 5 per 15 minutes, and it counts in the 10/hour of `PATCH /users/security` | user |
| `POST /users/me/deletion-code` | 3/hour | user |
| `POST /users/{user_id}/report` | 20/hour, and 10 reports per 24 hours in the database (`REPORT_LIMIT_REACHED`) | user |
| `GET /users/search?email=` | 20/hour | user |
| Both invitation routes | 100/hour together | user |
| `POST /support/contact` | 3/day | network |
| `POST /support/contact` | 20 messages per 24 hours (`MENSAJES_POR_DIA` in `src/config/cupo_de_contacto.py`, in memory: a restart resets it); then 429 `CONTACT_QUOTA_EXCEEDED` | whole app |
| `POST /competitions` | 10/hour | user |
| `POST /handicaps/update` | 5/hour | user |
| `POST /handicaps/refresh-mine` | 10/hour | user |
| `GET /handicaps/rfeg-candidates` | 10/hour | user |
| `POST /handicaps/rfeg-record` | 5/hour | user |
| Public leaderboard and standings, competition summary | 30/minute with a session, 600/minute without | user or network |

---

## 📋 Endpoint reference

**Session**: ✅ the route declares the session cookie; 🌐 it also answers without a
session (public competitions or public data); — no session.

### Health

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/` | Basic metadata (name, version, status) | — |
| `GET` | `/health` | Deployed version, commit, branch and environment | — |

### Authentication

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/auth/register` | Register a new user | — |
| `POST` | `/api/v1/auth/verify-email` | Verify the email with the token from the email | — |
| `POST` | `/api/v1/auth/resend-verification` | Resend the verification email (with a session) | ✅ |
| `POST` | `/api/v1/auth/resend-verification-link` | Ask for a new verification link with the expired one (no session) | — |
| `POST` | `/api/v1/auth/login` | Sign in (sets the session cookies) | — |
| `POST` | `/api/v1/auth/logout` | Sign out and revoke the refresh token | ✅ |
| `POST` | `/api/v1/auth/refresh-token` | Renew the access token from the refresh cookie | — |
| `GET` | `/api/v1/auth/current-user` | Current user | ✅ |
| `POST` | `/api/v1/auth/reauthenticate` | Confirm it is the owner: current password, or the emailed code (ADR-061) | ✅ |
| `POST` | `/api/v1/auth/reauthenticate/code` | Email a 6-digit code to an account without password (202, ADR-061) | ✅ |
| `POST` | `/api/v1/auth/forgot-password` | Request a password reset email | — |
| `POST` | `/api/v1/auth/validate-reset-token` | Check a reset token before showing the form | — |
| `POST` | `/api/v1/auth/reset-password` | Complete the password reset | — |
| `POST` | `/api/v1/auth/unlock-account` | Unlock an account manually (admin) | ✅ |
| `POST` | `/api/v1/auth/google` | Sign in or register with Google | — |
| `POST` | `/api/v1/auth/google/link` | Link a Google account | ✅ |
| `DELETE` | `/api/v1/auth/google/unlink` | Unlink the Google account | ✅ |

Linking and unlinking Google need the reauthentication mark (`403 REAUTHENTICATION_REQUIRED`
without it) on **every** account since ADR-061: with a password, from `POST
/auth/reauthenticate` with the password; without one, with the emailed code (below). Unlinking
Google is refused (400) only when it is the only way in: no password and no Apple.

#### Reauthentication: password or emailed code (ADR-061)

**This API must ship together with the web's code flow**: from it on, accounts without a
password can only link or unlink Google or Apple through the code.

- `POST /auth/reauthenticate/code` (session, CSRF, no body): accounts **without a password**
  and with a verified email only. Emails a 6-digit code to the account email, valid **10
  minutes**, voided after 5 wrong attempts, single use. It is sent and stored with the
  account row locked (the last code stored is the last one sent), and only once the email
  was accepted: asking again replaces the previous code, but if the email fails the
  previous one keeps working. It never touches a pending account-deletion code (separate
  slot). Answers **202**
  `{"message": "We have sent a 6-digit code to your email. It is valid for 10 minutes.",
  "expires_in": 600}`. The code is never in the response or the logs.
- `POST /auth/reauthenticate` (session, CSRF): `{"password": "..."}` (accounts with a
  password) or `{"code": "123456"}` (accounts without one, ASCII digits `0-9` only);
  exactly one, or 422. Answers 200
  `{"expires_in": 300}` and sets the same mark either way (cookie `reauth_token`, httpOnly,
  `SameSite=Strict`, `Path=/api/v1/auth`, 5 minutes, one use). A deletion code does not work
  here and a reauthentication code does not delete the account.

Errors with an `error_code` and a fixed English `detail`:

| Status | `error_code` | Route | When |
|--------|--------------|-------|------|
| 409 | `ACCOUNT_HAS_PASSWORD` | both | The account has a password: confirm with it (also `code` sent to `/reauthenticate` for such an account) |
| 403 | `REAUTHENTICATION_NEEDS_VERIFIED_EMAIL` | `/code` | The account email is not verified |
| 409 | `REAUTHENTICATION_EMAIL_UNREACHABLE` | `/code` | The account email is the Apple relay address of a link whose forwarding Apple reported disabled: the code would not arrive. Text: "Your account email is an Apple relay address and Apple is not forwarding it. Turn forwarding back on in your Apple account settings, or write to hola@comebackgolf.com." (a password reset would go to the same relay) |
| 502 | `REAUTHENTICATION_CODE_NOT_SENT` | `/code` | The email could not be sent (ask again later) |
| 400 | `INVALID_REAUTHENTICATION_CODE` | `/reauthenticate` | Wrong, expired, used, replaced or voided code (each wrong one counts; the 5th voids it) |
| 409 | `ACCOUNT_WITHOUT_PASSWORD` | `/reauthenticate` | `password` sent for an account without one: use the code |
| 401 | `CURRENT_PASSWORD_INCORRECT` | `/reauthenticate` | Wrong password |
| 429 | `TOO_MANY_SECURITY_CHANGES` | `/reauthenticate` | The security counter shared with `PATCH /users/security` |
| 401 | — | both | The session's account no longer exists |

The email (ES, then EN; subject «Tu código de confirmación - Comeback Golf | Your confirmation
code», never with the code): «Este es tu código para confirmar que eres tú antes de vincular
o desvincular Google o Apple en tu cuenta de Comeback Golf.» / «This is your code to confirm
it is you before linking or unlinking Google or Apple on your Comeback Golf account.», the
code in a box, «Vale durante 10 minutos.» / «It is valid for 10 minutes.» and «¿No lo has
pedido tú? No lo uses ni se lo des a nadie, y cierra las sesiones que no reconozcas en tu
perfil.» It never goes through Brevo.

`POST /auth/google` errors with an `error_code`:

| Status | `error_code` | When |
|--------|--------------|------|
| 400 | `GOOGLE_EMAIL_NOT_VERIFIED` | No linked account and Google did not verify the email: no sign-up, no link |
| 403 | `ACCOUNT_DEACTIVATED` | The account is deactivated |
| 409 | `GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE` | The verified account with that email already has another Google account linked (another `sub`). Nothing changes and no session: sign in with email and password (without one, create it with "Forgot password"), unlink the old Google account from the profile, then link the new one |

The 409 tells that the email has an account with a Google account linked only to someone who controls a Google identity with that email verified by Google; accepted, like the password reset flow.

#### Sign in with Apple (ADR-060)

Every Apple route answers **404** for a well-formed request while Apple is not configured
(any `APPLE_*` variable missing); a malformed body may get 422 first. The reauthentication mark of `POST /auth/reauthenticate` (cookie `reauth_token`,
`Path=/api/v1/auth`, 5 minutes, one use) is the one Google uses.

| Method | Path | Description | Session | CSRF |
|--------|------|-------------|---------|------|
| `POST` | `/api/v1/auth/apple/callback` | Apple's `form_post` return (web, PWA) | — | exempt |
| `POST` | `/api/v1/auth/apple/app-callback` | Apple's `form_post` return (Android app) | — | exempt |
| `POST` | `/api/v1/auth/apple` | Sign in or register with the return ticket | — | exempt |
| `POST` | `/api/v1/auth/apple/native` | Sign in or register from the iOS native sheet | — | exempt |
| `POST` | `/api/v1/auth/apple/link` | Link Apple with the return ticket | ✅ | ✅ |
| `POST` | `/api/v1/auth/apple/native/link` | Link Apple from the iOS native sheet | ✅ | ✅ |
| `DELETE` | `/api/v1/auth/apple/unlink` | Unlink Apple and revoke its token | ✅ | ✅ |
| `POST` | `/api/v1/auth/apple/notifications` | Apple's server-to-server notifications (ADR-062) | — | exempt |

**Returns** (`application/x-www-form-urlencoded`: `code`, `id_token`, `state`, `user`,
`error`). Always **303**, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, to the
front of the site the request came through (`FRONTEND_URL`, ADR-055):
`/auth/apple/callback` (or `/auth/apple/app-callback`) with `?ticket=…&state=…`;
`?error=user_cancelled_authorize|generic&state=…` when Apple sends an error or another
field is missing, malformed or too long (the state, once valid, always comes back);
`?error=generic` with **no state** only when the state itself fails (not exactly
`(login|link):<32 lowercase hex>`, with `.app` at the end on the app return and only there)
or the form cannot be read (files, too many fields).
Field caps: code 512 (printable ASCII), state 64, user 1024, id_token 4096, error 64;
no files. The `user` JSON is read only for `name.firstName`/`name.lastName` (up to 100
characters each; its email is ignored). The ticket lasts 5 minutes and is sealed for the
API only (AES-GCM): the code never travels in clear through the front.

**Bodies.** `POST /apple` and `/apple/link`: `{"ticket": str (≤ 2100), "nonce": str}`. `POST
/apple/native` and `/apple/native/link`: `{"authorization_code": str (≤ 512), "nonce": str,
"identity_token"?: str (1-4096), "given_name"?: str (≤ 100), "family_name"?: str (≤ 100)}`
(the names only matter when the account is created). Send the sheet's `identityToken` as
`identity_token`: if the `id_token` from the code exchange has no nonce, the nonce is
checked in it instead (Apple's keys, RS256, issuer, audience the bundle id on both tokens,
expiry, nonce, issued at most 10 minutes plus the 60 s clock-skew margin ago (660 s) and not
in the future) and its `sub` must be the exchange's. Without it, such an exchange answers
`APPLE_AUTH_FAILED`. `nonce` is the raw nonce kept when the sign-in started (16-128
characters `A-Z a-z 0-9 - . _ ~`); Apple signs its SHA-256 in hex. Malformed bodies answer
422.

**Responses.** Sign-in: like `POST /auth/google` (session cookies, `csrf_token`, `user`,
`is_new_user`, `device_id`) plus `name_missing`: the account has no first or last name (Apple
did not give it, or it was not a valid name), so the front sends the user to complete the
profile. Link: `{"message", "provider": "apple", "provider_email"}` (may be a private relay
address). Unlink: `{"message", "provider": "apple"}`.

Errors with an `error_code` and a fixed English `detail`:

| Status | `error_code` | Routes | When |
|--------|--------------|--------|------|
| 400 | `APPLE_AUTH_FAILED` | sign-in, link | Ticket expired, tampered or malformed; Apple refused the code; the `id_token` or its nonce did not match |
| 400 | `APPLE_EMAIL_MISSING` | sign-in, link | No link and Apple gave no email (or linking without one) |
| 400 | `APPLE_EMAIL_NOT_VERIFIED` | sign-in | No link and Apple did not verify the email |
| 403 | `ACCOUNT_DEACTIVATED` | sign-in | The account is deactivated |
| 409 | `APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE` | sign-in | The verified account with that email already has another Apple linked |
| 403 | `REAUTHENTICATION_REQUIRED` | link, unlink | Missing, used or expired mark, on every account: with the password or, without one, with the emailed code (ADR-061); on unlink it is checked before looking at the links |
| 403 | `APPLE_LINK_NEEDS_VERIFIED_EMAIL` | link | The account email is not verified |
| 409 | `APPLE_ALREADY_LINKED` | link | The account already has an Apple linked (also when another request links one at the same time) |
| 409 | `APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT` | link | That Apple is linked to another account (also when it is linked at the same time) |
| 400 | `APPLE_NOT_LINKED` | unlink | No Apple linked |
| 409 | `APPLE_ONLY_SIGN_IN_METHOD` | unlink | No password and no other provider |

Unlinking queues the revocation of every stored Apple token (the latest of each client: the
web Services ID and the iOS bundle id) in the same transaction and, as the very last step
(after the notices), revokes them right away in their own database session. Deleting the
account, a password reset and the claim of an unverified account do the same. If Apple
fails, they stay queued and a background job retries them every minute with growing waits
(1 min, 5 min, 30 min, 2 h, then every 12 h; it gives up after 20 attempts, about a week,
with an error in Sentry, and purges those rows 30 days later). The job never calls Apple
inside a transaction, and only picks up a new row 2 minutes after it was queued. Apple
answers 200 for a token that is already invalid (RFC 7009), so any other answer is retried;
a revoke that can never succeed (unknown client id, unusable client secret, a token no
configured key opens) gives up at once.
A queued token whose Apple ID has been linked again is dropped without revoking it. A
sign-in or link rejected after Apple exchanged the code also queues and revokes that fresh
token, unless that Apple ID is already linked to an account (revoking it could cut the
authorization that link uses). None of this ever changes the response.

**Reauthentication mark for the front.** `POST /auth/reauthenticate` leaves a mark valid for
5 minutes and one action: confirm the password (or, without one, the emailed code) right
before linking or unlinking (the Apple sheet can take a while; on `REAUTHENTICATION_REQUIRED`,
confirm again and retry). During the path change a browser may send two `reauth_token` cookies; any valid one
counts.

**Server-to-server notifications (ADR-062).** Apple posts `{"payload": "<JWT>"}` (JSON) to
`POST /auth/apple/notifications`; the URL to register in the Apple portal is
`https://api.comebackgolf.com/api/v1/auth/apple/notifications`. No session, no CSRF: the
JWT is checked with Apple's keys (the same cached client as sign-in; an unknown `kid`
refetches them at most once every 5 minutes, and an unknown `kid` always answers 503
`APPLE_NOTIFICATION_UNAVAILABLE`, whether the refetch is throttled or the key is still not
there after it), RS256, issuer
`https://appleid.apple.com`, audience the bundle id or the Services ID, `iat` required and
not in the future, `exp` if present, 60 s margin. Its `events` claim (JSON text) carries
`type`, `sub`, `event_time` (whole seconds; without a valid one, the JWT's `iat` is the
event time). `account-delete` and `account-deleted` (Apple's documentation uses both) are
the same event:

- `consent-revoked`, and `account-delete` of an account with another way in: that Apple
  link is removed, its tokens queued for revocation (tried at once) and **all the account's
  sessions closed**, and the user gets the email «Has dejado de usar Apple para entrar en
  Comeback Golf» (how to get back in: password, Google, or «Forgot password», which sets
  one). An Apple-only account stays, with no way in until that reset.
- `account-delete` of an account whose only way in was Apple (no password, no other
  provider, not an administrator): the account is **deleted like `POST /users/me/delete`**
  (anonymized, «Hemos eliminado tu cuenta», revocations). If something still in play holds
  it (the `ACCOUNT_IN_ACTIVE_COMPETITION` rule), the link is removed and sessions closed,
  no email, and it is deleted automatically (all pending accounts checked daily; if any
  fails, retried 5 and 30 minutes later, then reported to Sentry once) once nothing holds
  it, unless it got a password or any link meanwhile (also a new Apple ID: the old one was already removed).
- `email-disabled`, `email-enabled`: recorded on the link (`email_relay_disabled_at`) with
  the event time; only an event strictly newer than the last recorded one counts (an older
  one, or one of the same second, changes nothing); no email.
- An unknown `type`, an unknown `sub`, or an event from before the second the link was made
  (an event of that same second counts): nothing changes.

Any valid notification answers **200** `{"status": "ok"}` (the same whatever was done);
the same one twice leaves the same result. 400 `APPLE_NOTIFICATION_INVALID` only for a
malformed JWT, a missing `kid`, or a bad signature or claims; **503**
`APPLE_NOTIFICATION_UNAVAILABLE` when it cannot be checked now: Apple's keys could not be
fetched or read, or the `kid` is unknown (refetch throttled, or still unknown after it).
Temporary: Apple resends it; a forged `kid` gets the same 503 and changes nothing; 422 for a missing `payload` or one over 8192 characters (the whole body
is capped at 256 KB); 404 while Apple is off; 429 over 300 a minute per network (Apple may burst from a few IPs). Neither the
`sub` nor the email are logged.

### Users

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `PATCH` | `/api/v1/users/profile` | Update the profile | ✅ |
| `PATCH` | `/api/v1/users/security` | Update security data (password; a new email stays pending) | ✅ |
| `POST` | `/api/v1/users/me/email-change/confirm` | Confirm the pending new email | ✅ |
| `DELETE` | `/api/v1/users/me/email-change` | Cancel the pending new email | ✅ |
| `POST` | `/api/v1/users/me/accept-terms` | Accept the current Terms of use | ✅ |
| `GET` | `/api/v1/users/search` | Search a user | ✅ |
| `GET` | `/api/v1/users/search-autocomplete` | Autocomplete user search | ✅ |
| `GET` | `/api/v1/users/me/roles/{competition_id}` | My roles in a competition | ✅ |
| `GET` | `/api/v1/users/me/matches` | My match history | ✅ |
| `GET` | `/api/v1/users/me/stats` | My statistics | ✅ |
| `GET` | `/api/v1/users/me/stats/breakdown` | My strokes breakdown | ✅ |
| `GET` | `/api/v1/users/me/stats/golf-courses/{golf_course_id}` | My statistics on one course | ✅ |
| `POST` | `/api/v1/users/me/deletion-code` | Email a 6-digit code to confirm deleting an account without password, Google or Apple only (202) | ✅ |
| `POST` | `/api/v1/users/me/delete` | Delete my account: it is anonymized as «Jugador eliminado» (ADR-059) | ✅ |
| `PATCH` | `/api/v1/users/me/preferences` | My language and time zone (ADR-064) | ✅ |

`POST /users/me/delete` takes `{"password": "..."}` (accounts with a password) or
`{"code": "123456"}` (accounts without one, the code from `/users/me/deletion-code`,
valid 15 minutes, voided after 5 failures, single use; Apple-only accounts too, and their
Apple tokens are revoked after the deletion); exactly one, or 422. It answers
200 `{"result": "deleted"}` and clears the session cookies. The account is anonymized: shown
as «Jugador eliminado», no email, password or personal data, inactive for good; what was
played with others stays under it. It is refused only while the account is in something
still in play (see the 409 below; nothing changes and no email is sent). Errors:

| Status | `error_code` | When |
|--------|--------------|------|
| 400 | `CONFIRMATION_METHOD_MISMATCH` | Password for an account without one, or code for an account with one |
| 400 | `INVALID_DELETION_CODE` | Wrong, expired, used or voided code (each wrong one counts; the 5th voids it) |
| 400 | `ACCOUNT_HAS_PASSWORD` | `/me/deletion-code` for an account with a password |
| 401 | `CURRENT_PASSWORD_INCORRECT` | Wrong password; nothing changes |
| 403 | `ADMIN_CANNOT_DELETE_OWN_ACCOUNT` | Administrators cannot delete their own account (both routes) |
| 409 | `ACCOUNT_IN_ACTIVE_COMPETITION` | In a tournament not `COMPLETED`/`CANCELLED` (enrolled, requested or invited; organizer; captain or vice-captain) or in a quick match not finished; `blocking` lists them |
| 429 | `TOO_MANY_SECURITY_CHANGES` | The security counter shared with `PATCH /users/security` |
| 502 | `DELETION_CODE_NOT_SENT` | The code email could not be sent |

The 409 body (same in `DELETE /admin/users/{user_id}`). `name` is the tournament's name or,
for a quick match, when it is played: an ISO 8601 date-time with its offset (UTC), for the
app to show in the viewer's time zone. `role` is one of `organizer`, `captain`,
`vice_captain`, `paired`, `enrolled` (approved), `requested` (asked for a place),
`invited` (invitation not answered) for tournaments, or `creator`, `player` for quick
matches. Each tournament appears once, with its highest role (organizer > captain >
vice_captain > paired > enrolled > requested > invited):

```json
{
  "detail": "The account is still in a tournament or quick match in play. Finish it or leave it, then try again.",
  "error_code": "ACCOUNT_IN_ACTIVE_COMPETITION",
  "blocking": [
    {"type": "competition", "id": "8f0c...", "name": "Copa de Otoño", "role": "organizer"},
    {"type": "quick_match", "id": "41aa...", "name": "2026-12-01T23:30:00+00:00", "role": "player"}
  ]
}
```

**Preferences (ADR-064).** `PATCH /users/me/preferences` takes `{"language": "es"|"en",
"time_zone": "<IANA name>"}`, at least one; a field not sent (or null) is kept. It answers
200 with both as they are now (`null` when unset). The language also takes `ES` or a
regional tag (`es-ES`, `en_GB`). A zone the server's `zoneinfo` does not know (exact case)
is ignored when a valid language comes with it; alone it is 422, as are no field, an extra
field, any other language or a zone over 64, echoing neither the value nor an extra field's
name. They set the push notifications' language and
quiet hours (else the country's language and Europe/Madrid). Every user object
(`/auth/current-user`, login, sign-up...) carries `language` and `time_zone`, null when
unset. `POST /auth/register`, `/auth/google`, `/auth/apple` and `/auth/apple/native` take
an optional `language` (the web's): stored only when that request creates the account;
`es`/`en` or a regional tag (`en-GB`), anything else ignored, never an error. One
exception: when Google or Apple claims an unverified account with the same email, the
claim replaces its language with the incoming one (or clears it if none comes) and clears
its time zone, since they were set by whoever created it.

### Devices

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/users/me/devices` | List active devices | ✅ |
| `DELETE` | `/api/v1/users/me/devices/{device_id}` | Revoke a device | ✅ |
| `PUT` | `/api/v1/users/me/push-token` | Register this device's push token, APNs or FCM (ADR-063) | ✅ |
| `DELETE` | `/api/v1/users/me/push-token` | Stop push notifications on this device (204; 404 while push is not configured) | ✅ |
| `GET` | `/api/v1/users/me/badge` | The number on the app icon: what is new in Activity plus what is waiting for you (ADR-063) | ✅ |

### Avatars

Photo uploads (avatar and gallery) accept up to 10 MB.

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/avatar-presets` | List avatar presets | — |
| `GET` | `/api/v1/avatar-presets/{preset_id}/image` | Image of a preset | — |
| `POST` | `/api/v1/users/me/avatar/preset` | Set a preset as the active avatar | ✅ |
| `POST` | `/api/v1/users/me/avatar/upload` | Upload a new avatar photo | ✅ |
| `GET` | `/api/v1/users/me/avatar/uploads` | My avatar upload history | ✅ |
| `POST` | `/api/v1/users/me/avatar/uploads/{upload_id}/activate` | Reactivate a previous upload | ✅ |
| `GET` | `/api/v1/users/me/avatar/uploads/{upload_id}/image` | One of my uploaded photos | ✅ |
| `DELETE` | `/api/v1/users/me/avatar` | Remove the active avatar | ✅ |
| `GET` | `/api/v1/users/{user_id}/avatar` | A user's active avatar image | ✅ |

### Handicaps

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/handicaps/refresh-mine` | Refresh my handicap from the RFEG | ✅ |
| `POST` | `/api/v1/handicaps/update` | Update one user's handicap | ✅ |
| `POST` | `/api/v1/handicaps/update-multiple` | Update several users' handicaps | ✅ |
| `POST` | `/api/v1/handicaps/update-manual` | Update a handicap manually | ✅ |
| `GET` | `/api/v1/handicaps/rfeg-candidates` | RFEG records compatible with my name (ADR-070) | ✅ |
| `POST` | `/api/v1/handicaps/rfeg-record` | Confirm my RFEG record by its licence | ✅ |
| `DELETE` | `/api/v1/handicaps/rfeg-record` | Drop my confirmed RFEG record («Not me») | ✅ |
| `POST` | `/api/v1/handicaps/not-federated` | Turn off the «confirm your federation record» notice | ✅ |

### Admin

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/admin/stats` | Platform-wide statistics | ✅ |
| `GET` | `/api/v1/admin/users` | List users | ✅ |
| `PUT` | `/api/v1/admin/users/{user_id}` | Edit a user | ✅ |
| `PUT` | `/api/v1/admin/users/{user_id}/active` | Activate or deactivate an account | ✅ |
| `DELETE` | `/api/v1/admin/users/{user_id}` | Delete (anonymize) an account, same rule as `/users/me/delete` | ✅ |

`DELETE /admin/users/{user_id}` answers 204, 409 `ACCOUNT_IN_ACTIVE_COMPETITION` with
`blocking` (body above), or 404 if the account does not exist or is already anonymized. An
anonymized account (`is_anonymized` in the list) cannot be reactivated or edited: 409
`ACCOUNT_ANONYMIZED`.

Creating a tournament or a quick match, requesting or accepting a place, inviting by id or
by email, adding a friend to a quick match, sending a friend request, blocking and naming
captains, vice-captains or a substitute captain lock the accounts involved first (ADR-059). If the caller's own account was deactivated or deleted
mid-request they answer 401 (`detail` «Usuario no encontrado»), like a session without an
account; another player's inactive account is that endpoint's usual 404 (invitee, friend or
addressee not found), also when inviting by email the address of a deactivated account. Naming a
deactivated player captain gives the same 400 as one who is not eligible. Addresses in the
domain reserved for deleted accounts (`deleted.example` and its subdomains) are refused with
400 (invalid email) in registration, Google sign-in and email changes.

### Competitions

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions` | List competitions with filters | ✅ |
| `POST` | `/api/v1/competitions` | Create a competition | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}` | Get a competition | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}` | Update a competition | ✅ |
| `DELETE` | `/api/v1/competitions/{competition_id}` | Delete a competition | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}/summary` | Public summary of a competition | 🌐 |
| `PATCH` | `/api/v1/competitions/{competition_id}/stroke-play` | Change the stroke play settings | ✅ |

### Competitions: state transitions

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/competitions/{competition_id}/activate` | `DRAFT` → `ACTIVE` | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/close-enrollments` | `ACTIVE` → `CLOSED` | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/reopen-enrollments` | `CLOSED` → `ACTIVE` | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/start` | `CLOSED` → `IN_PROGRESS` | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/revert-status` | `IN_PROGRESS` → `CLOSED` | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/complete` | `IN_PROGRESS` → `COMPLETED` | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/revert-to-in-progress` | `COMPLETED` → `IN_PROGRESS` | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/cancel` | Any state → `CANCELLED` | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/captains` | Name the captains (closes enrollments) | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/handicap-updates` | Update handicaps from the RFEG | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/handicap-updates/schedule` | Schedule the handicap update | ✅ |
| `DELETE` | `/api/v1/competitions/{competition_id}/handicap-updates/schedule` | Cancel the scheduled handicap update | ✅ |
| `GET` | `/api/v1/competitions/me/handicaps-not-updated` | My handicaps not updated from the RFEG | ✅ |

### Competitions: golf courses

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions/{competition_id}/golf-courses` | List the competition's courses | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/golf-courses` | Add a course | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/golf-courses/reorder` | Reorder the courses | ✅ |
| `DELETE` | `/api/v1/competitions/{competition_id}/golf-courses/{golf_course_id}` | Remove a course | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}/course-tees` | Tee set fixed on each course for each gender | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/courses/{golf_course_id}/tee` | Fix a course's tee set for everyone of a gender | ✅ |

### Enrollments

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions/{competition_id}/enrollments` | List enrollments | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/enrollments` | Join a public competition | ✅ |
| `POST` | `/api/v1/enrollments/{enrollment_id}/approve` | Approve an enrollment | ✅ |
| `POST` | `/api/v1/enrollments/{enrollment_id}/reject` | Reject an enrollment | ✅ |
| `POST` | `/api/v1/enrollments/{enrollment_id}/cancel` | Cancel an enrollment | ✅ |
| `POST` | `/api/v1/enrollments/{enrollment_id}/withdraw` | Withdraw from a competition | ✅ |
| `POST` | `/api/v1/enrollments/{enrollment_id}/remove` | Remove an enrolled player | ✅ |
| `PUT` | `/api/v1/enrollments/{enrollment_id}/handicap` | Set a custom handicap | ✅ |
| `DELETE` | `/api/v1/enrollments/{enrollment_id}/handicap` | Remove the custom handicap | ✅ |
| `PUT` | `/api/v1/enrollments/{enrollment_id}/name-preference` | Choose alias or real name in this competition | ✅ |
| `GET` | `/api/v1/enrollments/{enrollment_id}/tees` | Tee sets of an enrollment, course by course | ✅ |
| `PUT` | `/api/v1/enrollments/{enrollment_id}/tee` | Change an enrollment's tee set | ✅ |
| `PUT` | `/api/v1/enrollments/{enrollment_id}/courses/{golf_course_id}/tee` | Change an enrollment's tee set on one course | ✅ |

### Invitations

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions/{competition_id}/invitations` | List a competition's invitations | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/invitations` | Invite by user ID | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/invitations/by-email` | Invite by email | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/invitations/personal` | Invite someone by WhatsApp with just a name: a personal invitation sent as a personal link (ADR-067) | ✅ |
| `GET` | `/api/v1/invitations/me` | My invitations | ✅ |
| `POST` | `/api/v1/invitations/{invitation_id}/respond` | Accept or decline an invitation | ✅ |
| `POST` | `/api/v1/invitations/{invitation_id}/cancel` | Cancel an invitation | ✅ |

### Competitions: teams

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/competitions/{competition_id}/teams` | Assign teams | ✅ |
| `DELETE` | `/api/v1/competitions/{competition_id}/teams` | Undo the teams | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/teams/{team}/captain` | Fill a team's captain seat | ✅ |
| `PUT` | `/api/v1/competitions/{competition_id}/teams/{team}/vice-captain` | Name a team's vice-captain | ✅ |

### Competitions: draft

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions/{competition_id}/draft` | View the draft room | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/draft` | Run the draw and open the draft room | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/draft/picks` | Pick a player | ✅ |

### Competitions: rounds and schedule

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/competitions/{competition_id}/rounds` | Create a round | ✅ |
| `PUT` | `/api/v1/competitions/rounds/{round_id}` | Update a round | ✅ |
| `DELETE` | `/api/v1/competitions/rounds/{round_id}` | Delete a round | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}/schedule` | Get the competition schedule | ✅ |
| `POST` | `/api/v1/competitions/{competition_id}/schedule/configure` | Configure the schedule | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/places` | Take a place in a time slot | ✅ |
| `DELETE` | `/api/v1/competitions/rounds/{round_id}/places/{user_id}` | Release a place in a time slot | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/waiting-list` | Join a time slot's waiting list | ✅ |
| `DELETE` | `/api/v1/competitions/rounds/{round_id}/waiting-list/{user_id}` | Leave a time slot's waiting list | ✅ |
| `GET` | `/api/v1/competitions/me/assigned-places` | Places the waiting list assigned to me | ✅ |
| `POST` | `/api/v1/competitions/me/assigned-places/{round_id}/acknowledge` | Acknowledge a place assigned by the waiting list | ✅ |

### Competitions: envelopes

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `PUT` | `/api/v1/competitions/rounds/{round_id}/envelope` | Hand in your team's envelope | ✅ |
| `GET` | `/api/v1/competitions/rounds/{round_id}/envelopes` | View a session's envelopes | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/envelopes/reveal` | Open a session's envelopes | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/envelopes/reset` | Redo a session's envelopes | ✅ |
| `GET` | `/api/v1/competitions/me/pending-envelopes` | My envelopes not handed in | ✅ |
| `GET` | `/api/v1/competitions/me/sessions-without-matches` | My sessions left without matches | ✅ |

### Competitions: matches (match play)

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/competitions/rounds/{round_id}/matches/generate` | Generate matches | ✅ |
| `GET` | `/api/v1/competitions/matches/{match_id}` | Match detail | ✅ |
| `PUT` | `/api/v1/competitions/matches/{match_id}/status` | Update a match's status | ✅ |
| `POST` | `/api/v1/competitions/matches/{match_id}/walkover` | Declare a walkover | ✅ |
| `PUT` | `/api/v1/competitions/matches/{match_id}/players` | Reassign a match's players | ✅ |

Generating and reassigning lock the players' accounts before saving (ADR-059): if one of
them is missing, deactivated or anonymized, they answer 409 `PLAYER_NO_LONGER_AVAILABLE` with a
fixed `detail` (the missing ids go to the server log) and nothing is saved; generate again.
When envelopes are opened, the session records the block reason `PLAYER_NO_LONGER_AVAILABLE`. Only
active accounts pair: one deactivated by an administrator or anonymized gets the same 409 on
every path (manual, automatic, envelopes, after the draft).

### Competitions: match play scoring

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/competitions/matches/{match_id}/scoring-view` | Scoring view of a match | ✅ |
| `POST` | `/api/v1/competitions/matches/{match_id}/scores/holes/{hole_number}` | Record a hole score | ✅ |
| `POST` | `/api/v1/competitions/matches/{match_id}/scorecard/submit` | Submit the scorecard | ✅ |
| `PUT` | `/api/v1/competitions/matches/{match_id}/concede` | Concede a match | ✅ |
| `POST` | `/api/v1/competitions/matches/{match_id}/players/{player_id}/withdraw` | Withdraw a player from a fourball | ✅ |
| `POST` | `/api/v1/competitions/matches/{match_id}/players/{player_id}/reinstate` | Undo a fourball player's withdrawal | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}/leaderboard` | Competition leaderboard | 🌐 |

### Competitions: tee groups and stroke play

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/competitions/rounds/{round_id}/groups/generate` | Generate a time slot's groups | ✅ |
| `GET` | `/api/v1/competitions/rounds/{round_id}/groups` | View a time slot's groups | ✅ |
| `DELETE` | `/api/v1/competitions/rounds/{round_id}/groups` | Delete a time slot's groups | ✅ |
| `PUT` | `/api/v1/competitions/rounds/{round_id}/groups/order` | Reorder a time slot's groups | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/groups/players` | Move a player to another group | ✅ |
| `POST` | `/api/v1/competitions/rounds/{round_id}/groups/close` | Close a time slot's groups (organizer) | ✅ |
| `GET` | `/api/v1/competitions/{competition_id}/groups/me` | My groups in a competition | ✅ |
| `PUT` | `/api/v1/competitions/groups/{group_id}/markers` | Change a group's markers | ✅ |
| `GET` | `/api/v1/competitions/groups/{group_id}/scoring-view` | The group, ready to score | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/scores/holes/{hole}` | Score a hole in a group | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/scorecard` | Hand in the scorecard | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/scorecard/retire` | Retire from the group | ✅ |
| `PUT` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/holes/{hole}` | Correct a hole (organizer) | ✅ |
| `DELETE` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/holes/{hole}` | Clear what was scored on a hole (organizer) | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/no-show` | Mark as no-show (organizer) | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/retire` | Retire a player (organizer) | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/reopen` | Reopen a scorecard (organizer) | ✅ |
| `POST` | `/api/v1/competitions/groups/{group_id}/players/{user_id}/validate-scored` | Validate the holes of a player without a marker (organizer) | ✅ |
| `GET` | `/api/v1/competitions/rounds/{round_id}/standings` | Standings of a time slot | 🌐 |
| `GET` | `/api/v1/competitions/{competition_id}/standings` | Overall standings | 🌐 |
| `GET` | `/api/v1/competitions/{competition_id}/standings/scratch` | Scratch standings | 🌐 |

### Golf courses

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/golf-courses` | List golf courses | ✅ |
| `GET` | `/api/v1/golf-courses/{golf_course_id}` | Get a golf course | ✅ |
| `POST` | `/api/v1/golf-courses/request` | Request a new golf course | ✅ |
| `PUT` | `/api/v1/golf-courses/{golf_course_id}` | Propose an update to a golf course | ✅ |
| `GET` | `/api/v1/golf-courses/{golf_course_id}/hole-map` | Hole map (GeoJSON) | ✅ |
| `GET` | `/api/v1/golf-courses/{golf_course_id}/hole-map/samples` | List hole samples | ✅ |
| `POST` | `/api/v1/golf-courses/{golf_course_id}/hole-map/samples/{hole_number}` | Submit a hole sample | ✅ |
| `POST` | `/api/v1/golf-courses/{golf_course_id}/hole-map/reports/{hole_number}` | Report a problem with a hole | ✅ |

### Golf courses: administration

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/golf-courses/admin` | Create a golf course directly | ✅ |
| `GET` | `/api/v1/golf-courses/admin/pending` | List pending golf courses | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{golf_course_id}/approve` | Approve a golf course | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{golf_course_id}/reject` | Reject a golf course | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{clone_id}/approve-update` | Approve a proposed update | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{clone_id}/reject-update` | Reject a proposed update | ✅ |
| `GET` | `/api/v1/golf-courses/admin/hole-maps/pending` | List pending hole maps | ✅ |
| `GET` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-map` | Hole map for review | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-map/approve` | Approve a hole map | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-map/reject` | Reject a hole map | ✅ |
| `GET` | `/api/v1/golf-courses/admin/hole-reviews` | List hole reviews | ✅ |
| `GET` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-reviews` | Hole review of a course | ✅ |
| `PUT` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-lines/{hole_number}` | Save a hole line | ✅ |
| `DELETE` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-lines/{hole_number}` | Reopen a hole | ✅ |
| `DELETE` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-reports/{report_id}` | Discard a hole report | ✅ |
| `DELETE` | `/api/v1/golf-courses/admin/{golf_course_id}/hole-samples/{sample_id}` | Delete a hole sample | ✅ |

### Quick matches

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/quick-matches` | Create a quick match | ✅ |
| `POST` | `/api/v1/quick-matches/start` | Create and start a quick match | ✅ |
| `GET` | `/api/v1/quick-matches/me` | List my quick matches | ✅ |
| `GET` | `/api/v1/quick-matches/{quick_match_id}` | Quick match detail | ✅ |
| `GET` | `/api/v1/quick-matches/{quick_match_id}/shared` | A friend's finished quick match (read-only) | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/start` | Start a quick match | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/complete` | Complete a quick match | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/reopen` | Reopen a finished quick match, creator only, up to 7 days and 3 times (ADR-065) | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/cancel` | Cancel a quick match (not a reopened one: 409, ADR-065) | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/hide` | Hide it from my history | ✅ |
| `DELETE` | `/api/v1/quick-matches/{quick_match_id}` | Delete a quick match that has not started, creator only; its personal links stop working (ADR-067) | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/participants` | Add a friend | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/participants/guest` | Add a guest | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/participants/slot` | Prepare a WhatsApp slot, creator only, before the start (ADR-067) | ✅ |
| `PATCH` | `/api/v1/quick-matches/{quick_match_id}/participants/{participant_id}/slot` | Confirm a WhatsApp slot: name and tee; its link works from then on (ADR-067) | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/participants/{target_participant_id}/release` | Release a claimed reserved slot back to the guest, creator only (ADR-066) | ✅ |
| `PUT` | `/api/v1/quick-matches/{quick_match_id}/participants/{target_participant_id}/team` | Put a participant in team A or B (Fourball, Foursomes), while pending | ✅ |
| `DELETE` | `/api/v1/quick-matches/{quick_match_id}/participants/{target_participant_id}` | Remove a participant | ✅ |
| `PATCH` | `/api/v1/quick-matches/{quick_match_id}/participants/{target_participant_id}/handicap` | Set a participant's handicap | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/holes/{hole_number}/score` | Score my own hole | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/participants/{target_participant_id}/holes/{hole_number}/score` | Score a hole for another participant | ✅ |
| `POST` | `/api/v1/quick-matches/{quick_match_id}/stats-exclusion` | Leave this match out of my statistics | ✅ |
| `DELETE` | `/api/v1/quick-matches/{quick_match_id}/stats-exclusion` | Count this match in my statistics again | ✅ |

**Reopening (ADR-065).** A quick match also returns `finished_at`, `reopen_until`,
`reopens_left` (of 3), `reopened_at` (an `IN_PROGRESS` match with it is a reopened one),
`can_reopen` and `can_cancel`, both for the caller. Reopen errors are 409 with `error_code` at
the root: `QUICK_MATCH_NOT_COMPLETED`, `REOPEN_WINDOW_CLOSED`, `REOPEN_LIMIT_REACHED`; cancelling
a reopened match, `REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED`.

### Friends

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/friends/me` | List my friends | ✅ |
| `POST` | `/api/v1/friends/requests` | Send a friend request | ✅ |
| `GET` | `/api/v1/friends/requests/me` | My pending friend requests | ✅ |
| `POST` | `/api/v1/friends/requests/{friendship_id}/respond` | Respond to a friend request | ✅ |
| `DELETE` | `/api/v1/friends/{friendship_id}` | Remove a friendship | ✅ |
| `POST` | `/api/v1/friends/{user_id}/block` | Block a user | ✅ |
| `PUT` | `/api/v1/social/activity-sharing` | Turn achievement sharing on or off | ✅ |

### Profiles and feed

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/users/{user_id}/profile` | A player's profile | ✅ |
| `GET` | `/api/v1/users/{user_id}/activity` | A player's published achievements | ✅ |
| `GET` | `/api/v1/users/{user_id}/games-together` | Games you finished with a friend | ✅ |
| `GET` | `/api/v1/users/me/feed` | My activity feed | ✅ |
| `GET` | `/api/v1/users/me/feed/unseen-count` | How much is new in my feed | ✅ |
| `PUT` | `/api/v1/users/me/feed/seen` | Mark the feed as seen | ✅ |
| `POST` | `/api/v1/users/{user_id}/report` | Report a player to the app's mailbox (201) | ✅ |

`POST /users/{user_id}/report` takes `{"reason": "INAPPROPRIATE_PHOTO" | "OFFENSIVE_NAME"
| "IMPERSONATION" | "HARASSMENT" | "OTHER", "details": "..." | null}` (details up to 500
characters, sent as plain text) and answers 201 `{"message": "..."}`. The reported player
is not told anything. Reporting the same player again within 24 hours is stored without a
second notice only if an earlier one was sent (no report is ever lost; rarely, two notices
arrive). Control characters (NUL included) are removed from details. Errors: 400 `CANNOT_REPORT_YOURSELF`,
404 `USER_NOT_FOUND` (missing, deactivated, or has blocked you), 422 invalid reason or
details too long, 429 `REPORT_LIMIT_REACHED` (10 reports per 24 hours).

### Profile photos

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/users/me/photos` | Upload a photo to my gallery | ✅ |
| `DELETE` | `/api/v1/users/me/photos/{photo_id}` | Delete one of my photos | ✅ |
| `GET` | `/api/v1/users/{user_id}/photos` | A player's photo gallery | ✅ |
| `GET` | `/api/v1/users/{user_id}/photos/{photo_id}/image` | A photo's image | ✅ |

### Countries

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `GET` | `/api/v1/countries` | List active countries | — |
| `GET` | `/api/v1/countries/{country_code}/adjacent` | List adjacent countries | — |

### Support

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/support/contact` | Contact form (emailed to the app's mailbox) | — |

### Invite links (ADR-066, ADR-067)

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/invite-links` | My invite link: the group link of my tournament, or with `personal_for` the personal link of a free slot of my quick match; created if missing | ✅ |
| `POST` | `/api/v1/invite-links/{link_id}/rotate` | Get a new link; the old one stops working (creator only) | ✅ |
| `POST` | `/api/v1/invite-links/{link_id}/revoke` | Revoke the link (creator only) | ✅ |
| `POST` | `/api/v1/invite-links/{link_id}/approval` | Turn approval of every entry on or off (private tournament, creator only) | ✅ |
| `GET` | `/api/v1/invite-links/{token}` | Preview of a link: who invites and the essentials of the tournament or match | 🌐 |
| `POST` | `/api/v1/invite-links/{token}/join` | Join with a link; a personal link takes its slot and is spent | ✅ |
| `GET` | `/api/v1/invite-links/{token}/card` | WhatsApp card: minimal Open Graph HTML for crawlers, always 200 | — |

### Shares (ADR-069)

| Method | Path | Description | Session |
|--------|------|-------------|---------|
| `POST` | `/api/v1/shares` | Share standings, a scorecard or the stats: stores a snapshot and returns its `/c/<ref>` link | ✅ |
| `GET` | `/api/v1/shares/{ref}` | Public view of a share; with a session it also returns `open_path`; `state: GONE` if the source no longer exists | 🌐 |
| `GET` | `/api/v1/shares/{ref}/card` | WhatsApp card: minimal Open Graph HTML for crawlers, always 200 | — |
| `GET`, `HEAD` | `/api/v1/shares/{ref}/image/v{version}/{theme}.png` | The share's 1200 x 630 PNG, immutable; theme `light` or `dark` | — |

---

## 🔗 Related

- Routers: `src/modules/*/infrastructure/api/v1/` and `src/shared/infrastructure/api/v1/`
- Registration of every router and its prefix: `main.py`
- Rate limits: `src/config/rate_limit.py`
- Module guides: [`docs/modules/user-management.md`](modules/user-management.md),
  [`docs/modules/competition-management.md`](modules/competition-management.md)
- Integration tests of the API: `tests/integration/api/v1/`
- Architecture decisions: [`docs/architecture/decisions/`](architecture/decisions/)
