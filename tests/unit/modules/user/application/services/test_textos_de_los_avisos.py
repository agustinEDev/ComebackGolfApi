"""
Los textos de los avisos y sus rutas (ADR-063, tabla del dueño del 4 dic 2026).

- 1-6. Cada motivo, su texto en español o inglés y la ruta de su tarjeta de Actividad.
- 3. La salida, con el día y la hora del campo: «sábado 9:10».
- 13. Nunca un hándicap ni un correo: solo lo que dicen los datos y el nombre.
"""

import pytest

from src.modules.user.application.services.textos_de_los_avisos import (
    idioma_del_pais,
    redacta,
    resumen,
)
from src.modules.user.domain.value_objects.aviso_push import PushReason

TORNEO = {"competition_id": "c-1", "competition_name": "Copa"}


class TestTextosDeLosAvisos:
    @pytest.mark.parametrize(
        ("motivo", "datos", "cuerpo", "ruta"),
        [
            (
                PushReason.INVITED_TO_TOURNAMENT,
                TORNEO,
                "Te han invitado a Copa",
                "/player/invitations",
            ),
            (
                PushReason.INVITATION_ACCEPTABLE_AGAIN,
                TORNEO,
                "Ya puedes aceptar la invitación a Copa",
                "/player/invitations",
            ),
            (
                PushReason.ENROLLMENT_CONFIRMED,
                TORNEO,
                "Ya estás inscrito en Copa",
                "/competitions/c-1",
            ),
            (
                PushReason.PLACE_FROM_WAITING_LIST,
                TORNEO,
                "Tienes plaza en Copa",
                "/competitions/c-1",
            ),
            (
                PushReason.TEE_TIME_ASSIGNED,
                {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10"},
                "Tu salida en Copa: sábado 9:10",
                "/competitions/c-1/schedule",
            ),
            (
                PushReason.TEE_TIME_ASSIGNED,
                {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10", "changed": "True"},
                "Ha cambiado tu salida en Copa: sábado 9:10",
                "/competitions/c-1/schedule",
            ),
            (
                PushReason.TEE_TIME_ASSIGNED,
                {**TORNEO, "round_date": "2026-12-06"},
                "Tu salida en Copa: domingo",
                "/competitions/c-1/schedule",
            ),
            (
                PushReason.TOURNAMENT_MATCH_RESULT,
                {**TORNEO, "outcome": "WON", "score": "3&2", "match_id": "m-1"},
                "Has ganado tu partido en Copa (3&2)",
                "/player/matches/m-1/scoring",
            ),
            (
                PushReason.TOURNAMENT_FINAL_STANDING,
                {**TORNEO, "position": "2"},
                "Has quedado 2.º en Copa",
                "/competitions/c-1",
            ),
            (
                PushReason.QUICK_MATCH_FINISHED,
                {"quick_match_id": "q-1", "position": "1", "total_players": "4"},
                "Partida terminada: has quedado 1.º de 4",
                "/quick-matches/q-1/scoring",
            ),
            (
                PushReason.HANDICAPS_NOT_UPDATED,
                {**TORNEO, "count": "3"},
                "3 jugadores sin actualizar con la RFEG en Copa",
                "/competitions/c-1",
            ),
            (
                PushReason.RFEG_HANDICAP_NOT_FOUND,
                TORNEO,
                "No te hemos encontrado en la RFEG para Copa: revisa tu nombre",
                "/profile/edit",
            ),
        ],
    )
    def test_redacta_each_reason_gives_its_text_and_route(self, motivo, datos, cuerpo, ruta):
        """
        Given: Un motivo con sus datos
        When: Se redacta en español
        Then: Su texto y la ruta de su tarjeta de Actividad
        """
        texto = redacta(motivo, datos, "es")

        assert (texto.cuerpo, texto.ruta) == (cuerpo, ruta)

    def test_redacta_tee_time_in_english_names_the_day_in_english(self):
        """
        Given: Una salida en sábado
        When: Se redacta en inglés
        Then: «Saturday 9:10»
        """
        texto = redacta(
            PushReason.TEE_TIME_ASSIGNED,
            {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10"},
            "en",
        )

        assert texto.cuerpo == "Your tee time in Copa: Saturday 9:10"

    def test_redacta_every_reason_has_a_text_in_both_languages(self):
        """
        Given: Todos los motivos
        When: Se redactan en los dos idiomas sin datos
        Then: Siempre hay un texto, y una ruta interna
        """
        for motivo in PushReason:
            for idioma in ("es", "en"):
                texto = redacta(motivo, {}, idioma, actor="Ana")
                assert texto.cuerpo
                assert texto.ruta.startswith("/")

    def test_redacta_player_joined_grouped_counts_them(self):
        """
        Given: Tres «se ha apuntado» de una competición
        When: Se redactan juntos
        Then: «3 jugadores se han apuntado a Copa»
        """
        texto = redacta(PushReason.PLAYER_JOINED, TORNEO, "es", actor="Ana", cuantos=3)

        assert texto.cuerpo == "3 jugadores se han apuntado a Copa"

    def test_resumen_goes_to_activity(self):
        """
        Given: Cinco alertas a la vez
        When: Se resumen
        Then: «Tienes 5 novedades», a Actividad
        """
        assert resumen(5, "es").cuerpo == "Tienes 5 novedades"
        assert resumen(5, "en").ruta == "/feed"

    @pytest.mark.parametrize(
        ("pais", "idioma"), [(None, "es"), ("ES", "es"), ("MX", "es"), ("GB", "en"), ("FR", "en")]
    )
    def test_idioma_del_pais_spanish_speaking_or_none_is_spanish(self, pais, idioma):
        """
        Given: El país de la cuenta
        When: Se elige el idioma
        Then: Español sin país o en uno de habla hispana; inglés en los demás
        """
        assert idioma_del_pais(pais) == idioma
