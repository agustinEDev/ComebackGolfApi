"""
El aviso silencioso de las invitaciones que caducan solas (ADR-063, decisión del 4 dic 2026).

    #   la invitación que caduca                       | la vuelta
    ----|---------------------------------------------|--------------------------------
    I1  a una cuenta                                  | BADGE a su invitado, una vez
    I2  solo a un correo de una cuenta verificada     | BADGE a esa cuenta
    I3  a un correo sin verificar, sin cuenta o roto  | nada (no le contaba)
    I4  dos del mismo invitado                        | un solo BADGE
    I5  la ventana y la tanda                         | desde hace un día hasta ahora
    I6  purgar                                        | las marcas de hace una semana
"""

from datetime import datetime, timedelta

import pytest

from src.modules.competition.application.ports.invitaciones_caducadas_port import (
    InvitadoQueCaduca,
)
from src.modules.competition.application.services.avisa_de_las_invitaciones_caducadas import (
    CONSERVA_LAS_MARCAS,
    TANDA,
    VENTANA,
    AvisaDeLasInvitacionesCaducadas,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio

AHORA = datetime(2026, 12, 5, 10, 0)
ANA, LUIS = UserId.generate(), UserId.generate()


class Caducadas:
    def __init__(self, *invitados):
        self.pendientes = list(invitados)
        self.llamadas = []
        self.purgadas = []

    async def marca_las_caducadas(self, desde, hasta, ahora, limite):
        self.llamadas.append((desde, hasta, ahora, limite))
        devueltos, self.pendientes = self.pendientes, []
        return devueltos

    async def purga(self, antes):
        self.purgadas.append(antes)
        return 0


class Cuenta:
    def __init__(self, user_id, verificada):
        self.id = user_id
        self._verificada = verificada

    def is_email_verified(self):
        return self._verificada


class Usuarios:
    def __init__(self, **cuentas):
        self.cuentas = cuentas
        self.consultas = []

    async def find_by_emails(self, emails):
        buscados = sorted(str(e.value) for e in emails)
        self.consultas.append(buscados)
        return [c for b in buscados if (c := self.cuentas.get(b.split("@")[0])) is not None]


class Uow:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class Buzon:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None


def _servicio(caducadas, buzon, usuarios=None):
    return AvisaDeLasInvitacionesCaducadas(
        Uow(), caducadas, usuarios or Usuarios(), buzon, reloj=lambda: AHORA
    )


class TestAvisaDeLasInvitacionesCaducadas:
    async def test_expired_invitation_to_an_account_badges_it_once(self):
        """
        Given: Una invitación a la cuenta de Ana que acaba de caducar (I1)
        When: Pasa la vuelta, y otra
        Then: Un BADGE para Ana, sin actor; la segunda, nada
        """
        caducadas, buzon = Caducadas(InvitadoQueCaduca(ANA, "ana@example.com")), Buzon()

        primera = await _servicio(caducadas, buzon).execute()
        segunda = await _servicio(caducadas, buzon).execute()

        assert [(a.user_id, a.kind, a.actor_id) for a in buzon.avisos] == [
            (ANA, PushKind.BADGE, None)
        ]
        assert (primera, segunda) == (1, 0)

    async def test_email_only_invitation_badges_the_verified_account(self):
        """
        Given: Una invitación solo a un correo, que es el verificado de Luis (I2)
        When: Caduca y pasa la vuelta
        Then: Un BADGE para Luis (a él le contaba)
        """
        caducadas = Caducadas(InvitadoQueCaduca(None, "luis@example.com"))
        buzon = Buzon()

        await _servicio(caducadas, buzon, Usuarios(luis=Cuenta(LUIS, True))).execute()

        assert [a.user_id for a in buzon.avisos] == [LUIS]

    @pytest.mark.parametrize("email", ["luis@example.com", "nadie@example.com", "no es correo"])
    async def test_unverified_unknown_or_broken_email_badges_nobody(self, email):
        """
        Given: Una invitación a un correo sin verificar, sin cuenta o mal guardado (I3)
        When: Caduca y pasa la vuelta
        Then: Nada (no le contaba a nadie), y la vuelta no revienta
        """
        caducadas, buzon = Caducadas(InvitadoQueCaduca(None, email)), Buzon()

        avisados = await _servicio(caducadas, buzon, Usuarios(luis=Cuenta(LUIS, False))).execute()

        assert (avisados, buzon.avisos) == (0, [])

    async def test_two_invitations_of_one_player_give_one_badge(self):
        """
        Given: Dos invitaciones de Ana que caducan a la vez, una a su cuenta y otra a su
               correo verificado (I4)
        When: Pasa la vuelta
        Then: Un solo BADGE para Ana, y su correo se busca una sola vez
        """
        caducadas = Caducadas(
            InvitadoQueCaduca(ANA, "ana@example.com"),
            InvitadoQueCaduca(None, "ana@example.com"),
            InvitadoQueCaduca(None, "ana@example.com"),
        )
        buzon, usuarios = Buzon(), Usuarios(ana=Cuenta(ANA, True))

        await _servicio(caducadas, buzon, usuarios).execute()

        assert [a.user_id for a in buzon.avisos] == [ANA]
        assert usuarios.consultas == [["ana@example.com"]]

    async def test_window_is_the_last_day_and_one_batch(self):
        """I5. Given la vuelta / Then pide las caducadas desde hace un día hasta ahora, en tanda."""
        caducadas = Caducadas()

        await _servicio(caducadas, Buzon()).execute()

        assert caducadas.llamadas == [(AHORA - VENTANA, AHORA, AHORA, TANDA)]
        assert timedelta(days=1) == VENTANA

    async def test_purge_keeps_a_week_longer_than_the_window(self):
        """I6. Given la purga / Then borra las marcas de hace más de una semana (> la ventana)."""
        caducadas = Caducadas()

        await _servicio(caducadas, Buzon()).purga()

        assert caducadas.purgadas == [AHORA - CONSERVA_LAS_MARCAS]
        assert CONSERVA_LAS_MARCAS > VENTANA


async def test_every_email_of_the_pass_is_looked_up_in_one_query():
    """
    Given: Tres invitaciones solo a correos (uno mal guardado) que caducan a la vez
    When: Pasa la vuelta
    Then: Una sola consulta con los correos válidos; BADGE a las cuentas verificadas
    """
    caducadas = Caducadas(
        InvitadoQueCaduca(None, "ana@example.com"),
        InvitadoQueCaduca(None, "luis@example.com"),
        InvitadoQueCaduca(None, "no es correo"),
    )
    buzon = Buzon()
    usuarios = Usuarios(ana=Cuenta(ANA, True), luis=Cuenta(LUIS, True))

    await _servicio(caducadas, buzon, usuarios).execute()

    assert usuarios.consultas == [["ana@example.com", "luis@example.com"]]
    assert {a.user_id for a in buzon.avisos} == {ANA, LUIS}


async def test_without_invitations_no_query():
    """Given ninguna invitación caducada / Then no se consulta ningún correo ni se avisa."""
    usuarios = Usuarios()
    buzon = Buzon()

    await _servicio(Caducadas(), buzon, usuarios).execute()

    assert (usuarios.consultas, buzon.avisos) == ([], [])


async def test_an_invitation_to_an_account_also_badges_who_has_its_email_verified():
    """
    Given: Una invitación a la cuenta de Ana enviada a un correo que hoy tiene verificado Luis
           (a los dos les contaba: por cuenta y por correo, F-07)
    When: Caduca y pasa la vuelta
    Then: BADGE para los dos, sin repetir
    """
    caducadas = Caducadas(
        InvitadoQueCaduca(ANA, "luis@example.com"), InvitadoQueCaduca(ANA, "luis@example.com")
    )
    buzon = Buzon()
    usuarios = Usuarios(luis=Cuenta(LUIS, True))

    await _servicio(caducadas, buzon, usuarios).execute()

    assert sorted(str(a.user_id.value) for a in buzon.avisos) == sorted(
        str(u.value) for u in (ANA, LUIS)
    )
