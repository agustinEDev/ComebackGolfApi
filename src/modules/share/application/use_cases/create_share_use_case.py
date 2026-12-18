"""Caso de uso: compartir una clasificación (ADR-069)."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from src.modules.share.application.dto.share_dto import (
    CreateShareRequestDTO,
    CreateShareResponseDTO,
)
from src.modules.share.application.exceptions import (
    MotivoNoDisponible,
    ShareLimitReachedError,
    ShareNotAvailableError,
    ShareNotSupportedError,
    ShareTargetNotFoundError,
    ShareTooBigError,
)
from src.modules.share.application.ports.lectura_port import (
    ClasificacionLeida,
    ILectorDeLoCompartido,
    TablaLeida,
)
from src.modules.share.application.ports.servicios_port import IReferenciasDeLosCompartidos
from src.modules.share.application.services.rutas_del_compartido import (
    ruta_de_la_imagen,
    url_de_la_pagina,
)
from src.modules.share.application.textos_del_compartido import para_enviar, texto
from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)
from src.modules.share.domain.services.ventana_de_cinco import ventana_de_cinco
from src.modules.share.domain.value_objects.instantanea import (
    Contenido,
    EstadisticasDelPerfil,
    EstadoDelJuego,
    FilaDeLaTabla,
    Instantanea,
    InstantaneaInvalidaError,
    PartidoRyder,
    TablaDeStrokePlay,
    TarjetaDelJugador,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, Theme, peticion_valida
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import InvalidTimeZoneError, TimeZone
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona, en_utc

# Cada uno es una fila que se queda: un tope por cuenta en 24 h (ADR-069)
COMPARTIDOS_AL_DIA = 200
_VENTANA = timedelta(hours=24)
ZONA_POR_DEFECTO = "Europe/Madrid"
# Los textos se cortan aquí: así la instantánea nunca pasa de su tope
LARGO_DEL_NOMBRE = 60
LARGO_DEL_TITULO = 100
_HOYOS = 18


class CreateShareUseCase:
    """
    Lee lo compartido con el caso de uso del módulo dueño, como lo ve quien comparte (sus
    reglas, tal cual: si no lo ve, el mismo 404 que si no existiera), guarda la instantánea
    con la huella de una referencia nueva y devuelve el enlace. La cuenta, activa y
    bloqueada antes de guardar (ADR-059), y el presupuesto contado con ella bloqueada.
    """

    def __init__(
        self,
        uow: ShareUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        lector: ILectorDeLoCompartido,
        referencias: IReferenciasDeLosCompartidos,
        sitio: str,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._lector = lector
        self._referencias = referencias
        self._sitio = sitio

    async def execute(self, request: CreateShareRequestDTO) -> CreateShareResponseDTO:
        """
        Raises:
            ShareNotSupportedError: Si el tipo no va con el alcance, o le falta algo
            ShareTargetNotFoundError: Si no existe o no lo ve
            ShareNotAvailableError: Si aún no ha empezado, no ha terminado o no hay golpes
            ShareLimitReachedError: Si ya creó los que caben en 24 h
            AccountNoLongerActiveError: Si su cuenta ya no está activa
        """
        quien = UserId(request.user_id)
        if not peticion_valida(request.kind, request.scope, request.target_id, request.subject_id):
            raise ShareNotSupportedError("Kind and scope do not go together")
        # Unas estadísticas no llevan destino (lo dice la validación): el suyo es su cuenta
        destino = request.target_id if request.target_id is not None else quien.value
        # Antes de abrir la transacción propia: la lectura confirma la suya
        leida = await self._lector.lee(
            request.scope,
            destino,
            quien,
            request.is_admin,
            kind=request.kind,
            subject_id=request.subject_id,
        )
        # Primero si ha empezado; luego si hay golpes; luego si alguien tiene puesto
        if leida.estado is None:
            raise ShareNotAvailableError(MotivoNoDisponible.NOT_STARTED)
        if _sin_golpes(leida):
            raise ShareNotAvailableError(MotivoNoDisponible.NO_SCORES)
        # Sin ningún puesto aún, en juego: nada que enseñar. Terminada (uno solo que cuenta,
        # sin puesto, como en Actividad), sí se comparte
        if leida.estado is not EstadoDelJuego.FINAL and _nadie_con_puesto(leida):
            raise ShareNotAvailableError(MotivoNoDisponible.NOT_STARTED)
        ahora = ahora_utc_sin_zona()
        zona = _zona(request.time_zone) or _zona(request.account_time_zone) or ZONA_POR_DEFECTO
        idioma = (
            Language.from_web(request.language)
            or Language.from_web(request.account_language)
            or Language.ES
        )
        contenido, jugadores = _contenido(leida, quien.value)
        instantanea = Instantanea(
            # Sin título (unas estadísticas), el de quien comparte
            titulo=(leida.titulo or request.sharer_name.strip())[:LARGO_DEL_TITULO],
            subtitulo=leida.subtitulo[:LARGO_DEL_NOMBRE] if leida.subtitulo else None,
            dia=leida.dia or _dia_local(leida.jugada_en, zona),
            estado=leida.estado,
            momento=ahora,
            quien_comparte=request.sharer_name.strip()[:LARGO_DEL_NOMBRE],
            contenido=contenido,
        )
        referencia = self._referencias.nueva()
        share = Share.crear(
            # Una referencia nueva siempre tiene huella; si no, la entidad no la acepta
            huella=self._referencias.huella(referencia) or "",
            kind=request.kind,
            scope=request.scope,
            target_id=destino,
            shared_by=quien,
            theme=request.theme,
            idioma=idioma,
            zona=zona,
            instantanea=instantanea,
            player_ids=tuple(UserId(j) if j is not None else None for j in jugadores),
            ahora=ahora,
        )
        async with self._uow:
            # El orden de los bloqueos, el del borrado de cuentas (la cuenta y luego lo que
            # cuelga de ella): quien comparte, las cuentas que salen (por id) y su cuota
            await bloquea_la_cuenta_activa(self._user_uow.users, quien)
            await self._anonimiza_las_que_no_se_ven(share, quien)
            await self._uow.shares.bloquea_la_cuota(quien)
            creados = await self._uow.shares.count_created_by_since(quien, ahora - _VENTANA)
            if creados >= COMPARTIDOS_AL_DIA:
                raise ShareLimitReachedError("Share limit reached")
            try:
                await self._uow.shares.add(share)
            except InstantaneaInvalidaError as error:
                raise ShareTooBigError("The snapshot does not fit") from error
        url = url_de_la_pagina(self._sitio, referencia)
        return CreateShareResponseDTO(
            url=url,
            image_paths={t.value: ruta_de_la_imagen(referencia, t) for t in Theme},
            # De la instantánea guardada: ya anonimizada (un borrado, quien no comparte)
            text=para_enviar(
                share.instantanea or instantanea, request.kind, request.scope, idioma, url
            ),
        )

    async def _anonimiza_las_que_no_se_ven(self, share: Share, quien: UserId) -> None:
        """
        Bloquea las cuentas que salen (FOR KEY SHARE, en orden estable de id): un borrado a
        la vez espera, o ya ganó y su nombre se guarda como «Jugador» (ADR-059). Quien no
        comparte su actividad tampoco sale con su nombre (ni su hándicap) en lo que comparten
        otros, y su tarjeta solo la comparte él: a otro, el mismo 404 que si no la viera.

        Raises:
            ShareTargetNotFoundError: Si es la tarjeta de quien no comparte su actividad
        """
        cuentas = {c for c in share.player_ids if c is not None and c != quien}
        # Una sola lectura, ordenada por id (la de los emparejamientos, ADR-059)
        activas = await self._user_uow.users.lock_for_pairing(cuentas)
        privadas = {
            u.id
            for u in await self._user_uow.users.find_by_ids(list(activas))
            if not u.share_activity
        }
        if privadas and share.kind is ShareKind.SCORECARD:
            raise ShareTargetNotFoundError("The player does not share their activity")
        for cuenta in (cuentas - activas) | privadas:
            share.anonimiza(cuenta, texto(share.idioma, "jugador_borrado"))


def _dia_local(instante: datetime | None, zona: str) -> date | None:
    """El día de un instante en la zona de quien comparte."""
    en_su_zona = en_utc(instante)
    return en_su_zona.astimezone(ZoneInfo(zona)).date() if en_su_zona is not None else None


def _zona(nombre: str | None) -> str | None:
    """La zona si existe (exacta, con sus mayúsculas); si no, nada."""
    if nombre is None:
        return None
    try:
        return TimeZone(nombre).value
    except InvalidTimeZoneError:
        return None


def _sin_golpes(leida: ClasificacionLeida) -> bool:
    """Una tarjeta sin ningún hoyo jugado, o unas estadísticas sin ninguna vuelta."""
    contenido = leida.contenido
    if isinstance(contenido, TarjetaDelJugador):
        return contenido.jugados == 0
    if isinstance(contenido, EstadisticasDelPerfil):
        return contenido.vueltas == 0
    return False


def _nadie_con_puesto(leida: ClasificacionLeida) -> bool:
    """Una tabla donde aún no tiene puesto nadie: no hay nada que enseñar (A9, A13)."""
    return isinstance(leida.contenido, TablaLeida) and all(
        f.puesto is None for f in leida.contenido.filas
    )


def _tras(tras: int | None, estado: EstadoDelJuego) -> int | None:
    """Los hoyos jugados, solo en juego y con la vuelta sin acabar."""
    if estado is EstadoDelJuego.LIVE and tras is not None and 0 < tras < _HOYOS:
        return tras
    return None


def _contenido(leida: ClasificacionLeida, quien: UUID) -> tuple[Contenido, tuple[UUID | None, ...]]:
    """Lo que se guarda y las cuentas que salen en ello, en su orden (None sin cuenta)."""
    if isinstance(leida.contenido, TarjetaDelJugador):
        nombres = tuple(n[:LARGO_DEL_NOMBRE] for n in leida.contenido.nombres)
        return replace(leida.contenido, nombres=nombres), leida.player_ids
    if isinstance(leida.contenido, PartidoRyder):
        partido = leida.contenido
        return replace(
            partido,
            jugadores_a=tuple(n[:LARGO_DEL_NOMBRE] for n in partido.jugadores_a),
            jugadores_b=tuple(n[:LARGO_DEL_NOMBRE] for n in partido.jugadores_b),
        ), leida.player_ids
    if not isinstance(leida.contenido, TablaLeida):
        return leida.contenido, leida.player_ids
    estado = leida.estado or EstadoDelJuego.FINAL
    filas = leida.contenido.filas
    # Solo con puesto: sin él (sin empezar, NR, NP), el podio
    suya = next(
        (i for i, f in enumerate(filas) if f.user_id == quien and f.puesto is not None), None
    )
    inicio, fin, modo = ventana_de_cinco(len(filas), suya)
    elegidas = filas[inicio:fin]
    tabla = TablaDeStrokePlay(
        tipo=leida.contenido.tipo,
        jugadores=len(filas),
        modo=modo,
        filas=tuple(
            FilaDeLaTabla(
                puesto=f.puesto,
                empatado=f.empatado,
                nombre=f.nombre[:LARGO_DEL_NOMBRE],
                valor=f.valor,
                golpes_brutos=f.golpes_brutos,
                golpes_netos=f.golpes_netos,
                # Solo en la ventana: sin él (el podio), `suya` es None
                resaltada=inicio + i == suya,
                tras=_tras(f.tras, estado),
                hcp=f.hcp,
            )
            for i, f in enumerate(elegidas)
        ),
    )
    return tabla, tuple(f.user_id for f in elegidas)
