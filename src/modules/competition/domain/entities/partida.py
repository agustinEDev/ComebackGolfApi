"""
Partida - Un grupo de stroke play que sale junto a su hora (#251, PR 4).

Decidido con Agustín el 6-9 oct 2026:

- Se genera por franja, de 3 o 4 jugadores; de 1 solo queda por bajas (D4):
  incompleta y sin marcador, hasta que el organizador la arregle.
- La hora no se guarda: sale de la hoja de salidas por su número, así que
  reordenar o mover la primera salida no deja horas viejas por ahí.
- Marcadores en cadena, que el organizador puede cambiar sin que nadie se marque
  a sí mismo (D12). Al meter o quitar a alguien, la cadena se rehace.
- Empezada, no se toca: ni jugadores, ni marcadores, ni número (D1, D2, D11).
- Si alguien se retira o no se presenta, los que quedan se marcan en círculo
  por orden de salida; reabrir una tarjeta no lo toca. Quien se queda solo sin
  salir puede recibir a un jugador de otra partida (QA del 11 oct 2026).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime

from src.modules.user.domain.value_objects.user_id import UserId

from ..policies.marcadores_en_cadena import MIN_PARA_MARCAR, MarcadoresEnCadena
from ..value_objects.competition_id import CompetitionId
from ..value_objects.estado_de_tarjeta import EstadoDeTarjeta
from ..value_objects.estado_partida import EstadoPartida
from ..value_objects.jugador_de_partida import JugadorDePartida
from ..value_objects.partida_id import PartidaId
from ..value_objects.round_id import RoundId
from .golpe_de_partida import GolpeDePartida

MAX_JUGADORES = 4


class PartidaInvalidaError(ValueError):
    """La partida no es posible, y el mensaje dice por qué."""


class PartidaLlenaError(PartidaInvalidaError):
    """Ya juegan 4: no entra nadie más que juegue (QA 2, 12 oct 2026)."""


class PartidaEmpezadaError(ValueError):
    """La partida ya salió: no se toca."""


class PartidaNoEmpezadaError(ValueError):
    """La partida aún no ha empezado: no hay tarjeta que entregar."""


class TarjetaCerradaError(ValueError):
    """Esa tarjeta ya está entregada, retirada o sin presentarse."""


class TarjetaYaAbiertaError(ValueError):
    """Reabrir una tarjeta que ya está abierta: otro organizador se adelantó (#545)."""

    error_code = "SCORECARD_ALREADY_OPEN"
    message = "Esa tarjeta ya está abierta."


class TieneGolpesError(ValueError):
    """Jugó (su marca «ha jugado» o algo en su tarjeta): se retira, no es un no presentado."""

    error_code = "PLAYER_HAS_STROKES"
    message = "Ya ha jugado (anotó desde su pantalla o tiene algo en su tarjeta): retíralo."


class Partida:
    """Un grupo que sale junto en una franja."""

    def __init__(
        self,
        id: PartidaId,
        competition_id: CompetitionId,
        round_id: RoundId,
        numero: int,
        jugadores: Sequence[JugadorDePartida],
        marcadores: Mapping[UserId, UserId],
        estado: EstadoPartida,
        estados_de_tarjeta: Mapping[UserId, EstadoDeTarjeta] | None = None,
        traidos: Collection[UserId] = (),
        jugaron: Collection[UserId] = (),
        tocada_el: datetime | None = None,
    ):
        self._comprobar_numero(numero)
        self._comprobar_jugadores(jugadores)
        self._id = id
        self._competition_id = competition_id
        self._round_id = round_id
        self._numero = numero
        self._jugadores = list(jugadores)
        self._marcadores = dict(marcadores)
        self._estado = estado
        self._tarjetas = {
            j.user_id: (estados_de_tarjeta or {}).get(j.user_id, EstadoDeTarjeta.JUGANDO)
            for j in jugadores
        }
        self._comprobar_que_caben()
        MarcadoresEnCadena.validar_leidos(self.quedan, marcadores)
        self._traidos = {u for u in traidos if u in self._tarjetas}
        # «Ha jugado»: lo que hizo él desde su pantalla; no se apaga (13 oct 2026)
        self._jugaron = {u for u in jugaron if u in self._tarjetas}
        # Cuándo se guardó por última vez: lo pone el repositorio al leerla, y es
        # el margen del cierre de cada hora (28 dic 2026). Nueva, aún no se ha guardado
        self._tocada_el = tocada_el

    @classmethod
    def crear(
        cls,
        competition_id: CompetitionId,
        round_id: RoundId,
        numero: int,
        jugadores: Sequence[JugadorDePartida],
    ) -> "Partida":
        """Una partida nueva, sin salir, con los marcadores en cadena."""
        return cls(
            id=PartidaId.generate(),
            competition_id=competition_id,
            round_id=round_id,
            numero=numero,
            jugadores=jugadores,
            marcadores=MarcadoresEnCadena.de([j.user_id for j in jugadores]),
            estado=EstadoPartida.SCHEDULED,
        )

    # ==================== Comandos ====================

    def quitar(self, user_id: UserId) -> None:
        """Saca a un jugador; la cadena de marcadores se rehace con los que quedan."""
        self._sin_empezar()
        if user_id not in self.user_ids:
            raise PartidaInvalidaError("Ese jugador no está en la partida.")
        self._jugadores = [j for j in self._jugadores if j.user_id != user_id]
        self._tarjetas.pop(user_id, None)
        self._traidos.discard(user_id)
        self._jugaron.discard(user_id)
        self._rehacer_el_circulo()

    def meter(self, jugador: JugadorDePartida, jugadores_por_partida: int) -> None:
        """Mete a un jugador al final, si cabe; la cadena se rehace."""
        self._sin_empezar()
        if jugador.user_id in self.user_ids:
            raise PartidaInvalidaError("Ese jugador ya está en la partida.")
        if len(self.quedan) >= jugadores_por_partida:
            raise PartidaLlenaError("La partida está llena.")
        self._jugadores = [*self._jugadores, jugador]
        self._tarjetas[jugador.user_id] = EstadoDeTarjeta.JUGANDO
        self._rehacer_el_circulo()

    def acompanar(self, jugador: JugadorDePartida) -> None:
        """
        Mete a quien viene de otra partida para que el que se quedó solo, sin
        salir aún, tenga marcador (QA del 11 oct 2026). Los no presentados siguen
        en la partida, pero no ocupan sitio (2.ª pasada, 12 oct): siempre cabe.
        """
        self._sin_empezar()
        if len(self.quedan) != 1:
            raise PartidaInvalidaError("Solo se acompaña a quien se ha quedado solo.")
        if jugador.user_id in self.user_ids:
            raise PartidaInvalidaError("Ese jugador ya está en la partida.")
        self._jugadores = [*self._jugadores, jugador]
        self._tarjetas[jugador.user_id] = EstadoDeTarjeta.JUGANDO
        self._traidos.add(jugador.user_id)
        self._rehacer_el_circulo()

    def cambiar_marcadores(self, marcadores: Mapping[UserId, UserId]) -> None:
        """Otra asignación de marcadores, si es válida (D12)."""
        self._sin_empezar()
        MarcadoresEnCadena.validar(self.quedan, marcadores)
        self._marcadores = dict(marcadores)

    def renumerar(self, numero: int) -> None:
        """Otro número de salida: la hora sale de él."""
        self._sin_empezar()
        self._comprobar_numero(numero)
        self._numero = numero

    def recalcular(self, jugadores: Sequence[JugadorDePartida]) -> None:
        """La foto nueva de los mismos jugadores (otro campo, otro hándicap fijado)."""
        self._sin_empezar()
        if sorted(str(j.user_id) for j in jugadores) != sorted(str(u) for u in self.user_ids):
            raise PartidaInvalidaError("Recalcular no cambia quién juega.")
        por_id = {j.user_id: j for j in jugadores}
        self._jugadores = [por_id[u] for u in self.user_ids]

    # ==================== La partida en juego (PR 5) ====================

    def empezar(self) -> None:
        """El primer golpe la pone en juego (P2); si ya lo estaba, nada."""
        if self._estado == EstadoPartida.SCHEDULED:
            self._estado = EstadoPartida.IN_PROGRESS

    def entregar(self, user_id: UserId) -> None:
        """
        Entrega su tarjeta (P3); con todas cerradas, la partida acaba.

        Que todos sus hoyos estén validados lo mira quien llama (P4).
        """
        self._cerrar_tarjeta(user_id, EstadoDeTarjeta.ENTREGADA)

    def retirar(self, user_id: UserId) -> None:
        """Lo deja a medias: NR en Medal; en Stableford cuenta lo jugado (P6)."""
        self._cerrar_tarjeta(user_id, EstadoDeTarjeta.RETIRADO)

    def no_presentado(self, user_id: UserId, golpes: Iterable[GolpeDePartida]) -> None:
        """
        No se presentó (P6): también antes de que la partida empiece. Si jugó
        (`quienes_jugaron`: su marca «ha jugado», que no se apaga aunque se borren
        sus golpes, o algo en su tarjeta), no lo es: se rechaza y el organizador
        lo retira (#550).
        """
        self._de_la_partida(user_id)
        if self._tarjetas[user_id] != EstadoDeTarjeta.JUGANDO:
            raise TarjetaCerradaError("Esa tarjeta ya está cerrada.")
        if user_id in self.quienes_jugaron(golpes):
            raise TieneGolpesError(TieneGolpesError.message)
        self._tarjetas[user_id] = EstadoDeTarjeta.NO_PRESENTADO
        self._rehacer_el_circulo()
        self._acabar_si_no_queda_nadie()

    def reabrir_tarjeta(self, user_id: UserId, jugadores_por_partida: int = MAX_JUGADORES) -> None:
        """
        El organizador la vuelve a abrir para corregirla (P9). Un no presentado
        vuelve a ocupar sitio: solo si cabe y, sin salir, con marcador (12 oct
        2026). A los demás no se les tocan los marcadores.
        """
        self._de_la_partida(user_id)
        if self._tarjetas[user_id] == EstadoDeTarjeta.JUGANDO:
            raise TarjetaYaAbiertaError(TarjetaYaAbiertaError.message)
        era_no_presentado = self._tarjetas[user_id] == EstadoDeTarjeta.NO_PRESENTADO
        # Cuentan también los retirados: siguen ocupando su sitio (/code-review)
        if era_no_presentado and self._que_ocupan_sitio() >= jugadores_por_partida:
            raise PartidaLlenaError(
                f"Ya son {jugadores_por_partida} en la partida: mueve antes a uno para reabrirla."
            )
        self._tarjetas[user_id] = EstadoDeTarjeta.JUGANDO
        if era_no_presentado and not self.empezada:
            self._rehacer_el_circulo()
        if self._estado == EstadoPartida.COMPLETED:
            self._estado = EstadoPartida.IN_PROGRESS

    def cerrar(self, completas: Collection[UserId], sin_golpes: Collection[UserId] = ()) -> None:
        """
        El organizador cierra la partida (P3, la red). Las tarjetas aún en juego:
        completas, entregadas; sin ningún golpe anotado, no presentado; el resto,
        retirado. Las ya cerradas se quedan como estaban.
        """
        for user_id, estado in self._tarjetas.items():
            if estado != EstadoDeTarjeta.JUGANDO:
                continue
            if user_id in completas:
                self._tarjetas[user_id] = EstadoDeTarjeta.ENTREGADA
            elif user_id in sin_golpes:
                self._tarjetas[user_id] = EstadoDeTarjeta.NO_PRESENTADO
            else:
                self._tarjetas[user_id] = EstadoDeTarjeta.RETIRADO
        self._rehacer_el_circulo()
        self._estado = EstadoPartida.COMPLETED

    def marcar_que_jugo(self, user_id: UserId) -> None:
        """
        Enciende su marca «ha jugado»: anotó algo desde su pantalla (su golpe o el
        de quien marca). No se apaga: estuvo en el campo (13 oct 2026).
        """
        self._de_la_partida(user_id)
        self._jugaron.add(user_id)

    def quienes_jugaron(self, golpes: Iterable[GolpeDePartida]) -> set[UserId]:
        """
        Quién estuvo en el campo: la marca «ha jugado», o algo en su tarjeta
        ahora mismo, lo pusiera quien lo pusiera (la tarjeta en papel). Lo de la
        tarjeta se puede borrar; la marca, no (13 oct 2026).
        """
        en_su_tarjeta = {
            golpe.user_id
            for golpe in golpes
            if golpe.partida_id == self.id and golpe.apuntado and golpe.user_id in self._tarjetas
        }
        return self._jugaron | en_su_tarjeta

    def _cerrar_tarjeta(self, user_id: UserId, estado: EstadoDeTarjeta) -> None:
        self._de_la_partida(user_id)
        if not self.empezada:
            raise PartidaNoEmpezadaError("La partida aún no ha empezado.")
        if self._tarjetas[user_id] != EstadoDeTarjeta.JUGANDO:
            raise TarjetaCerradaError("Esa tarjeta ya está cerrada.")
        self._tarjetas[user_id] = estado
        if estado == EstadoDeTarjeta.RETIRADO:
            self._rehacer_el_circulo()
        self._acabar_si_no_queda_nadie()

    def _rehacer_el_circulo(self) -> None:
        self._marcadores = MarcadoresEnCadena.de(self.quedan)

    def _acabar_si_no_queda_nadie(self) -> None:
        if self.empezada and EstadoDeTarjeta.JUGANDO not in self._tarjetas.values():
            self._estado = EstadoPartida.COMPLETED

    def _de_la_partida(self, user_id: UserId) -> None:
        if user_id not in self._tarjetas:
            raise PartidaInvalidaError("Ese jugador no está en la partida.")

    # ==================== Consultas ====================

    @property
    def estados_de_tarjeta(self) -> dict[UserId, EstadoDeTarjeta]:
        return dict(self._tarjetas)

    @property
    def quedan(self) -> list[UserId]:
        """Por orden de salida, los que no se retiraron ni faltaron: marcan y son marcados."""
        return [u for u in self.user_ids if not self._tarjetas[u].fuera_de_la_partida()]

    @property
    def sin_marcador_en_juego(self) -> list[UserId]:
        """
        Quienes siguen jugando sin nadie en juego que les marque: también si su
        marcador ya entregó y puede haberse ido. Lo puede validar el organizador.
        """
        marcado_por = {marcado: marcador for marcador, marcado in self._marcadores.items()}
        return [
            u
            for u in self.user_ids
            if self._tarjetas[u] == EstadoDeTarjeta.JUGANDO
            and (u not in marcado_por or self._tarjetas[marcado_por[u]] != EstadoDeTarjeta.JUGANDO)
        ]

    @property
    def jugaron(self) -> set[UserId]:
        """Quién tiene encendida la marca «ha jugado»."""
        return set(self._jugaron)

    @property
    def traidos(self) -> set[UserId]:
        """Quienes vinieron de otra partida a acompañar al que se quedó solo."""
        return set(self._traidos)

    def may_mark(self, scorer_id: UserId, marked_id: UserId) -> bool:
        """Si `scorer_id` le apunta los golpes a `marked_id`: solo a quien le toca."""
        return self._marcadores.get(scorer_id) == marked_id

    @property
    def id(self) -> PartidaId:
        return self._id

    @property
    def competition_id(self) -> CompetitionId:
        return self._competition_id

    @property
    def round_id(self) -> RoundId:
        return self._round_id

    @property
    def numero(self) -> int:
        return self._numero

    @property
    def jugadores(self) -> tuple[JugadorDePartida, ...]:
        return tuple(self._jugadores)

    @property
    def user_ids(self) -> list[UserId]:
        return [j.user_id for j in self._jugadores]

    @property
    def marcadores(self) -> dict[UserId, UserId]:
        """marcador -> marcado."""
        return dict(self._marcadores)

    @property
    def estado(self) -> EstadoPartida:
        return self._estado

    @property
    def tocada_el(self) -> datetime | None:
        """La última vez que se guardó (reabrir, anotar, mover a alguien), o None si es nueva."""
        return self._tocada_el

    @property
    def empezada(self) -> bool:
        return self._estado.empezada()

    @property
    def incompleta(self) -> bool:
        """
        De un solo jugador que juega: sin marcador, hasta que el organizador la
        arregle (D4). Los no presentados y retirados siguen en la partida, pero
        no cuentan (revisión del 11 oct 2026).
        """
        return len(self.quedan) < MIN_PARA_MARCAR

    # ==================== Reglas ====================

    def _sin_empezar(self) -> None:
        if self.empezada:
            raise PartidaEmpezadaError("La partida ya ha salido y no se puede cambiar.")

    @staticmethod
    def _comprobar_numero(numero: int) -> None:
        if numero < 1:
            raise PartidaInvalidaError("Las partidas se numeran desde 1.")

    def _que_ocupan_sitio(self) -> int:
        """Todos menos los no presentados: los retirados jugaron y siguen dentro."""
        return sum(e != EstadoDeTarjeta.NO_PRESENTADO for e in self._tarjetas.values())

    def _comprobar_que_caben(self) -> None:
        """Los no presentados siguen en la partida, pero no ocupan sitio (QA 2, 12 oct 2026)."""
        if self._que_ocupan_sitio() > MAX_JUGADORES:
            raise PartidaInvalidaError(
                f"Como mucho juegan {MAX_JUGADORES} por partida; los no presentados, aparte."
            )

    @staticmethod
    def _comprobar_jugadores(jugadores: Sequence[JugadorDePartida]) -> None:
        if not jugadores:
            raise PartidaInvalidaError("Una partida tiene al menos un jugador.")
        if len({j.user_id for j in jugadores}) != len(jugadores):
            raise PartidaInvalidaError("Un jugador solo puede estar una vez en la partida.")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Partida) and self._id == other._id

    def __hash__(self) -> int:
        return hash(self._id)
