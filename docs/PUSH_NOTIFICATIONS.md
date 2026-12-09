# Push notifications: what moves the badge and what the apps read

Operational detail of [ADR-063](architecture/decisions/ADR-063-push-notifications-and-app-badge.md):
the decision lives there; this page lists every cause and the payload contract, and is
updated whenever a cause is added.

## What the number counts

The Activity `unseen_count` plus one per thing waiting for the user: tournament invitations
not answered (pending, not expired), each match open for scoring today (in progress, or
scheduled for today in the course's time and past its opening hour, the own scorecard not
handed in) or with rival holes to validate, counted once per match, quick matches in
progress, each own competition with requests to approve, envelopes to deliver, sessions
without matches, places assigned from the waiting list, handicaps not updated with the RFEG,
pending friend requests (one in all, like the card) and a missing handicap. An unseen
Activity entry matched by type and source (the invitation, the round of a waiting-list
place, the competition of handicaps not updated or not found; a friend request; a quick
match reopened and still in play, ADR-065) does not add another while that item is counted;
once it is not, it counts like any other.

## What queues a silent BADGE

A BADGE carries no actor (it only refreshes the recipient's own number) and goes in the
same transaction as its cause. Each transaction enqueues **once, at its end**, with every
user gathered: the outbox locks each user's waiting row, and one call locks them always in
the same order (several calls could deadlock with another transaction).

| Area | Change | Who gets it |
|---|---|---|
| Activity | events published for the author's friends, own achievements, the feed seen | author / friends / viewer |
| Activity | anything withdrawn (also by competition: a tournament cancelled or reopened, a close republished) | whoever saw it: author, friends |
| Friendships | request sent, answered, removed; block and unblock | both sides (the blocked user may notice; accepted) |
| Invitations | answered, withdrawn or closed (closing enrollment, naming captains, filling up, cancelling), in the invitation's own transaction | the invitee: the account and the one with the email verified (F-07), also without an Activity entry; only for an invitation that counted (pending, not expired), never for one waiting (on hold) |
| Enrollment | request arrives, is resolved or cancelled; withdrawal; closing enrollment | the player, the organizer, the captains (and who gets the place from the waiting list; on closing a stroke play, who was waiting for a tee window or leaves without one) |
| Teams and captains | teams formed or undone (also by approving a request or accepting an invitation), captains named (before and after) or a vacant one filled, the automatic schedule | organizer, captains |
| Competition status | cancelled, completed, back to closed (also closing enrollment, from open or in progress), back to in progress | organizer, captains, every approved player and every player of a match or tee group still there (also one who withdrew with it started) |
| Reopening enrollment | by hand or by moving the dates (R3): invitations waiting back to pending, requests count again, tee groups not started deleted, those started stop counting, handicaps not updated withdrawn | organizer, captains, every approved player, the players of what stays, the invitees of the invitations back |
| Starting the competition | by hand or by its first hole (match, tee group, organizer correction): handicaps not updated stop counting | organizer, captains, every approved player and the players of what is played |
| Ryder scoring | a hole, a validation, a card, concede, walkover, reassign, fourball player withdrawn | the match players |
| Stroke-play scoring | a hole, handing in, withdrawing (player or organizer), organizer corrections, deletions, reopening, no-show, validating a lone player, closing the window | the tee group players (and those moved) |
| Envelopes | delivered, revealed, reset, opening by themselves when read | organizer, captains, match players |
| Rounds | created, updated (players before and after, and waiting-list places), deleted, matches generated | organizer, captains, match and tee group players |
| Handicap | a missing one set or cleared (manually, RFEG, admin, bulk) | the account |
| Quick matches | started, cancelled, finished (the finisher gets only the number), also by the automatic close, published or not | players with an account |
| Quick matches | reopened (ADR-065): an ALERT for the others told, a BADGE for everyone | players with an account |

Not notified (owner's decision): hard deletion of a quick match.

**Anti-harassment.** A friend request sounds at most once a day per (recipient, actor); a
quick match reopened or finished, at most once a day per (recipient, match, reason), counted
from when the last one was enqueued or sent. The
rest only move the number.

## What changes with nothing written

A job in the lifespan (every minute, advisory lock `612_2026`, only with APNs or FCM
configured and off in tests), each part in its own session:

- **Scoring that opens by itself** (6:00, 12:00, 18:00 in the course's time zone, or a tee
  sheet's first tee time; Ryder sessions scheduled or in play and every stroke-play tee
  window, whatever its round status): a marker in `round_opening_notices` (round, opening
  time) with `ON CONFLICT DO NOTHING`; a round moved to another time is a new opening.
- **Invitations that expire**: pending ones that expired in the **last day** (a longer outage
  leaves older ones to the next change of that user), 500 a pass, with a marker in
  `invitation_expiry_notices` (invitation, expiry); a new deadline that expires is notified
  again. Notified: the account it was sent to and whoever has its email verified (one query).

Markers older than 7 days are purged hourly. All the openings of a pass are marked in one
statement (`INSERT … ON CONFLICT DO NOTHING RETURNING`), and only those it inserts are
notified.

## Deleting an account

`push_outbox` has no foreign key to `users` (ADR-063): enqueueing does not lock the account,
so it never crosses an account deletion (account first, then its rows). Anonymising the
account deletes its rows with the last personal data deleter, after the invitations: a
cause that already locked its invitation merges its badge into the waiting one, and taking
that row first would cross it again. A row left behind (an enqueue that committed after it)
belongs to an account without tokens: the sender drops it and the purge removes it after 7
days.

## Pending causes

- Verifying or changing an email: invitations sent to that address start or stop counting
  for the account, and nothing refreshes its number until the next change.

## Follow-ups

Internal improvements, not causes:

- An index for the openings candidates (rounds by date with a tee sheet) if the table grows;
  today the pass reads a three-day window.
- `rondas_entre` still lives on the openings port; moving it to the round repository was
  left out (the in-memory repository does not know competition statuses).

## What the apps read

- iOS (APNs, HTTP/2, provider JWT ES256 cached 50 min, a `.p8` only for APNs, topic
  `APPLE_BUNDLE_ID`): alert `{"aps": {"alert": {"body"}, "badge", "sound": "default"},
  "route"}`, priority 10; silent `{"aps": {"badge"}}`, priority 5, push type `alert`.
- Android (FCM HTTP v1, service account): alert `notification.body`,
  `android.notification.notification_count`, `data.route`, `data.badge` (a string);
  silent: data only, `data.badge`.
- 410 (only if the token was saved before its `timestamp`), `BadDeviceToken`,
  `UNREGISTERED`, `SENDER_ID_MISMATCH` drop the token. Off (404) while both providers are
  missing; a half provider does not start outside development. Hosts are fixed in code.
