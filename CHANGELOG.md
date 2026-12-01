# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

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
