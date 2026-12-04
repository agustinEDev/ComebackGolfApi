# ADR-063: Push Notifications and the App Icon Badge

**Status:** Proposed
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Store apps (Capacitor) - App Review guideline 4.2; OWASP A01, A02, A04, A09
**Related:** ADR-060 (Sign in with Apple, ES256 signing), the Activity feed and its unseen count

---

## Context

The iOS and Android apps load the website. App Review may reject an app that adds nothing
native (guideline 4.2), and players want to know about invitations, tee times and results
without opening it. The website already counts what is new in Activity, but a WebView cannot
set the iOS icon number, and with the app closed only a push can change it.

## Decision

Owner decisions, 3 Dec 2026.

**The number** (`GET /api/v1/users/me/badge`, session), capped at 99: the Activity
`unseen_count` (the feed's rule) **plus one per thing waiting for the user**, the same as
the dashboard's «Requiere tu atención»: tournament invitations not answered (pending, not
expired), each match open for scoring today (in progress, or scheduled for today in the
course's time and past its opening hour, the own scorecard not handed in) or with rival
holes to validate, counted **once
per match**, quick matches in progress, each own competition with requests to approve,
envelopes to deliver, sessions without matches, places assigned from the waiting list,
handicaps not updated with the RFEG, pending friend requests (one in all, like the card)
and a missing handicap. Something pending is counted **once**: its unseen Activity entry
(matched by type and source: the invitation, the round of a waiting-list place, the
competition of handicaps not updated or not found; a friend request) does not add another
while that item is counted; once it is not, the entry counts like any other. It goes down by
itself when each is resolved. A fixed number of queries, no N+1.

**The tokens.** Table `push_tokens`: one per `user_devices` row (FK, cascade), `platform`
`IOS`|`ANDROID`, the token (≤ 1024: a unique btree rejects keys over ~2700 bytes), and for
iOS the APNs environment. `PUT /api/v1/users/me/push-token` (session + CSRF) stores it for
the session's device (the access token's `did`, never the body or the device cookie),
locked like logout and refused if the access predates a session close; saves of one token
queue on an advisory lock. Only for a platform whose provider is configured (else 422).
`DELETE` removes it. It also goes on logout, device revocation, password change and every
other close of all sessions, account deletion, the 30-day stale device purge (cascade), and
Apple's 410 or FCM's `UNREGISTERED`; the hourly cleanup drops any left on revoked devices.
**Idleness does not remove it** (owner, 3 Dec): the session still expires after 24 h, but
the phone keeps getting notifications, and tapping one leads to sign in. Never logged nor
returned. **Accepted risk:** a token PUT from another account moves there (logged as a
security event); it is not guessable and the provider binds it to its device.

**The outbox.** Table `push_outbox`, written **in the same transaction** as its cause, so a
rollback sends nothing and a provider outage never blocks the cause:

- `ALERT` (sound and banner): the Activity events addressed to the user themselves
  (audience `SELF`: invitation, enrollment approved/rejected/closed, place from the waiting
  list, tee time, own match result, notices to the organizer) and a friend request received.
- `BADGE` (silent, only the number): anything else that changes it (a friend's
  achievement, an invitation answered, a hole validated, Activity seen, a match opening or
  closing). Several pending `BADGE` rows of one user are sent as one.

Nothing is queued for a user who has no token, nor from someone who blocked them.

**The sender.** A periodic job in the `lifespan`, like the quick match closing: every 10 s,
under a Postgres advisory lock, claims rows with `SKIP LOCKED` and a 2-minute lease,
**computes the number when sending** (never stale), and sends to every token of the user.
Retries after 30 s, 2 min and 10 min; dropped at the 5th failure (an hour-old alert is
noise); sent and dropped rows purged after 7 days. Off in tests.

**The providers** (ports in `application`, adapters in `infrastructure`):

- iOS: **APNs directly** over HTTP/2, a provider JWT (ES256, cached 50 min) signed with a
  **new .p8 key only for APNs** (`APNS_KEY_ID`, `APNS_PRIVATE_KEY`, never Sign in with
  Apple's; `APPLE_TEAM_ID`), topic
  `APPLE_BUNDLE_ID`. Alert: `aps.alert`, `aps.badge`, `aps.sound`; silent: `aps.badge` only.
  Nothing for iOS goes through Google.
- Android: **FCM HTTP v1** with a service account (`FCM_SERVICE_ACCOUNT_JSON`): a
  notification with `notification_count`, or a data message when silent.
- Off (404) while both are missing; with one, only its platform's tokens. A half or
  malformed provider does not start outside development, like Sign in with Apple.

**The text** is in the user's language, with detail («Te han invitado a Torneo de
Navidad», «Tu salida: sábado 9:10») and never a handicap, an email or a report. The payload
carries only an **internal route** to open, checked by the app against its own routes.

## Alternatives Considered

- **FCM for both**: one sender, but Google would see every iOS notification. **Sending
  inside the request**: a slow or failing provider would slow or fail the cause.
- **A generic text** («Tienes novedades»): more private, much less useful (owner's choice).
  **Web Push for the PWA and browsers**: a third channel; later.

## Consequences

- In two parts. **This one**: the tokens and the badge, with two additive migrations
  (`push_tokens`, and GIN indexes on the match players, built concurrently). **Next**: the
  outbox (`push_outbox`), the sender and the APNs/FCM adapters.
- Manual steps: Push Notifications on the App ID and a new APNs key; a Firebase project for
  Android only; `APNS_KEY_ID`, `APNS_PRIVATE_KEY` and `FCM_SERVICE_ACCOUNT_JSON` in Render
  (the Apple team and bundle ids are already there); review both stores' privacy answers.
- The web asks for permission from a card in Activity and a switch in the profile, never on
  opening (web ADR-018); the apps get a small native plugin (iOS 1.1, Android 1.2).
