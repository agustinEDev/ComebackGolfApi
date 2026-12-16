# ADR-068: Sharing a Snapshot by WhatsApp (Image + Link)

**Status:** Proposed
**Date:** December 16, 2026
**Version:** Unreleased
**Context:** WhatsApp integration, phase 2 (share); OWASP A01, A02, A04, A05, A09
**Related:** ADR-066/067 (card, Worker), ADR-059 (deletion), ADR-064 (language, zone), ADR-038/041

## Context

Players post results in the group chat. The owner (16 Dec 2026): only **two things** are shared,
a **standings** (a tournament's overall one, or the one of your match) or a **scorecard**, plus
the profile stats, with a striking image (brand paper with perforation, Montserrat, 1200 x 630,
light paper on Deep Forest, dark paper on Sand) and a link. Whoever opens it without the app sees
the image, the big logo and the store buttons; the detail needs the app. Names are fine.

## Decision

**A share is an immutable snapshot** (module `share`), table `shares`: `id, fingerprint, kind,
scope, target_id, shared_by, theme, language, time_zone, snapshot JSONB (version inside),
player_ids, created_at, gone_at`; unique `fingerprint`, indexes `(shared_by, created_at)`,
`(scope, target_id)`, GIN `player_ids`. The link never expires; in play the image says «En
juego · 13:40» (the moment of sharing, in the sharer's zone).

**What can be shared** (`kind` / `scope`), each only where the app already shows it:
- `STANDINGS` / `OVERALL` (the competition): Ryder, the team score; Stableford, points; Medal,
  gross and net strokes (the stroke-play standings gain `gross_strokes` / `net_strokes`).
- `STANDINGS` / `ROUND` (the round): stroke play, the «Clasificación de la franja» tab of the
  group screen. There is no per-group standings in the code; this is «your match's» one.
- `STANDINGS` / `RYDER_MATCH` (the match): its players and result («2&1», «3UP» thru 12).
- Next PR: `STANDINGS` / `QUICK_MATCH`, `SCORECARD` (18 holes in miniature, strokes and
  Stableford points per hole, gross, net to par with the frozen playing handicap) and `STATS`
  (handicap and trend, best round, birdies, rounds; no chart).
Stroke play keeps 5 rows centred on the sharer (clamped); without a position (organiser, admin,
not started, NR/NP), the top 5.

**Reference.** `secrets.token_urlsafe(24)` (32 chars, 192 bits); only its SHA-256 is stored: a
DB leak gives no links and rotating `SECRET_KEY` voids none (unlike ADR-066's HMAC). Not stored,
so never handed out twice: no dedup; the web creates one share per sheet and theme.

**Creating.** `POST /api/v1/shares {kind, scope, target_id, theme, language?, time_zone?}`:
session, CSRF, terms; no verified email. The snapshot is read **through the owning module's use
cases with the sharer as viewer** (leaderboard, overall and round standings), so their rules
(private, the friends' key, admin) apply as they are. Can't see or missing: one 404
`SHARE_TARGET_NOT_FOUND`; not started: 409 `SHARE_NOT_AVAILABLE` (`reason`). Language: body,
account, `es`; zone: body, account, `Europe/Madrid`. The account is locked active (ADR-059)
before the budget is counted. 201 `{url: <first FRONTEND_URL>/c/<ref>, image_paths, text}`.
Snapshot: max 8 KB (CHECK 16 KB); short names as the sharer sees them; account ids only in
`player_ids`; never emails, indices, categories or rows beyond five.

**Public reads** (`ref` malformed or over 64 chars: 404 before the DB):
- `GET /shares/{ref}`: `state` `OK`/`GONE`, `kind`, `scope`, `theme`, `label`, `chip`, `title`,
  `headline`, `sharer_first_name`, `image_path`; with a session, `open_path` (the target's
  screen, whose rules decide). Unknown: 404 `SHARE_NOT_FOUND`.
- `GET /shares/{ref}/card`: Open Graph HTML like ADR-066's (escaped, no script, `no-store`,
  `noindex`, `no-referrer`); not live: the generic one. The image URL is absolute from the
  request only when its `Host` belongs to one of the web's cookie domains (or is local): a
  forged Host cannot point the card elsewhere; otherwise the brand image.
- `GET|HEAD /shares/{ref}/image/v{n}/{light|dark}.png` (`v{n}`: template version): painted on a
  miss; `public, max-age=31536000, s-maxage=86400, immutable` (a day at Cloudflare, so a deletion
  lasts a day at most), `Cross-Origin-Resource-Policy: cross-origin`, `noindex`.

**Deletion.** A target gone (competition deleted, round or match regenerated) is seen on read:
the snapshot is emptied (`gone_at`, CHECK), generic page and card, image 404 `no-store`. Next
PR, in the account deletion transaction (ADR-059): the sharer's shares are deleted and, in every
other snapshot listing him (`player_ids`), his name becomes «Jugador». No removal by hand.

**Rendering** (infrastructure): Python SVG templates (the `Papel` frame of the chosen design,
the original wordmark paths), texts escaped, long names cut with «…» measured with Pillow;
`resvg-py` 0.5 (MIT; resvg Apache-2.0 or MIT) with only the bundled Montserrat 700-900 (SIL OFL
1.1, `OFL.txt` beside) and `skip_system_fonts`: the same PNG in CI and Render (40-60 KB);
quantized if over 300 KB. A worker thread, two at a time per process, 3 s (503 `no-store`).

**Limits and security.** Create 20/min, 200/day and 200 rows per 24 h per user (429
`SHARE_LIMIT_REACHED`); reads `limite_de_lo_publico`. A01 the owner module's rules, public reads
give only the image's facts; A02 192-bit reference, hash at rest; A03 escaped SVG and HTML, enums,
`extra=forbid`; A04 budget, semaphore; A05 CSP, `noindex`; A07 session + CSRF; A08 hashes in
`requirements.lock`; A09 `/shares/` and `/c/` covered by `rutas_con_token_tapado`; A10 nothing
fetched from outside.

**Architecture.** `src/modules/share`; ports in application (`ILectorDeClasificaciones`,
`IDestinosDeLosCompartidos`, `IReferenciasDeLosCompartidos`, `IPintorDeImagenes`); adapters call
competition's use cases (as `invite_link`). import-linter: `share` in the layer and purity
contracts, `resvg_py` forbidden outside infrastructure, new `share-no-foreign-infra` and
`nadie-importa-share`; provider `src.config.dependencies.compartir`.

**Worker and web** (next PRs): the `comebackgolf-invite-card` Worker also takes `www…/c/*`
(bots get the card); «Compartir» on each standings, scorecard and own stats, a sheet with
Claro|Oscuro that creates the share and preloads the PNG for `navigator.share({files})`; the
public page `/c/:token` with the big logo, the image and the stores.

## Consequences

- An image outlives later changes, by design. **Rollback:** downgrade `f6a8c0e2b4d7` drops the
  table; every `/c/` link then shows the generic page.
