# ADR-068: Sharing a Snapshot by WhatsApp (Image + Link)

**Status:** Proposed
**Date:** December 16, 2026
**Version:** Unreleased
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
- Next PR: `STANDINGS` / `QUICK_MATCH`, `SCORECARD` (18 holes, strokes and points per hole,
  net to par with the frozen playing handicap) and `STATS` (no chart).
Stroke play keeps 5 rows centred on the sharer (clamped); without a position (organiser, admin,
not started, NR/NP), the top 5.

**Reference.** `secrets.token_urlsafe(24)` (32 chars, 192 bits); only its SHA-256 is stored: a
DB leak gives no links, rotating `SECRET_KEY` voids none, and it is never handed out twice (no
dedup; the web creates one share per sheet and theme).

**Creating.** `POST /api/v1/shares {kind, scope, target_id, theme, language?, time_zone?}`:
session, CSRF, terms; no verified email. The snapshot is read **through the owning module's use
cases with the sharer as viewer** (leaderboard, overall and round standings), so their rules
(private, the friends' key, admin) apply as they are. Can't see or missing: one 404
`SHARE_TARGET_NOT_FOUND`, also for a cancelled or draft competition; not started (enrolling,
or nobody placed yet, a live match without a hole): 409 `SHARE_NOT_AVAILABLE` (`reason`). The
sharer's name is the one the app shows (alias), never the legal one. Language: body,
account, `es`; zone: body, account, `Europe/Madrid`. The account is locked active (ADR-059)
before the budget is counted. 201 `{url: <first FRONTEND_URL>/c/<ref>, image_paths, text}`.
Snapshot: texts cut (100 the title, 60 a name), 8 KB checked before saving (422 `SHARE_TOO_BIG`);
one that cannot be read shows as gone. Names as the sharer sees them; account ids only in
`player_ids`, in their order; never emails, indices, categories or rows beyond five.

**Public reads** (`ref` not 32 base64url chars: 404 before the DB):
- `GET /shares/{ref}`: `state` `OK`/`GONE`, `kind`, `scope`, `theme`, `label`, `chip`, `title`,
  `headline`, `sharer_name`, `image_path`; with a session, `open_path` (the target's
  screen, whose rules decide). Unknown: 404 `SHARE_NOT_FOUND`.
- `GET /shares/{ref}/card`: Open Graph HTML like ADR-066's (escaped, no script, `no-store`,
  `noindex`, `no-referrer`); not live: the generic one. The image URL is absolute from the
  request only when its `Host` is a plain host name (and port) of one of the web's cookie
  domains, or local: a forged Host cannot point the card elsewhere; otherwise the brand image.
- `GET|HEAD /shares/{ref}/image/v{n}/{light|dark}.png` (`v{n}`: template version): painted
  on a miss and kept in a small per-process LRU (64); HEAD never paints; a query string is a
  404. `public, max-age=31536000, s-maxage=86400, immutable`: only Cloudflare drops it after a
  day (a deletion lasts a day there at most); browsers and WhatsApp keep their own copy, as
  with any image already sent. `Cross-Origin-Resource-Policy: cross-origin`, `noindex`.

**Deletion.** A target gone (competition deleted, round or match regenerated) is seen on read:
the snapshot is emptied (`gone_at`, CHECK), generic page and card, image 404 `no-store`. The
account is anonymised, not deleted, so the `shared_by` cascade never fires: an
`IBorradorDeDatosPersonales` (ADR-059), in the deletion transaction, deletes the sharer's
shares and, in every other snapshot listing him (GIN on `player_ids`), turns his name into
«Jugador» and drops him from the list. No removal by hand.

**Rendering** (infrastructure): SVG templates (the chosen `Papel` frame, the original wordmark
paths), texts escaped and without what XML 1.0 forbids, long names cut with «…»; `resvg-py` 0.5
(MIT) with only the bundled Montserrat 700-900 (OFL 1.1): the same PNG in CI and Render (40-60
KB, quantized over 300 KB). Two threads at a time per process: 3 s only to WAIT for a slot,
freed when the thread really ends; any painting error is a 503 `no-store`.

**Limits and security.** Create 20/min, and 200 rows per 24 h per user counted with the
account locked (429 `SHARE_LIMIT_REACHED`); reads, card and image `limite_de_lo_publico`. A01
the owner module's rules, public reads give only the image's facts; A02 192-bit reference,
hash at rest; A03 escaped SVG and HTML, enums, `extra=forbid`; A04 budget, LRU, semaphore;
A05 CSP, `noindex`; A07 session + CSRF; A08 hashes in `requirements.lock`; A09 `/shares/` and
`/c/` hidden by `rutas_con_token_tapado`; A10 nothing fetched from outside.

**Architecture.** `src/modules/share`, ports in application, adapters calling competition's use
cases (as `invite_link`); import-linter: `share` in the layer and purity contracts, `resvg_py`
only in infrastructure, `share-no-foreign-infra`, `nadie-importa-share`.

**Worker and web** (next PRs): the Worker also takes `www…/c/*` (bots get the card); a
«Compartir» sheet with Claro|Oscuro preloads the PNG for `navigator.share({files})`; the page
`/c/:token` shows the big logo, the image and the stores.

## Consequences

- An image outlives later changes, by design. **Rollback:** downgrade `f6a8c0e2b4d7` drops the
  table; every `/c/` link then shows the generic page.
