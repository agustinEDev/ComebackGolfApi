"""
«Juan se ha unido con tu enlace» para el creador (ADR-066).

| Caso | Situación                                  | Resultado                                     |
|------|--------------------------------------------|-----------------------------------------------|
| A1   | Juan entra en un torneo por el enlace      | Aviso SELF al creador con el torneo y Juan;   |
|      |                                            | ALERT con actor Juan, agrupada por el torneo  |
| A2   | Juan entra en una partida rápida           | Aviso con la partida y su campo; ALERT con    |
|      |                                            | la partida, agrupada por ella                 |
| A3   | Juan vuelve a entrar en el mismo torneo    | Uno solo, el nuevo; no vuelve a sonar         |
| A4   | Juan y Bea entran en el mismo torneo       | Dos avisos, uno por jugador                   |
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.social.application.dto.invite_link_joined_dto import (
    PublishInviteLinkJoinedRequestDTO,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    PublishInviteLinkJoinedUseCase,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind, PushReason
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

CREADOR, JUAN, BEA = UserId.generate(), UserId.generate(), UserId.generate()
TORNEO = uuid4()


class _Buzon:
    def __init__(self):
        self.avisos: list = []
        self.traslados: dict[str, str] = {}
        self.sustituidas: dict = {}

    async def encola(self, avisos):
        self.avisos.extend(avisos)
        return len(avisos)

    async def traslada_origenes(self, de_a):
        self.traslados.update(de_a)

    async def sustituye_alertas(self, de_a):
        self.sustituidas.update(de_a)


class _Usuarios:
    async def find_by_id(self, user_id):
        nombre = "Juan" if user_id == JUAN else "Bea"
        return SimpleNamespace(id=user_id, display_name=nombre, share_activity=True)

    async def find_by_ids(self, ids):
        return [await self.find_by_id(i) for i in ids]


class _UserUow(SimpleNamespace):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


def _caso(social, buzon):
    return PublishInviteLinkJoinedUseCase(social, _UserUow(users=_Usuarios()), buzon)


def _torneo(jugador=JUAN):
    return PublishInviteLinkJoinedRequestDTO(
        creator_id=CREADOR.value,
        player_id=jugador.value,
        target_kind="COMPETITION",
        target_id=TORNEO,
        target_name="Copa de Invierno",
    )


async def _del_creador(social):
    async with social:
        return [
            e
            for e in social.activity_events._events
            if e.user_id == CREADOR and e.type is ActivityEventType.INVITE_LINK_JOINED
        ]


async def test_publish_competition_join_notifies_creator_grouped_by_tournament():
    """
    Given: Juan entra en el torneo del creador con su enlace
    When: se publica
    Then: el creador tiene su aviso con el torneo y Juan, y una ALERT con actor Juan
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()

    await _caso(social, buzon).execute(_torneo())

    (evento,) = await _del_creador(social)
    assert evento.payload["competition_id"] == str(TORNEO)
    assert evento.payload["competition_name"] == "Copa de Invierno"
    assert evento.payload["player_id"] == str(JUAN.value)
    assert evento.payload["player_name"] == "Juan"
    (alerta,) = [a for a in buzon.avisos if a.kind is PushKind.ALERT]
    assert alerta.user_id == CREADOR
    assert alerta.reason is PushReason.INVITE_LINK_JOINED
    assert alerta.actor_id == JUAN
    assert alerta.group_key == f"INVITE_LINK_JOINED:{TORNEO}"


async def test_publish_quick_match_join_carries_match_and_course():
    """
    Given: Juan entra en una partida rápida con el enlace
    When: se publica
    Then: el aviso y la ALERT llevan la partida y su campo
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    partida = uuid4()

    await _caso(social, buzon).execute(
        PublishInviteLinkJoinedRequestDTO(
            creator_id=CREADOR.value,
            player_id=JUAN.value,
            target_kind="QUICK_MATCH",
            target_id=partida,
            course_name="La Reserva",
        )
    )

    (evento,) = await _del_creador(social)
    assert evento.payload["quick_match_id"] == str(partida)
    assert evento.payload["course_name"] == "La Reserva"
    (alerta,) = [a for a in buzon.avisos if a.kind is PushKind.ALERT]
    assert alerta.params["quick_match_id"] == str(partida)
    assert alerta.group_key == f"INVITE_LINK_JOINED:{partida}"


async def test_publish_same_player_twice_keeps_one_notice():
    """
    Given: Juan entra, sale y vuelve a entrar en el mismo torneo
    When: se publica las dos veces
    Then: el creador tiene un solo aviso suyo, el nuevo (el de antes se sustituye), y la
          segunda entrada NO vuelve a sonar: solo su número (anti acoso: salir y volver en
          bucle no le llena el móvil al creador)
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()

    await _caso(social, buzon).execute(_torneo())
    (primero,) = await _del_creador(social)
    await _caso(social, buzon).execute(_torneo())

    (segundo,) = await _del_creador(social)
    assert segundo.id != primero.id
    assert len([a for a in buzon.avisos if a.kind is PushKind.ALERT]) == 1
    assert buzon.avisos[-1].kind is PushKind.BADGE


async def test_publish_two_players_gives_one_notice_each():
    """
    Given: Juan y Bea entran en el mismo torneo
    When: se publica cada entrada
    Then: dos avisos, uno por jugador
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()

    await _caso(social, buzon).execute(_torneo(JUAN))
    await _caso(social, buzon).execute(_torneo(BEA))

    jugadores = {e.payload["player_id"] for e in await _del_creador(social)}
    assert jugadores == {str(JUAN.value), str(BEA.value)}


async def test_replacing_notice_moves_its_pending_alert_to_the_new_one():
    """
    Given: Juan entró (su aviso y su alerta, aún por salir) y vuelve a entrar
    When: se publica la segunda entrada
    Then: la alerta pendiente del aviso sustituido pasa al nuevo (no se pierde), y la
          segunda no suena por su cuenta
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    await _caso(social, buzon).execute(_torneo())
    (primero,) = await _del_creador(social)

    await _caso(social, buzon).execute(_torneo())

    (segundo,) = await _del_creador(social)
    assert buzon.traslados == {str(primero.id): str(segundo.id)}
    assert len([a for a in buzon.avisos if a.kind is PushKind.ALERT]) == 1


async def test_first_notice_moves_nothing():
    """Given: Juan entra por primera vez When: se publica Then: no hay nada que trasladar"""
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()

    await _caso(social, buzon).execute(_torneo())

    assert buzon.traslados == {}


async def test_replacing_with_another_type_rewrites_the_pending_alert():
    """
    Given: Juan pidió entrar (aviso y alerta «pide entrar», aún por salir)
    When: luego entra de verdad (otro tipo: «se ha unido»)
    Then: la alerta pendiente pasa a ser la del aviso nuevo (motivo, datos, grupo y
          origen), sin sonar otra vez: la del mismo tipo solo se traslada
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    await _caso(social, buzon).execute(_torneo().model_copy(update={"pending_approval": True}))
    async with social:
        (pidio,) = [e for e in social.activity_events._events if e.user_id == CREADOR]

    await _caso(social, buzon).execute(_torneo())

    (entro,) = await _del_creador(social)
    nueva = buzon.sustituidas[str(pidio.id)]
    assert buzon.traslados == {}
    assert (nueva.reason, nueva.source_id, nueva.actor_id) == (
        PushReason.INVITE_LINK_JOINED,
        str(entro.id),
        JUAN,
    )
    assert nueva.group_key == f"INVITE_LINK_JOINED:{TORNEO}"
    assert nueva.params["competition_id"] == str(TORNEO)
    assert len([a for a in buzon.avisos if a.kind is PushKind.ALERT]) == 1


async def test_silent_replacement_of_a_request_does_not_ring_nor_move_its_alert():
    """
    Given: Juan pidió entrar (aviso y alerta «pide entrar», aún por salir)
    When: entra al apagar el organizador la aprobación: «se ha unido» en silencio
    Then: el aviso pasa a «se ha unido» con la fecha del de antes; no suena, y la alerta de
          la solicitud no pasa al nuevo (se pierde con el aviso borrado) (ADR-066)
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    await _caso(social, buzon).execute(_torneo().model_copy(update={"pending_approval": True}))
    async with social:
        (pidio,) = [e for e in social.activity_events._events if e.user_id == CREADOR]
    buzon.avisos.clear()

    await _caso(social, buzon).execute(_torneo().model_copy(update={"silent": True}))

    (entro,) = await _del_creador(social)
    assert entro.published_at == pidio.published_at
    # Y la hora a la que pasó: la de la solicitud, como dice el CHANGELOG (2.ª pasada)
    assert entro.occurred_at == pidio.occurred_at
    # Marcado en silencio: no cuenta como novedad en el número (11 dic 2026)
    assert entro.payload["silent"] is True
    assert [a for a in buzon.avisos if a.kind is PushKind.ALERT] == []
    assert (buzon.traslados, buzon.sustituidas) == ({}, {})


async def test_silent_notice_without_a_previous_one_does_not_ring_either():
    """
    Given: nadie tenía aviso de Juan (se perdió o se borró)
    When: se publica «se ha unido» en silencio (entró al apagar la aprobación)
    Then: el aviso, sí; la alerta, no
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()

    await _caso(social, buzon).execute(_torneo().model_copy(update={"silent": True}))

    (evento,) = await _del_creador(social)
    assert evento.payload["silent"] is True
    assert [a for a in buzon.avisos if a.kind is PushKind.ALERT] == []


async def test_silent_replacement_of_a_newer_request_does_nothing():
    """
    Given: Juan entró al apagar la aprobación (admitido en un momento) y después volvió a
           pedir entrar (su aviso «pide entrar», más nuevo que la admisión)
    When: llega tarde el «se ha unido» en silencio de aquella admisión
    Then: no pisa el aviso de la solicitud nueva: nada cambia
    """
    from datetime import timedelta

    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    await _caso(social, buzon).execute(_torneo().model_copy(update={"pending_approval": True}))
    async with social:
        (pidio,) = [e for e in social.activity_events._events if e.user_id == CREADOR]

    await _caso(social, buzon).execute(
        _torneo().model_copy(
            update={
                "silent": True,
                "silent_admitted_at": pidio.published_at - timedelta(minutes=1),
            }
        )
    )

    async with social:
        quedan = [e for e in social.activity_events._events if e.user_id == CREADOR]
    assert [(e.id, e.type) for e in quedan] == [(pidio.id, pidio.type)]


async def test_silent_replacement_of_a_joined_notice_does_nothing():
    """
    Given: Juan ya tiene «se ha unido» (entró de otra forma después)
    When: llega tarde un «se ha unido» en silencio de una admisión anterior
    Then: nada cambia: solo sustituye el «pide entrar» de esa solicitud
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    await _caso(social, buzon).execute(_torneo())
    (entro,) = await _del_creador(social)

    await _caso(social, buzon).execute(
        _torneo().model_copy(update={"silent": True, "silent_admitted_at": entro.published_at})
    )

    assert [e.id for e in await _del_creador(social)] == [entro.id]
