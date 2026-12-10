"""
Sentry Configuration Module

Configuración centralizada de Sentry para error tracking y performance monitoring.

Características:
- Integración automática con FastAPI
- Captura de contexto HTTP (request, user, headers)
- Performance monitoring (APM)
- Profiling de código
- Breadcrumbs automáticos
- Filtrado de datos sensibles (PII)

OWASP Coverage:
- A09: Logging & Monitoring Failures (+2.0 pts)
  → Error tracking automático con stack traces
  → Performance monitoring con métricas de latencia
  → Contexto completo de requests fallidos
  → Alertas configurables en dashboard Sentry

Configuración requerida:
- SENTRY_DSN: URL del proyecto Sentry (obligatorio)
- ENVIRONMENT: development, staging, production
- SENTRY_TRACES_SAMPLE_RATE: % de transacciones a capturar (default: 0.1 = 10%)
- SENTRY_PROFILES_SAMPLE_RATE: % de perfiles a capturar (default: 0.1 = 10%)
"""

import logging
import re
from typing import cast

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.types import Breadcrumb, BreadcrumbHint, Event, Hint

from src.config import version
from src.config.arranque_seguro import en_desarrollo_declarado
from src.config.settings import settings
from src.shared.infrastructure.http.rutas_con_token_tapado import tapa_los_tokens
from src.shared.infrastructure.logging.security_logger import ETIQUETA_DE_EVENTO_DE_SEGURIDAD

logger = logging.getLogger(__name__)

# Los loggers del log de auditoría (`security.audit` y uno por fichero). Sus eventos
# HIGH y CRITICAL ya los manda el propio log, filtrados (F-05b); por la integración
# irían enteros —el correo de un login, en las migas de pan— y el CRITICAL dos veces
LOGGERS_DE_AUDITORIA = "security.audit*"


# Lo que el SDK no quita solo (BE #466): el secreto de la regla de Cloudflare y
# la IP del usuario. `send_default_pii=False` solo conoce Authorization, Cookie,
# X-Forwarded-For y pocas más
_CABECERAS_QUE_NO_SALEN = frozenset({"x-origin-verify", "cf-connecting-ip", "true-client-ip"})


def _quita_cabeceras_de_origen(event: Event) -> Event:
    """Borra del evento las cabeceras del secreto y de la IP, en cualquier grafía."""
    cabeceras = (event.get("request") or {}).get("headers")
    if isinstance(cabeceras, dict):
        for nombre in [n for n in cabeceras if n.lower() in _CABECERAS_QUE_NO_SALEN]:
            del cabeceras[nombre]
    return event


# Lo único de la petición que lleva un evento de seguridad (revisión de la fase 2)
_DE_LA_PETICION_EN_LOS_EVENTOS_DE_SEGURIDAD = ("method", "url")


def _recorta_los_eventos_de_seguridad(event: Event) -> Event:
    """
    Un evento del log de seguridad sale con el método y la ruta de la petición y sin IP.

    La integración de FastAPI adjunta el cuerpo de la petición a lo que se capture
    dentro de ella (el correo tecleado en un login o en un cambio de correo), y la IP
    no debe salir (BE #466): el log de seguridad (stdout) ya la guarda. Tampoco van
    las migas ni los extras: los de otro logger de la misma petición pueden llevar
    el correo (/code-review de la fase 2).
    """
    if ETIQUETA_DE_EVENTO_DE_SEGURIDAD not in (event.get("tags") or {}):
        return event
    peticion = event.get("request")
    if isinstance(peticion, dict):
        # La URL del SDK ya va sin la query (esa va aparte, en query_string)
        event["request"] = {
            clave: peticion[clave]
            for clave in _DE_LA_PETICION_EN_LOS_EVENTOS_DE_SEGURIDAD
            if clave in peticion
        }
    event.pop("breadcrumbs", None)
    event.pop("extra", None)
    usuario = event.get("user")
    if isinstance(usuario, dict):
        usuario.pop("ip_address", None)
    contexto = (event.get("contexts") or {}).get(ETIQUETA_DE_EVENTO_DE_SEGURIDAD)
    if isinstance(contexto, dict):
        contexto.pop("ip_address", None)
    return event


# La URL de APNs lleva el token del dispositivo (ADR-063): la integración de httpx la pone
# en cada miga de pan (y en cada span, con trazas). Se tapa lo que sigue a la ruta
_RUTA_DE_UN_DISPOSITIVO = re.compile(r"(/3/device/)[^/?#\s\"']+")


# Los únicos hosts a los que se propagan las trazas: los nuestros
HOSTS_PROPIOS = [r"^https://([a-z0-9-]+\.)*comebackgolf\.com(/|$)"]


def tapa_el_dispositivo(texto: object) -> object:
    """
    El texto con el token del dispositivo de APNs y el de un enlace de invitación
    (ADR-066) tapados; lo que no es texto, igual.
    """
    if isinstance(texto, str):
        return tapa_los_tokens(_RUTA_DE_UN_DISPOSITIVO.sub(r"\1***", texto))
    return texto


def _tapa_en(diccionario: dict, *claves: str) -> None:
    for clave in claves:
        if clave in diccionario:
            diccionario[clave] = tapa_el_dispositivo(diccionario[clave])


def before_breadcrumb(crumb: Breadcrumb, _hint: BreadcrumbHint) -> Breadcrumb | None:
    """Cada miga de pan sale sin el token de un dispositivo en su URL ni en su mensaje."""
    _tapa_en(crumb, "message")
    datos = crumb.get("data")
    if isinstance(datos, dict):
        _tapa_en(datos, "url", "http.url")
    return crumb


def _tapa_los_spans(event: Event) -> None:
    spans = event.get("spans")
    if not isinstance(spans, list):
        return
    for span in spans:
        if isinstance(span, dict):
            _tapa_en(span, "description")
            datos = span.get("data")
            if isinstance(datos, dict):
                _tapa_en(datos, "url", "http.url")


def _tapa_la_peticion(event: Event) -> None:
    """
    La URL de la petición, su Referer y el mensaje, sin el token de un enlace de
    invitación (ADR-066): va en la ruta, y quien lo tiene entra.
    """
    peticion = event.get("request")
    if isinstance(peticion, dict):
        _tapa_en(peticion, "url")
        cabeceras = peticion.get("headers")
        if isinstance(cabeceras, dict):
            for nombre in cabeceras:
                cabeceras[nombre] = tapa_el_dispositivo(cabeceras[nombre])
    # El evento es un dict (el TypedDict del SDK no deja escribir `object`)
    _tapa_en(cast(dict, event), "transaction", "message")
    entrada = event.get("logentry")
    if isinstance(entrada, dict):
        formateado = entrada.get("formatted")
        _tapa_en(entrada, "message", "formatted")
        if entrada.get("formatted") != formateado:
            # Un parámetro puede ser el token a secas: el mensaje ya va entero, tapado
            entrada.pop("params", None)
        elif isinstance(entrada.get("params"), list):
            entrada["params"] = [tapa_el_dispositivo(p) for p in entrada["params"]]
    for excepcion in (event.get("exception") or {}).get("values") or []:
        if isinstance(excepcion, dict):
            _tapa_en(excepcion, "value")


def before_send_transaction(event: Event, _hint: Hint) -> Event | None:
    """
    Las transacciones también llevan la petición: salen sin el secreto ni la IP, ni el
    token de un enlace en la URL (ADR-066). Y sus spans de httpx, sin el token del
    dispositivo en la URL (ADR-063).
    """
    _tapa_la_peticion(event)
    _tapa_los_spans(event)
    return _quita_cabeceras_de_origen(event)


def before_send(event: Event, hint: Hint) -> Event | None:
    """
    Hook ejecutado antes de enviar eventos a Sentry.

    Permite:
    - Filtrar eventos específicos (ej. health checks)
    - Modificar datos antes de enviarlos
    - Añadir contexto adicional
    - Prevenir envío de datos sensibles (PII)

    Args:
        event: Evento de Sentry a enviar
        hint: Información adicional sobre el evento (exception, log_record, etc.)

    Returns:
        Event modificado (o None para descartarlo)
    """
    _quita_cabeceras_de_origen(event)
    _recorta_los_eventos_de_seguridad(event)
    _tapa_la_peticion(event)

    # Filtrar health checks del endpoint "/"
    url = event.get("request", {}).get("url")
    if isinstance(url, str) and url.endswith("/"):
        return None

    # Filtrar requests OPTIONS (CORS preflight)
    if event.get("request", {}).get("method") == "OPTIONS":
        return None

    # Filtrar 404 Not Found (ruido común)
    # Acceso robusto: verificar que exception.values existe y no está vacía
    exception_values = event.get("exception", {}).get("values")
    if exception_values and len(exception_values) > 0:
        exception_type = exception_values[0].get("type")

        # Acceso robusto: verificar que exc_info es tupla/lista con suficientes elementos
        exc_info = hint.get("exc_info")
        if exc_info and isinstance(exc_info, (tuple, list)) and len(exc_info) > 1:
            exception_instance = exc_info[1]

            # Filtrar HTTPException 404
            if exception_type == "HTTPException" and "404" in str(exception_instance):
                return None

    return event


def build_release() -> str:
    """
    Release que se declara a Sentry: `comebackgolf-api@<versión>`.

    La versión sale de la misma fuente que `GET /health` (`APP_VERSION`), sin
    una segunda copia a mano. Se lee al llamar, no al importar, para que siga
    siempre a esa fuente. Si está vacía, se dice `unknown`: nunca un número
    inventado.
    """
    app_version = version.APP_VERSION.strip()
    return f"comebackgolf-api@{app_version or 'unknown'}"


def init_sentry() -> None:
    """
    Inicializa Sentry SDK con configuración para FastAPI.

    Solo se inicializa si SENTRY_DSN está configurado en variables de entorno.
    En desarrollo local, es opcional (útil para debug sin enviar datos).

    """
    if not settings.SENTRY_DSN:
        logger.info("🔕 Sentry disabled - SENTRY_DSN not configured")
        return

    ignore_logger(LOGGERS_DE_AUDITORIA)

    # Configurar integración de logging
    # Captura automáticamente logs de nivel ERROR o superior
    logging_integration = LoggingIntegration(
        level=logging.INFO,  # Captura breadcrumbs de nivel INFO+
        event_level=logging.ERROR,  # Envía eventos solo para ERROR+
    )

    # Inicializar Sentry SDK
    release = build_release()
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.SENTRY_ENVIRONMENT,
        # Integraciones automáticas
        integrations=[
            FastApiIntegration(
                transaction_style="endpoint"  # Agrupar por endpoint (/users/{id} vs /users/123)
            ),
            SqlalchemyIntegration(),
            logging_integration,
        ],
        # Performance Monitoring (APM)
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        # Profiling (código CPU/memoria)
        profiles_sample_rate=settings.SENTRY_PROFILES_SAMPLE_RATE,
        # Hook para filtrar/modificar eventos
        before_send=before_send,
        before_send_transaction=before_send_transaction,
        # Sin el token de los dispositivos en las migas de httpx (ADR-063)
        before_breadcrumb=before_breadcrumb,
        # Las cabeceras de trazas (sentry-trace, baggage) solo a lo nuestro: nunca a
        # Apple, Google ni ningún otro proveedor
        trace_propagation_targets=HOSTS_PROPIOS,
        # Metadata
        release=release,  # Misma versión que expone /health
        # Request data (incluir en eventos)
        send_default_pii=False,  # NO enviar PII automáticamente (GDPR compliance)
        # Ningún cuerpo de petición, en ninguna ruta (S-01, auditoría del 18 nov 2026): el
        # SDK los adjuntaba y su filtro solo tacha claves exactas, así que
        # `current_password`, `new_password` o `new_email` salían en claro. Antes había
        # una lista de rutas a mano; así no depende de acordarse de cada ruta nueva
        max_request_body_size="never",
        # SECURITY: send_default_pii=False NO cubre las variables locales de cada frame
        # del stack trace -- el SDK las adjunta por defecto. Cualquier logger.error()
        # dentro de un except que tenga en scope un secreto (p.ej. self.api_key en
        # los transportes de envio_de_correo) lo habría mandado a Sentry
        # íntegro. Causa raíz del incidente de fuga de la API key de Mailgun (Jul 2026).
        include_local_variables=False,
        max_breadcrumbs=50,  # Máximo de breadcrumbs por evento
        # Debug mode (solo para desarrollo)
        # Solo en un desarrollo declarado, con la regla del arranque (fase 6, B-09)
        debug=en_desarrollo_declarado(),
    )

    logger.info(
        f"✅ Sentry initialized - "
        f"release={release}, "
        f"env={settings.SENTRY_ENVIRONMENT}, "
        f"traces={settings.SENTRY_TRACES_SAMPLE_RATE:.0%}, "
        f"profiles={settings.SENTRY_PROFILES_SAMPLE_RATE:.0%}"
    )
