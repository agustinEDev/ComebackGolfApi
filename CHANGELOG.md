# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **De la fila de la clasificación a la tarjeta.** Las tres clasificaciones de stroke play
  (franja, general y scratch) traen en cada fila `played_cards`: las partidas donde ese jugador
  tiene algo anotado, con su jornada (`group_id`, `round_id`, `round_date`, `session_type`), por
  calendario, para que la web abra su tarjeta al tocarle. Solo las que quien mira puede abrir
  con `scoring-view` (tabla del 27 oct 2026): dentro, todas; con la llave de un amigo, las
  partidas de ese amigo; sin sesión, ninguna. Sin nada anotado, lista vacía. Campo nuevo y
  opcional: sin migración ni cambio incompatible.

- **Las partidas de un torneo que nadie termina se cierran solas**, como la partida rápida. Un
  Stableford no se podía completar porque tres jugadores, con los 18 hoyos validados, no
  pulsaron «Entregar», y la competición no se termina con una partida sin acabar. Ahora, al
  **acabar el día siguiente a la jornada** (hora del campo; sin zona, UTC), una tarea que pasa
  cada hora (`CierreDeFranjas`) cierra las partidas sin acabar de esa franja igual que el
  organizador al cerrar la franja: tarjeta con los 18 hoyos validados, entregada; a medias,
  retirado; sin ningún golpe, no presentado. Las tarjetas ya cerradas no se tocan.
  - **Solo con la competición en juego y algo jugado de verdad.** Si nadie ha anotado ningún
    golpe en todo el torneo (aplazado sin mover la fecha, aunque el organizador lo pusiera en
    juego a mano), no se toca nada: quedarían todos no presentados.
  - **Margen de 24 horas:** una partida tocada hace menos de un día (una tarjeta reabierta, un
    hoyo corregido) no se cierra sola; el organizador tiene ese día para corregir.
  - La competición **no** se termina sola: «Completar» sigue siendo del organizador.
  - Sin avisos: solo el número del icono. Sin migración. Al desplegar, la primera vuelta
    cierra lo que hubiera pendiente de jornadas pasadas (en PRO, a 28 dic, nada).

## [2.95.0] - 2026-12-23

### Added

- **«Confirma tu ficha» de la RFEG** (ADR-070). A quien la federación tiene con otro nombre (un
  segundo nombre de más, un apellido con guion) la app no le encontraba nunca, aunque su ficha
  viniera en la respuesta: solo valía el nombre idéntico. Ahora se le ofrecen las fichas
  **compatibles** con su nombre (`GET /handicaps/rfeg-candidates`), confirma la suya
  (`POST /handicaps/rfeg-record`) y se guarda su licencia (`users.rfeg_licence`, que viaja en el
  usuario). Desde entonces su hándicap se consulta por licencia en todos los caminos (alta,
  refresco al entrar, botón del perfil, actualización de varios y competiciones). «No soy yo»:
  `DELETE /handicaps/rfeg-record`. Ninguna ficha se asigna sin confirmar.
- **Aviso fijo «Confirma tu ficha federativa»** (ADR-070): `rfeg_record_pending` en el usuario.
  Se enciende cuando la RFEG contesta y no tiene a un jugador de España (al entrar, en el alta,
  con el botón del perfil o en la actualización de varios), nunca cuando no responde; se apaga
  al encontrarle o al confirmar una ficha. Cuenta una vez en el número del icono, junto con el
  hándicap que falta. **«No estoy federado»** (`POST /handicaps/not-federated`) lo apaga hasta
  que cambie su nombre o pulse él «Actualizar desde RFEG».

### Changed

- `POST /handicaps/update` guarda el aviso de la ficha antes de responder 404 cuando la RFEG no
  encuentra al jugador; la respuesta no cambia. Con ficha confirmada, el texto del 404 ya no
  habla del nombre.
- Cambiar el nombre o el país (el jugador o un admin) mueve el número del icono si con ello se
  apaga el aviso de la ficha.
- Un hándicap de la RFEG fuera de rango se trata como ilegible en vez de dar un error.
- `POST /handicaps/refresh-mine` devuelve también `rfeg_record_pending`.
- CI: la batería de integración tiene un tope de 30 minutos, para que una ejecución colgada no
  ocupe el runner hasta el límite de GitHub.

## [2.94.1] - 2026-12-22

### Security

- **starlette 1.11.2** (antes 1.10.0): corrige dos consumos de recursos sin límite
  (SNYK-PYTHON-STARLETTE-24583851 y SNYK-PYTHON-STARLETTE-24633707).
- **python-multipart 0.0.36** (antes 0.0.34): corrige un recorrido de directorios
  (SNYK-PYTHON-PYTHONMULTIPART-24526747). Se usa en las subidas del avatar y de la foto de
  perfil; el fallo solo afectaba a Windows.
- `requirements.lock` regenerado para las dos: solo cambian esas dos entradas.
- **Aviso de Pillow exceptuado en Dependency Review** (GHSA-rr9w-vmjp-9cg9, media, publicado
  el 22 dic 2026): afecta a `ImageMath` en Pillow <= 13.0.0, no tiene versión corregida y este
  código no la usa. Un test lo vigila y avisa de quitar la excepción al subir Pillow.

## [2.94.0] - 2026-12-22

### Security

- **urllib3 2.8.1** (dependencia de sentry-sdk): corrige CVE-2026-141412 (cabeceras del proxy
  filtradas en redirecciones por túnel), CVE-2026-141413 (gzip multimiembro que repite datos y
  agota la memoria), CVE-2026-141414 (DoS con tamaños de chunk negativos) y CVE-2026-141415
  (bucle infinito con Brotli por chunks).
- **`codeql-action/upload-sarif` 4.39.7** en el CI: corrige GHSA-r4rr-x8p7-qv2x.

### Added

- **El hándicap de cada hoyo en la vista de una partida de stroke play**
  (`GET /competitions/groups/{id}/scoring-view`, `holes[].stroke_index`): el de la barra del
  jugador, leído del campo como los metros; `null` si el campo o su tarjeta no están. Es
  informativo: los golpes que recibe siguen siendo los fijados al cerrar las inscripciones. Lo
  enseñará la tarjeta única de la web, igual que en la partida rápida.

### Changed

- **Las imágenes de compartir van en Gabarito**, la tipografía nueva de la marca, en vez de
  Montserrat: tres instancias fijas (negrita, extranegrita y negra) sacadas de la variable
  oficial de Google Fonts (OFL 1.1), un punto más finas (650, 750 y 850) porque Gabarito pesa
  más al mismo número, como en la web. Los ficheros de fuente pasan de 1,4 MB a 308 KB. Los
  textos se miden a cuerpo grande y con el motor básico de Pillow, el de la imagen de
  producción: a cuerpos pequeños medía hasta un 14 % de más y las etiquetas quedaban
  descuadradas; ahora se queda a menos de un 4 % de lo que se pinta (hasta un 9 % de más en
  textos cargados de parejas de letras que se acercan, y un par de píxeles de menos por cada
  pareja que la fuente separa, como «Tï»). La versión de la imagen pasa a 2, para que nadie
  sirva de su caché la de la tipografía anterior. Gabarito no tiene cirílico
  ni griego, ni las letras propias del vietnamita: un título en esos alfabetos sale con el
  glifo de «falta» de la fuente (el vietnamita, con la letra y su acento), sin descolocar la
  imagen. ADR-069 sigue nombrando Montserrat: la tipografía no es su decisión.
- **Dependencias** (Dependabot de diciembre, segunda tanda, sustituye a #166–#168 y
  #199–#202): fastapi 0.168.0, uvicorn 0.56.0, sqlalchemy 2.1.10, cryptography 51.0.1, idna
  3.22 y pip 26.3.1 en la imagen; en desarrollo, ruff 0.17.7, grimp 3.21 y pytest-xdist 3.9.0.
  Se han regenerado `requirements.lock`, `requirements-bootstrap.lock` y
  `requirements-mutacion.lock` (en este solo cambian idna y sqlalchemy).

### Fixed

- **Las cifras grandes de la imagen de estadísticas** ya no cuentan el espaciado tras la
  última cifra al ajustarse a su hueco: con el espaciado negativo podían salirse un par de
  píxeles.
- **La vista de la partida lee la tarjeta del campo una vez por barra**, no una por jugador.

## [2.93.1] - 2026-12-22

### Documentation

- Documentation brought up to date with v2.93.0: README (versions, counts, the `invite_link`
  and `share` modules), ROADMAP, API reference (the invite-link, share, push-token, badge and
  WhatsApp-slot routes), data model, environment variables (push, `DB_SSLMODE`), design
  document, project structure, module guides and test counts.

## [2.93.0] - 2026-12-18

### Changed

- **Shared stats open the stats or the sharer's profile**: with a session, the `open_path` of a
  `STATS` share (`PROFILE` scope) is `/stats` for whoever shared them and `/players/{id}` for
  anyone else, where the web applies what a friend and a non-friend see. It follows the
  profile's own rule (`me_bloqueo`): none (the web falls back to the dashboard) when the
  sharer's account is not active or the sharer blocked the viewer; a viewer who blocked the
  sharer, or a sharer with activity sharing off, still gets the profile.

### Documentation

- ADR-068 was released and is now obsolete: removed, and ADR-069 replaces it whole, with the
  screen each share opens. References point at ADR-069; released entries are untouched.

## [2.92.0] - 2026-12-18

### Changed

- **The overall standings of a tournament open its standings** (#189): with a session, the
  `open_path` of an `OVERALL` share is `/competitions/{id}/leaderboard`, the web's standings
  page (Ryder, Stableford or Medal), instead of the competition page. Rounds, Ryder matches and
  stroke play groups still open the competition page; quick matches and stats are unchanged.

## [2.91.1] - 2026-12-17

### Fixed

- La imagen de una tarjeta no repite el par cuando el nombre del campo ya dice el de la
  vuelta: «Golf de Meis - Par 72», no «Golf de Meis - Par 72 · Par 72» (también «Par-72» o
  «Par.72»). Con otro número («Par 3 Valencia», o el campo jugado a 9 hoyos), el par real
  detrás, como siempre: «La Reserva · Par 72».

## [2.91.0] - 2026-12-17

**La web 2.107.0 sale justo después** (la página `/c/<ref>` y el botón «Compartir»). La ruta
`www.comebackgolf.com/c/*` del Worker `comebackgolf-invite-card` se añade a mano en
Cloudflare.

Compartir por WhatsApp (ADR-068): las clasificaciones, las tarjetas y las estadísticas.
Migraciones `f6a8c0e2b4d7` (tabla nueva `shares`, sin datos; la versión anterior no la lee) y
`a7c9e1f3b5d8` (los tipos y alcances nuevos en sus CHECK; volver atrás EXIGE su `downgrade`,
que borra las tarjetas, las estadísticas y las clasificaciones de partidas rápidas
compartidas: la versión anterior no sabe leerlas). Dependencia nueva: `resvg-py` 0.5.0 (MIT),
y las fuentes Montserrat empaquetadas (SIL OFL 1.1).

### Added

- `POST /api/v1/shares {kind: STANDINGS, scope, target_id, theme, language?, time_zone?}`:
  compartir la general de un torneo (`OVERALL`: la Ryder, su marcador por equipos; un
  Stableford o un Medal, su tabla), la de una franja de stroke play (`ROUND`) o un
  enfrentamiento de la Ryder (`RYDER_MATCH`). Se lee con las reglas del torneo, como lo ve
  quien comparte: lo que no ve, el mismo 404 `SHARE_TARGET_NOT_FOUND` que lo que no existe
  (también un torneo cancelado o en borrador); sin empezar o sin nadie con puesto, 409
  `SHARE_NOT_AVAILABLE` (`reason: NOT_STARTED`), y un partido terminado sin resultado,
  `NO_RESULT`. Guarda una instantánea (cinco filas centradas en quien comparte; sin puesto,
  las cinco primeras; en el Medal, golpes brutos y neto respecto al par; en juego, los hoyos
  de cada fila) con el nombre que enseña la app de quien comparte (su alias) y, del enlace,
  solo su huella. Devuelve `url` (`<web>/c/<ref>`, no caduca), `image_paths` (claro y
  oscuro) y `text`. Sesión y CSRF, sin correo verificado; 20/minuto y 200 al día por cuenta
  (429 `SHARE_LIMIT_REACHED`). Un cuerpo que no vale (tema, tipo o alcance desconocidos, un
  campo de más), 422 `SHARE_NOT_SUPPORTED` con su texto fijo, sin repetir lo enviado (al log,
  solo qué campos fallaron y de qué tipo; en OpenAPI, ese 422); el resto de la API sigue con
  el 422 de FastAPI.
- Compartir la tarjeta de un jugador (`kind: SCORECARD`, con `subject_id`): de un partido de la
  Ryder (`RYDER_MATCH`), de una partida de stroke play (`STROKE_GROUP`) o de una partida rápida
  (`QUICK_MATCH`, también la de un invitado sin cuenta, por su `participant_id`). Los 18 hoyos
  (una sola fila si acabó con nueve), solo lo validado, con golpes y puntos Stableford por
  hoyo (la raya, «—» y 0); un punto por cada golpe que recibe en cada hoyo, jugado o no
  (hueco, el que da un «plus»); los golpes que recibe en lo jugado («Recibe 3 golpes», «Sin
  golpes», «Devuelve 2 golpes»; en match play, sobre la diferencia), bruto, neto respecto al
  par y total; en juego, «tras el N» (el último hoyo jugado). En foursomes, la de la pareja,
  sin puntos. Sin hoyos, 409 `NO_SCORES`. Quien no comparte su actividad sale como «Jugador»
  (sin hándicap) en lo que comparten otros, y su tarjeta solo la comparte él (a otro, el
  mismo 404).
- Compartir la clasificación de una partida rápida terminada (`STANDINGS` / `QUICK_MATCH`), con
  el mismo cálculo que lo publicado en Actividad (quién cuenta, puestos y desempate por el
  índice con el que jugó cada uno); un match play, sus jugadores y su resultado («3&2» si se
  decidió antes). Sin terminar, 409 `NOT_FINISHED`; nadie con nueve hoyos, `NO_SCORES`.
- Compartir las estadísticas propias (`kind: STATS`, `scope: PROFILE`, sin destino): hándicap y
  tendencia («+2,1» si es más), mejor vuelta, birdies y vueltas («100+» en el tope), sin
  gráfico. Sin vueltas, 409 `NO_SCORES`. Un tipo y un alcance que no van juntos (o con destino
  de más o de menos), 422 `SHARE_NOT_SUPPORTED`.
- Las imágenes concuerdan con el número: «1 punto repartido» (y «½»), «1 jugador», «1 punto»,
  «1 golpe», «1 punto stableford», «1 birdie», «1 vuelta», también en inglés.
- `GET /api/v1/shares/{ref}`: la ficha mínima de la página `/c/` (sin sesión; con ella,
  además `open_path`). Lo compartido ya borrado, solo `state: GONE`; una referencia mala, 404
  `SHARE_NOT_FOUND`.
- `GET /api/v1/shares/{ref}/card`: la tarjeta Open Graph para WhatsApp (siempre 200; sin un
  compartido vivo, la genérica).
- `GET|HEAD /api/v1/shares/{ref}/image/v1/{light|dark}.png`: la imagen de 1200 x 630,
  pintada desde la instantánea, inmutable en el navegador y un día en Cloudflare. Con query
  string, 404; el HEAD no pinta; las últimas, en memoria del proceso.
- Borrar la cuenta (ADR-059) borra sus compartidos y, en los de otros donde sale, cambia su
  nombre por «Jugador».
- Las estadísticas del jugador dan `best_round`: los golpes de la mejor vuelta entera (18
  hoyos) de las que ya cuentan (las mismas que `rounds_played`, con su tope por origen).
- La general de stroke play da en cada fila `gross_strokes` y `net_strokes` (los golpes de
  lo que cuenta).

### Security

- La referencia de un compartido no sale en los logs ni en Sentry (`/shares/[token]`,
  `/c/[token]`), como el token de los enlaces de invitación.

### Changed

- El vínculo nuevo de Google o Apple que hace el propio usuario
  (`GoogleAccountLinkedAuditEvent`, `AppleAccountLinkedAuditEvent` con `automatic` false)
  queda solo en el registro de auditoría, todavía HIGH: ya no va a Sentry, donde saltaba con
  cada vínculo nuevo. El automático por correo y desvincular siguen yendo, con su tope.

## [2.90.0] - 2026-12-16

**La API y la web salen juntas** (la web deja de usar `reserved_slots` y `/claim`).

Invitar por WhatsApp, rediseño tras probarlo en el iPhone (ADR-067, que sustituye la parte de
la partida rápida de ADR-066). Migración `c3e5a7b9d1f2`: columnas nulas
`invite_links.parent_target_id` (uno personal guarda su hueco en `target_id` y su partida
aquí), `used_at` y `used_by` (clave ajena ON DELETE SET NULL, con su índice parcial), y anula
los enlaces de grupo vivos de las partidas rápidas. No toca el índice único: la versión
anterior sigue creando enlaces durante el despliegue.

### Added

- Invitar por WhatsApp a un torneo (además de su enlace de grupo): `POST
  /competitions/{id}/invitations/personal {invitee_name, personal_message?}` crea una
  invitación personal, solo con el nombre (sin correo ni cupo de correos; las reglas de
  invitar de siempre). Su enlace, el personal: `POST /invite-links` con `target_kind:
  COMPETITION` y `personal_for` = el id de la invitación. Al entrar con él se ata a quien
  entra y se acepta con las reglas de siempre; atada a otro, `ALREADY_USED` (y la vista
  previa, con sesión de otro, `USED`). Antes de atarla se mira lo que impide entrar: caducada,
  torneo cerrado o en juego, plazo, ya inscrito (`ALREADY_PLAYING`, lo mismo que la vista
  previa), quitado por el organizador después de invitarle, y el perfil (400 `GENDER_REQUIRED`/`HANDICAP_REQUIRED`): sin atarla, sigue libre.
  Si aceptarla falla después (draft, equipos, sin plaza, o algo inesperado), vuelve a quedar
  libre. Quien la usó
  y sigue inscrito vuelve a abrirla: vista previa `OPEN` y entrar, `already_in`; si se fue,
  `CLOSED`. Su vista previa sigue las reglas de aceptar una invitación (con equipos que aún se
  deshacen, abierta; con el draft abierto, cerrada; sin plaza, `FULL`). Retirarla anula su
  enlace (`REVOKED`), no si ya estaba aceptada; rechazar la solicitud de quien la tenía atada
  la suelta. Solo la crea el creador del torneo. Su
  inscripción recuerda el enlace. Al organizador, «Juan ha aceptado tu invitación por
  WhatsApp a Copa». Migración `d4a6c8e0b2f4`: `invitations.invitee_email` admite nulo y
  `invitations.invitee_name` nueva (una de las dos, siempre). Volver atrás esa migración BORRA
  las invitaciones personales, también las aceptadas (las inscripciones se quedan).
- Enlace personal de cada hueco de una partida rápida: `POST /invite-links` con
  `personal_for` (el `participant_id` del hueco). De un solo uso: el primero que entra lo
  gasta (`used_at` en la respuesta), en la misma transacción que ocupa el hueco; después, la
  vista previa solo dice `USED` (como uno anulado; la tarjeta, la genérica) y entrar da 409
  `INVITE_LINK_NOT_AVAILABLE` con `reason: ALREADY_USED` (a quien lo gastó y sigue dentro,
  `already_in`). Su hueco ya no libre: `CLOSED`. «Sacar otro» de un personal da otro del
  mismo hueco, solo con el hueco libre (si no, 404). Quitar el hueco anula su enlace.
- Con sesión, quien ya juega en la partida ve el enlace personal de otro hueco como
  `ALREADY_PLAYING`.
- La barra de un hueco es FIJA, la que le puso el creador (decisión del dueño, 15 dic 2026):
  `POST /invite-links/{token}/join` no lleva cuerpo y nunca la cambia; si el creador le libera,
  el hueco vuelve con ella.
- El hueco que vuelve a quedar libre tras ocuparlo alguien con su enlace (el creador le libera
  con «Liberar» o le quita sin empezar, o se va él) trae `released: true`, solo para el creador
  y mientras se puede volver a ocupar (sin empezar, en juego o terminada hace 48 h como mucho;
  cancelada, no), también al volver a la partida: para ofrecer «Enviar otro enlace» con su
  `participant_id`. False para los demás y siempre en la vista compartida. Se guarda (sin
  migración: `freed_after_claim` en el JSONB, aparte de lo anotado sin cobertura, que no
  cambia) y se va al ocuparlo otra vez. Un hueco liberado en la época del enlace de grupo
  también: pedir su enlace crea uno personal.
- El participante que ocupó un hueco trae `slot_id`, solo para el creador (null para los
  demás): el id del hueco, para pedir su enlace (`personal_for`) y sacar otro tras liberarle.
- La vista previa trae `personal`, y en uno personal que deja entrar `tee_color` y
  `tee_gender` del hueco; sin plazas libres y sin el nombre del hueco.
- Invitar por WhatsApp desde el asistente de la partida rápida, en un toque (migración
  `e5b7d9f1a3c6`, columna `quick_matches.from_wizard`):
  - `POST /quick-matches` admite `quick_match_id` (el de la web: reintentar devuelve la misma,
    200, también si dos se cruzan; el de una de otro, 409) y `from_wizard` (solo ahí se marca). La partida del asistente sin empezar no sale
    en «Mis partidas» hasta empezar; abandonada, se BORRA sola a las 24 h de crearse con sus
    enlaces anulados (las demás pendientes siguen cancelándose a los 7 días).
  - `POST /quick-matches/{id}/participants/slot {participant_id, team?}` (creador, sin
    empezar): un sitio preparado, sin nombre ni barra (`prepared: true` en el participante),
    con el id que genera la web (201; reintentar, 200 sin crear otro, ni revive uno ya quitado u
    ocupado; el de otro participante o de una cuenta, 409). Prepararlo y confirmarlo, solo en la
    del asistente; en otra, 409 `QUICK_MATCH_NOT_FROM_WIZARD`. Su enlace se pide como el de
    cualquier hueco (`POST /invite-links` con `personal_for`); hasta confirmarlo, su vista
    previa y entrar dicen `CLOSED`.
  - `PATCH /quick-matches/{id}/participants/{participant_id}/slot {first_name, last_name?,
    tee_color, tee_gender?, team?}`: le pone nombre y barra (obligatoria, del campo; 422 si
    no); 409 `SLOT_NOT_AVAILABLE` si no es un hueco libre. Desde entonces su enlace vale.
  - Empezar con un sitio sin confirmar: 409 `SLOT_NOT_CONFIRMED`.
  - `POST /quick-matches/start` con el id de una partida guardada sin empezar (del asistente)
    la completa con los jugadores de la petición (un amigo que ya entró con su enlace no se
    repite; uno con un bloqueo con quien ya entró, 409 `PLAYERS_BLOCKED`, también al añadir un
    amigo a una partida sin empezar) y la empieza; con otro campo, formato, porcentaje, modo o barra del creador, 409
    `PENDING_SETTINGS_CHANGED`. Otra pendiente con ese id se devuelve sin tocar, como antes.
  - `DELETE /quick-matches/{id}` (creador, solo la del asistente sin empezar; 204; otra
    pendiente, 409 `QUICK_MATCH_NOT_FROM_WIZARD`): «Cancelar» el asistente la borra con sus
    sitios y sus jugadores, olvida lo que dejó en Actividad (también todos los avisos al
    creador de quien entró por WhatsApp, siga o no; uno que llegue tarde ya no se publica) y
    sus enlaces quedan anulados (`REVOKED`). A quien ya había entrado no se le avisa.

### Changed

- Quien ocupa un hueco con su enlace antes de empezar la partida queda, al empezarla, de
  anotador de sí mismo (como si hubiera entrado con ella en juego), aunque quien la empieza
  no le cuente.
- Un hueco reservado (`reserved_for_link`) lleva barra: sin ella, 422 (al añadirlo y al crear
  y empezar de una vez).
- El aviso al creador cuando ocupan su hueco dice «Juan ha aceptado tu invitación por
  WhatsApp a tu partida en X».

### Removed

- El enlace de grupo de la partida rápida: pedirlo o sacar otro de uno viejo da 422
  `GROUP_LINK_NOT_FOR_QUICK_MATCH`; los vivos se anulan en la migración.
- `POST /invite-links/{token}/claim` y `reserved_slots` («¿Eres Juan?») en la vista previa.

## [2.89.0] - 2026-12-14

**La API y la web salen juntas**: la web trae la pantalla `/i/<token>`, la tarjeta del tipo
nuevo de Actividad `INVITE_LINK_JOINED`, el botón «Invitar por WhatsApp» y el reparto de
equipos de una partida por parejas; y un Worker de Cloudflare en `www…/i/*` (en el repo de la
web) manda a los rastreadores a `GET /api/v1/invite-links/{token}/card`. Sin la web nadie crea
enlaces, así que el aviso `INVITE_LINK_JOINED` no puede sonar antes. La API es aditiva: la web
desplegada ignora el tipo nuevo y los campos nuevos.

Invitar por WhatsApp, fase 1 (ADR-066). Módulo nuevo `invite_link`. Migraciones aditivas
`b2d4f6a8c0e1` (tabla nueva `invite_links`, uno vivo por destino con un índice único parcial,
y `enrollments.joined_via_link_id`, nula, con clave ajena ON DELETE SET NULL) y `c4f6a8b0d2e3`
(`enrollments.removed_by_organizer`, false en todas las de antes, y
`quick_matches.removed_by_creator_ids`, lista vacía), y `e6b8d0f2a4c6`, un índice parcial
concurrente sobre `enrollments.joined_via_link_id`. Sin variables nuevas: la clave de los
tokens se deriva de `SECRET_KEY`, y **cambiar `SECRET_KEY` invalida todos los enlaces** (cada
creador saca el suyo otra vez).

### Fixed (tras la pasada en el Kind del 11 dic 2026)

- Los límites de los enlaces cuentan por usuario y no por enlace ni por token: encadenando
  ids se saltaba el de «sacar otro» (10/minuto y 100/día) y el de la aprobación. Vista
  previa, entrar y ocupar, en todos los tokens: 30/minuto por usuario con sesión, y sin ella
  600/minuto por red (`limite_de_lo_publico`, compartido en producción hasta BE #466);
  la tarjeta sigue por token (la piden los rastreadores).
- Un token de más de 64 caracteres ya no da 422 con el token en `input`: se mira a mano
  antes de su firma, y la tarjeta da la genérica (200) y la vista previa, entrar y ocupar,
  404 `INVITE_LINK_NOT_FOUND`.
- Decisiones del dueño:
  - Quitado por el organizador y LUEGO invitado otra vez (invitación pendiente mandada
    después de quitarle): el enlace le deja entrar como a cualquier invitado; queda
    readmitido y su invitación, aceptada. Una invitación de antes sigue dando CLOSED.
    Migración aditiva `a9c1e3f5b7d8`: `enrollments.removed_at` (cuándo le quitó o rechazó;
    las ya marcadas toman su `updated_at`).
  - Una solicitud por el enlace A que se vuelve a pedir por el B (tras sacar otro) pasa a B
    y entra al apagar la aprobación en B.
  - Al apagar la aprobación, el aviso «pide entrar» de quien entra solo pasa a
    `INVITE_LINK_JOINED` («X se ha unido con tu enlace») sin sonar, con la fecha de la
    solicitud y marcado `silent`: se resolvió y nunca cuenta como novedad en el número.
  - El nombre de la partida rápida y los de sus invitados y huecos se limpian al entrar
    como el del torneo (sin etiquetas ni invisibles), no al leerlos: una partida guardada
    antes con un nombre raro se sigue leyendo. Un invitado cuyo nombre son solo etiquetas
    («<Ana>») da un 422 que lo dice. La inicial del hueco es su primera letra («<3 Pérez»
    → «Juan P.»), y sin letra, sin inicial.
  - **La ficha de un torneo privado y lo que cuelga de ella por su id** (agenda, campos,
    barras, draft, mis partidas, invitaciones, sobres de una sesión, barras de una
    inscripción) solo la ven el organizador, un admin, quien tiene una inscripción aprobada
    o invitada y quien tiene una invitación pendiente o en espera (también la lista de
    inscritos, que antes salía vacía); quien solo pidió entrar,
    no (ve lo del enlace y su «Solicitud enviada»). Al resto, el mismo 404 que si no
    existiera, que oculta sus datos pero no que existe (el resumen es público). Un guardián
    exige la puerta, o un motivo, en cada ruta GET por el id de un torneo, una ronda o una
    inscripción. Lo jugado (clasificaciones y partidas) sigue
    con su regla (403 `PRIVATE_COMPETITION` y la llave de la Actividad); la lista de
    inscritos ya no enseñaba a nadie a quien está fuera; la vista previa y la tarjeta no
    cambian.
  - **El listado (`GET /competitions`, también «Mis competiciones») usa la misma regla**,
    en lote y una sola vez por petición (el listado la pasa a la vista, que no la repite).
    Un privado en el que solo se tiene una solicitud sale como tarjeta reducida «Solicitud
    enviada», con `limited: true` (discriminador en el OpenAPI) y solo
    `id`, `name`, `organizer_name` (como en el enlace), `start_date`, `end_date`,
    `tournament_type`, `status`, `visibility`, `user_enrollment_status` (`REQUESTED`) y
    `my_enrollment_id` (para retirarla con `POST /enrollments/{id}/cancel`). Las tarjetas
    enteras llevan `limited: false`. Diferencias que se quedan a propósito: lo jugado mira
    solo la inscripción aprobada (y la llave), y los inscritos, su alcance.
  - **El resumen público (`/summary`) de un privado**, a quien no lo ve (ni por esa regla
    ni por la llave de lo jugado), solo trae `visibility`, `tournament_type`, `has_teams`
    y `status`: sin id, nombre ni fechas. Con su solicitud pendiente, entero (lo mismo que
    su tarjeta reducida); con la llave, también. Mira la sesión: con el token caducado o
    inválido, el 401 de siempre (la web refresca y repite, como con la clasificación de la
    misma página); sin token, sin los Términos aceptados o con un fallo inesperado al
    leerla (con un aviso en el log), como un visitante, nunca un 500.
  - **Quitar o rechazar a alguien retira sus invitaciones abiertas** (pendientes o en
    espera) a ese torneo, a su cuenta y, si lo ha verificado, a su correo, igual que las
    retira quien invita: una ya vencida queda EXPIRED, su aviso de invitado sale de
    Actividad y se encola su número. Una invitación de antes de quitarle (de datos de
    antes) no le abre la ficha ni el listado, no sale en sus invitaciones (si ya venció, sí,
    como caducada), ni en el número ni en las que el feed de Actividad da por abiertas, no
    cuenta para lo que ve de los inscritos ni impide que el organizador le vuelva a invitar
    (se retira al hacerlo), y al aceptarla se retira y da 409 `INVITATION_SUPERSEDED`
    (código propio; si ya había vencido, queda caducada y da el error de siempre). Tras un
    rechazo, el enlace da CLOSED haya o no invitación previa.
  - Borrar la cuenta con solicitudes pendientes (REQUESTED): ya no la retienen (el 409 ya
    no trae `requested`); se retiran solas (CANCELLED) en la misma transacción, releídas
    con su fila bloqueada (si la aprobaron a la vez, 409 con lo que la retiene ahora), y se
    encola el número del organizador. Una que la rechazaron o cancelaron a la vez se salta,
    y nunca sale un 409 sin nada. Los avisos «X pide entrar» de esa cuenta se borran. Igual
    al borrarla un admin, al avisar Apple y en el repaso diario de borrados de Apple.

### Fixed (tras la segunda pasada en el Kind del 12 dic 2026)

- **Golpes sin cobertura a un hueco que se ocupa antes de enviarlos**: ya no se pierden.
  `POST /api/v1/quick-matches/{id}/participants/{pid}/holes/{n}/score` acepta un
  `annotated_at` opcional (la hora a la que se anotó en el móvil, la de la cola). Un golpe al
  id viejo de un hueco ya ocupado, anotado antes de ocuparlo y de quien le anotaba entonces,
  entra a nombre de quien lo ocupó, salvo que este anotara después ese hoyo (gana el último).
  Sin `annotated_at`, o con una hora posterior, el 404 de siempre: el creador no le anota
  golpes nuevos. La hora de ocupar se guarda desde ahora (`claimed_slot.claimed_at`, en el
  JSONB, sin migración): un hueco ocupado antes no la tiene y no entra nada. **La web tiene
  que mandar `annotated_at` desde la cola.**
- Y al revés: quien ocupó un hueco anota lo suyo sin cobertura y el creador lo libera antes
  de enviarse. `POST /api/v1/quick-matches/{id}/holes/{n}/score` acepta también
  `annotated_at`: lo anotado antes de liberar (o justo entonces) entra en el hueco, salvo que
  haya en ese hoyo un golpe posterior; después, o sin hora, el rechazo de siempre. La hora de
  liberar se guarda en el hueco (`released_claim`, en el JSONB).
- `annotated_at` lo pone el móvil, así que se acota en los dos casos: solo vale si la
  petición llega como mucho **6 h** después de ocupar o liberar (hora del servidor), si no es
  anterior al inicio de la partida, y, tras liberar, si quien lo manda se anotaba mientras
  ocupaba el hueco (y solo lo anotado desde que lo ocupó; una liberación de antes sin esa
  hora no cuenta); por delegación, si era quien anotaba el hueco al ocuparlo (el reparto de
  ese momento, que no cambia aunque luego se oculte o se reabra), y solo lo anotado después
  de la última liberación, si otra cuenta lo tuvo antes. Como mucho, un hoyo más que el último anotado en la partida al cambiar de
  manos. **Lo que entra así solo rellena hoyos vacíos**: nunca pisa un golpe, aunque sea más
  viejo; entonces responde 200 con el que había (por delegación) o, a quien ya no está, 409
  `HOLE_ALREADY_SCORED` («Ese hoyo ya tiene golpe»), sin datos del golpe, también si ese golpe
  era suyo. Tampoco pisa un golpe al hueco ya libre que traiga una hora anterior a
  su liberación. `annotated_at` exige zona horaria y un año entre 2000 y 2100 (si no, 422).
  Cada golpe que entra así deja un registro con los ids. Quien deja un hueco por su cuenta
  (no liberado) pierde su cola.
- Ocupar o liberar un hueco de una partida rápida terminada: hasta **48 h** después de
  terminarla (antes, los 7 días de reabrir), con un plazo propio. El detalle lo da en
  `slots_claimable_until` (aparte de `reopen_until`; null si no hay huecos libres ni ocupados).
- `GET /users/me/stats`: los torneos (total y activos) cuentan solo las inscripciones
  APPROVED; ni solicitudes (la tarjeta reducida), ni invitaciones sin aceptar, ni
  canceladas, rechazadas o retiradas, ni las de torneos borrados. Activos, de esas, las de
  torneos que aún no han terminado (ni COMPLETED ni CANCELLED; un DRAFT cuenta).
- El aviso convertido en «se ha unido» al apagar la aprobación conserva también la hora de
  la solicitud (`occurred_at`), no la de apagar.
- El aviso de Actividad de una invitación superada (anterior a una baja) no cuenta como
  novedad, ni en el número.
- `GET /competitions/rounds/{id}/groups` de una privada que no es una franja: 403
  `PRIVATE_COMPETITION` a quien no ve lo jugado, antes del 400 `NOT_A_TEE_WINDOW`.
- La vista previa del enlace de un torneo dice `CLOSED` a quien el organizador quitó o
  rechazó (con sesión y sin invitación nueva), antes de pulsar «Entrar». A quien ya está
  dentro, no (entrar le dice `already_in`).

### Added

- Aprobar cada entrada del enlace de un torneo **privado** (ADR-066). Migración aditiva
  `f1a3c5e7b9d2`: `invite_links.requires_approval`, apagada en todos los de antes, y el índice
  `ix_invite_links_target_created_at` (el último enlace de cada destino).
  - `POST /api/v1/invite-links/{id}/approval` (`{"requires_approval": true|false}`), solo el
    organizador, en el enlace vivo de su torneo, mientras siga siendo suyo, con su cuenta
    bloqueada y el límite de sacar otro (10/minuto, 100/día): devuelve el enlace con
    `requires_approval`. Sacar otro enlace la conserva, y también pedir uno nuevo tras
    anularlo (hereda la del último). Encenderla en una partida rápida o en un torneo público,
    422 `INVITE_LINK_APPROVAL_NOT_SUPPORTED` con `reason` `QUICK_MATCH` o
    `PUBLIC_TOURNAMENT`; en uno anulado, 409 con `REVOKED`; de otro, 404. Apagarla vale
    siempre: también en uno anulado y en una partida rápida (ahí no cambia nada). Cada cambio
    deja su línea de auditoría.
  - **Al pasar de encendida a apagada, aprueba** solo las solicitudes que llegaron por ese
    enlace (las de uno filtrado y ya sustituido siguen pendientes hasta apagarla en él), por
    orden de llegada y mientras quepan, solo con el torneo abierto al enlace (activo, en
    plazo, sin equipos formados ni draft abierto) y con las reglas de aprobar a mano. Se
    salta (sigue pendiente) a quien le falta perfil, tiene un bloqueo con el organizador o la
    cuenta desactivada; sin sitio se para. Mandar «apagada» otra vez no aprueba más. Va en
    la misma transacción que el cambio, con el enlace y luego el torneo bloqueados: quien
    entre mientras tanto espera y no adelanta a una solicitud más antigua; si falla, no
    cambia nada y el error sube. La respuesta dice `approved_count` (cuántas entraron) y
    queda una línea de auditoría con las inscripciones y usuarios. Cada una recibe
    «aceptado» como al aprobarla y deja de contar en el número del organizador.
  - Encendida, entrar con el enlace pasa las mismas puertas (bloqueos, quitados, equipos,
    draft, plazo, perfil, plazas; cerrado o lleno ganan aunque ya tuviera la solicitud) pero
    deja una solicitud `REQUESTED` con el enlace, que no ocupa plaza: `POST .../join`
    responde `pending_approval: true` y `already_in: false` (solo dice «dentro»; también al
    pulsar otra vez, que no cambia ni avisa nada). El organizador recibe el aviso nuevo
    `INVITE_LINK_ENTRY_REQUESTED` (Actividad y móvil): «Juan pide entrar en la Copa de
    Invierno con tu enlace» («Juan asks to join … through your link»); agrupados, «Juan y 2
    más piden entrar en …», por torneo, con Juan de actor (un bloqueo lo calla); abre el
    torneo. En el número cuenta la solicitud, no el aviso: al aprobarla o rechazarla deja de
    contar y el aviso sigue en Actividad. La aprueba o rechaza como siempre; aprobada mira la
    plaza en ese momento; rechazada, el enlace le responde CLOSED. Si el organizador ya le
    había invitado (también a su correo verificado), entra directo. Una solicitud de antes
    sin enlace se queda con él al pedirla por el enlace.
  - `GET /api/v1/invite-links/{token}` acepta la sesión (opcional): si quien mira ya está
    invitado, `requires_approval: false` para él. Sin sesión, como siempre.
  - Si el torneo pasa a público, deja de aplicarse: la vista previa dice
    `requires_approval: false` y se entra directo.
  - La vista previa y el enlace del organizador dicen `requires_approval`.

- `POST /api/v1/invite-links` (`target_kind` COMPETITION o QUICK_MATCH y `target_id`): el
  creador obtiene el enlace de su torneo o su partida rápida; si no tiene, se crea, y
  pedirlo otra vez da el mismo. `POST /api/v1/invite-links/{id}/rotate` saca otro (el de
  antes deja de valer; desde uno anulado también da uno nuevo; solo si el destino sigue
  siendo suyo; con su propio límite: 10 por minuto y 100 al día por usuario) y
  `POST /api/v1/invite-links/{id}/revoke` lo anula (204). A quien no es el creador, 404
  `INVITE_LINK_NOT_FOUND`. Crear y sacar otro comparten 100 enlaces nuevos por usuario en
  24 h: pasado eso, 429 `INVITE_LINK_LIMIT_REACHED` (el de antes sigue valiendo); pedir el
  que ya tiene y anular no gastan. La dirección, `<sitio principal>/i/<token>`; solo vale
  el token canónico. Crear, sacar otro, anular y entrar dejan una línea de auditoría en el
  log (ids del enlace, del destino y del usuario, sin datos personales ni el token).
- El token de un enlace no queda en el log de accesos de Uvicorn ni sale a Sentry (URL,
  Referer, mensaje): se ve `/invite-links/[token]`.
- `GET /api/v1/invite-links/{token}`, sin sesión: `inviter_name` (el nombre con el que se ve
  a quien invita, su alias si lo tiene; null si su cuenta ya no está activa) y del destino
  solo nombre, fecha (la de una partida, en la zona de quien invita; Madrid si no tiene),
  campo, formato, plazas libres (null con franjas), estado (`OPEN`, `CLOSED` o `FULL`) y el
  token canónico. De uno anulado, solo `target_kind` y `state: REVOKED`. Un token manipulado
  y uno de un enlace que no existe, el mismo 404. Con el límite de lo público: por red para
  quien no tiene sesión, hasta que cuente la IP real (BE #466).
- `POST /api/v1/invite-links/{token}/join`, con sesión, CSRF y sin correo verificado: en un
  torneo entra aprobado con las reglas de aceptar una invitación (su solicitud o su
  invitación pendiente quedan aprobadas; una inscripción cerrada se reutiliza; con franjas,
  entra sin franja y la pone el organizador); en una partida rápida pendiente, sin ser amigo
  del creador y, en un Fourball o un Foursomes, sin equipo. Ya dentro, 200 con
  `already_in`. Si no se puede, 409 `INVITE_LINK_NOT_AVAILABLE` con `reason`: `CLOSED`
  (cerrado, con los equipos formados o la sala del draft abierta; un bloqueo en cualquier
  sentido con el creador o, en una partida, con cualquiera de los que ya juegan; el creador
  con la cuenta desactivada; o le quitó o rechazó el organizador, le retiró su invitación
  —a su cuenta o a su correo verificado— o le quitó el creador de la partida: irse uno
  mismo no cuenta, y solo le devuelve el paso que le readmitan —aprobar su solicitud, una
  invitación nueva aceptada, que el creador le añada—, no pedir plaza él otra vez),
  `FULL`, `REVOKED` u `OWN_LINK` (el creador con su propio enlace). Sin género o sin
  hándicap en un Stableford o un Medal, 400 `GENDER_REQUIRED` o `HANDICAP_REQUIRED`. Dos a
  la vez por la última plaza: entra uno; anular mientras alguien entra espera a que termine.
- `GET /api/v1/invite-links/{token}/card`: la tarjeta de WhatsApp, un HTML mínimo con Open
  Graph («Ana te invita a Copa de Invierno», «Sáb 20 dic · La Reserva», la imagen de marca
  del sitio principal) sin script; con un token malo o de un enlace anulado, la genérica de
  Comeback Golf.
- Actividad `INVITE_LINK_JOINED` para el creador, con su aviso al móvil agrupado por el
  destino («Juan se ha unido a X con tu enlace»; varios seguidos, «Juan y 3 más»). Si el
  mismo jugador sale y vuelve, el aviso se sustituye sin volver a sonar (si su alerta aún
  no había salido, pasa al aviso nuevo); dos a la vez suenan una sola vez.
- `joined_via_link` en las inscripciones (solo para el organizador y los admin) y en los
  participantes de una partida rápida (solo para su creador).
- `PUT /api/v1/quick-matches/{id}/participants/{participant_id}/team` (`{"team": "A"|"B"}`):
  el creador pone el equipo de quien entró sin él por el enlace, o lo cambia de equipo si
  cabe, mientras la partida está pendiente. `team_pending` en cada participante dice quién
  lo espera, y empezar sin todos los equipos da 422 `PARTICIPANTS_WITHOUT_TEAM`.
- Al borrar la cuenta se anulan todos sus enlaces de invitación, en la misma transacción:
  quien pulse uno ve `REVOKED`, sin su nombre.
- Huecos reservados de partida rápida (ADR-066), con el mismo enlace. Sin migración: dos
  claves nuevas en el JSONB de los participantes (`reserved_for_link`, `claimed_slot`).
  - `POST /api/v1/quick-matches/{id}/participants/guest` acepta `reserved_for_link: true`:
    el creador guarda el sitio de «Juan» como un invitado (hándicap, barras y equipo con las
    mismas reglas; basta el nombre: `last_name` es opcional solo en un hueco), y cuenta como
    plaza. También al crear y empezar de una vez (`POST /api/v1/quick-matches/start`: un
    `GUEST` con `reserved_for_link: true`), para empezar sin Juan.
  - La vista previa de una partida lista `reserved_slots` (`participant_id` y `name`, con el
    nombre y la inicial del apellido: «Juan P.») de los huecos sin ocupar mientras se pueden
    ocupar: sin empezar, en juego y hasta 48 h después de terminar. `state` sigue diciendo
    solo si hay plaza libre (`OPEN`); los huecos van aparte. La tarjeta de WhatsApp no nombra
    huecos. Anulado o con el creador desactivado, ninguno.
  - `POST /api/v1/invite-links/{token}/claim` (`{"participant_id"}`), con sesión, CSRF y sin
    correo verificado: el invitado pasa a ser su cuenta, en su sitio y con lo anotado (los
    golpes pasan a él); empezada, juega con el índice fijado al empezar y se anota solo a sí
    mismo (los demás siguen anotando a quien anotaban, menos a él; también en Foursomes);
    sin empezar, con el hándicap de su cuenta y, si no tiene, con el del hueco. Ya lo
    había ocupado, 200 `already_in`. 409 `INVITE_LINK_NOT_AVAILABLE` con `reason`
    `SLOT_TAKEN` (ocupado por otro, o no es un hueco), `ALREADY_PLAYING` (ya juega en
    ella), o `CLOSED`, `REVOKED`, `OWN_LINK` como al entrar (también con el enlace de un
    torneo). Dos a la vez por el mismo hueco: lo ocupa uno.
  - Ocupado tras terminar: su resultado y sus logros salen en Actividad en su sitio (la
    fecha con la que salió la partida) y sin alerta al móvil; cuenta en sus estadísticas. Los
    resultados ya publicados de los demás se reescriben en su sitio (su rival o compañero
    pasa a ser su cuenta), sin avisos; al liberarlo, vuelven a nombrar al invitado. En una
    terminada, quien ocupa el hueco no pasa a anotar hasta que se reabra.
  - Ocupar un hueco sin empezar pide el perfil como entrar en un torneo: 400
    `HANDICAP_REQUIRED` en un Stableford o un Medal con hándicap si ni el hueco ni la cuenta
    lo tienen, y 400 `GENDER_REQUIRED` si el hueco no tiene barras y la cuenta no tiene
    género. Empezada, manda lo fijado.
  - El creador recibe un aviso propio, `INVITE_LINK_SLOT_CLAIMED` (Actividad y móvil), con
    `slot_name` en el payload: «Juan ha ocupado su hueco en tu partida en X» (en inglés,
    «Juan took their spot in your match at X»); agrupados, «Juan y 2 más han ocupado sus
    huecos en …». Con las reglas de siempre (un bloqueo lo calla; volver a ocuparlo no vuelve
    a sonar, tampoco si antes entró en una plaza libre: los dos avisos se sustituyen). Suena
    también con la partida terminada, para que el creador pueda liberar a un impostor; a los
    demás jugadores, nada.
  - `POST /api/v1/quick-matches/{id}/participants/{participant_id}/release`, solo el
    creador: vuelve «Juan» con lo anotado y quien lo ocupó sale, marcado como quitado (el
    enlace ya no le deja volver); lo que la partida le publicó se retira, también en una
    reabierta (su «reabierta»). 409
    `SLOT_NOT_CLAIMED` o `SLOT_CLAIM_WINDOW_CLOSED`.
  - Si quien ocupó un hueco sale él solo de la partida (sin empezar), o el creador le quita
    con el botón de siempre (`DELETE .../participants/{id}`), vuelve el hueco libre para él
    o para otro; solo si le quitó el creador queda marcado y el enlace no le deja volver.
  - Al liberar o quitar a un participante queda una línea de auditoría en el log (solo ids).
  - **Vuelta atrás**: una versión anterior de la API no sabe leer un invitado sin apellido
    (un hueco con solo el nombre); volver a ella tras esta release rompería esas partidas.
  - En cada participante, `reserved_for_link` (hueco sin ocupar), `claimed` y `slot_name`
    (el nombre del hueco que ocupó; nunca en la vista de solo lectura de los amigos).

### Changed

- Aceptar una invitación y apuntarse a una pública comparten con el enlace las reglas de
  entrar ya aprobado (`entrada_aprobada`), sin cambiar su comportamiento.
- Quitar a un inscrito y rechazar una solicitud dejan constancia de que lo hizo el
  organizador; quitar a un participante de una partida rápida, de que lo hizo su creador.

## [2.88.1] - 2026-12-10

**Tras la release, comprobar en PRO los avisos al iPhone (APNs) e Iniciar sesión con Apple**:
cryptography sube de versión mayor (51) y viene compilada con OpenSSL 4.1.1. Lo que usamos
(cargar las claves .p8 y RSA, AES-GCM, firmas ES256/RS256 con PyJWT) no cambia y los tests
pasan, pero solo PRO usa las claves de verdad.

### Changed

- **Dependencias** (Dependabot de diciembre, sustituye a #104, #105 y #135–#141): cryptography
  51.0.0, httpx 0.29.0, uvicorn 0.55.0 (el log de accesos muestra la ruta tal como llega, sin
  descodificar), bcrypt 5.1.0, sentry-sdk 2.77.0 y pillow-heif 1.9.0; en desarrollo,
  cyclonedx-bom 9.0.2. Imagen base `python:3.14-slim` con el digest nuevo (Python 3.14.10 y
  Debian 13.8) y `codeql-action/upload-sarif` 4.39.5 en el CI. El `requirements.lock` se ha
  regenerado.

## [2.88.0] - 2026-12-09

**La web 2.103.0 tiene que salir justo detrás**: trae la tarjeta del tipo nuevo de Actividad
`QUICK_MATCH_REOPENED` y el botón «Reabrir partida». La API es aditiva y la web desplegada
ignora el tipo nuevo, pero hasta entonces nadie puede reabrir desde la web.

Reabrir una partida rápida terminada (API #146, ADR-065). Migración aditiva `a9c1e3f5b7d2`
(tres columnas de `quick_matches`: `finished_at` y `reopened_at`, que admiten NULL, y
`reopen_count`, no nula con 0 por defecto; sin índice): las terminadas cuyo `updated_at` es de
la última semana reciben como fin la hora del despliegue (7 días desde entonces). Se mira
`updated_at`, no cuándo terminaron: una terminada antes pero tocada esta semana (tirada a la
papelera o dejada fuera de las estadísticas) también entra. Las demás no se pueden reabrir.
En PRO, el 9 dic, cumplen la condición 12 partidas.

### Added

- `POST /api/v1/quick-matches/{id}/reopen`: el creador vuelve a poner en juego su partida
  durante 7 días desde que la terminó y como mucho 3 veces (409 `QUICK_MATCH_NOT_COMPLETED`,
  `REOPEN_WINDOW_CLOSED` o `REOPEN_LIMIT_REACHED` en la raíz). Se retiran de Actividad su
  resultado y sus logros. Al terminarla otra vez, a mano o sola, vuelven a su sitio (la
  fecha de su primera publicación, no arriba como nuevos) y, si estaban ocultos, ocultos;
  la alerta de «terminada» suena como siempre, con su límite diario. Reciben el aviso
  `QUICK_MATCH_REOPENED` en Actividad los demás jugadores con cuenta activa, sin quien la tiene
  en su papelera ni las cuentas desactivadas o borradas; en el móvil, solo con token, sin
  bloqueo con el creador y con el límite diario.
- La partida devuelve `finished_at`, `reopen_until`, `can_reopen`, `reopens_left`,
  `reopened_at` y `can_cancel`.
- Una partida reabierta no se puede cancelar (409 `REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED` en
  la raíz): para devolverla, el creador la termina.

### Changed

- Anti acoso: una sola alerta al día por (destinatario, partida, motivo) para «reabierta» y
  «terminada»; las demás, solo el número.
- El cierre automático cuenta el plazo de una reabierta desde la reapertura, la devuelve a
  terminada aunque no tenga golpes nuevos y la vuelve a publicar aunque llegue tarde.
- Una partida en juego nunca cuenta como «tirada por todos»: borrar una cuenta no se lleva de
  verdad una reabierta que otro tiene en su papelera.
- Un aviso «reabierta» sin ver de una partida que sigue en juego no suma otra vez al número.

### Fixed

- Terminar o cancelar una partida (a mano o por el cierre automático) actualiza el número de
  todos sus jugadores, aunque no se publique nada.
- Los publicadores de Actividad no publican una partida reabierta entre su lectura y su
  escritura. Al terminar una REABIERTA no dan su resultado ni sus logros de tarjeta a quien la
  tiene en su papelera (mirado en la partida bloqueada); la primera vez que se termina, esos
  eventos se crean como siempre y la papelera los esconde al leer.
- El límite diario de alertas de una partida cuenta también desde que la anterior se envió.
- Lo que cubría un anotador que tiene la partida en su papelera pasa a los demás anotadores.

### Security

- Quien tiene una partida en su papelera no puede anotar en ella, ni para sí ni por otro (404,
  A01): una reabierta vuelve a estar en juego, pero para él no existe, como su detalle. Ese
  jugador recibe también 404, y no 403, al pedir reabrirla.

## [2.87.0] - 2026-12-08

**Los avisos al móvil quedan APAGADOS en PRO hasta poner en Render sus variables** (`APNS_KEY_ID`,
`APNS_PRIVATE_KEY`, `APPLE_TEAM_ID`, `APPLE_BUNDLE_ID` para APNs; `FCM_SERVICE_ACCOUNT_JSON` para
FCM): sin ellas las rutas del token responden 404, no se encola nada y la tarea de envío no
arranca. `GET /users/me/badge` y las preferencias funcionan desde el despliegue.

Avisos al móvil (ADR-063): los tokens de cada dispositivo, el número del icono, y la cola y
el envío por APNs y FCM. Seis migraciones, aditivas: `c4f8a2d6e1b9` (la tabla `push_tokens`,
que la release anterior no conoce), `d5a9b3e7f2c4` (índices GIN de los jugadores de un
partido, creados CONCURRENTLY: no bloquean escrituras), `e7b1c3d5f9a2` (la tabla
`push_outbox`), `f8c2d4e6a1b3` (la tabla `round_opening_notices`, tras `a9c3e5f7b2d4`),
`b6d8f0a2c4e7` (la tabla `invitation_expiry_notices`) y `d7f9b1c3e5a8` (quita la clave ajena
de `push_outbox` a `users`: encolar y borrar una cuenta se esperaban en cruz; la
anonimización borra su cola). Dependencia nueva: `httpx[http2]` (h2, hpack y hyperframe,
MIT), porque APNs solo habla HTTP/2.

Idioma y zona horaria de la cuenta (ADR-064): migración aditiva `a9c3e5f7b2d4` (dos columnas
de `users` que admiten NULL, sin valor por defecto: solo cambia el catálogo).

### Added

- **Idioma y zona horaria de la cuenta (ADR-064)**: `users.language` («es» o «en») y
  `users.time_zone` (un nombre IANA que conoce `zoneinfo`, de 64 como mucho). El registro,
  Google y Apple aceptan un `language` opcional, el de la web, que guarda solo la cuenta que
  se crea en esa petición (uno que no se entiende se ignora: el alta nunca falla por él), o la
  cuenta sin verificar que Google o Apple toman (con el idioma de ese acceso, o ninguno, y sin
  la zona que le puso quien la creó).
  `PATCH /api/v1/users/me/preferences` cambia uno o los dos (sesión, CSRF, 20 por minuto;
  422 sin repetir lo recibido; una zona desconocida se ignora si llega con un idioma válido, y
  sola es un 422; `localtime` y otras entradas de tzdata que no son zonas, también) y devuelve
  los dos. El usuario (current-user, login, alta...)
  los trae, null sin ellos. Los avisos al móvil usan ese idioma (sin él, el del país) y las
  horas de silencio en esa zona (sin ella, Madrid); la hora de salida sigue en la del campo.
  Borrar la cuenta los quita. La zona no va a ningún log.

- **La cola de avisos al móvil (ADR-063; el detalle, en `docs/PUSH_NOTIFICATIONS.md`)**: tabla
  `push_outbox`, escrita en la misma transacción que lo que causa el aviso (si se deshace, no
  se manda nada; un proveedor caído nunca lo frena). Suenan (con texto en el idioma de la
  cuenta, o según su país, y la ruta interna donde se actúa: las invitaciones, el horario del
  torneo, la partida, la competición): la invitación y «ya puedes aceptarla», lo de la
  inscripción, la salida («Tu salida en X: sábado 9:10»), el resultado de un partido, el puesto
  final y la partida rápida propios, la solicitud de amistad y los avisos al organizador («3
  jugadores se han apuntado a X», agrupados 10 minutos). Quien pulsa «Terminar» en una partida
  rápida no recibe la alerta de cómo acabó (solo el número); al cerrarse sola, la reciben
  todos. En silencio, solo el número: lo de los amigos, los logros propios, Actividad vista,
  amistades y bloqueos (los dos lados), lo que Actividad retira (también al cancelar o reabrir
  un torneo y al volver a publicar su cierre), invitaciones, solicitudes e inscripciones
  (cancelar, retirarse), cada cambio de la anotación (hoyos y tarjetas de partido y de franja,
  retirarse de una franja, lo que el organizador corrige, borra, reabre, valida, marca o cierra
  en las franjas, retirar a un jugador de un fourball, conceder, walkover, reasignar), sobres
  (también los que se abren solos al mirarlos, en esa misma transacción), rondas y partidos
  generados, el hándicap que falta (ponerlo o quitarlo) y las partidas rápidas que empiezan o
  se cancelan. Una invitación que se responde, se retira o se cierra (al cerrar la inscripción,
  nombrar capitanes, llenarse o cancelarse) avisa en su misma transacción a su cuenta y a la
  que tiene verificado el correo al que se mandó, también sin aviso en Actividad. Formar o
  deshacer los equipos, nombrar o cubrir capitanes y la agenda automática avisan al organizador
  y a los capitanes (los de antes y los de ahora); cancelar, terminar o devolver el torneo a
  cerrada o a en juego, además, a cada inscrito. Reabrir la inscripción (a mano o al mover las
  fechas) avisa al organizador, a los capitanes, a cada inscrito y a los invitados cuyas
  invitaciones vuelven; empezar la competición (a mano o por su primer hoyo), al organizador y
  a cada inscrito. Los casos de uso que resuelven invitados por correo exigen el repositorio de
  usuarios: no se puede montar uno sin él. Nada para quien no tiene token ni causado por
  alguien con quien hay un bloqueo; nunca un hándicap, un correo ni una denuncia en el texto.
  Al enviarla, una alerta ya no suena si su origen se fue (el aviso retirado, la solicitud
  contestada) o hay un bloqueo nuevo; un aviso que sustituye a otro igual (otra pasada de la
  RFEG, la misma clasificación) solo cambia el número. Cerrar un torneo y apagar la publicación
  en Actividad también cambian el número de quien lo ve. Una solicitud de amistad repetida por
  la misma persona en 24 h solo cambia el número. Cada transacción encola una vez, al final y
  con todos (las filas se bloquean siempre en el mismo orden). Solo espera un número por
  usuario (los nuevos se juntan en él), y encolar a miles de destinatarios va por lotes.
- **Lo que cambia el número solo con la hora**: una tarea cada minuto (con avisos
  configurados y fuera de los tests, su propio candado) avisa en silencio a los jugadores de
  una ronda cuando su anotación se abre sola (6:00, 12:00 o 18:00 en la zona del campo, o la
  primera salida de una franja, esté la ronda en el estado que esté), y al invitado de una invitación sin responder que caduca
  (su cuenta, o la que tiene verificado el correo al que se mandó; mira el último día, 500
  por vuelta; una caída de más de un día deja las anteriores al siguiente cambio). Una vez por apertura y por caducidad: lo apunta en `round_opening_notices` o
  `invitation_expiry_notices` en la misma transacción; las marcas se purgan a los 7 días.
- **El envío, cada 10 s**: una tarea del `lifespan` (con APNs o FCM y fuera de los tests)
  reclama usuarios enteros con candado de Postgres, `SKIP LOCKED` y un plazo de 3 minutos
  (con un minuto de margen antes de cada usuario y de cada envío; lo que ya llegó nunca se
  reenvía), y envía sin nada bloqueado, con el número calculado al enviar, a todos los
  dispositivos del usuario; si lo de un usuario falla, suma un fallo y la vuelta sigue.
  Varias alertas a la vez, una («Tienes N novedades», un grupo cuenta una); de 23:00 a 08:00
  (en la zona de la cuenta, o la de Madrid) esperan a las 08:00, y el número sale igual (se mira otra vez justo antes
  de cada envío con sonido). Una alerta de más de 12 h
  ya no sale (salvo la que aplazó el silencio). El número en silencio solo sale si cambió
  para ese dispositivo (`push_tokens.last_badge`; uno nuevo lo recibe siempre). Con los
  avisos apagados no se encola nada. Reintentos a los 30 s, 2 min y 10 min; al quinto fallo
  se descarta. Un dispositivo que Apple o Google dan por perdido pierde su token (tras un
  410, solo si se guardó antes de él). Lo enviado y lo descartado se purga a los 7 días.
  APNs directo por HTTP/2 (JWT ES256 cada 50 min, nunca más de uno cada 20 tras un rechazo);
  FCM HTTP v1 (token de acceso de la cuenta de servicio). Una alerta caduca a las 12 h
  también en el proveedor (la que aplazó el silencio, 10 minutos desde que sale); el número,
  al momento. Un aviso igual vuelto a publicar se queda las alertas aún por salir del que
  sustituye. Quitar una amistad cambia el número de los dos. Una vuelta que perdió su plazo
  no cambia nada al devolver, y solo vuelve a esperar un número por usuario. El nombre de un
  torneo sale sin nada con forma de correo. Un token de iOS es hexadecimal. Hosts fijos; en el log, solo cuentas; la ruta del dispositivo, tapada en
  Sentry y fuera de los logs de h2.

- **El token de avisos de cada dispositivo (ADR-063)**: `PUT /api/v1/users/me/push-token`
  (sesión y CSRF) guarda el token de APNs (iOS, con su entorno `production` o `sandbox`) o de
  FCM (Android), de hasta 1024 caracteres, para el dispositivo de la sesión, el `did` del
  token de acceso (con su fila bloqueada, como al cerrar sesión), nunca uno del cuerpo ni la
  cookie del dispositivo; uno por dispositivo, y el mismo token en un solo dispositivo (si el
  teléfono cambia de cuenta, deja la anterior; dos guardados del mismo token a la vez se
  ponen en fila). `DELETE` lo quita (204 también sin token). Tabla `push_tokens`, colgada de
  `user_devices` en cascada. Un acceso emitido antes de cerrar las sesiones del dispositivo
  no lo vuelve a poner. APNs necesita `APNS_KEY_ID`, `APNS_PRIVATE_KEY` (una .p8 EC P-256),
  `APPLE_TEAM_ID` y `APPLE_BUNDLE_ID`; FCM, `FCM_SERVICE_ACCOUNT_JSON` (una cuenta de
  servicio). Sin ninguno las dos rutas responden 404; con uno solo, un token de la otra
  plataforma es un 422; fuera de desarrollo, uno a medias o mal escrito no arranca. El token nunca se escribe en un log ni vuelve en una respuesta
  (tampoco en un 422).
- **El token se va con la sesión**: cerrar sesión, revocar un dispositivo (también por el
  robo de su refresco), borrar la cuenta y la purga de dispositivos sin usar (30 días) quitan
  el suyo; cambiar la contraseña o cerrar todas las sesiones de la cuenta (desactivarla, la
  toma de una cuenta sin verificar, Apple) quitan todos los de la cuenta, en la misma
  transacción. La limpieza de cada hora quita los que quedaran en dispositivos revocados. La
  inactividad no lo quita: la sesión caduca a las 24 h, pero el teléfono sigue recibiendo
  avisos. Si un token pasa de otra cuenta a esta, queda en el log de seguridad (sin el
  token).
- **El número del icono (ADR-063)**: `GET /api/v1/users/me/badge` (sesión, 60/min) da
  `{"count": n}`, de 0 a 99: lo nuevo de Actividad (la regla del feed) más una por cada cosa
  que espera, como «Requiere tu atención»: invitaciones por contestar (pendientes y sin
  caducar, las en espera no), partidos y partidas de hoy ya abiertos en la hora del campo o
  en juego sin su tarjeta entregada, o con hoyos del jugador al que marca por validar (uno
  por partido), partidas
  rápidas en juego, cada competición suya con solicitudes de inscripción por aprobar,
  sobres, sesiones sin partidos, plazas de la lista de espera, hándicaps sin actualizar con
  la RFEG, las solicitudes de amistad (una en total) y la falta de hándicap. Lo pendiente
  cuenta una vez: su aviso en Actividad (una invitación, una plaza de la lista de espera,
  unos hándicaps sin actualizar o sin encontrar en la RFEG, casados por su tipo y su origen;
  una solicitud de amistad) no suma otra mientras ese pendiente se cuente; si ya no se
  cuenta, el aviso cuenta como cualquier otro. Cuesta las mismas consultas tenga el jugador
  una competición o varias.

### Changed

- «Iniciar sesión con Apple» se da por configurado solo con sus variables propias:
  `APPLE_TEAM_ID` y `APPLE_BUNDLE_ID` solas (las que comparte con APNs) ya no son una
  configuración a medias. Con alguna propia, se siguen exigiendo todas. El motor de la base
  de datos esconde los valores enviados en el texto de sus errores (`hide_parameters`).
- La regla de cuándo abre una ronda (la hora de su sesión, o la primera salida de una
  franja con hoja de salidas) pasa al dominio (`ScoringOpeningService`); la agenda la usa
  igual. «Las plazas asignadas» lee sus competiciones y franjas de una vez, no una por
  competición.
- Los proveedores de la agenda, los sobres y la generación de partidos pasan a
  `src/config/dependencies/competicion_agenda.py`.

### Fixed

- **CodeQL `py/weak-sensitive-data-hashing` (#6) cerrada sin descartarla** (#143): el dominio
  recibe el hash guardado del enlace de recuperación y nunca el token en claro; la búsqueda
  exacta por el SHA-256 en el repositorio es la comprobación del token (documentada y fijada
  con tests de contrato en memoria y en Postgres). Sin cambios para el usuario.
- **Los tests ya no pueden mandar correos de verdad**: el 4 dic 2026 los de integración
  mandaron avisos reales (el del buzón «[Cuenta] Account deleted by its owner») con las
  claves del `.env` local. Como con `SENTRY_DSN`, `tests/conftest.py` vacía
  `MAILGUN_API_KEY`, `RESEND_API_KEY` y `BREVO_API_KEY` y fija `EMAIL_TRANSPORT=mailgun` (nunca
  el Mailpit del Kind) antes de cargar el `.env`. Un guardián lo comprueba con la red
  cortada: el envío de la app, el buzón y los avisos del borrado no salen.
- **Ni avisos al móvil de verdad**: el mismo `conftest.py` vacía `APNS_KEY_ID`,
  `APNS_PRIVATE_KEY` y `FCM_SERVICE_ACCOUNT_JSON`, así que `settings.PUSH` no tiene
  proveedor y no se encola ni se envía nada. Su guardián, también con la red cortada,
  comprueba que el envío que monta la app no llama a Apple ni a Google. Los tests que
  necesitan los avisos encendidos ya se ponen su propia `ConfiguracionDePush`.
- **Ni Apple ni Google de verdad**: el mismo `conftest.py` vacía todas las variables de
  «Iniciar sesión con Apple» (todas a la vez: así está apagado y no a medias) y
  `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET`. Sin esas dos, el canje del código de Google
  ya no llama a Google, en ningún entorno: lo rechazaría igual. Un guardián comprueba, con
  la red cortada, que ni la revocación de los tokens de Apple al borrar la propia cuenta ni
  el canje de Google salen.

## [2.86.0] - 2026-12-03

«Iniciar sesión con Apple» completo (ADR-060, ADR-061, ADR-062). **Sale junto con la web 2.100.0, la API primero**: desde esta versión vincular o desvincular Google o Apple pide confirmar también a las cuentas sin contraseña (el código por correo de la web). Las rutas de Apple responden 404 mientras falte su configuración en Render.

Cuatro migraciones (`e3a9c7b5d1f2`, `f6c2a8d4b1e3`, `a7d3e9f1c5b2`, `b8e4f2a6c9d1`), aditivas: la release anterior no lee ni escribe lo nuevo.
**Para las notas de la release:** volver a una versión anterior a esta cuando ya haya cuentas
vinculadas con Apple rompe la lectura de esas filas (el código viejo no conoce
`provider = 'apple'`); y en el log de seguridad la clave `google_unlinked` pasa a ser
`links_removed`.

### Added

- **La base de «Iniciar sesión con Apple» (ADR-060)**, aún sin rutas: `OAuthProvider.APPLE`;
  el canje del código con appleid.apple.com (client secret ES256 firmado con la `.p8`, de una
  hora como mucho) y la comprobación del `id_token` (claves de Apple guardadas 24 horas y
  pedidas otra vez ante un `kid` desconocido, solo RS256, emisor, audiencia del client id,
  caducidad con 60 s de margen y el nonce como SHA-256 del que guardó el front); la revocación
  del refresh token; el cifrado AES-256-GCM (`APPLE_TOKEN_KEY`, con id de clave para rotarla)
  y el ticket de vuelta de 5 minutos. En `user_oauth_accounts`, el refresh token cifrado, el
  client id y si el correo es de reenvío (guardados al dar de alta, al vincular por el correo y
  en cada inicio de sesión); y la tabla `apple_revocations_pending`, donde se encola el token de
  cada vínculo que se quita sin pasar por el perfil (la toma de una cuenta sin verificar,
  restablecer la contraseña de una verificada y borrar la cuenta), en la misma transacción,
  para revocarlo y reintentarlo si falla. Si el id_token no trae correo, se entra igual con el
  vínculo ya hecho; sin vínculo, sin correo no hay alta ni vínculo. Variables `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY`,
  `APPLE_SERVICES_ID`, `APPLE_BUNDLE_ID`, `APPLE_REDIRECT_URI` y `APPLE_TOKEN_KEY`: Apple se
  activa solo con todas, y fuera de desarrollo la API no arranca con ellas a medias o mal
  escritas.
- **Las rutas de «Iniciar sesión con Apple» (ADR-060)**, en `/api/v1/auth`: las dos vueltas de
  Apple (`/apple/callback` y `/apple/app-callback`, exentas de CSRF, siempre 303 al front sin
  caché ni Referer, con el código sellado en un ticket de 5 minutos), entrar o darse de alta
  con el ticket (`/apple`) o desde la hoja nativa de iOS (`/apple/native`), vincular
  (`/apple/link` y `/apple/native/link`) y desvincular (`DELETE /apple/unlink`), con los
  límites y las reglas de Google y sus códigos de error `APPLE_*`. El nombre de Apple solo vale
  para el alta y solo si es un nombre de verdad; sin él la respuesta trae `name_missing` para
  completar el perfil. Con Apple sin configurar, todas responden 404 a una petición bien
  formada. Vincular, 10 por hora y usuario.
- **El reintento de las revocaciones de Apple**: una tarea de la API (como la limpieza de
  sesiones, con su candado) repasa la cola cada minuto con esperas crecientes (1 min, 5 min,
  30 min, 2 h y luego cada 12 h) y deja de intentarlo a los 20 intentos, con un error en
  Sentry; las borra 30 días después y avisa a Sentry una vez al día de cuántas hay. No llama
  a Apple dentro de una transacción: reclama las filas, confirma y apunta cada resultado
  aparte. Arranca solo con Apple configurado. Un token cuyo Apple se ha vuelto a vincular
  se quita de la cola sin revocarlo (cortaría el vínculo nuevo); una revocación que no puede
  salir nunca (client id ajeno, clave que no firma, token que ninguna clave abre) se da por
  perdida al momento, con un error en Sentry. Las claves viejas de `APPLE_TOKEN_KEY` no se
  quitan nunca.
- **Un token de Apple por cliente**: entrar desde la web y desde la app de iOS ya no pisa el
  token del otro; al desvincular, borrar la cuenta, restablecer la contraseña o tomar una
  cuenta sin verificar se revocan todos. Restablecer y la toma también los intentan revocar
  al momento.
- **La hoja nativa de iOS manda su `identity_token`**: si el canje no trae el nonce, se
  comprueba en él (del mismo usuario). Desvincular Apple, 10 por hora y usuario.
- **Revocar el token de Apple al momento**: al desvincular Apple y al borrar la cuenta, como
  último paso (tras los avisos) y en su propia sesión de base de datos; si Apple falla, se
  queda en la cola para reintentarlo. También el token recién canjeado de un acceso o un
  vínculo con Apple rechazados. Nunca cambia la respuesta.
- **El código por correo para las cuentas sin contraseña (ADR-061)**: vincular o desvincular
  Google o Apple pide ahora a TODAS las cuentas la marca de `POST /auth/reauthenticate`; las
  que no tienen contraseña (solo Google o Apple) piden un código de 6 cifras con `POST
  /auth/reauthenticate/code` (3 por hora y usuario; correo verificado) y lo canjean en `POST
  /auth/reauthenticate` con `{"code"}` en vez de `{"password"}`, que deja la misma marca. Es el
  mecanismo del código de borrado (su bcrypt, 5 fallos, un solo uso), con 10 minutos y su
  propósito dentro del hash, en su propia casilla (`users.reauth_code_*`): pedirlo, fallarlo o
  gastarlo no toca el código de borrar la cuenta. Se guarda solo si el correo salió (si no,
  sigue valiendo el de antes). El correo («Tu código de confirmación», ES/EN) nunca sale por
  Brevo. Códigos nuevos: `ACCOUNT_HAS_PASSWORD` (409), `REAUTHENTICATION_NEEDS_VERIFIED_EMAIL`
  (403), `REAUTHENTICATION_EMAIL_UNREACHABLE` (409: el correo es un reenvío de Apple que
  Apple ya no reenvía), `REAUTHENTICATION_CODE_NOT_SENT` (502) e
  `INVALID_REAUTHENTICATION_CODE` (400). Los códigos (también el de borrar) solo admiten las
  cifras 0-9. **Sale junto con el flujo del código de la web.**
- **Desvincular sin contraseña**: una cuenta sin contraseña con Google y Apple puede quitar
  cualquiera de los dos (con la marca del código); solo se rechaza quitar la única forma de
  entrar. Antes, Google no se podía desvincular nunca sin contraseña.
- **Borrar una cuenta solo de Apple**, con el código de borrado del correo, como las de solo
  Google; sus tokens de Apple se revocan tras el borrado.
- **Los avisos de servidor a servidor de Apple (ADR-062)**: `POST
  /api/v1/auth/apple/notifications`, exenta de CSRF, 300 por minuto por red (Apple puede mandar ráfagas desde pocas IPs). Comprueba el JWT
  con las claves de Apple (RS256, emisor, audiencia el bundle id o el Services ID, `iat`).
  Las claves de Apple, con el mismo cliente que el inicio de sesión: un `kid` desconocido las
  vuelve a pedir como mucho una vez cada 5 minutos. Retirar el permiso a la app quita ese
  vínculo, revoca sus tokens, cierra todas las sesiones de la cuenta y le manda el correo
  «Has dejado de usar Apple para entrar en Comeback Golf» con cómo volver a entrar (la
  cuenta sigue: si Apple era su única forma de entrar, la recupera con «¿Olvidaste tu
  contraseña?»). Borrar el Apple ID hace lo mismo, salvo si Apple era su ÚNICA forma de
  entrar: entonces la cuenta se borra como cuando la borra su dueño, o, si algo en juego la
  retiene, queda pendiente y se borra sola cuando nada la retenga (lo mira una vez al día
  la tarea de las revocaciones de Apple). Desactivar o activar el reenvío del correo se
  apunta en el vínculo, por la hora del evento (solo uno estrictamente posterior al último).
  `account-delete` y `account-deleted` (Apple usa las dos) son el mismo evento; un evento del
  mismo segundo en que se hizo el vínculo cuenta. Migración `b8e4f2a6c9d1`. Idempotente;
  siempre 200 con un aviso válido, 400 `APPLE_NOTIFICATION_INVALID` si no, y 503
  `APPLE_NOTIFICATION_UNAVAILABLE` si ahora no se puede comprobar (las claves de Apple), para
  que Apple lo reenvíe. Una cuenta pendiente que vuelve a entrar (contraseña o cualquier
  vínculo, también un Apple ID nuevo) ya no se borra; el repaso diario las recorre todas y,
  si alguna falla, se repite a los 5 y a los 30 minutos; al tercer fallo del día, un aviso
  en Sentry con cuántas (sin datos de nadie). **Tras la release**, dar de alta en el portal de Apple
  `https://api.comebackgolf.com/api/v1/auth/apple/notifications`.
- **Vincular con un proveedor a la vez desde dos peticiones** ya no da un 500: la
  restricción que salta se traduce (con Apple, `APPLE_ALREADY_LINKED` o
  `APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT`; con Google, el 400 de siempre).
- **El aviso por correo de Apple vinculado o desvinculado**, como el de Google, y sus líneas
  `APPLE LINKED` / `APPLE UNLINKED` en el log de seguridad. Un test exige ambas cosas a cada
  proveedor.

### Changed

- **El log de una cuenta sin verificar que se queda quien demuestra el correo** dice
  `links_removed` en vez de `google_unlinked` (cuenta los vínculos de cualquier proveedor) y
  `via` ya no vale «google» por defecto.
- **La marca de contraseña confirmada** (`POST /auth/reauthenticate`) vale ahora para todo
  `/api/v1/auth` (antes solo `/auth/google`): la piden también vincular y desvincular Apple. Al
  gastarla se borra también la de la ruta de antes.
- **Por dentro, los proveedores de Google** salen de `dependencies/usuarios.py` (en el tope de
  líneas) a `dependencies/identidad_externa.py`, con los de Apple.
- **El correo de contraseña cambiada** dice qué proveedores (Google, Apple) se le quitaron al
  restablecerla, en vez de solo Google; y el de cuenta asegurada dice que se quitó la
  contraseña con cualquier proveedor, no solo con Google.

- **Por dentro, el acceso con Google ya no depende de Google**, sin cambiar nada de lo que se
  ve: resolver la cuenta (vínculo, vínculo automático por el correo verificado, la toma de una
  cuenta sin verificar o el alta) y emitir la sesión son servicios comunes
  (`ResuelveLaCuentaExterna`, `EmiteLaSesion`) sobre una `IdentidadExterna`; la toma quita los
  vínculos de todos los proveedores, y el log de vínculos lleva el proveedor como parámetro.
  Preparación para «Iniciar sesión con Apple».

### Fixed

- **Entrar con otro Google con el correo de una cuenta que ya tiene uno ya no da un 500.** Si
  una cuenta verificada tiene un Google vinculado y alguien entra con OTRO Google (otro `sub`)
  con el mismo correo verificado (p. ej. un administrador de Google Workspace que vuelve a crear
  al usuario), el vínculo automático chocaba con `uq_user_provider` (un Google por cuenta).
  Ahora `POST /api/v1/auth/google` responde 409 `GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE`, sin vincular,
  avisar ni abrir sesión, y queda en el log de seguridad como acceso rechazado; el vínculo nunca
  se cambia en silencio: el dueño entra con su contraseña (si no tiene, la crea con «¿Olvidaste
  tu contraseña?»), quita el Google de antes desde el perfil y vincula el nuevo. Una cuenta sin
  verificar sigue como hasta ahora (la toma quita los vínculos de antes); una desactivada, el 403
  de siempre. Los otros dos rechazos del acceso con Google (correo sin verificar por Google, y
  ese Google vinculado a la vez a otra cuenta) también quedan ahora en el log de seguridad.

## [2.85.0] - 2026-12-02

Borrar la propia cuenta y denunciar a un jugador (ADR-059). Dos migraciones (`c4d8e2f6a1b3`,
`d9f3b7a5c2e1`), aditivas: la release anterior no lee ni escribe lo nuevo.

### Added

- **Borrar la propia cuenta desde la app.** `POST /users/me/delete` con la contraseña, o con
  el código de 6 cifras que manda `POST /users/me/deletion-code` a las cuentas sin contraseña
  (solo Google: vale 15 minutos, se anula al quinto fallo y sirve una vez; se guarda su bcrypt,
  nunca el código). Borrar es **anonimizar** (decidido el 2 dic 2026): la cuenta se queda como
  «Jugador eliminado», sin correo (uno propio de la cuenta, `deleted-<id>@deleted.example`),
  contraseña, alias, hándicap, país, género ni avatar, inactiva para siempre y con
  `users.anonymized_at`; en la misma transacción se borran sus sesiones y dispositivos, sus
  cuentas de Google, su historial de contraseñas, sus fotos (avatar y perfil), sus amistades
  y bloqueos, su actividad publicada, las denuncias que hizo o recibió y las invitaciones que
  recibió. Lo jugado con los demás (golpes, partidos, inscripciones, torneos y partidas que
  creó, campos que pidió) se queda a su nombre anonimizado; las aceptaciones de los Términos
  también, fechadas para la purga de los 3 años. En los avisos del organizador («X se ha
  apuntado», «X ha entrado y se han deshecho los equipos») su nombre pasa a «Jugador
  eliminado». Una cuenta borrada no recibe correos de restablecer la contraseña ni de
  verificación (la misma respuesta que un correo desconocido) ni se la puede invitar por su
  id (404). Solo se rechaza mientras esté en algo que
  sigue en juego: inscrito (aprobado, pedido o invitado), organizador, capitán o subcapitán de
  un torneo sin terminar ni cancelar, o en una partida rápida sin terminar (409
  `ACCOUNT_IN_ACTIVE_COMPETITION`, con `blocking`: el id, el nombre del torneo o cuándo se
  juega la partida (fecha y hora ISO con zona, para pintarla en la hora de quien mira) y el
  papel: `organizer`, `captain`, `vice_captain`, `paired`, `enrolled`, `requested`,
  `invited`, `creator` o `player`; un torneo sale una vez, con su papel más alto). Responde `{"result": "deleted"}`, borra las cookies de sesión, avisa al usuario
  por correo («Hemos eliminado tu cuenta») y al buzón de la app (el id y «anonimizada», sin su
  correo), y queda en el log de seguridad. Lo que la retiene se lee con la fila de la cuenta
  bloqueada. Un administrador no puede borrarse (403 `ADMIN_CANNOT_DELETE_OWN_ACCOUNT`).
  Códigos nuevos: `INVALID_DELETION_CODE`, `CONFIRMATION_METHOD_MISMATCH`,
  `ACCOUNT_HAS_PASSWORD`, `DELETION_CODE_NOT_SENT`, `ACCOUNT_IN_ACTIVE_COMPETITION`,
  `ACCOUNT_ANONYMIZED`.
- **Denunciar a un jugador.** `POST /users/{user_id}/report` con un motivo
  (`INAPPROPRIATE_PHOTO`, `OFFENSIVE_NAME`, `IMPERSONATION`, `HARASSMENT`, `OTHER`) y detalles
  opcionales (hasta 500 caracteres). Se guarda en `player_reports` y avisa al buzón de la app
  en texto plano; al denunciado no se le dice nada. Como mucho 10 denuncias al día por
  usuario (429 `REPORT_LIMIT_REACHED`); repetir la del mismo jugador en 24 horas se guarda sin
  otro aviso (`notice_skipped`) solo si una anterior se avisó: ninguna denuncia se pierde, y a
  cambio alguna vez llegan dos avisos. Un aviso que falla queda apuntado (`notice_failed_at`). Los detalles se
  guardan sin caracteres de control (un NUL daba un 500), y si falla apuntar cómo acabó el aviso
  la denuncia sigue en pie (201). No se puede uno denunciar a sí mismo (400
  `CANNOT_REPORT_YOURSELF`); un jugador que no existe, está desactivado o ha bloqueado a quien
  denuncia da el mismo 404 `USER_NOT_FOUND`. El aviso dice el motivo en español y marca el
  correo de quien denuncia como el de su cuenta, quizá sin verificar.
- **Darse de baja no exige aceptar antes unos Términos nuevos**: las dos rutas de la baja
  entran en `TERMS_EXEMPT_ROUTES` (obligar a aceptar condiciones nuevas para poder irse choca
  con el derecho de supresión).

### Changed

- **El borrado del administrador también anonimiza**, con la misma regla que el propio
  (`AnonimizaLaCuenta`): ya no lo impiden los torneos y partidas terminados, los golpes ni los
  campos pedidos, solo lo que sigue en juego (409 `ACCOUNT_IN_ACTIVE_COMPETITION` con
  `blocking`). Una cuenta anonimizada da 404 si se vuelve a borrar, y 409 `ACCOUNT_ANONYMIZED`
  si se intenta reactivar o editar; el listado del panel la marca con `is_anonymized`.
- **Generar y reasignar partidos bloquean las cuentas de sus jugadores** (`FOR KEY SHARE`, con
  el repositorio de usuarios en la misma transacción) antes de guardar: un borrado de cuenta a
  la vez espera, o el emparejamiento ve que el jugador ya no existe y responde 409
  `PLAYER_NO_LONGER_AVAILABLE` con un texto fijo (los ids, al log del servidor), que se
  reintente; al abrir los sobres queda apuntado en la sesión con ese motivo, no como
  inesperado. Desde el 2 dic 2026 tampoco se empareja una cuenta inactiva: ni la que el
  administrador desactivó ni la anonimizada, por ningún camino (a mano, al generar, al abrir
  los sobres o tras el draft). Los
  jugadores de un partido no tienen clave ajena: sin esto podía quedar uno que ya no existe.
- **Lo que se guarda con una cuenta dentro la bloquea primero** (`FOR KEY SHARE`, solo si
  está activa y sin anonimizar): crear un torneo o una partida rápida, pedir o aceptar una
  plaza, invitar por id o por correo, añadir a un amigo a una partida, pedir amistad,
  bloquear y nombrar capitanes, subcapitanes o un capitán que sustituye (a una cuenta
  desactivada no se la nombra: el error de siempre de cada caso). Así nada se cuela justo después de borrarla, y la cuenta se bloquea antes que
  las filas que el borrado borra (invitaciones, amistades), para que no se esperen en cruz.
  Si la cuenta de quien lo pide ya no está, 401 como una sesión sin cuenta; si es la de otro
  jugador, el 404 de siempre de cada caso: invitar por correo a la dirección de una cuenta
  desactivada y bloquear a una desactivada o borrada también dan 404.
- **Restablecer la contraseña mira la cuenta con su fila bloqueada**: a una desactivada o
  borrada no se le genera enlace ni se le gasta cupo (la respuesta genérica de siempre, y en
  el log su propio motivo). El reenvío de la verificación en segundo plano relee la cuenta
  justo antes de mandar y no manda nada si ya no está activa. Y nadie puede darse de alta,
  entrar con Google ni cambiar su correo a una dirección del dominio que ocupa el sitio del
  correo en las cuentas borradas (`deleted.example` y sus subdominios): 400, correo no válido.
- **El formulario de contacto y las denuncias limpian el texto con la misma pieza**
  (`texto_plano`, en el dominio compartido), sin cambiar lo que llega al buzón.

### Fixed

- **Desactivar una cuenta con varios dispositivos abiertos ya no da un 500.** SQLAlchemy ordena
  por clave primaria las filas que guarda de una vez y `UserDeviceId` no se podía ordenar
  («Could not sort objects by primary key»): fallaba al desactivar desde el panel. Lo encontró la batería del Kind; ahora se ordena por su valor, como
  `UserId`.

## [2.84.1] - 2026-12-01

### Fixed

- **Actualizar el hándicap con la RFEG vuelve a funcionar.** Desde el 1 dic 2026 el cortafuegos de
  la federación (CloudFront) responde 403 «Request blocked» a toda consulta de su buscador sin un
  `Referer` de `rfegolf.es`: fallaban la actualización desde el perfil, el refresco al entrar y la
  búsqueda al registrarse. La consulta lleva ahora ese `Referer` y nada más de su web; el
  `User-Agent` sigue siendo el propio, ahora `CG/1.0` (antes `RCF/1.0`). Se pide a la federación
  un acceso oficial.
- **Un rechazo de la RFEG avisa en Sentry.** Ese bloqueo no se vio: cada llamante apuntaba el fallo
  como aviso y Sentry solo levanta incidencias con los errores. Ahora un 4xx de la federación queda
  como error, con solo el código y quién respondió (`server`, `x-cache`), sin nombres ni URL; una
  caída (5xx) o un tiempo agotado siguen como estaban.

### Changed

- **El importador de campos de OpenStreetMap se identifica como `CG/1.0`** con el contacto de la
  marca (`hola@comebackgolf.com`), y no como `RCF/1.0` con un correo personal. Overpass pide un
  contacto en cada cliente.

## [2.84.0] - 2026-12-01

La dirección de vuelta de Google de la app de las tiendas. Aditiva y sin migraciones: sin el
campo nuevo la API responde como en la 2.83.0, así que puede publicarse antes que el front.

### Added

- **Una dirección de vuelta de Google propia para la app de las tiendas (ADR-058).**
  `POST /auth/google` y `POST /auth/google/link` aceptan `from_app`, un booleano estricto
  (por defecto `false`). Con él, la `redirect_uri` que va a Google es
  `/auth/google/app-callback` en el sitio de la petición (elegido de la lista configurada,
  como hasta ahora), la dirección que la app de Android reclama con un App Link; sin él no
  cambia nada. **Esta release va antes que la del front y la de la app**, y la dirección
  hay que darla de alta en el cliente OAuth de Google Cloud (ver
  `docs/pendientes-de-release.md`).

## [2.83.0] - 2026-11-30

Arreglos de la auditoría v2 (línea base del 29 nov) y de la batería del Kind. Sin migraciones.
Cambia un contrato: las cookies de sesión pasan a llamarse `__Host-access_token` y
`__Host-refresh_token` (con transición, nadie pierde la sesión), y hay códigos de error nuevos
(`INVITATION_EMAIL_DAILY_LIMIT`, `RESET_LINK_LOCKED`) que el frontend 2.97.0 sabe decir. Va con el
frontend 2.97.0, que se despliega justo después. Tras desplegar: `DB_SSLMODE=require` en Render
(`docs/pendientes-de-release.md`).

### Security

- **Cookies de sesión solo para la API** (auditoría v2, V-08, ADR-056 sustituye al ADR-054, #101): en
  producción, `__Host-access_token` y `__Host-refresh_token`, sin Domain. Ya no llegan a `www`
  ni a otros subdominios. Nadie pierde la sesión: la de refresh vieja vale mientras dura la
  transición. Justo tras desplegar, cada navegador recibe un 401 en su primera petición y
  refresca solo.
- **Historial de contraseñas sin huecos** (ADR-057 sustituye al ADR-029, #102, #103): la recuperación por
  correo ya no deja volver a una contraseña reciente, y la del alta cuenta desde el primer
  cambio. En los dos sitios la nueva no puede ser ninguna de las 5 últimas, la actual incluida,
  y la que se va entra en el historial si no estaba. Sin migración. Si se rechaza en la
  recuperación, el enlace sigue valiendo hasta el tercer rechazo; entonces se gasta y hay que
  pedir otro. Ese tercer rechazo responde con su propio código, `RESET_LINK_LOCKED`, para que la
  pantalla diga por qué; después, el enlace gastado responde `RESET_TOKEN_INVALID`.
- **El log de seguridad dice quién choca con un límite** (#102): cada 429 con una sesión válida lleva
  su usuario; antes todos quedaban como «Anonymous».
- **Tope de correos de invitación** (auditoría v2, V-01, #99): 50 por organizador en 24 h,
  invitando y reabriendo inscripciones. Pasado el tope, a quien tiene cuenta le llega la
  invitación sin correo (la ve en la app); a un correo sin cuenta se responde 429
  `INVITATION_EMAIL_DAILY_LIMIT` con `limit`. El tope global y por plan, en #98.
- **TLS hacia PostgreSQL, a demanda** (V-02, #100): con `DB_SSLMODE=require` la API y las
  migraciones exigen TLS. Sin la variable no cambia nada; fuera de desarrollo, avisa al arrancar.
- **Formulario de contacto**: 3 mensajes al día por red (antes 10); el tope de toda la app sigue
  en 20 (V-06, #100).
- **Un campo sin aprobar** añadido a una competición o a una partida rápida ya no devuelve su
  nombre ni su estado (SB-03, #99).
- **El historial de contraseñas se purga**: al guardar una, se borran las de más de un año,
  salvo las 5 últimas que mira la comprobación (DB-F06, #99).
- **`check_config.py`** ya no imprime `SECRET_KEY` ni el principio de `DATABASE_URL` (CodeQL,
  #99). Las imágenes de Postgres del CI van fijadas por digest (V-14, #99).

### Changed

- **Dependencias**: sentry-sdk 2.76.0 (#99); el lock de la prueba de mutación, regenerado para
  decorator 5.3.2, con sentry-sdk 3 retenido (#96).
- **Prueba de mutación semanal** del código de puntuación en el CI, sin bloquear (#92).

## [2.82.2] - 2026-11-28

Mantenimiento: dependencias al día y limpieza tras el renombrado. Sin migraciones ni cambio de
contrato. Va con el frontend 2.96.2.

### Changed

- **Dependencias** (#87): FastAPI 0.165.0 (los límites nuevos de cuerpo, formularios y
  concurrencia vienen apagados por defecto), email-validator 2.4.0 y secure 2.0.2; en
  desarrollo, ruff, pip-tools y cyclonedx-bom. El `requirements.lock` se ha regenerado.
- **Limpieza tras el renombrado** (#88, #89): el contacto de la licencia pasa a
  hola@comebackgolf.com; el plan de pago sale del repositorio; se borran la auditoría de julio
  de 2026, el plan RAG que no se hizo y un paquete vacío. El `.env.example` trae
  `EMAIL_TRANSPORT=mailpit`, para que una copia en local no entregue correos de verdad (fuera de
  desarrollo la app sigue exigiendo mailgun).

## [2.82.1] - 2026-11-28

**Primera release desde el repositorio nuevo `agustinEDev/ComebackGolfApi`.** Sin cambios en el
código ni migraciones: solo documentación. Va con el frontend 2.96.1.

### Changed

- **Documentación renovada** (#84): README rehecho; referencia de la API (213 operaciones),
  diagrama de la base de datos (44 tablas), módulos, despliegue, entornos, runbook, guía de la
  pipeline, modelo de amenazas, problemas de seguridad conocidos y los README de Kind, Docker y
  tests, al día con el nombre y los repos nuevos.

## [2.82.0] - 2026-11-27

**El código deja de nombrar la marca vieja** (#947, #948). Sin migraciones ni cambio de
contrato. Al desplegar, cada sesión abierta recibe un 403 de CSRF que el frontend recupera solo
(refresca y reintenta): la etiqueta de la clave cambió. Va con el frontend 2.96.0, que no
depende de él. Probado en el Kind recreado con los nombres nuevos (`comebackgolf-cluster`) y el
frontend 2.96.0: barrido de pantallas sin errores.

### Changed

- **El código ya no nombra la marca vieja** (renombrado a Comeback Golf, primera parte: `src/`
  y `tests/`). Las referencias a issues pasan a «BE #N» (los números anteriores a los repos
  nuevos son de los archivados). Un test impide que vuelva; se quedan los roles de la base de
  datos (`rydercup_app`, `rydercupam_*`), como la propia base, y el modo de juego Ryder.
- **Etiquetas de las claves derivadas con el nombre nuevo**: la del token CSRF y la de la huella
  de los correos en el registro de seguridad. Al desplegar, cada sesión abierta recibe un 403
  de CSRF que el frontend recupera solo (refresca y reintenta). Las huellas de correo de antes
  y de después del despliegue no coinciden: no se puede cruzar un mismo correo entre las dos.
- La release que se declara a Sentry pasa a `comebackgolf-api@<versión>`.
- **Segunda parte del renombrado: Kind, Docker, documentación, scripts y CI.** El clúster local
  pasa a `comebackgolf-cluster`, con namespace `comebackgolf`, imágenes `comebackgolf-api` y
  `comebackgolf-web` y base `comebackgolf_dev` (hay que recrearlo). Los enlaces apuntan ya a
  los repos nuevos (`ComebackGolfApi`, `ComebackGolfWeb`) y el script de importar campos usa
  `course.import@comebackgolf.com` (en PRO se actualiza esa fila a la vez). El guardián mira
  ahora todo el repo, salvo este CHANGELOG.

## Earlier versions

The history up to this version lives in the archived repository `agustinEDev/RyderCupAM`.
