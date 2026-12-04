"""
El envío de los avisos al móvil, cada 10 segundos (ADR-063).

Como el reintento de las revocaciones de Apple: una tarea del propio proceso de la API
que nunca llama a Apple ni a Google con nada bloqueado.
1. Con el candado de Postgres y en una sesión corta: una vez por hora, la purga de los
   terminados hace más de 7 días (sin parar la vuelta si falla); luego reclama una tanda
   (`SKIP LOCKED`, suyos 2 minutos) y confirma. Suelta el candado.
2. Sin candado ni transacción abierta: el envío, usuario a usuario (`EnviaLosAvisos`).
   Con varios procesos, cada aviso es de una sola vuelta: la reclamación y el plazo.

El número del icono se calcula al enviar, en su propia sesión, con el mismo caso de uso
que `GET /users/me/badge`. Se arranca en el `lifespan` con avisos configurados (APNs o
FCM) y fuera de los tests (`envio_activado`).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.candado_de_postgres import con_candado
from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.tope_de_consultas import con_tope
from src.modules.social.infrastructure.adapters.causas_de_los_avisos_adapter import (
    SQLAlchemyCausasDeLosAvisos,
)
from src.modules.user.application.services.envia_los_avisos import (
    EnviaLosAvisos,
    ResumenDelEnvio,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.external.apns_push_sender import ApnsPushSender
from src.modules.user.infrastructure.external.fcm_push_sender import FcmPushSender
from src.modules.user.infrastructure.external.push_sender_por_plataforma import (
    PushSenderPorPlataforma,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

# Su propio candado: distinto del de la limpieza (511_2026), el reintento (3012_2026) y
# los demás
CANDADO_DEL_ENVIO_DE_AVISOS = 412_2026
INTERVALO_SEGUNDOS = 10
# Lo más que puede tardar una consulta del envío (leer, contar el número, guardar)
TOPE_DE_CADA_CONSULTA_MS = 10_000
PURGA_CADA = timedelta(hours=1)


def envio_activado(entorno: Mapping[str, str], push: ConfiguracionDePush) -> bool:
    """Con APNs o FCM configurados y fuera de los tests (la regla de las demás tareas)."""
    return push.activado and entorno.get("TESTING", "").lower() != "true"


def sender_de(push: ConfiguracionDePush) -> PushSenderPorPlataforma:
    """Los proveedores configurados, con los hosts fijos de sus adaptadores."""
    apns = (
        ApnsPushSender(
            push.apns_key_id, push.apns_private_key, push.apple_team_id, push.apple_bundle_id
        )
        if push.apns
        else None
    )
    fcm = FcmPushSender(push.fcm_service_account_json) if push.fcm else None
    return PushSenderPorPlataforma(apns, fcm)


class NumeroDelIconoEnSesionPropia:
    """El número de `GET /users/me/badge`, en una sesión propia para cada usuario."""

    def __init__(self, fabrica: async_sessionmaker[AsyncSession]):
        self._fabrica = fabrica

    async def de(self, user_id: UserId) -> int:
        from src.config.dependencies import (  # noqa: PLC0415 - la composition root, al usarse
            get_competition_uow,
            get_golf_course_uow,
            get_my_badge_use_case,
            get_quick_match_uow,
            get_social_uow,
        )
        from src.modules.social.application.dto.badge_dto import (  # noqa: PLC0415
            GetMyBadgeRequestDTO,
        )

        async with con_tope(self._fabrica(), TOPE_DE_CADA_CONSULTA_MS) as sesion:
            caso = get_my_badge_use_case(
                get_social_uow(sesion),
                SQLAlchemyUnitOfWork(sesion),
                get_competition_uow(sesion),
                get_golf_course_uow(sesion),
                get_quick_match_uow(sesion),
                sesion,
            )
            respuesta = await caso.execute(GetMyBadgeRequestDTO(user_id=str(user_id.value)))
            return respuesta.count


def _hubo_algo(resumen: ResumenDelEnvio) -> bool:
    """Si la vuelta hizo algo que contar (solo cuentas: nada de nadie)."""
    return any(
        (
            resumen.alertas,
            resumen.numeros,
            resumen.numeros_sin_cambio,
            resumen.fallidos,
            resumen.usuarios_fallidos,
            resumen.caducados,
            resumen.descartados,
            resumen.soltados,
        )
    )


class EnvioDeAvisos:
    """Una vuelta cada 10 segundos sobre la cola de avisos."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        sender: PushSenderPorPlataforma,
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._fabrica = fabrica
        self._sender = sender
        self._esperar = esperar
        self._reloj = reloj
        self._numero = NumeroDelIconoEnSesionPropia(fabrica)
        self._ultima_purga: datetime | None = None

    def _servicio(self, sesion: AsyncSession) -> EnviaLosAvisos:
        return EnviaLosAvisos(
            SQLAlchemyUnitOfWork(sesion),
            self._sender,
            self._numero,
            reloj=self._reloj,
            causas=SQLAlchemyCausasDeLosAvisos(sesion),
        )

    async def vigilar(self) -> None:
        """Hasta que la app se apague. Una vuelta que falla no para las siguientes."""
        try:
            while True:
                try:
                    resumen = await self.vuelta()
                    if resumen and _hubo_algo(resumen):
                        logger.info(
                            "Push pass: %s alerts, %s badges, %s unchanged badges, %s held, "
                            "%s failed, %s users failed, %s stale or without cause, "
                            "%s dropped, %s devices gone, %s released",
                            resumen.alertas,
                            resumen.numeros,
                            resumen.numeros_sin_cambio,
                            resumen.aplazados,
                            resumen.fallidos,
                            resumen.usuarios_fallidos,
                            resumen.caducados,
                            resumen.descartados,
                            resumen.dispositivos_quitados,
                            resumen.soltados,
                        )
                except Exception:
                    logger.exception("Push pass failed; trying again in 10 s")
                await self._esperar(INTERVALO_SEGUNDOS)
        finally:
            await self._sender.cierra()

    async def vuelta(self) -> ResumenDelEnvio | None:
        """Una vuelta, o None si otro proceso tiene el candado."""

        async def _con_el_candado():
            async with self._fabrica() as sesion:
                servicio = self._servicio(sesion)
                await self._purga(servicio)
                return await servicio.reclama()

        reclamados = await con_candado(
            self._fabrica.kw["bind"], CANDADO_DEL_ENVIO_DE_AVISOS, _con_el_candado
        )
        if reclamados is None:
            return None
        lease_id, avisos = reclamados
        if not avisos:
            return ResumenDelEnvio()
        # Ya sin candado ni transacción: Apple y Google, y cada resultado en la suya. Con
        # tope en cada consulta: una lenta no se come el margen del plazo
        async with con_tope(self._fabrica(), TOPE_DE_CADA_CONSULTA_MS) as sesion:
            return await self._servicio(sesion).procesa(lease_id, avisos)

    async def _purga(self, servicio: EnviaLosAvisos) -> None:
        """Una vez por hora; si falla, solo un aviso en el log y se reintenta a la siguiente."""
        ahora = self._reloj()
        if self._ultima_purga is not None and ahora - self._ultima_purga < PURGA_CADA:
            return
        try:
            borrados = await servicio.purga()
        except Exception as error:
            logger.warning("Push queue purge failed: %s", type(error).__name__)
            return
        self._ultima_purga = ahora
        if borrados:
            logger.info("Push queue purge: %s rows", borrados)
