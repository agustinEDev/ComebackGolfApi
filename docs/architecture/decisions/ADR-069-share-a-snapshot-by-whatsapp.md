# ADR-069: Sharing a Snapshot by WhatsApp (Image + Link)

**Status:** Accepted · **Date:** December 18, 2026 · **Version:** 2.91.0 (screens: 2.92.0, next)
**Supersedes:** ADR-068 (released in 2.91.0), whole: same decision, with what each share opens
**Context:** WhatsApp integration, phase 2 (share); OWASP A01, A02, A04, A05, A09
**Related:** ADR-066/067 (card, Worker), ADR-059 (deletion), ADR-064 (language, zone), ADR-038/041

## Context

Players post results in the group chat. The owner (16 Dec 2026): only a **standings** (overall,
or your match's) or a **scorecard** is shared, plus the profile stats, with a striking image
(the brand's paper, Montserrat, 1200 x 630, light on Deep Forest, dark on Sand) and a link that
opens the image, the big logo and the stores without the app. Names are fine.

## Decision

**A share is an immutable snapshot** (module `share`), table `shares`: `id, fingerprint, kind,
scope, target_id, shared_by, theme, language, time_zone, snapshot JSONB (version inside),
player_ids, created_at, gone_at`; unique `fingerprint`, indexes `(shared_by, created_at)`,
`(scope, target_id)`, GIN `player_ids`. The link never expires; in play the image says «En
juego · 13:40» (the moment of sharing, in the sharer's zone).

**What can be shared** (`kind` / `scope`), each only where the app already shows it:
- `STANDINGS` / `OVERALL` (the competition): Ryder, the team score; Stableford, points; Medal,
  gross strokes and net to par («−3», «Par»), what it is ranked by (the stroke-play standings
  gain `gross_strokes` / `net_strokes`). Live rows say how many holes they have played.
- `STANDINGS` / `ROUND` (the round): stroke play, the «Clasificación de la franja» tab of the
  group screen. There is no per-group standings in the code; this is «your match's» one.
- `STANDINGS` / `RYDER_MATCH` (the match): its players and result («2&1», «3UP» thru 12). A
  finished one without a result (walkover, conceded) is not shared (409 `NO_RESULT`).
- `STANDINGS` / `QUICK_MATCH`: a finished quick match (else 409 `NOT_FINISHED`), with each
  playing handicap, by THE calculation of Activity (`clasificacion_de_la_partida_rapida`): who
  counts (9 holes at least; none, `NO_SCORES`), ties by the played index, one alone counting
  has no position; match play, its players and result as Activity's («3&2», `Partido`).
- `SCORECARD` / `RYDER_MATCH`, `STROKE_GROUP` or `QUICK_MATCH` + `subject_id` (read, not
  stored; account, or quick-match participant: a guest too): the 18 holes (one row if it ended with nine), only
  validated ones, strokes and Stableford points per hole (a pickup «—», 0), playing handicap,
  gross, net to par, total; live, thru N (last hole). Foursomes: the pair's ball, no points.
  Someone with `share_activity` off is «Jugador» (no handicap) in what others share, and only
  he shares his card (others: the same 404); also a quick-match player the viewer can't see.
- `STATS` / `PROFILE` (the target is the sharer's account: their own stats): handicap («+2,1» if plus) and trend, best
  round (lowest gross of the 18-hole rounds the stats count, capped per origin by
  `MAX_ROUNDS_AGGREGATED`: new `best_round`), gross birdies, rounds («100+» at the cap).
Stroke play keeps 5 rows centred on the sharer; without a position, the top 5. No holes or
rounds: 409 `NO_SCORES`; a pair kind/scope that does not exist: 422 `SHARE_NOT_SUPPORTED`.

**Reference.** `secrets.token_urlsafe(24)` (192 bits); only its SHA-256 is stored: a DB leak
gives no links, rotating `SECRET_KEY` voids none; never handed out twice (no dedup).

**Creating.** `POST /api/v1/shares {kind, scope, target_id?, subject_id?, theme, language?,
time_zone?}`: session, CSRF, terms; no verified email. Read **through the owning module's use
cases with the sharer as viewer** (standings, scoring views, shared quick match, stats): their
rules apply as they are. Can't see or missing: one 404 `SHARE_TARGET_NOT_FOUND` (also cancelled
or draft); not started, finished or scored: 409 `SHARE_NOT_AVAILABLE` (`reason`). The sharer is
named as the app shows them (alias). Language: body, account, `es`; zone: body, account, Madrid.
Locks, in the account deletion's order: the sharer, the accounts shown (by id; one deleted
meanwhile is saved as «Jugador»), then the daily quota (advisory, per account). 201 `{url:
<first FRONTEND_URL>/c/<ref>, image_paths, text}`. Snapshot: texts cut (100 / 60), 8 KB
checked before saving (422 `SHARE_TOO_BIG`); unreadable shows as gone; account ids only in
`player_ids`, in the order of the names; never emails, indices, categories or extra rows.

**Public reads** (`ref` not 32 base64url chars: 404 before the DB):
- `GET /shares/{ref}`: `state` `OK`/`GONE`, `kind`, `scope`, `theme`, `label`, `chip`, `title`,
  `headline`, `sharer_name`, `image_path`; with a session, `open_path`, a web screen whose
  rules decide on entering: `OVERALL`, `/competitions/{id}/leaderboard`; `ROUND`,
  `RYDER_MATCH`, `STROKE_GROUP`, `/competitions/{id}`; `QUICK_MATCH`,
  `/quick-matches/{id}/shared`; `PROFILE`, `/stats` to the sharer and `/players/{sharer}` to
  anyone else, by THE profile's rule (`me_bloqueo`): none if the account is not active or its
  owner blocked the viewer (a viewer who blocked him, or both, does get it; `share_activity`
  off does not matter). None: the web goes to the dashboard. Unknown: 404 `SHARE_NOT_FOUND`.
- `GET /shares/{ref}/card`: Open Graph HTML like ADR-066's; not live, the generic one. The
  image URL is absolute only for a plain `Host` of the web's cookie domains (or local).
- `GET|HEAD /shares/{ref}/image/v{n}/{light|dark}.png` (`v{n}`: template version): painted
  on a miss and kept in a small per-process LRU (64); HEAD never paints; a query string is a
  404. `public, max-age=31536000, s-maxage=86400, immutable`: only Cloudflare drops it after a
  day (a deletion lasts that there); browsers and WhatsApp keep their copy. CORP cross-origin.

**Deletion.** A target gone (competition deleted, round or match regenerated) is seen on read:
the snapshot is emptied (`gone_at`, CHECK), generic page and card, image 404 `no-store`. The
account is anonymised, not deleted, so the `shared_by` cascade never fires: an
`IBorradorDeDatosPersonales` (ADR-059), in the deletion transaction, deletes the sharer's
shares and, in every other snapshot listing him (GIN on `player_ids`), turns his name into
«Jugador» and drops him from the list. No removal by hand.

**Rendering** (infrastructure): SVG templates (S-* artboards), texts escaped and cut with «…»;
`resvg-py` 0.5 (MIT, holds the GIL: ~40 ms) with only the bundled Montserrat (OFL 1.1), 35-60
KB. Two threads per process; 3 s only to wait for a slot; any painting error, 503 `no-store`.

**Limits and security.** Create 20/min and 200 rows per 24 h per user (429
`SHARE_LIMIT_REACHED`); reads, card and image `limite_de_lo_publico`. A01
the owner module's rules, public reads give only the image's facts; A02 192-bit reference,
hash at rest; A03 escaped SVG and HTML, enums, `extra=forbid`; A04 budget, LRU, semaphore;
A05 CSP, `noindex`; A07 session + CSRF; A08 hashes in `requirements.lock`; A09 `/shares/` and
`/c/` hidden by `rutas_con_token_tapado`; A10 nothing fetched from outside.

**Architecture.** `src/modules/share`, ports in application, adapters calling the owners' use
cases; import-linter: `share-no-foreign-infra`, `nadie-importa-share`, `resvg_py` only in infra.

**Worker and web** (web ADR-021): the Worker also takes `www…/c/*` (bots get the card); the
page `/c/:token` shows the big logo, the image, the stores and, with a session, the button.

## Consequences

- An image outlives later changes, by design. **Rollback REQUIRES `downgrade`** (an older
  version can't read the new kinds; from this one an unknown kind/scope reads as gone): it
  deletes the card, stats and quick-match standings (`STANDINGS`/`QUICK_MATCH`) shares;
  `f6a8c0e2b4d7`'s drops the table (`/c/`: generic page).
