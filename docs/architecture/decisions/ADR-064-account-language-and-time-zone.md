# ADR-064: The Account's Language and Time Zone

**Status:** Proposed
**Date:** December 4, 2026
**Version:** Unreleased
**Context:** Push notifications (ADR-063) for players outside Spain; OWASP A01, A04, A09
**Related:** ADR-063 (push notifications), ADR-059 (deletion is anonymisation)

---

## Context

Push texts took their language from the account's country (Spanish-speaking countries and
Andorra, or no country: Spanish; else English) and quiet hours were 23:00–08:00 in Madrid
for everyone. A Spaniard who uses the web in English got Spanish, and a player in Mexico
or Japan had alerts held in their afternoon and sounding at night.

## Decision

**Two optional fields on `users`**, value objects in the user domain: `language` (`es` or
`en`, `VARCHAR(2)`) and `time_zone` (an IANA name in `zoneinfo.available_timezones()`,
exact case, at most 64, `VARCHAR(64)`). NULL for accounts that have none. An unknown stored
value reads as NULL: loading an account (sign-in, the session) never fails for it.

**At sign-up** (email registration, Google, Apple ticket and native) the body may carry
`language`, the one the web is using. It is read leniently: `es`/`en` in any case, or a
regional tag (`es-ES`, `en_GB`) as its language; **anything else is ignored**, never a 422,
so a sign-up is not lost over it (schema: an optional string, not an enum). Only an account
created by that request stores it; signing in to an existing one leaves it alone.

**`PATCH /api/v1/users/me/preferences`** `{language?, time_zone?}`: session and CSRF,
20/minute per user, terms required like any route. At least one; a field not sent (or
null) is kept, never cleared. A language other than `es`/`en`, an unknown zone or an extra
field is 422, validated in the route so the error never echoes the input. 200 with both as
they are now, like the other PATCH routes. The row is locked; an anonymised account is 404.

**Read back** in the user DTO (`/auth/current-user`, login, sign-up, profile and the rest
that return it): `language` and `time_zone`, null when unset. Additive.

**Push** (ADR-063): the text uses the stored language, else the country rule; quiet hours
are 23:00–08:00 in the stored zone, else Europe/Madrid, when planning and right before each
audible send. A tee time keeps the course's time zone.

**Deletion** (own, admin, Apple) anonymises the row and clears both.

**Privacy.** The zone says roughly where someone lives: it is never logged (with or
without identity), not sent to Sentry, and not echoed in errors.

## Alternatives Considered

- **Language from `Accept-Language` on every request**: changes with the device and is not
  there when the sender runs. **Zone from the country**: wrong for countries with several
  (US, Mexico, Brazil, Spain's Canaries). **Strict language at sign-up** (422 on unknown):
  would lose sign-ups over a cosmetic field.
- **Zone from the IP**: needs a GeoIP database and is wrong behind VPNs.

## Consequences

- Additive migration `a9c3e5f7b2d4` (two nullable columns, no default: a catalogue-only
  change). The OpenAPI diff is additive (one route, optional request fields, response
  fields).
- The web sends `language` at sign-up and calls the PATCH with the browser's zone and
  language (its own PR). Until then every account keeps the old behaviour.
