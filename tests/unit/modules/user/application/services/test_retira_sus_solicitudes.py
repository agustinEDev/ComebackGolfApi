"""
Retirar las solicitudes pendientes de una cuenta al borrarla (ActividadDeLaCuenta,
decisión del dueño, 11 dic 2026; ADR-059): releídas con su fila bloqueada, las cerradas se
saltan, una aprobada o invitada a la vez se dice al final, y el número de quien organiza.
"""

import pytest

from src.modules.user.application.services.actividad_de_la_cuenta import ActividadDeLaCuenta
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.user.application.services.test_actividad_de_la_cuenta import (
    VIVOS,
    _Escenario,
)

pytestmark = pytest.mark.asyncio


# --- B6 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("competicion_en", VIVOS)
async def test_una_solicitud_pendiente_no_retiene_la_cuenta(competicion_en):
    """
    B6. Given: Una solicitud pendiente (REQUESTED) en un torneo vivo
    When: Se mira lo que la retiene
    Then: Nada: al borrar la cuenta se retira sola (decisión del dueño, 11 dic 2026)
    """
    e = _Escenario()
    await e.inscripcion(await e.competicion(competicion_en), "REQUESTED")

    assert await e.retiene() == []


async def test_retirar_sus_solicitudes_cancela_las_pendientes_de_los_vivos():
    """
    B7. Given: Solicitudes pendientes en dos torneos vivos (lo que la retiene ya se miró:
        nada; las de uno terminado ni salen)
    When: Se retiran sus solicitudes
    Then: Las dos, canceladas
    """
    e = _Escenario()
    vivos = [await e.competicion("ACTIVE"), await e.competicion("CLOSED")]
    for competicion in vivos:
        await e.inscripcion(competicion, "REQUESTED")

    async with e.competiciones:
        retiradas = await e.actividad.retira_sus_solicitudes(e.yo)
        estados = [
            (await e.competiciones.enrollments.find_by_user_and_competition(e.yo, c.id)).status
            for c in vivos
        ]

    assert retiradas == 2
    assert [estado.value for estado in estados] == ["CANCELLED", "CANCELLED"]


@pytest.mark.parametrize("estado", ["APPROVED", "INVITED"])
async def test_retirar_con_una_inscripcion_que_retiene_lo_dice(estado):
    """
    B10. Given: Una inscripción aprobada o invitada en uno vivo, aparecida después de mirar
         lo que la retiene (la aprobaron o la invitaron a la vez)
    When: Se retiran sus solicitudes
    Then: SolicitudYaNoPendienteError: quien borra vuelve a mirar lo que la retiene
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    await e.inscripcion(await e.competicion("ACTIVE"), estado)

    with pytest.raises(SolicitudYaNoPendienteError):
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)
        return len(avisos)

    async def traslada_origenes(self, de_a):
        return None


async def test_retirar_sus_solicitudes_refresca_el_numero_de_quien_organiza():
    """
    B8. Given: Su solicitud pendiente en un torneo vivo de Luis
    When: Se retiran sus solicitudes
    Then: El número del icono de Luis, encolado una vez (una solicitud menos por decidir)
    """
    e = _Escenario()
    buzon = _Buzon()
    e.actividad = ActividadDeLaCuenta(e.competiciones, e.partidas, buzon=buzon)
    luis = UserId.generate()
    competicion = await e.competicion("ACTIVE", creador=luis)
    await e.inscripcion(competicion, "REQUESTED")

    async with e.competiciones:
        await e.actividad.retira_sus_solicitudes(e.yo)

    assert [(a.user_id, a.kind.value) for a in buzon.avisos] == [(luis, "BADGE")]


async def test_retirar_una_solicitud_que_ya_no_esta_pendiente_lo_dice():
    """
    B9. Given: Su solicitud pendiente, que se aprueba justo antes de bloquear su fila
    When: Se retiran sus solicitudes
    Then: SolicitudYaNoPendienteError: quien borra vuelve a mirar lo que la retiene
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    competicion = await e.competicion("ACTIVE")
    await e.inscripcion(competicion, "REQUESTED")
    original = e.competiciones.enrollments.find_by_id_for_update

    async def aprobada_mientras(enrollment_id):
        inscripcion = await original(enrollment_id)
        inscripcion.approve()
        return inscripcion

    e.competiciones.enrollments.find_by_id_for_update = aprobada_mientras

    with pytest.raises(SolicitudYaNoPendienteError):
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)


@pytest.mark.parametrize("cerrada", ["reject", "cancel"])
async def test_retirar_una_solicitud_cerrada_mientras_se_salta(cerrada):
    """
    B11. Given: Su solicitud pendiente, que se rechaza o se cancela justo antes de bloquear
         su fila
    When: Se retiran sus solicitudes
    Then: Se salta (ya no la retiene) y no se dice nada: 0 retiradas
    """
    e = _Escenario()
    await e.inscripcion(await e.competicion("ACTIVE"), "REQUESTED")
    original = e.competiciones.enrollments.find_by_id_for_update

    async def cerrada_mientras(enrollment_id):
        inscripcion = await original(enrollment_id)
        getattr(inscripcion, cerrada)()
        return inscripcion

    e.competiciones.enrollments.find_by_id_for_update = cerrada_mientras

    async with e.competiciones:
        assert await e.actividad.retira_sus_solicitudes(e.yo) == 0


async def test_retirar_sigue_con_las_demas_y_lo_cuenta_aunque_una_cambie():
    """
    B12. Given: Su solicitud pendiente en el torneo de Luis y, en otro, una inscripción ya
         aprobada (aparecida después de mirar lo que la retiene)
    When: Se retiran sus solicitudes
    Then: La de Luis, retirada y su número encolado igualmente; el error lo dice al final,
          con cuántas se retiraron (quien borra no tiene que volver a pasar)
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        SolicitudYaNoPendienteError,
    )

    e = _Escenario()
    buzon = _Buzon()
    e.actividad = ActividadDeLaCuenta(e.competiciones, e.partidas, buzon=buzon)
    luis = UserId.generate()
    await e.inscripcion(await e.competicion("ACTIVE"), "APPROVED")
    await e.inscripcion(await e.competicion("ACTIVE", creador=luis), "REQUESTED")

    with pytest.raises(SolicitudYaNoPendienteError) as error:
        async with e.competiciones:
            await e.actividad.retira_sus_solicitudes(e.yo)

    assert error.value.retiradas == 1
    assert [a.user_id for a in buzon.avisos] == [luis]
