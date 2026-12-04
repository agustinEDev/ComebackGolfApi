"""
Las preferencias de la cuenta: idioma y zona horaria (ADR-064).

| Caso | Situación                                     | Resultado                               |
|------|-----------------------------------------------|-----------------------------------------|
| P1   | cuenta nueva sin idioma                       | sin idioma ni zona                      |
| P2   | alta con idioma (correo, Google o Apple)      | lo guarda; sin zona                     |
| P3   | cambiar solo el idioma                        | cambia; la zona sigue                   |
| P4   | cambiar solo la zona                          | cambia; el idioma sigue                 |
| P5   | sin ninguna                                   | ValueError; nada cambia                 |
| P6   | una cuenta anonimizada                        | AccountAnonymizedError                  |
| P7   | anonimizar                                    | las dos, fuera                          |
| P8   | un proveedor se queda una cuenta sin verificar| su idioma (o ninguno); sin zona         |
| P9   | un proveedor vincula una cuenta verificada    | no cambian                              |
"""

from datetime import timedelta

import pytest

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions import AccountAnonymizedError
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import TimeZone
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

AHORA = ahora_utc_sin_zona() - timedelta(minutes=1)
MEXICO = TimeZone("America/Mexico_City")


def _cuenta(language: Language | None = None) -> User:
    return User.create(
        first_name="Ana",
        last_name="Pérez",
        email_str="ana@test.com",
        plain_password="SecureP@ssw0rd123",
        language=language,
    )


def test_create_without_language_leaves_both_preferences_empty():
    """Given un alta sin idioma / When se crea / Then sin idioma ni zona (P1)."""
    user = _cuenta()

    assert user.language is None
    assert user.time_zone is None


def test_create_with_language_stores_it_without_time_zone():
    """Given un alta con la web en inglés / When se crea / Then inglés, sin zona (P2)."""
    user = _cuenta(Language.EN)

    assert user.language is Language.EN
    assert user.time_zone is None


def test_create_from_oauth_with_language_stores_it():
    """Given un alta con Google o Apple y la web en inglés / Then guarda el inglés (P2)."""
    user = User.create_from_oauth(
        first_name="Ana", last_name="Pérez", email_str="ana@test.com", language=Language.EN
    )

    assert user.language is Language.EN
    assert user.time_zone is None


def test_update_preferences_only_language_keeps_the_time_zone():
    """
    Given: Una cuenta en español con la zona de México
    When: Cambia solo el idioma
    Then: Inglés, y la zona sigue siendo la de México (P3)
    """
    user = _cuenta(Language.ES)
    user.update_preferences(time_zone=MEXICO)

    user.update_preferences(language=Language.EN)

    assert user.language is Language.EN
    assert user.time_zone == MEXICO


def test_update_preferences_only_time_zone_keeps_the_language():
    """
    Given: Una cuenta en inglés sin zona
    When: Guarda solo la zona de México
    Then: La zona, y el idioma sigue en inglés (P4); se apunta el cambio
    """
    user = _cuenta(Language.EN)
    antes = user.updated_at

    user.update_preferences(time_zone=MEXICO)

    assert user.time_zone == MEXICO
    assert user.language is Language.EN
    assert user.updated_at >= antes


def test_update_preferences_without_any_raises_and_changes_nothing():
    """Given una cuenta / When cambia sin ninguna preferencia / Then ValueError (P5)."""
    user = _cuenta(Language.ES)

    with pytest.raises(ValueError, match="At least one preference"):
        user.update_preferences()

    assert user.language is Language.ES
    assert user.time_zone is None


def test_update_preferences_on_anonymized_account_raises():
    """Given una cuenta borrada / When cambia sus preferencias / Then no puede (P6)."""
    user = _cuenta()
    user.anonimiza(AHORA)

    with pytest.raises(AccountAnonymizedError):
        user.update_preferences(language=Language.EN)

    assert user.language is None


def test_anonimiza_clears_language_and_time_zone():
    """
    Given: Una cuenta con idioma y zona
    When: Se anonimiza (su borrado, el del administrador o el de Apple)
    Then: Las dos, fuera (P7)
    """
    user = _cuenta(Language.EN)
    user.update_preferences(time_zone=MEXICO)

    user.anonimiza(AHORA)

    assert user.language is None
    assert user.time_zone is None


def test_claim_with_verified_oauth_takes_the_new_language_and_drops_the_zone():
    """
    Given: Una cuenta SIN verificar que alguien creó en español con la zona de México
    When: Un proveedor que verificó el correo se la queda, con la web en inglés (P8)
    Then: Inglés, y sin la zona de quien la creó
    """
    user = _cuenta(Language.ES)
    user.update_preferences(time_zone=MEXICO)

    assert user.claim_with_verified_oauth(language=Language.EN) is True

    assert user.language is Language.EN
    assert user.time_zone is None


def test_claim_with_verified_oauth_without_language_drops_both():
    """Given una cuenta sin verificar con preferencias / When se la queda sin idioma (P8)
    Then: Sin ninguna de las de quien la creó."""
    user = _cuenta(Language.ES)
    user.update_preferences(time_zone=MEXICO)

    user.claim_with_verified_oauth(language=None)

    assert (user.language, user.time_zone) == (None, None)


def test_claim_with_verified_oauth_on_verified_account_changes_nothing():
    """Given una cuenta verificada con preferencias / When un proveedor la vincula (P9)
    Then: No es una toma: sus preferencias siguen."""
    user = _cuenta(Language.ES)
    user.update_preferences(time_zone=MEXICO)
    user.confirm_email_ownership()

    assert user.claim_with_verified_oauth(language=Language.EN) is False

    assert (user.language, user.time_zone) == (Language.ES, MEXICO)
