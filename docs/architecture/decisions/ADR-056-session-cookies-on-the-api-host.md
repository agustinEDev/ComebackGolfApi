# ADR-056: Session Cookies Live on the API Host; the Cookie Domain Is Chosen per Request

**Status:** Accepted (replaces ADR-054)
**Date:** November 29, 2026
**Context:** Shared infrastructure; Security - OWASP A01, A05, A07
**Author:** Agustín Estévez

---

## Context

The frontend reads the CSRF cookie from `www` (double-submit), so that cookie must be set
for the whole site. ADR-054 set all four domain cookies (access, refresh, CSRF, device)
with `Domain=` the site, chosen per request from the `COOKIE_DOMAIN` allow-list, because
the API is served under two domains during the rename (`comebackgolf.com` and the old one).

The v2 baseline audit (V-08, 29 Nov 2026) found the cost: the access and refresh cookies
were sent to `www` (the static host) and to any subdomain, and a sibling subdomain could
plant its own. Only the CSRF cookie needs the parent domain.

## Decision

1. **Session cookies are host-only in production**: `__Host-access_token` and
   `__Host-refresh_token`, without `Domain`, `Secure`, `Path=/`. The prefix makes the
   browser enforce it. In development (no HTTPS, where `__Host-` is refused) they keep
   their old names and domain.
2. **CSRF and device cookies keep the per-request domain** from `COOKIE_DOMAIN`, a
   comma-separated allow-list, default first. Each request gets the entry its `Host`
   belongs to (normalised; equal or ending in `.` + entry; most specific wins), never a
   domain built from the `Host`. A host that matches nothing gets the first entry. One
   place decides: `get_cookie_domain()` in `cookie_handler`. The `Host` travels in a
   context variable set by the pure ASGI middleware `DominioDeLasCookies`.
3. **Migration without logging anyone out**: setting or deleting the session cookies
   also deletes the old `access_token`/`refresh_token` on the parent domain, and
   `read_refresh_token` accepts the old refresh cookie when the new one is missing (each
   use is logged). The old access cookie is not accepted: it lasts 15 minutes and the web
   refreshes on 401. **The fallback is temporary**: it is removed in the first release at
   least 8 days after this one ships (refresh tokens live 7 days), as listed in
   `docs/pendientes-de-release.md`.
4. **One read rule**: refresh, logout, the CSRF session check and the rate-limit key read
   the session through `read_access_token` / `read_refresh_token`.
5. **A malformed `COOKIE_DOMAIN` entry stops the boot outside development**
   (`arranque_seguro`).

## Why this is safe

- `__Host-` cookies cannot be set or overwritten by another subdomain, and are never sent
  to `www`. Until the fallback goes, a sibling subdomain can still plant an old-style
  refresh cookie for a browser with no new one (login CSRF), as it could before; with
  a new cookie present, the new one wins.
- A forged `Host` can only make the response name another entry of the list; browsers
  drop a cookie whose `Domain` is not the sending site.
- `www` → `api` is same-site, so host-only cookies still go with `credentials: 'include'`.

## Consequences

- Right after the release each browser gets one 401 on its first request, then refreshes.
  The Kind runs in development and cannot exercise the production branch: check in
  production that `__Host-*` cookies appear and the old ones disappear.
- Adding a domain is configuration: deploy; register the redirect URI with Google; extend
  `COOKIE_DOMAIN`, `FRONTEND_ORIGINS` and `GOOGLE_REDIRECT_URI`; then expose the host.
- The two sites do not share a session. **The old domain must not be let go** while
  browsers may hold its cookies (device, 1 year).
- `GOOGLE_REDIRECT_URI` is a list too, chosen like the cookie domain. The new Cloudflare
  zone needs the `X-Origin-Verify` rule (ADR-041).
- The device cookie still reaches `www`; it is not a credential and its owner is checked.

## Alternatives rejected

- **All cookies host-only**: the frontend could not read the CSRF cookie.
- **Accepting the old access cookie too**: it would keep cookie tossing of access tokens
  open during the migration, to save one refresh per browser.
- **Moving the device cookie as well**: every user would get a "new device".
