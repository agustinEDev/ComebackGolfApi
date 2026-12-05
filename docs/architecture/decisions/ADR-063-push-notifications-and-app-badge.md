# ADR-063: Push Notifications and the App Icon Badge

**Status:** Proposed
**Date:** December 3, 2026
**Version:** Unreleased
**Context:** Store apps (Capacitor) - App Review guideline 4.2; OWASP A01, A02, A04, A09
**Related:** ADR-060 (Sign in with Apple, ES256 signing), ADR-064 (the account's language and
time zone), the Activity feed and its unseen count

---

## Context

The apps load the website. App Review may reject an app that adds nothing native (4.2),
and players want to know about invitations, tee times and results without opening it. A
WebView cannot set the iOS icon number; with the app closed only a push can change it.

## Decision

**The number** (owner, 3 Dec 2026; `GET /api/v1/users/me/badge`), capped at 99: the Activity
`unseen_count` (the feed's rule) **plus one per thing waiting for the user**, the same as
the dashboard's «Requiere tu atención»: tournament invitations not answered (pending, not
expired), each match open for scoring today (in progress, or scheduled for today in the
course's time and past its opening hour, the own scorecard not handed in) or with rival
holes to validate, counted **once per match**, quick matches in progress, each own
competition with requests to approve,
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

**The outbox** (owner's table, 4 Dec 2026). Table `push_outbox`, written **in the same
transaction** as its cause (a port on the cause's session; Activity through one hook for the
events it actually inserts and every one it withdraws, by competition too), so a rollback
sends nothing and a provider outage never blocks the cause. Nothing is queued while no
provider is configured, for a user without a token, nor caused by someone in a block with
them. Params come from a closed list.

- `ALERT` (sound, in the account's language, else Spanish or English by its country;
  ADR-064): the user's own notices (invitation, enrollment, tee time, own results, organizer
  notices, «player joined» grouped per competition for 10 minutes) and a friend request. Its
  route is **where the user acts**: invitations, the tournament schedule, the match, else
  the competition. Who pressed «Terminar» gets only the number of their quick match result.
- `BADGE` (silent; no actor: it only refreshes the recipient's own number): anything else
  that changes it (friends' events, own achievements, Activity seen or withdrawn,
  friendships, blocks and unblocks (both sides: the blocked user may notice the number
  change; accepted), invitations, requests, enrollments, every scoring change (a tee group
  withdrawal too), envelopes (also those opening by themselves when read), rounds (their
  match and tee group players, before and after), generated matches, a handicap set or
  cleared). A job (every minute) adds what changes with nothing written, once each: scoring
  that opens by itself and invitations that expired in the last day (a longer outage leaves
  older ones to the next change; a marker table in the same transaction, `ON CONFLICT DO
  NOTHING`, purged after 7 days). One waits per user (partial unique index): a new one
  merges into it and locks it until its cause commits, so each transaction enqueues
  **once**, at its end, with every user (rows always locked in the same order). What
  Activity withdraws is noted for the open transaction only. A notice replacing an identical
  one (another RFEG pass) and a friend request repeated within 24 h only refresh the number;
  the replacement takes over the pending alerts of the one it replaces.

**The sender.** Every 10 s, under an advisory lock, claims whole users, those with alerts
first (`SKIP LOCKED`, 3-minute lease by the database clock; a minute must be left before
each user and each send; 10 s per query) and sends with
nothing locked; rows are given back only under their own lease (locked and checked
first; at most one number per user waits again, the rest are dropped), a user whose part fails
gets one failure without stopping the pass, and what reached a device is never resent. An
alert whose source is gone (event withdrawn, request answered) or whose actor is now in a
block with the recipient does not sound. Blocks and sources come from the social module
through a port (`ICausasDeLosAvisos`); ids travel as one array and rows in batches. Per user: one alert, or «Tienes N novedades» (N units) to Activity, or only the
number, **computed when sending**. An alert older than 12 h is dropped, unless quiet hours
held it: from 23:00 to 08:00 (in the account's time zone, else Madrid; ADR-064) alerts wait, checked again
right before each audible send. A provider gets the alert's own 12 h expiry (10 more minutes
from the send only for one held by quiet hours). A silent number
equal to the last one that device got (`push_tokens.last_badge`, reset when a token is
saved) is not sent again; an alert always carries it. Retries after 30 s, 2 min, 10 min,
10 min; dropped at the 5th failure; purged after 7 days. Off in tests.

**The payload** (what the apps read):

- iOS (APNs, HTTP/2, provider JWT ES256 cached 50 min, a **.p8 only for APNs**, topic
  `APPLE_BUNDLE_ID`): alert `{"aps": {"alert": {"body"}, "badge", "sound": "default"},
  "route"}`, priority 10; silent `{"aps": {"badge"}}`, priority 5, push type `alert`.
- Android (FCM HTTP v1, service account): alert `notification.body`,
  `android.notification.notification_count`, `data.route`, `data.badge` (a string);
  silent: data only, `data.badge`.
- 410 (only if the token was saved before its `timestamp`), `BadDeviceToken`,
  `UNREGISTERED`, `SENDER_ID_MISMATCH` drop the token. Off (404) while both providers are
  missing; a half provider does not start outside development. Hosts are fixed in code.

## Alternatives Considered

- **FCM for both**: one sender, but Google would see every iOS notification. **Sending
  inside the request**: a slow or failing provider would slow or fail the cause.
- **A generic text** («Tienes novedades»): more private, much less useful (owner's choice).
  **Web Push for the PWA and browsers**: a third channel; later. **A column on
  `invitations`** for the expiry marker: an ALTER on a live table for a job's bookkeeping.

## Consequences

- Five additive migrations: `push_tokens`, GIN indexes on the match players (built
  concurrently), `push_outbox` (with `push_tokens.last_badge`) and the two marker tables.
  New dependency: `httpx[http2]` (h2, MIT). Device paths are masked in Sentry and the h2
  logs.
- Manual steps: Push Notifications on the App ID and a new APNs key; a Firebase project for
  Android only; `APNS_KEY_ID`, `APNS_PRIVATE_KEY` and `FCM_SERVICE_ACCOUNT_JSON` in Render
  (the Apple team and bundle ids are already there); review both stores' privacy answers.
- The web asks for permission from a card in Activity and a switch in the profile, never on
  opening (web ADR-018); the apps get a small native plugin (iOS 1.1, Android 1.2).
