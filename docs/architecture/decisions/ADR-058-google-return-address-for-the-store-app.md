# ADR-058: A Google Return Address of Its Own for the Store App

**Status:** Accepted
**Date:** December 1, 2026
**Version:** v2.84.0
**Context:** Security - OWASP A07 (ASVS 5.0 V10)
**Related:** ADR-056 (session cookies on the API host; one return address per front);
frontend ADR-014 (Google sign-in inside the store apps)

---

## Context

The Android app (ComebackGolfApp) loads the web app in a WebView. Google refuses OAuth
inside an embedded WebView, so the sign-in page opens in the system browser and the
return has to come back into the app. The safe way is a verified Android App Link: the
app claims an `https` address of the site, and Android hands that address only to the
app signed with our key.

The first design made the app claim the web's own return address,
`/auth/google/callback`. Tried on an emulator with the link verified: Android then gives
the app **every** return to that address, also the ones of a user signing in from Chrome
on a phone that has the app installed. The app has neither that `state` nor that PKCE
verifier, so the web sign-in would break on those phones.

## Decision

**The app has a return address of its own on the same site,
`/auth/google/app-callback`, and it is the only one it claims.**

Google demands, when the code is exchanged, the same `redirect_uri` the code was asked
with. So the exchange has to know which of the two it was:

- `POST /auth/google` and `POST /auth/google/link` accept **`from_app`**, a strict boolean
  that defaults to `false`.
- With `from_app: true`, the `redirect_uri` sent to Google is the site of the request with
  the path `/auth/google/app-callback`. The site is chosen as in ADR-056: from the
  configured list, by the request's `Host` (the first one when the `Host` matches none),
  never built from the `Host` or the body. What is kept from the configured address is
  its origin, written as a browser writes it (lower-case scheme and host, the port only
  when it is not the scheme's own), because the frontend computes the same address and
  Google compares the two character by character. Fixed path, no query.
- Without it, nothing changes. The frontend in production does not send the field.

**Release order: this goes out first.** A backend without this change ignores
`from_app` (unknown fields are not rejected) and exchanges with the web's address, which
Google refuses. The frontend and the app that send it come after.

No new setting: the app's address is derived from `GOOGLE_REDIRECT_URI`. The address has
to be added to the OAuth client in the Google Cloud console, next to the web's.

## Security

- **The client chooses between two addresses fixed by the server, with a yes or a no.**
  It cannot supply an address: `"true"`, `1` or a URL in `from_app` are a 422, and Google
  is not called.
- **Lying about `from_app` gains nothing.** Google rejects the exchange when the address
  does not match the one the code was issued for; it is the same error as a bad code.
- PKCE, the `state` check, CSRF, rate limits and the cookies are untouched. The session
  still lands only where the code verifier was.
- The verified App Link, the Custom Tab and the «Volver a la app» fallback live in the
  app and the frontend (frontend ADR-014).

## Alternatives Considered

- **Sharing the web's return address:** breaks the web sign-in on phones with the app, as
  found on the emulator.
- **Always returning through the browser** and passing to the app with a button: no API
  change, but one more tap on every sign-in, and the browser sits in the middle of every
  return.
- **A one-time code minted by the API** for the app: a new endpoint and a new bearer
  credential for something the App Link already solves with the secrets staying put.
- **A setting for the app's address:** one more thing to configure per front, to say
  something that follows from the web's address.

## Consequences

- Two authorized redirect URIs per front in the Google client. Adding a domain (ADR-056)
  now means registering both; `docs/FRONTEND_INTEGRATION.md` lists them.
- A failed exchange logs `from_app`, so an address missing in the console shows as «only
  the app fails».
- The exchange port takes `from_app`; every implementation and test double of
  `IGoogleOAuthService` has the new argument.
- iOS will reuse the same address with Universal Links.
