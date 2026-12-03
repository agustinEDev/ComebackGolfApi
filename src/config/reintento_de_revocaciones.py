"""
El reintento de las revocaciones de Apple, cada minuto (ADR-060).

Como la limpieza de sesiones, una tarea del propio proceso de la API, pero sin llamar a
Apple con nada bloqueado:
1. Con el candado de Postgres y en una sesión corta: borra las agotadas hace más de 30
   días y, una vez al día por proceso, avisa a Sentry de cuántas hay agotadas (un aviso,
   sin datos de nadie), cada cosa sin parar la vuelta si falla; luego reclama una tanda
   (las marca suyas 10 minutos y confirma). Suelta el candado.
2. Sin candado ni transacción abierta: llama a Apple con cada una y apunta cada resultado
   en su transacción corta (otra sesión).

Y una vez al día por proceso, al final de la vuelta, los borrados que pidió Apple y
esperaban a que nada retuviera la cuenta (ADR-062): cada cuenta, con su fila bloqueada y en
su transacción. Si el repaso o alguna cuenta falla, se reintenta como mucho 3 veces ese día
(a los 5 y a los 30 minutos); al tercero, el día se da por hecho y Sentry recibe un aviso
con cuántas fallaron (sin datos de nadie).

Se arranca en el `lifespan` con su propia condición: fuera de los tests y con Apple
configurado (`reintento_activado`).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, timedelta

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.candado_de_postgres import con_candado
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.services.borrado_por_apple import RepasoDeLasPendientes
from src.modules.user.application.services.reintenta_las_revocaciones import (
    ReintentaLasRevocaciones,
    ResumenDeLaVuelta,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

# Su propio candado: distinto del de la limpieza (511_2026) y los demás
CANDADO_DEL_REINTENTO = 3012_2026
# Cada minuto: la espera más corta tras un fallo
INTERVALO_SEGUNDOS = 60

Piezas = tuple[IAppleSignInService | None, ICifradoDeSecretos | None]
BorraLasPendientes = Callable[[], Awaitable[RepasoDeLasPendientes]]


def reintento_activado(entorno: Mapping[str, str], apple_habilitado: bool) -> bool:
    """Con Apple configurado y fuera de los tests (la regla de las demás tareas)."""
    return apple_habilitado and entorno.get("TESTING", "").lower() != "true"


def piezas_de_apple() -> Piezas:
    """El servicio de Apple (el del proceso) y el cifrado, o None con Apple apagado."""
    from src.config.dependencies import (  # noqa: PLC0415 - la composition root, al usarse
        get_apple_sign_in_service,
        get_cifrado_de_secretos,
    )

    return get_apple_sign_in_service(), get_cifrado_de_secretos()


def borradora_de_las_pendientes(
    fabrica: async_sessionmaker[AsyncSession],
) -> BorraLasPendientes:
    """Los borrados pendientes de Apple, con las piezas del borrado en sesiones propias."""

    async def borra() -> RepasoDeLasPendientes:
        from src.config.dependencies import (  # noqa: PLC0415 - la composition root, al usarse
            borrado_por_apple_en_sesiones_propias,
        )

        async with fabrica() as sesion, fabrica() as actividad, fabrica() as revocaciones:
            borrado = borrado_por_apple_en_sesiones_propias(sesion, actividad, revocaciones)
            return await borrado.borra_las_pendientes(SQLAlchemyUnitOfWork(sesion))

    return borra


# Los repasos de los borrados pendientes de Apple que se intentan un mismo día, y las
# esperas entre ellos si fallan: una cuenta que falla siempre no repasa cada minuto
REPASOS_POR_DIA = 3
ESPERAS_ENTRE_REPASOS = (timedelta(minutes=5), timedelta(minutes=30))


def avisa_de_los_borrados_fallidos(fallidas: int | None) -> None:
    """El aviso de que el repaso de hoy no terminó: un número (o el repaso entero), sin datos."""
    que = f"{fallidas} accounts" if fallidas is not None else "the whole sweep"
    sentry_sdk.capture_message(
        f"Pending Apple deletions still failing after {REPASOS_POR_DIA} tries today: {que}",
        level="warning",
    )


def avisa_a_sentry(agotadas: int) -> None:
    """El aviso diario de las agotadas: un número, sin datos de nadie."""
    sentry_sdk.capture_message(
        f"Apple revocations given up and still queued: {agotadas}", level="warning"
    )


class ReintentoDeRevocaciones:
    """Una vuelta por minuto sobre la cola de revocaciones de Apple."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        piezas: Callable[[], Piezas],
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
        *,
        avisa: Callable[[int], None] = avisa_a_sentry,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        borra_pendientes: BorraLasPendientes | None = None,
        avisa_de_pendientes: Callable[[int | None], None] = avisa_de_los_borrados_fallidos,
    ):
        """
        Args:
            fabrica: Las sesiones de BD fuera de una petición
            piezas: El servicio de Apple y el cifrado, o None con Apple apagado
            esperar: La espera entre vueltas (los tests la cambian)
            avisa: El aviso diario de cuántas hay agotadas (si hay alguna)
            reloj: La hora de ahora, sin zona
            borra_pendientes: Los borrados pendientes de Apple (ADR-062); por defecto, los
                de verdad sobre la `fabrica`
            avisa_de_pendientes: El aviso de que el repaso de hoy siguió fallando
        """
        self._fabrica = fabrica
        self._piezas = piezas
        self._esperar = esperar
        self._avisa = avisa
        self._reloj = reloj
        self._ultimo_aviso: date | None = None
        self._borra_pendientes = borra_pendientes or borradora_de_las_pendientes(fabrica)
        self._avisa_de_pendientes = avisa_de_pendientes
        # El repaso de los borrados pendientes: de qué día, si está hecho, cuántos intentos
        # lleva y desde cuándo se puede volver a intentar
        self._dia_del_repaso: date | None = None
        self._repaso_hecho = False
        self._intentos_del_repaso = 0
        self._repaso_no_antes: datetime | None = None
        # El aviso a Sentry del repaso agotado, si aún no salió: se reintenta solo él
        self._aviso_por_dar: tuple[int | None] | None = None

    async def vigilar(self) -> None:
        """Hasta que la app se apague. Una vuelta que falla no para las siguientes."""
        while True:
            try:
                resumen = await self.vuelta()
                if resumen and (resumen.revocadas or resumen.fallidas):
                    logger.info(
                        "Apple revocation retry: %s done, %s failed",
                        resumen.revocadas,
                        resumen.fallidas,
                    )
            except Exception:
                logger.exception("Apple revocation retry failed; trying again in a minute")
            await self._esperar(INTERVALO_SEGUNDOS)

    async def vuelta(self) -> ResumenDeLaVuelta | None:
        """Una vuelta, o None si Apple está apagado u otro proceso tiene el candado."""
        apple, cifrado = self._piezas()
        if apple is None or cifrado is None:
            return None

        def _servicio(sesion: AsyncSession) -> ReintentaLasRevocaciones:
            return ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion), apple, cifrado, reloj=self._reloj
            )

        async def _con_el_candado() -> list[RevocacionPendiente]:
            async with self._fabrica() as sesion:
                servicio = _servicio(sesion)
                # Antes de reclamar, y sin parar la vuelta si fallan: un fallo aquí nunca
                # deja filas reclamadas sin intentar
                await self._purga(servicio)
                await self._aviso_diario(servicio)
                return await servicio.reclama()

        reclamadas = await con_candado(
            self._fabrica.kw["bind"], CANDADO_DEL_REINTENTO, _con_el_candado
        )
        if reclamadas is None:
            return None
        # Ya sin candado ni transacción: Apple, y cada resultado en la suya
        async with self._fabrica() as sesion:
            resumen = await _servicio(sesion).procesa(reclamadas)
        await self._repaso_diario()
        return resumen

    async def _repaso_diario(self) -> None:
        """
        Una vez al día por proceso, los borrados pendientes de Apple (ADR-062). Si el repaso
        falla, o falla alguna cuenta, se reintenta en una vuelta posterior: a los 5 minutos
        y luego a los 30. Al tercer intento fallido del día, el día se da por hecho y se
        avisa a Sentry: una cuenta que falla siempre no repasa cada minuto. Si el aviso no
        sale, se reintenta él solo en las vueltas siguientes (uno al día como mucho).
        """
        ahora = self._reloj()
        if self._dia_del_repaso != ahora.date():
            self._dia_del_repaso = ahora.date()
            self._repaso_hecho = False
            self._intentos_del_repaso = 0
            self._repaso_no_antes = None
            self._aviso_por_dar = None
        if self._aviso_por_dar is not None:
            # Un aviso que no salió: solo él, sin repetir el repaso
            self._da_el_aviso()
        if self._repaso_hecho or (self._repaso_no_antes and ahora < self._repaso_no_antes):
            return
        self._intentos_del_repaso += 1
        fallidas: int | None
        try:
            repaso = await self._borra_pendientes()
        except Exception as error:
            logger.warning("Pending Apple deletions failed: %s", type(error).__name__)
            fallidas = None
        else:
            if repaso.borradas:
                logger.info("Pending Apple deletions done: %s", repaso.borradas)
            fallidas = repaso.fallidas
            if not fallidas:
                self._repaso_hecho = True
                return
            logger.warning("Pending Apple deletions failed for %s accounts", fallidas)
        if self._intentos_del_repaso >= REPASOS_POR_DIA:
            # Tres veces hoy: el día se da por hecho, con un aviso (sin datos de nadie)
            self._repaso_hecho = True
            self._aviso_por_dar = (fallidas,)
            self._da_el_aviso()
            return
        self._repaso_no_antes = ahora + ESPERAS_ENTRE_REPASOS[self._intentos_del_repaso - 1]

    def _da_el_aviso(self) -> None:
        """
        El aviso del repaso agotado. Si falla, se queda por dar y se reintenta en las vueltas
        siguientes, sin repetir el repaso; salido, ya no más ese día.
        """
        if self._aviso_por_dar is None:
            return
        (fallidas,) = self._aviso_por_dar
        try:
            self._avisa_de_pendientes(fallidas)
        except Exception as error:
            logger.warning("Pending Apple deletions notice failed: %s", type(error).__name__)
            return
        self._aviso_por_dar = None

    async def _purga(self, servicio: ReintentaLasRevocaciones) -> None:
        """Las agotadas hace más de 30 días, fuera. Si falla, solo un aviso en el log."""
        try:
            await servicio.purga_las_agotadas()
        except Exception as error:
            logger.warning("Apple revocation purge failed: %s", type(error).__name__)

    async def _aviso_diario(self, servicio: ReintentaLasRevocaciones) -> None:
        """
        Una vez al día POR PROCESO (con varios, uno por cada uno), cuántas hay agotadas, si
        hay alguna. El día solo se da por avisado si se pudo contar y el aviso salió (o no
        había ninguna): si algo falla, se repite en la vuelta siguiente, sin parar la tanda.
        """
        hoy = self._reloj().date()
        if self._ultimo_aviso == hoy:
            return
        try:
            agotadas = await servicio.cuenta_las_agotadas()
        except Exception as error:
            logger.warning("Apple revocation count failed: %s", type(error).__name__)
            return
        if agotadas:
            try:
                self._avisa(agotadas)
            except Exception as error:
                # Sin aviso, el día no se da por avisado: se repite en la vuelta siguiente
                logger.warning("Apple revocation notice failed: %s", type(error).__name__)
                return
        self._ultimo_aviso = hoy
