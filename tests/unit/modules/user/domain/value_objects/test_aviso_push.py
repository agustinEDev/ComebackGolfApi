"""
Tests del Value Object AvisoPush (ADR-063): un aviso al móvil por encolar.

Casos de la tabla aprobada (4 dic 2026):
- ALERT con motivo; BADGE sin motivo ni datos.
- 13. Los datos son de una lista cerrada: nunca un hándicap, un correo ni una denuncia.
- 6. «Se ha apuntado» se agrupa por competición.
"""

import pytest

from src.modules.user.domain.value_objects.aviso_push import (
    MAX_LONGITUD_DE_UN_DATO,
    AvisoPush,
    AvisoPushInvalidoError,
    PushKind,
    PushReason,
)
from src.modules.user.domain.value_objects.user_id import UserId

YO = UserId.generate()
OTRO = UserId.generate()


class TestAvisoPush:
    def test_alerta_with_none_params_drops_them_and_stringifies_the_rest(self):
        """
        Given: Una alerta con un dato vacío (None) y uno numérico
        When: Se crea
        Then: El vacío no se guarda y el número va como texto
        """
        aviso = AvisoPush.alerta(
            YO, PushReason.TOURNAMENT_FINAL_STANDING, {"position": 3, "competition_name": None}
        )

        assert aviso.kind is PushKind.ALERT
        assert dict(aviso.params) == {"position": "3"}

    def test_numero_without_reason_is_a_badge(self):
        """
        Given: Un aviso solo del número
        When: Se crea
        Then: Es BADGE, sin motivo ni datos
        """
        aviso = AvisoPush.numero(YO)

        assert aviso.kind is PushKind.BADGE
        assert aviso.reason is None
        assert dict(aviso.params) == {}

    @pytest.mark.parametrize("clave", ["handicap", "email", "reason", "player_name"])
    def test_alerta_with_a_param_outside_the_list_is_rejected(self, clave):
        """
        Given: Un dato que no está en la lista cerrada (un hándicap, un correo...)
        When: Se crea la alerta
        Then: No vale
        """
        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush.alerta(YO, PushReason.ENROLLMENT_APPROVED, {clave: "x"})

    def test_alerta_with_too_long_param_is_rejected(self):
        """
        Given: Un dato más largo de lo que cabe
        When: Se crea la alerta
        Then: No vale
        """
        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush.alerta(
                YO,
                PushReason.ENROLLMENT_APPROVED,
                {"competition_name": "x" * (MAX_LONGITUD_DE_UN_DATO + 1)},
            )

    def test_badge_with_reason_is_rejected(self):
        """
        Given: Un BADGE con motivo
        When: Se crea
        Then: No vale: el número no suena
        """
        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush(YO, PushKind.BADGE, PushReason.FRIEND_REQUEST)

    def test_alert_without_reason_is_rejected(self):
        """
        Given: Una ALERT sin motivo
        When: Se crea
        Then: No vale: no habría texto
        """
        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush(YO, PushKind.ALERT)

    def test_params_cannot_be_changed_after_creation(self):
        """
        Given: Una alerta creada
        When: Se intenta cambiar un dato
        Then: No se puede
        """
        aviso = AvisoPush.alerta(YO, PushReason.ENROLLMENT_APPROVED, {"competition_id": "c"})

        with pytest.raises(TypeError):
            aviso.params["competition_id"] = "otro"  # type: ignore[index]

    def test_actor_equal_to_recipient_is_forgotten(self):
        """
        Given: Una alerta causada por su propio destinatario
        When: Se crea
        Then: Sin actor: nadie se bloquea a sí mismo
        """
        assert AvisoPush.alerta(YO, PushReason.PLAYER_JOINED, actor_id=YO).actor_id is None
        assert AvisoPush.alerta(YO, PushReason.PLAYER_JOINED, actor_id=OTRO).actor_id == OTRO

    def test_badge_with_actor_or_source_is_rejected(self):
        """
        Given: Un BADGE con actor o con origen
        When: Se crea
        Then: No vale: solo refresca el número de quien lo recibe
        """
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush(YO, PushKind.BADGE, actor_id=OTRO)
        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush(YO, PushKind.BADGE, source_kind=PushSource.FRIEND_REQUEST, source_id="x")

    def test_source_needs_kind_and_id(self):
        """Given una alerta con origen a medias / Then no vale."""
        from src.modules.user.domain.value_objects.aviso_push import PushSource

        with pytest.raises(AvisoPushInvalidoError):
            AvisoPush(
                YO,
                PushKind.ALERT,
                PushReason.FRIEND_REQUEST,
                source_kind=PushSource.FRIEND_REQUEST,
            )

    def test_group_key_of_player_joined_is_per_competition(self):
        """
        Given: «Se ha apuntado» de una competición y otra alerta de la misma
        When: Se mira su grupo
        Then: Solo la primera se agrupa, por su competición
        """
        apuntado = AvisoPush.alerta(YO, PushReason.PLAYER_JOINED, {"competition_id": "c1"})
        aprobada = AvisoPush.alerta(YO, PushReason.ENROLLMENT_APPROVED, {"competition_id": "c1"})

        assert apuntado.group_key == "PLAYER_JOINED:c1"
        assert aprobada.group_key is None
        assert AvisoPush.alerta(YO, PushReason.PLAYER_JOINED).group_key is None

    def test_group_key_of_invite_link_joined_is_per_target(self):
        """
        Given: Entradas por el enlace en un torneo y en una partida rápida (ADR-066)
        When: Se mira su grupo
        Then: Se agrupan por su destino; sin destino, van solas
        """
        torneo = AvisoPush.alerta(YO, PushReason.INVITE_LINK_JOINED, {"competition_id": "c1"})
        partida = AvisoPush.alerta(YO, PushReason.INVITE_LINK_JOINED, {"quick_match_id": "q1"})

        assert torneo.group_key == "INVITE_LINK_JOINED:c1"
        assert partida.group_key == "INVITE_LINK_JOINED:q1"
        assert AvisoPush.alerta(YO, PushReason.INVITE_LINK_JOINED).group_key is None
        # Ocupar un hueco reservado se agrupa aparte, por la partida
        hueco = AvisoPush.alerta(YO, PushReason.INVITE_LINK_SLOT_CLAIMED, {"quick_match_id": "q1"})
        assert hueco.group_key == "INVITE_LINK_SLOT_CLAIMED:q1"
        # Las solicitudes por el enlace, por el torneo
        pide = AvisoPush.alerta(
            YO, PushReason.INVITE_LINK_ENTRY_REQUESTED, {"competition_id": "c1"}
        )
        assert pide.group_key == "INVITE_LINK_ENTRY_REQUESTED:c1"
