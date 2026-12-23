"""La ficha federativa confirmada en la cuenta (23 dic 2026)."""

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.ficha_federativa import LicenciaFederativaNoValidaError
from src.shared.domain.services.instante_utc import ahora_en_utc


def _usuario() -> User:
    return User.create("Lucas", "Prado-Torres Calvo", "lucas@example.com", "V@l1dP@ss123!", "ES")


def test_cuenta_nueva_no_tiene_ficha():
    """Given una cuenta recién creada, When se mira su ficha, Then no tiene."""
    assert _usuario().rfeg_licence is None


def test_confirma_ficha_guarda_la_licencia_normalizada():
    """Given una cuenta, When confirma una ficha, Then guarda su licencia en mayúsculas."""
    usuario = _usuario()

    usuario.confirma_ficha_federativa(" gc01234567 ")

    assert usuario.rfeg_licence == "GC01234567"


def test_confirma_ficha_no_toca_el_handicap():
    """Given una cuenta con hándicap, When confirma una ficha, Then el hándicap lo pone quien llama."""
    usuario = _usuario()
    usuario.update_handicap(21.0)

    usuario.confirma_ficha_federativa("GC01234567")

    assert usuario.handicap.value == pytest.approx(21.0)


def test_confirma_ficha_con_licencia_sin_forma_no_guarda_nada():
    """Given una licencia sin forma, When se confirma, Then se rechaza y no queda guardada."""
    usuario = _usuario()

    with pytest.raises(LicenciaFederativaNoValidaError):
        usuario.confirma_ficha_federativa("no vale")

    assert usuario.rfeg_licence is None


def test_cambiar_el_nombre_conserva_la_ficha():
    """Given una ficha confirmada, When cambia su nombre, Then la conserva (decidido 23 dic 2026)."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")

    usuario.update_profile(first_name="Luc", last_name="Perez")

    assert usuario.rfeg_licence == "GC01234567"


def test_desvincula_ficha_la_olvida_y_deja_el_handicap():
    """Given una ficha confirmada y un hándicap, When dice «No soy yo», Then solo se va la ficha."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")
    usuario.update_handicap(19.2)

    usuario.desvincula_ficha_federativa()

    assert usuario.rfeg_licence is None
    assert usuario.handicap.value == pytest.approx(19.2)


def test_desvincula_sin_ficha_no_cambia_nada():
    """Given una cuenta sin ficha, When desvincula, Then no se toca ni su fecha de cambio."""
    usuario = _usuario()
    antes = usuario.updated_at

    usuario.desvincula_ficha_federativa()

    assert usuario.rfeg_licence is None
    assert usuario.updated_at == antes


def test_anonimiza_borra_la_ficha():
    """Given una ficha confirmada, When se borra la cuenta, Then la licencia se borra con ella."""
    usuario = _usuario()
    usuario.confirma_ficha_federativa("GC01234567")

    usuario.anonimiza(ahora_en_utc())

    assert usuario.rfeg_licence is None
