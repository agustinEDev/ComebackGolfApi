# ADR-065: Reopening a Finished Quick Match

**Status:** Proposed
**Date:** December 8, 2026
**Version:** Unreleased
**Context:** API #146 (a Stableford finished with a hole unscored for everyone); OWASP A01, A04
**Related:** ADR-063 (push notifications and badge), the automatic close of quick matches

---

## Context

`COMPLETED` was a final state: a creator who finished a quick match by mistake had no way to
fix the card. The owner decided (8 Dec 2026, nine questions) that the creator can reopen it.

## Decision

**Domain.** `QuickMatch.reopen(now)`, only from `COMPLETED` and while
`now <= finished_at + 7x24 h` (app clock, inclusive) and **at most 3 times** in total
(`MAX_REOPENS`, `reopen_count`) → `IN_PROGRESS`, `finished_at = NULL`, `reopened_at = now`. It is **not** a transition of the general table: with it, `start()`
would restart a finished match. `complete(now)` stores `finished_at`, so the 7 days count from
the **last** finish. `reopen_deadline` / `can_be_reopened_at` live only in the domain; the
DTO asks them. `started_at` and `played_at` never move. Errors carry their `error_code` at the
root of the 409: `QUICK_MATCH_NOT_COMPLETED`, `REOPEN_WINDOW_CLOSED`, `REOPEN_LIMIT_REACHED`
(a 4th reopening; finishing after the 3rd still works). A reopened match
(`IN_PROGRESS` with `reopened_at`) **cannot be cancelled** (owner, 8 Dec 2026): it was
played, and cancelling would lose its results; the creator finishes it to restore it.
`cancel()` answers 409 `REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED` (`can_be_cancelled()` is
the same rule), and the automatic close never reaches it (it completes a reopened match).

**Route.** `POST /api/v1/quick-matches/{id}/reopen` (session, CSRF, 20/hour) → 200 with the
match. 404 if it does not exist, the caller does not play it or the creator trashed it; 403
for another player (404 if that player trashed it: for them it does not exist). The DTO adds
`finished_at`, `reopen_until`, `reopens_left`, `reopened_at`, `can_reopen` (the caller is the
creator, completed, inside the window, with reopenings left and not in their trash) and
`can_cancel` (the creator, and the domain says it can be cancelled).

**One transaction** with the match row locked: reopen and save; then, through the port
`QuickMatchReopeningInterface` on the same session, Activity locks the players, withdraws
`QUICK_MATCH_FINISHED` and the round achievements of **every** player (not the ones flagged
`from_tournament`): hole in one, eagle, birdie, personal best («best card») and new course,
whatever the round publisher emits, keeping the withdrawal notes so they come back with their
date and hidden state when it is finished again (the result's note keeps only its date, see
**Back to its place**); replaces any earlier `QUICK_MATCH_REOPENED` and publishes the new one; and enqueues the
push once. If anything fails, nothing is reopened. «New course» is withdrawn, not handed over:
`keep_only_the_oldest` gives it back on the next finish.

**Who is told.** Participants with an active, non-anonymised account, except the creator,
guests and whoever trashed it. `QUICK_MATCH_REOPENED` is SELF, sounds (ALERT) with the creator
as actor (a block silences the push, not the Activity entry) and payload `golf_course_id`,
`course_name`, `player_id`, `player_name`, `reopened_at`. Text: «{creator} ha reabierto la
partida en {course}» / «{creator} has reopened the match at {course}» (without a course,
«vuestra partida rápida» / «your quick match»); route `/quick-matches/{id}/scoring`. Every
player with an account, the creator included, gets a BADGE. The entry stays when the match is
finished again; a new reopening replaces it.

**Anti-harassment.** At most one ALERT per (recipient, match, reason) in 24 h for
`QUICK_MATCH_REOPENED` and `QUICK_MATCH_FINISHED`, counted from when the last one was enqueued
or sent (one held by quiet hours); the rest become BADGE. Friend requests keep
their (recipient, actor) rule. `course_name` joins the allowed push keys (public).

**Badge.** An unseen «reopened» notice of a match still in play counts once (the match).

**Automatic close.** A reopened match's deadline counts from `reopened_at` (end of the next
day, course time); when it closes it goes back to `COMPLETED` even with no new strokes, and it
always publishes again, however late (it was public before; otherwise its results and «new
course» would be lost). Finishing or cancelling (by hand or by the job)
enqueues a BADGE for every player with an account in its own transaction.

**Back to its place** (owner, 9 Dec 2026). Finished again, by hand or by the job, the
republished `QUICK_MATCH_FINISHED` and achievements keep the `published_at` of their **first**
publication (and their `occurred_at`): they return to their place in Activity, not on top as
new. One rule, `ActivityEventType.keeps_its_place` (achievements and `QUICK_MATCH_FINISHED`),
read by the repository when it withdraws (it notes the date) and when it publishes (it applies
it); `WithdrawnAchievement.of` notes the hidden state only for achievements, so the result
takes the visibility of the moment. Before, the job only seemed to keep it: it publishes with
`played_at`, which matched the first publication only when that one also came from the job.
A first publication keeps today's date (now, or `played_at` from the job). Hard deletion
purges the note. Alert and badge rules are untouched; the unread count compares
`published_at` with the last visit, so an entry already seen does not count again.

**Race.** Both publishers re-read the match locked in their write transaction and publish
only if it is still `COMPLETED` with the `finished_at` they read (a version): a reopening in
between publishes nothing, and a second finish publishes its own. The version is kept as a
value: under the shared session the lock refreshes the same object that was read. Once a
match was reopened, neither publisher gives a player who trashed it its result or card
achievements (it ranks them); their «new course» stays held by it, hidden by the trash. A
first publication keeps today's behaviour (published, hidden by the trash on read).

**Trash.** A reopened match may sit in another player's trash: it is never «trashed by
everyone» while in play, so deleting the creator's account cannot hard-delete it. For that
player it does not exist: no detail, no reopening and no scoring (404); what they covered
as a scorer passes to the others (`active_scorer_ids`).

**Migration** `a9c1e3f5b7d2`: three columns (`finished_at`, `reopened_at` nullable;
`reopen_count` NOT NULL DEFAULT 0), no index, no read (valid offline). Matches completed whose
`updated_at` is in the last 7 days get `finished_at` = deployment time (a fresh week); older
ones stay NULL and cannot be reopened. Accepted: during the Render rollout an old instance
that finishes a match after the migration leaves `finished_at` NULL (not reopenable), a
window of seconds.

## Alternatives Considered

- **`COMPLETED → IN_PROGRESS` in the transition table**: `start()` would restart a finished
  match. **Withdraw only the creator's results**: the others' would describe a card that is
  being changed. **Push to everyone with no limit**: reopen/finish in a loop would spam.

## Consequences

- Trash and stats exclusion stay forbidden while in progress (409); exclusion marks survive.
- The web adds the «Reopen match» button on the finished match (its own PR).
