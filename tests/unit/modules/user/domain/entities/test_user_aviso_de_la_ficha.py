"""
El aviso fijo «Confirma tu ficha federativa» de la cuenta (ADR-070, 23 dic 2026).

    estado      | qué pasa                                   | queda
    ------------|--------------------------------------------|-----------
    nada        | la RFEG no le encuentra (automático)       | pendiente
    nada        | la RFEG no le encuentra (lo pidió él)      | pendiente
    pendiente   | la RFEG le encuentra                       | nada
    pendiente   | confirma una ficha                         | nada
    pendiente   | «No estoy federado»                        | apagado
    apagado     | la RFEG no le encuentra (automático)       | apagado
    apagado     | la RFEG no le encuentra (lo pidió él)      | pendiente
    apagado     | cambia su nombre, apellidos o país         | nada
    cualquiera  | no es de España y la RFEG no le encuentra  | no cambia
"""

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.ficha_federativa import AVISO_APAGADO, AVISO_PENDIENTE
from src.shared.domain.services.instante_utc import ahora_en_utc


def _usuario(pais: str | None = "ES") -> User:
    return User.create("Lucas", "Prado-Torres Calvo", "lucas@example.com", "V@l1dP@ss123!", pais)


def _pendiente() -> User:
    usuario = _usuario()
    usuario.federacion_no_lo_encontro(a_peticion_suya=False)
    return usuario


def _apagado() -> User:
    usuario = _pendiente()
    usuario.declara_no_federado()
    return usuario


def test_cuenta_nueva_no_tiene_aviso():
    """Given una cuenta recién creada, When se mira, Then no hay aviso."""
    usuario = _usuario()

    assert usuario.rfeg_notice is None
    assert usuario.rfeg_record_pending is False


@pytest.mark.parametrize("a_peticion_suya", [False, True])
def test_no_encontrado_enciende_el_aviso(a_peticion_suya):
    """Given una cuenta de España sin aviso, When la RFEG no le encuentra, Then queda pendiente."""
    usuario = _usuario()

    usuario.federacion_no_lo_encontro(a_peticion_suya=a_peticion_suya)

    assert usuario.rfeg_notice == AVISO_PENDIENTE
    assert usuario.rfeg_record_pending is True


@pytest.mark.parametrize("pais", ["PT", None])
def test_no_encontrado_fuera_de_espana_no_enciende_nada(pais):
    """Given una cuenta que no es de España, When la RFEG no le encuentra, Then sigue sin aviso."""
    usuario = _usuario(pais)

    usuario.federacion_no_lo_encontro(a_peticion_suya=True)

    assert usuario.rfeg_notice is None


def test_encontrado_apaga_el_aviso():
    """Given el aviso pendiente, When la RFEG le encuentra, Then desaparece."""
    usuario = _pendiente()

    usuario.federacion_lo_encontro()

    assert usuario.rfeg_notice is None


def test_confirmar_una_ficha_apaga_el_aviso():
    """Given el aviso pendiente, When confirma su ficha, Then desaparece."""
    usuario = _pendiente()

    usuario.confirma_ficha_federativa("GC01234567")

    assert usuario.rfeg_notice is None


def test_no_estoy_federado_lo_deja_apagado():
    """Given el aviso pendiente, When dice «No estoy federado», Then queda apagado."""
    usuario = _apagado()

    assert usuario.rfeg_notice == AVISO_APAGADO
    assert usuario.rfeg_record_pending is False


def test_apagado_un_refresco_automatico_no_lo_vuelve_a_encender():
    """Given «No estoy federado», When un refresco automático no le encuentra, Then sigue apagado."""
    usuario = _apagado()

    usuario.federacion_no_lo_encontro(a_peticion_suya=False)

    assert usuario.rfeg_notice == AVISO_APAGADO


def test_apagado_si_lo_pide_el_y_sigue_sin_aparecer_se_enciende():
    """Given «No estoy federado», When pulsa actualizar y no aparece, Then vuelve a pendiente."""
    usuario = _apagado()

    usuario.federacion_no_lo_encontro(a_peticion_suya=True)

    assert usuario.rfeg_notice == AVISO_PENDIENTE


@pytest.mark.parametrize(
    "cambio",
    [{"first_name": "Luc"}, {"last_name": "Prado Torres"}, {"country_code_str": "PT"}],
)
def test_apagado_cambiar_nombre_o_pais_lo_olvida(cambio):
    """Given «No estoy federado», When cambia su nombre, apellidos o país, Then se olvida."""
    usuario = _apagado()

    usuario.update_profile(**cambio)

    assert usuario.rfeg_notice is None


def test_apagado_cambiar_solo_el_alias_no_lo_toca():
    """Given «No estoy federado», When cambia solo su alias, Then sigue apagado."""
    usuario = _apagado()

    usuario.update_profile(alias="lucas7")

    assert usuario.rfeg_notice == AVISO_APAGADO


def test_pendiente_dejar_espana_lo_quita():
    """Given el aviso pendiente, When pasa a otro país, Then desaparece: allí no se le busca."""
    usuario = _pendiente()

    usuario.update_profile(country_code_str="PT")

    assert usuario.rfeg_record_pending is False


def test_desvincular_la_ficha_no_toca_el_aviso():
    """Given «No estoy federado» con una ficha, When desvincula, Then el aviso sigue como estaba."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")
    usuario.declara_no_federado()

    usuario.desvincula_ficha_federativa()

    assert usuario.rfeg_notice == AVISO_APAGADO


def test_anonimizar_borra_el_aviso():
    """Given el aviso pendiente, When se borra la cuenta, Then no queda."""
    usuario = _pendiente()

    usuario.anonimiza(ahora_en_utc())

    assert usuario.rfeg_notice is None


class TestElHandicapPideAtencion:
    def test_sin_handicap_pide_atencion(self):
        """Given sin hándicap y sin aviso, Then pide atención."""
        assert _usuario().handicap_pide_atencion is True

    def test_con_handicap_y_sin_aviso_no_pide(self):
        """Given con hándicap y sin aviso, Then no pide atención."""
        usuario = _usuario()
        usuario.update_handicap(12.0)

        assert usuario.handicap_pide_atencion is False

    def test_con_handicap_y_aviso_pendiente_pide(self):
        """Given con hándicap (a mano) y el aviso pendiente, Then pide atención."""
        usuario = _pendiente()
        usuario.update_handicap(12.0)

        assert usuario.handicap_pide_atencion is True

    def test_con_handicap_y_aviso_apagado_no_pide(self):
        """Given con hándicap y «No estoy federado», Then no pide atención."""
        usuario = _apagado()
        usuario.update_handicap(12.0)

        assert usuario.handicap_pide_atencion is False


def test_no_soy_yo_deja_de_constar_como_actualizado_hoy():
    """Given una ficha confirmada con su hándicap de hoy, When «No soy yo», Then el hándicap se queda pero ya no consta como de hoy."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")
    usuario.update_handicap(5.0)
    assert usuario.handicap_updated_at is not None

    usuario.desvincula_ficha_federativa()

    assert usuario.handicap.value == pytest.approx(5.0)
    assert usuario.handicap_updated_at is None


def test_no_soy_yo_sin_ficha_no_toca_la_fecha_del_handicap():
    """Given sin ficha y con hándicap de hoy, When «No soy yo», Then la fecha no cambia."""
    usuario = _usuario()
    usuario.update_handicap(5.0)

    usuario.desvincula_ficha_federativa()

    assert usuario.handicap_updated_at is not None


def test_quien_reclama_la_cuenta_no_hereda_la_ficha_ni_el_aviso():
    """Given una cuenta sin verificar con ficha confirmada, When su dueña la reclama con Google, Then sin ficha ni aviso."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")
    usuario.declara_no_federado()

    assert usuario.claim_with_verified_oauth(language=None) is True

    assert usuario.rfeg_licence is None
    assert usuario.rfeg_notice is None
