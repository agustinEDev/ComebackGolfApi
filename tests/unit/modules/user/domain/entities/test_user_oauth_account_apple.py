"""
Lo que guarda un vínculo de Apple (ADR-060): el refresh token cifrado, su client id y si
el correo es de reenvío. Un vínculo de Google no lleva nada de eso.
"""

import pytest

from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId


def _apple(**extra) -> UserOAuthAccount:
    return UserOAuthAccount.create(
        user_id=UserId.generate(),
        provider=OAuthProvider.APPLE,
        provider_user_id="000123.abc.4567",
        provider_email="x@privaterelay.appleid.com",
        **extra,
    )


def test_create_apple_link_with_token_keeps_token_client_and_relay_flag():
    """
    Given: Un vínculo de Apple con token cifrado, client id y correo de reenvío
    When: Se crea
    Then: Los guarda tal cual
    """
    vinculo = _apple(
        refresh_token_cifrado="k.cifrado",
        client_id="com.comebackgolf.signin",
        is_private_email=True,
    )

    assert vinculo.refresh_token_cifrado == "k.cifrado"
    assert vinculo.client_id == "com.comebackgolf.signin"
    assert vinculo.is_private_email is True


def test_create_google_link_without_apple_fields_leaves_them_empty():
    """
    Given: Un vínculo de Google, como hasta ahora
    When: Se crea sin los campos nuevos
    Then: Sin token, sin client id y sin correo de reenvío
    """
    vinculo = UserOAuthAccount.create(
        user_id=UserId.generate(),
        provider=OAuthProvider.GOOGLE,
        provider_user_id="g-1",
        provider_email="ana@gmail.com",
    )

    assert vinculo.refresh_token_cifrado is None
    assert vinculo.client_id is None
    # Google no dice nada de reenvío: ni sí ni no
    assert vinculo.is_private_email is None


def test_create_apple_link_with_own_email_keeps_false():
    """
    Given: Un vínculo de Apple con el correo de verdad (no de reenvío)
    When: Se crea
    Then: is_private_email es False, no None (Apple sí lo dice)
    """
    assert _apple(is_private_email=False).is_private_email is False


def test_actualiza_el_token_with_new_token_replaces_token_and_client():
    """
    Given: Un vínculo de Apple con un token de la web
    When: Entra desde la app de iOS y se guarda el token nuevo
    Then: Quedan el token y el client id nuevos (el que hay que revocar es el último)
    """
    vinculo = _apple(refresh_token_cifrado="k.viejo", client_id="com.comebackgolf.signin")

    vinculo.actualiza_el_token("k.nuevo", "com.comebackgolf.app")

    assert vinculo.refresh_token_cifrado == "k.nuevo"
    assert vinculo.client_id == "com.comebackgolf.app"


@pytest.mark.parametrize(("token", "client_id"), [("", "com.x.y"), ("k.t", ""), ("", "")])
def test_actualiza_el_token_without_token_or_client_raises(token, client_id):
    """
    Given: Un token o un client id vacíos
    When: Se intenta guardar
    Then: ValueError, y el vínculo sigue con lo de antes
    """
    vinculo = _apple(refresh_token_cifrado="k.viejo", client_id="com.comebackgolf.signin")

    with pytest.raises(ValueError):
        vinculo.actualiza_el_token(token, client_id)

    assert vinculo.refresh_token_cifrado == "k.viejo"
    assert vinculo.client_id == "com.comebackgolf.signin"


def test_str_with_token_does_not_show_it():
    """
    Given: Un vínculo con token cifrado
    When: Se pasa a texto (un log, una traza)
    Then: El token no aparece, ni cifrado
    """
    vinculo = _apple(refresh_token_cifrado="k.secreto-cifrado", client_id="com.x.y")

    assert "secreto-cifrado" not in str(vinculo)
    assert "secreto-cifrado" not in repr(vinculo)


def test_constructor_without_relay_flag_leaves_it_unknown():
    """
    Given: Un vínculo construido sin decir si el correo es de reenvío
    When: Se pregunta
    Then: None (no se inventa un «no»)
    """
    vinculo = UserOAuthAccount(
        id=None,
        user_id=UserId.generate(),
        provider=OAuthProvider.GOOGLE,
        provider_user_id="g-2",
        provider_email="ana@gmail.com",
    )

    assert vinculo.is_private_email is None


# Un token por cliente (revisor M2, PR 7a). Tabla de casos de actualiza_el_token:
#   guardado (último / otro)   | llega             | queda (último / otro)
#   — / —                      | web W1            | W1 / —
#   W1 / —                     | web W2            | W2 / —        (el mismo cliente: el último)
#   W1 / —                     | nativo N1         | N1 / W1       (el otro cliente se guarda)
#   N1 / W1                    | web W2            | W2 / N1       (W1, del mismo cliente que W2, sale)
#   N1 / W1                    | nativo N2         | N2 / W1
# Al desvincular o borrar se revocan TODOS los guardados: tokens_guardados()
WEB, NATIVO = "com.comebackgolf.signin", "com.comebackgolf.app"


@pytest.mark.parametrize(
    ("antes", "llega", "despues"),
    [
        ((None, None), ("W1", WEB), [("W1", WEB)]),
        (((("W1", WEB)), None), ("W2", WEB), [("W2", WEB)]),
        ((("W1", WEB), None), ("N1", NATIVO), [("N1", NATIVO), ("W1", WEB)]),
        ((("N1", NATIVO), ("W1", WEB)), ("W2", WEB), [("W2", WEB), ("N1", NATIVO)]),
        ((("N1", NATIVO), ("W1", WEB)), ("N2", NATIVO), [("N2", NATIVO), ("W1", WEB)]),
    ],
)
def test_actualiza_el_token_keeps_the_latest_token_per_client(antes, llega, despues):
    """
    Given: Un vínculo de Apple con sus tokens guardados
    When: Llega un token nuevo de un cliente
    Then: Queda el último de cada cliente (el último canje primero)
    """
    ultimo, otro = antes
    vinculo = _apple(
        refresh_token_cifrado=ultimo[0] if ultimo else None,
        client_id=ultimo[1] if ultimo else None,
    )
    if otro:
        vinculo._otro_refresh_token_cifrado, vinculo._otro_client_id = otro

    vinculo.actualiza_el_token(*llega)

    assert vinculo.tokens_guardados() == despues
    assert (vinculo.refresh_token_cifrado, vinculo.client_id) == despues[0]


def test_tokens_guardados_of_a_google_link_is_empty():
    """
    Given: Un vínculo sin tokens (Google)
    When: Se piden sus tokens
    Then: Ninguno
    """
    assert _apple().tokens_guardados() == []
