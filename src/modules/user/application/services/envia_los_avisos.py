"""
El envío de la cola de avisos al móvil (ADR-063), sin llamar a Apple ni a Google con
nada bloqueado. Como el reintento de las revocaciones de Apple, en dos pasos:

1. `reclama`: en una transacción corta (y con el candado de la tarea), toma los que tocan
   (`SKIP LOCKED`) y los marca como suyos 2 minutos. Ningún otro proceso los toca
   mientras; si este se cae, vuelven a tocar al acabar el plazo.
2. `procesa`: sin transacción abierta, usuario a usuario: decide qué sale, calcula su
   número **ahora**, lo manda a cada uno de sus dispositivos y guarda cómo quedó cada
   aviso en su transacción corta, solo si sigue siendo suyo. Si se le acaba el plazo, los
   que quedan se sueltan sin tocar.

Qué sale de los avisos de un usuario (tabla del 4 dic 2026):
- «Se ha apuntado» de una competición: si ya salió uno en los últimos 10 minutos, espera
  a que se cumplan y sale entonces junto con los que lleguen («3 jugadores...»).
- De 23:00 a 08:00 en su hora (la zona de la cuenta; sin ella, Madrid: ADR-064), las
  alertas esperan a las 08:00.
- Una alerta sale con su texto; varias a la vez, una sola: «Tienes N novedades», a
  Actividad. Lleva el número del icono.
- Sin alerta que mandar, solo el número (los BADGE; o el de las alertas que esperan,
  que ya lo cambian): uno por usuario y vuelta, cada 10 s como mucho.

Lo que dijo cada dispositivo: si llegó a alguno, enviado. Uno que ya no vale (APNs 410,
FCM UNREGISTERED) pierde su token. Si no llegó a ninguno y alguno falló, un fallo (se
reintenta); si no había ninguno que valiera, descartado. En el log, solo cuentas: nunca
un token ni un texto.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from src.modules.user.application.ports.causas_de_los_avisos_port import (
    SIN_CAUSAS_RETIRADAS,
    ICausasDeLosAvisos,
)
from src.modules.user.application.ports.numero_del_icono_port import INumeroDelIcono
from src.modules.user.application.ports.push_sender_port import (
    Entrega,
    IPushSender,
    MensajePush,
    ResultadoDelEnvio,
)
from src.modules.user.application.services.textos_de_los_avisos import (
    idioma_de_la_cuenta,
    redacta,
    resumen,
)
from src.modules.user.domain.entities.aviso_en_cola import AvisoEnCola
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.horas_de_silencio import en_silencio, fin_del_silencio
from src.modules.user.domain.value_objects.aviso_push import PushSource
from src.modules.user.domain.value_objects.push_token import PushToken
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.zona_por_defecto import ZONA_POR_DEFECTO

logger = logging.getLogger(__name__)

# Cuántos usuarios (con todo lo suyo) reclama una vuelta
TANDA = 100
PLAZO_DE_LA_RECLAMACION = timedelta(minutes=3)
# Lo que puede tardar lo de un usuario en el peor caso, y lo que se exige que quede del
# plazo antes de empezarlo y antes de cada envío: el número del icono (unas consultas) y
# un envío por FCM (token de acceso y mensaje, 5 s de conexión y 10 s de respuesta cada
# uno) caben de sobra. Si no queda, se suelta sin tocar
MARGEN_DEL_PLAZO = timedelta(seconds=60)
VENTANA_DEL_GRUPO = timedelta(minutes=10)
CONSERVA_LOS_TERMINADOS = timedelta(days=7)


@dataclass
class ResumenDelEnvio:
    """Cuentas de una vuelta, para el log."""

    alertas: int = 0
    numeros: int = 0
    aplazados: int = 0
    fallidos: int = 0
    descartados: int = 0
    dispositivos_quitados: int = 0
    soltados: int = 0
    # Usuarios cuya parte de la vuelta falló (leer, contar, guardar): sus avisos, un fallo
    usuarios_fallidos: int = 0
    # Alertas de hace más de 12 h, que ya no salen
    caducados: int = 0
    # Dispositivos que ya tenían ese número: el silencioso no se repite
    numeros_sin_cambio: int = 0


INTENTOS_DE_GUARDAR_LO_ENTREGADO = 3


class _EntregadoSinGuardarError(Exception):
    """Llegó al teléfono y no se pudo apuntar: no es un fallo del aviso."""


@dataclass
class _Lectura:
    """Lo que hace falta leer de un usuario antes de mandarle nada."""

    user: User | None
    tokens: list[PushToken]
    nombres: dict[UserId, str]
    ultimos_de_grupo: dict[tuple[UserId, str], datetime]
    numeros_enviados: dict[str, int]
    bloqueadas: set[tuple[UserId, UserId]]
    origenes_vivos: set[tuple[PushSource, str]]

    def sin_causa(self, aviso: AvisoEnCola) -> bool:
        """
        Una alerta que ya no debe sonar: un bloqueo entre su destinatario y quien la causó,
        o su origen ya no está (el evento retirado; la solicitud contestada o cancelada).
        """
        if not aviso.es_alerta:
            return False
        if aviso.actor_id is not None and (aviso.user_id, aviso.actor_id) in self.bloqueadas:
            return True
        return (
            aviso.source_kind is not None
            and aviso.source_id is not None
            and (aviso.source_kind, aviso.source_id) not in self.origenes_vivos
        )


@dataclass
class _Plan:
    """Lo que sale ahora para un usuario y lo que espera."""

    mensaje: MensajePush
    salen: list[AvisoEnCola]
    aplazados: list[AvisoEnCola]


class EnviaLosAvisos:
    """Una vuelta sobre la cola de avisos."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        sender: IPushSender,
        numero: INumeroDelIcono,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        zona: ZoneInfo = ZONA_POR_DEFECTO,
        causas: ICausasDeLosAvisos = SIN_CAUSAS_RETIRADAS,
    ):
        """
        Args:
            uow: La unidad de trabajo de usuarios (la cola, los tokens, las cuentas)
            sender: APNs y FCM, según la plataforma
            numero: El número del icono de ahora mismo
            reloj: La hora de ahora, en UTC y sin zona
            zona: La de las horas de silencio de las cuentas que no guardan una
            causas: Los bloqueos y si el origen de cada alerta sigue ahí
        """
        self._uow = uow
        self._sender = sender
        self._numero = numero
        self._reloj = reloj
        self._zona = zona
        # Bloqueos y orígenes, del módulo social, sobre la sesión de `uow`
        self._causas = causas

    async def reclama(self) -> tuple[UUID, list[AvisoEnCola]]:
        """Los que tocan, marcados como de esta vuelta, en una transacción corta."""
        ahora = self._reloj()
        async with self._uow:
            return await self._uow.push_outbox.reclama(
                ahora, ahora + PLAZO_DE_LA_RECLAMACION, TANDA
            )

    async def purga(self) -> int:
        """Los enviados y descartados de hace más de 7 días, fuera."""
        async with self._uow:
            return await self._uow.push_outbox.purga(self._reloj() - CONSERVA_LOS_TERMINADOS)

    async def procesa(self, lease_id: UUID, avisos: Sequence[AvisoEnCola]) -> ResumenDelEnvio:
        """Usuario a usuario; lo que no da tiempo a mandar se suelta sin tocar."""
        resumen_ = ResumenDelEnvio()
        # Del plazo de verdad (el que guardó la reclamación), no de cuando empieza esto
        hasta = min(
            (a.leased_until for a in avisos if a.leased_until is not None),
            default=self._reloj() + PLAZO_DE_LA_RECLAMACION,
        )
        limite = hasta - MARGEN_DEL_PLAZO
        por_usuario: dict[UserId, list[AvisoEnCola]] = {}
        for aviso in avisos:
            por_usuario.setdefault(aviso.user_id, []).append(aviso)
        pendientes = list(por_usuario.items())
        for indice, (user_id, suyos) in enumerate(pendientes):
            if self._reloj() >= limite:
                quedan = [a for _, resto in pendientes[indice:] for a in resto]
                async with self._uow:
                    resumen_.soltados = await self._uow.push_outbox.devuelve(quedan, lease_id)
                break
            await self._aislado(user_id, suyos, lease_id, limite, resumen_)
        return resumen_

    async def _aislado(
        self,
        user_id: UserId,
        suyos: list[AvisoEnCola],
        lease_id: UUID,
        limite: datetime,
        resumen_: ResumenDelEnvio,
    ) -> None:
        """
        Un usuario, sin que lo suyo pare la vuelta: si algo falla (leer su cuenta, contar
        su número, guardar), sus avisos suman un fallo con su espera y se sigue con el
        siguiente. Sin esto, el primero de la cola la bloqueaba para todos, vuelta tras
        vuelta, sin que sus intentos crecieran.
        """
        originales = [replace(a) for a in suyos]
        try:
            await self._de_un_usuario(user_id, suyos, lease_id, limite, resumen_)
        except _EntregadoSinGuardarError:
            # Llegó al teléfono y no se pudo apuntar: nunca un fallo, que lo reenviaría.
            # Siguen reclamados hasta que acabe el plazo (ver `_guarda_lo_entregado`)
            resumen_.usuarios_fallidos += 1
            logger.warning("Push delivered but its state could not be saved")
        except Exception as error:
            # Sin datos de nadie: solo el tipo del error
            logger.warning("Push pass failed for one user: %s", type(error).__name__)
            resumen_.usuarios_fallidos += 1
            ahora = self._reloj()
            for aviso in originales:
                aviso.fallido(ahora)
            try:
                await self._guarda(originales, lease_id, [])
            except Exception as otro:
                # Ni eso: se quedan reclamados hasta que acabe el plazo, y entonces vuelven
                logger.warning("Push pass could not save a failure: %s", type(otro).__name__)

    async def _de_un_usuario(
        self,
        user_id: UserId,
        suyos: list[AvisoEnCola],
        lease_id: UUID,
        limite: datetime,
        resumen_: ResumenDelEnvio,
    ) -> None:
        ahora = self._reloj()
        originales = [replace(a) for a in suyos]
        lectura = await self._lee(user_id, suyos, ahora)
        user = lectura.user
        tokens = [t for t in lectura.tokens if self._sender.acepta(t.platform)]
        if user is None or not tokens:
            # Sin dispositivo al que mandarlo: no hay nada que reintentar
            for aviso in suyos:
                aviso.descartado(ahora)
            resumen_.descartados += len(suyos)
            await self._guarda(suyos, lease_id, [])
            return

        # Una alerta de hace más de 12 h ya es ruido (salvo la que aplazó el silencio), y
        # la que ya no tiene causa no suena: un bloqueo de después, la solicitud ya
        # contestada o cancelada, el aviso de Actividad retirado
        caducados = [a for a in suyos if a.caducado(ahora) or lectura.sin_causa(a)]
        for aviso in caducados:
            aviso.descartado(ahora)
        resumen_.caducados += len(caducados)
        vivos = [a for a in suyos if a not in caducados]

        # Las horas de silencio, en la hora del usuario (ADR-064)
        zona = self._zona_de(user)
        plan = await self._planea(
            user, vivos, lectura.nombres, lectura.ultimos_de_grupo, ahora, zona
        )
        resumen_.aplazados += len(plan.aplazados)
        invalidos: list[tuple[str, datetime | None]] = []
        llegaron: dict[str, int] = {}
        resultados: list[ResultadoDelEnvio] = []
        for token in tokens:
            # El plazo, antes de cada envío: pasado, otra vuelta podría reclamarlos y
            # mandarlos otra vez
            if self._reloj() >= limite:
                break
            if plan.mensaje.es_alerta and not llegaron and en_silencio(self._reloj(), zona):
                # Empezó el silencio mientras se preparaba: la alerta espera a las 08:00 y
                # sale solo el número (si aún no llegó a ningún dispositivo)
                plan = self._al_silencio(plan, self._reloj(), resumen_, zona)
            if (
                not plan.mensaje.es_alerta
                and lectura.numeros_enviados.get(token.value) == plan.mensaje.numero
            ):
                # Ese dispositivo ya tiene ese número: el silencioso no se repite
                resumen_.numeros_sin_cambio += 1
                resultados.append(ResultadoDelEnvio.SENT)
                continue
            entrega = await self._envia(token, plan.mensaje)
            if entrega.resultado is ResultadoDelEnvio.SENT:
                llegaron[token.value] = plan.mensaje.numero
            if entrega.resultado is ResultadoDelEnvio.INVALID_DEVICE:
                invalidos.append((token.value, entrega.invalido_desde))
            resultados.append(entrega.resultado)
        if len(resultados) < len(tokens) and ResultadoDelEnvio.SENT not in resultados:
            # No llegó a ninguno y se acabó el tiempo: se sueltan como estaban (los
            # dispositivos que ya dijeron que no valen, fuera igual)
            resumen_.soltados += len(suyos)
            await self._guarda(originales, lease_id, invalidos)
            return
        resumen_.dispositivos_quitados += len(invalidos)
        self._apunta(plan, resultados, ahora, resumen_)
        if ResultadoDelEnvio.SENT in resultados:
            await self._guarda_lo_entregado(suyos, lease_id, invalidos, llegaron)
            return
        await self._guarda(suyos, lease_id, invalidos, llegaron)

    async def _guarda_lo_entregado(
        self,
        suyos: list[AvisoEnCola],
        lease_id: UUID,
        invalidos: list[tuple[str, datetime | None]],
        llegaron: dict[str, int],
    ) -> None:
        """
        Lo que ya llegó se apunta como enviado, reintentando el guardado (cada vez en su
        transacción): nunca se vuelve a mandar. Si no se puede, sube `_EntregadoSinGuardarError`
        y los avisos esperan al final del plazo, cuando otra vuelta los podría reenviar:
        el único caso sin arreglo, con la base de datos caída tres veces seguidas.
        """
        for intento in range(INTENTOS_DE_GUARDAR_LO_ENTREGADO):
            try:
                await self._guarda(suyos, lease_id, invalidos, llegaron)
                return
            except Exception as error:
                logger.warning(
                    "Saving a delivered push failed (try %s): %s",
                    intento + 1,
                    type(error).__name__,
                )
        raise _EntregadoSinGuardarError

    async def _lee(self, user_id: UserId, suyos: list[AvisoEnCola], ahora: datetime) -> _Lectura:
        """
        La cuenta, sus tokens con el último número de cada uno, los nombres de quien causó
        sus alertas y sus grupos.
        """
        alertas = [a for a in suyos if a.es_alerta]
        actores = list({a.actor_id for a in alertas if a.actor_id})
        grupos = {(user_id, a.group_key) for a in suyos if a.group_key}
        async with self._uow:
            return _Lectura(
                user=await self._uow.users.find_by_id(user_id),
                tokens=await self._uow.push_tokens.find_for_user(user_id),
                nombres={u.id: u.display_name for u in await self._uow.users.find_by_ids(actores)},
                ultimos_de_grupo=await self._uow.push_outbox.enviados_desde(
                    grupos, ahora - VENTANA_DEL_GRUPO
                ),
                numeros_enviados=await self._uow.push_tokens.last_badges(user_id),
                bloqueadas=await self._causas.bloqueadas(
                    {(a.user_id, a.actor_id) for a in alertas if a.actor_id is not None}
                ),
                origenes_vivos=await self._causas.siguen(
                    {
                        (a.source_kind, a.source_id)
                        for a in alertas
                        if a.source_kind is not None and a.source_id is not None
                    }
                ),
            )

    def _zona_de(self, user: User) -> ZoneInfo:
        """La zona de la cuenta; sin ella, la de por defecto (Madrid). Nunca va al log."""
        return user.time_zone.zona if user.time_zone is not None else self._zona

    async def _planea(
        self,
        user: User,
        suyos: list[AvisoEnCola],
        nombres: dict[UserId, str],
        ultimos: dict[tuple[UserId, str], datetime],
        ahora: datetime,
        zona: ZoneInfo,
    ) -> _Plan:
        aplazados: list[AvisoEnCola] = []
        alertas: list[AvisoEnCola] = []
        for aviso in (a for a in suyos if a.es_alerta):
            ultimo = ultimos.get((user.id, aviso.group_key)) if aviso.group_key else None
            if ultimo is not None and ultimo + VENTANA_DEL_GRUPO > ahora:
                # Ya salió uno de su grupo hace menos de 10 minutos: junto con los que
                # lleguen, cuando se cumplan
                aviso.aplazado(ultimo + VENTANA_DEL_GRUPO)
                aplazados.append(aviso)
            elif en_silencio(ahora, zona):
                aviso.aplazado_por_silencio(fin_del_silencio(ahora, zona))
                aplazados.append(aviso)
            else:
                alertas.append(aviso)
        numeros = [a for a in suyos if not a.es_alerta]

        cuantos = await self._numero.de(user.id)
        idioma = idioma_de_la_cuenta(
            user.language.value if user.language else None,
            user.country_code.value if user.country_code else None,
        )
        # Las de un mismo grupo cuentan como una alerta (la agrupada)
        unidades: dict[str, list[AvisoEnCola]] = {}
        for aviso in alertas:
            unidades.setdefault(aviso.group_key or str(aviso.id), []).append(aviso)
        if len(unidades) == 1:
            (juntas,) = unidades.values()
            primera = juntas[0]
            texto = redacta(
                primera.motivo,
                primera.params,
                idioma,
                actor=nombres.get(primera.actor_id) if primera.actor_id else None,
                cuantos=len(juntas),
            )
            mensaje = MensajePush(cuantos, texto.cuerpo, texto.ruta, _caduca(alertas, ahora))
        elif unidades:
            # Cuántas novedades: una por unidad (las de un grupo, una), como cuando es una
            texto = resumen(len(unidades), idioma)
            mensaje = MensajePush(cuantos, texto.cuerpo, texto.ruta, _caduca(alertas, ahora))
        else:
            # Sin alerta que mandar ahora: el número, que también cambian las que esperan
            mensaje = MensajePush(cuantos)
        return _Plan(mensaje, [*alertas, *numeros], aplazados)

    def _al_silencio(
        self, plan: _Plan, ahora: datetime, resumen_: ResumenDelEnvio, zona: ZoneInfo
    ) -> _Plan:
        """El plan, con sus alertas para las 08:00 (en su hora) y solo el número para ahora."""
        hasta = fin_del_silencio(ahora, zona)
        alertas = [a for a in plan.salen if a.es_alerta]
        for aviso in alertas:
            aviso.aplazado_por_silencio(hasta)
        resumen_.aplazados += len(alertas)
        return _Plan(
            MensajePush(plan.mensaje.numero),
            [a for a in plan.salen if not a.es_alerta],
            [*plan.aplazados, *alertas],
        )

    async def _envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        try:
            return await self._sender.envia(token, mensaje)
        except Exception as error:
            # El adaptador no debería lanzar; si lo hace, un fallo más (sin el token)
            logger.warning("Push provider call raised %s", type(error).__name__)
            return Entrega(ResultadoDelEnvio.FAILED)

    @staticmethod
    def _apunta(
        plan: _Plan,
        resultados: list[ResultadoDelEnvio],
        ahora: datetime,
        resumen_: ResumenDelEnvio,
    ) -> None:
        """Llegó a alguno: enviados. Si no, un fallo; o descartados si ninguno valía."""
        if ResultadoDelEnvio.SENT in resultados:
            for aviso in plan.salen:
                aviso.enviado(ahora)
            if plan.mensaje.es_alerta:
                resumen_.alertas += 1
            else:
                resumen_.numeros += 1
            return
        if ResultadoDelEnvio.FAILED in resultados:
            for aviso in plan.salen:
                aviso.fallido(ahora)
            resumen_.fallidos += len(plan.salen)
            resumen_.descartados += sum(1 for a in plan.salen if a.finished_at is not None)
            return
        for aviso in plan.salen:
            aviso.descartado(ahora)
        resumen_.descartados += len(plan.salen)

    async def _guarda(
        self,
        suyos: list[AvisoEnCola],
        lease_id: UUID,
        invalidos: list[tuple[str, datetime | None]],
        llegaron: dict[str, int] | None = None,
    ) -> None:
        """
        En una transacción corta: los tokens que ya no valen, el número que llegó a cada
        dispositivo y cómo quedó cada aviso.
        """
        async with self._uow:
            for valor, desde in invalidos:
                await self._uow.push_tokens.delete_by_value(valor, desde)
            for valor, numero in (llegaron or {}).items():
                await self._uow.push_tokens.set_last_badge(valor, numero)
            await self._uow.push_outbox.devuelve(suyos, lease_id)


# Lo que se le pide al proveedor como mínimo, aunque la alerta sea vieja (la que aplazó
# el silencio): que la intente un rato
CADUCIDAD_MINIMA = timedelta(minutes=10)


def _caduca(alertas: Sequence[AvisoEnCola], ahora: datetime) -> datetime:
    """
    Hasta cuándo puede entregarla el proveedor: 12 h desde la más antigua. Solo si alguna
    la aplazó el silencio (y puede tener más de 12 h), un rato más desde ahora.
    """
    caduca = min(a.caduca for a in alertas)
    if any(a.quiet_held for a in alertas):
        return max(caduca, ahora + CADUCIDAD_MINIMA)
    return caduca
