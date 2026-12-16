"""
Los textos de los avisos y sus rutas (ADR-063, tabla del dueño del 4 dic 2026).

- 1-6. Cada motivo, su texto en español o inglés y la ruta donde se actúa sobre él.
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
                {**TORNEO, "round_date": "2026-12-05", "tee_time": "09:10", "changed": "1"},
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
        Then: Su texto y la ruta donde se actúa sobre él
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


# «09:10» con cifras arábigo-índicas: isdigit las acepta, la hora no
_ARABES = "".join(map(chr, (0x660, 0x669))) + ":" + "".join(map(chr, (0x661, 0x660)))


class TestRevisionDeLosTextos:
    @pytest.mark.parametrize(
        ("hora", "sale"),
        [
            ("09:10", "sábado 9:10"),
            ("09:10:00", "sábado 9:10"),
            (_ARABES, "sábado"),
            ("25:00", "sábado"),
            ("9.10", "sábado"),
        ],
    )
    def test_tee_time_only_ascii_hours_are_read(self, hora, sale):
        """
        Given: Una hora de salida en varios formatos (cifras árabes, imposible, con punto)
        When: Se redacta la salida
        Then: Solo se lee la hora con cifras ASCII; si no se entiende, solo el día
        """
        texto = redacta(
            PushReason.TEE_TIME_ASSIGNED,
            {**TORNEO, "round_date": "2026-12-05", "tee_time": hora},
            "es",
        )

        assert texto.cuerpo == f"Tu salida en Copa: {sale}"

    @pytest.mark.parametrize(
        ("nombre", "queda"),
        [
            ("Copa info@club.com", "Te han invitado a Copa"),
            ("ana.perez@gmail.com", "Te han invitado a tu torneo"),
            ("Copa (contacto: x@y.es) 2026", "Te han invitado a Copa (contacto: 2026"),
        ],
    )
    def test_competition_name_never_carries_an_email(self, nombre, queda):
        """
        Given: Un torneo cuyo nombre lleva un correo
        When: Se redacta su aviso
        Then: El correo no sale (sin él, el nombre o el genérico)
        """
        texto = redacta(PushReason.INVITED_TO_TOURNAMENT, {"competition_name": nombre}, "es")

        assert "@" not in texto.cuerpo
        assert texto.cuerpo == queda


class TestPartidaReabierta:
    """API #146: «Ana ha reabierto la partida en Montealegre», a la anotación."""

    @pytest.mark.parametrize(
        ("idioma", "datos", "cuerpo"),
        [
            (
                "es",
                {"quick_match_id": "q-1", "course_name": "Montealegre"},
                "Ana ha reabierto la partida en Montealegre",
            ),
            (
                "en",
                {"quick_match_id": "q-1", "course_name": "Montealegre"},
                "Ana has reopened the match at Montealegre",
            ),
            ("es", {"quick_match_id": "q-1"}, "Ana ha reabierto vuestra partida rápida"),
            ("en", {"quick_match_id": "q-1"}, "Ana has reopened your quick match"),
        ],
    )
    def test_redacta_quick_match_reopened(self, idioma, datos, cuerpo):
        texto = redacta(PushReason.QUICK_MATCH_REOPENED, datos, idioma, actor="Ana")

        assert texto.cuerpo == cuerpo
        assert texto.ruta == "/quick-matches/q-1/scoring"

    def test_a_course_name_never_carries_an_email(self):
        texto = redacta(
            PushReason.QUICK_MATCH_REOPENED,
            {"quick_match_id": "q-1", "course_name": "x@y.com"},
            "es",
            actor="Ana",
        )

        assert "@" not in texto.cuerpo


class TestTextoDeQuienEntraPorElEnlace:
    """«Juan se ha unido a X con tu enlace» y, agrupados, «Juan y 3 más» (ADR-066)."""

    @pytest.mark.parametrize(
        ("datos", "idioma", "cuerpo", "ruta"),
        [
            (TORNEO, "es", "Juan se ha unido a Copa con tu enlace", "/competitions/c-1"),
            (TORNEO, "en", "Juan joined Copa through your link", "/competitions/c-1"),
            (
                {"quick_match_id": "q-1", "course_name": "La Reserva"},
                "es",
                "Juan se ha unido a tu partida en La Reserva con tu enlace",
                "/quick-matches/q-1/scoring",
            ),
            (
                {"quick_match_id": "q-1"},
                "en",
                "Juan joined your quick match through your link",
                "/quick-matches/q-1/scoring",
            ),
        ],
    )
    def test_one_join_names_player_and_target(self, datos, idioma, cuerpo, ruta):
        """
        Given: Alguien entra por el enlace en un torneo o una partida
        When: Se redacta el aviso a su creador
        Then: Su nombre, el destino y la ruta a ese destino
        """
        texto = redacta(PushReason.INVITE_LINK_JOINED, datos, idioma, actor="Juan")

        assert texto.cuerpo == cuerpo
        assert texto.ruta == ruta

    def test_grouped_joins_name_first_and_count_others(self):
        """
        Given: Cuatro entradas por el enlace en los mismos 10 minutos
        When: Se redactan juntas
        Then: «Juan y 3 más se han unido a Copa»
        """
        es = redacta(PushReason.INVITE_LINK_JOINED, TORNEO, "es", actor="Juan", cuantos=4)
        en = redacta(PushReason.INVITE_LINK_JOINED, TORNEO, "en", actor="Juan", cuantos=4)

        assert es.cuerpo == "Juan y 3 más se han unido a Copa"
        assert en.cuerpo == "Juan and 3 more joined Copa"


class TestTextoDeQuienOcupaSuHueco:
    """
    «Juan ha aceptado tu invitación por WhatsApp a tu partida en X» y, agrupados, «Juan y 2
    más» (ADR-067).
    """

    @pytest.mark.parametrize(
        ("datos", "idioma", "cuerpo"),
        [
            (
                {"quick_match_id": "q-1", "course_name": "La Reserva"},
                "es",
                "Juan ha aceptado tu invitación por WhatsApp a tu partida en La Reserva",
            ),
            (
                {"quick_match_id": "q-1", "course_name": "La Reserva"},
                "en",
                "Juan accepted your WhatsApp invite to your match at La Reserva",
            ),
            (
                {"quick_match_id": "q-1"},
                "es",
                "Juan ha aceptado tu invitación por WhatsApp a tu partida rápida",
            ),
            (
                {"quick_match_id": "q-1"},
                "en",
                "Juan accepted your WhatsApp invite to your quick match",
            ),
            (
                {"competition_id": "c-1", "competition_name": "Copa"},
                "es",
                "Juan ha aceptado tu invitación por WhatsApp a Copa",
            ),
            (
                {"competition_id": "c-1", "competition_name": "Copa"},
                "en",
                "Juan accepted your WhatsApp invite to Copa",
            ),
            # Sin el nombre del torneo (al limpiarlo no queda nada): un torneo, no una partida
            (
                {"competition_id": "c-1", "competition_name": "juan@example.com"},
                "es",
                "Juan ha aceptado tu invitación por WhatsApp a tu torneo",
            ),
            (
                {"competition_id": "c-1"},
                "en",
                "Juan accepted your WhatsApp invite to your tournament",
            ),
        ],
    )
    def test_one_claim_names_player_and_match(self, datos, idioma, cuerpo):
        """
        Given: Juan ocupa con el enlace el hueco que le guardaron
        When: Se redacta el aviso a su creador
        Then: Su nombre y la partida; abre la partida
        """
        texto = redacta(PushReason.INVITE_LINK_SLOT_CLAIMED, datos, idioma, actor="Juan")

        assert texto.cuerpo == cuerpo
        # Una partida, a anotar; un torneo, a su página
        assert texto.ruta == (
            "/quick-matches/q-1/scoring" if "quick_match_id" in datos else "/competitions/c-1"
        )

    def test_grouped_claims_name_first_and_count_others(self):
        """
        Given: Tres huecos ocupados en los mismos 10 minutos
        When: Se redactan juntos
        Then: «Juan y 2 más han aceptado tu invitación por WhatsApp a tu partida en La Reserva»
        """
        datos = {"quick_match_id": "q-1", "course_name": "La Reserva"}

        es = redacta(PushReason.INVITE_LINK_SLOT_CLAIMED, datos, "es", actor="Juan", cuantos=3)
        en = redacta(PushReason.INVITE_LINK_SLOT_CLAIMED, datos, "en", actor="Juan", cuantos=3)

        assert es.cuerpo == (
            "Juan y 2 más han aceptado tu invitación por WhatsApp a tu partida en La Reserva"
        )
        assert en.cuerpo == (
            "Juan and 2 more accepted your WhatsApp invites to your match at La Reserva"
        )


class TestTextoDeQuienPideEntrar:
    """«Juan pide entrar en Copa con tu enlace» y, agrupados, «Juan y 2 más» (ADR-066)."""

    @pytest.mark.parametrize(
        ("datos", "idioma", "cuerpo"),
        [
            (TORNEO, "es", "Juan pide entrar en Copa con tu enlace"),
            (TORNEO, "en", "Juan asks to join Copa through your link"),
            ({"competition_id": "c-1"}, "es", "Juan pide entrar en tu torneo con tu enlace"),
            (
                {"competition_id": "c-1"},
                "en",
                "Juan asks to join your tournament through your link",
            ),
        ],
    )
    def test_one_request_names_player_and_tournament(self, datos, idioma, cuerpo):
        """
        Given: Juan pide entrar por el enlace que pide aprobar cada entrada
        When: Se redacta el aviso al organizador
        Then: Su nombre y el torneo; lleva al torneo, donde se aprueba
        """
        texto = redacta(PushReason.INVITE_LINK_ENTRY_REQUESTED, datos, idioma, actor="Juan")

        assert texto.cuerpo == cuerpo
        assert texto.ruta == "/competitions/c-1"

    def test_request_route_is_always_the_tournament(self):
        """
        Given: El aviso de una solicitud con un `quick_match_id` que no debería llevar
        When: Se redacta
        Then: Al torneo igualmente, donde se aprueba: no a una partida
        """
        datos = {**TORNEO, "quick_match_id": "q-1"}

        texto = redacta(PushReason.INVITE_LINK_ENTRY_REQUESTED, datos, "es", actor="Juan")

        assert texto.ruta == "/competitions/c-1"

    def test_grouped_requests_name_first_and_count_others(self):
        """
        Given: Tres solicitudes en los mismos 10 minutos
        When: Se redactan juntas
        Then: «Juan y 2 más piden entrar en Copa»
        """
        es = redacta(PushReason.INVITE_LINK_ENTRY_REQUESTED, TORNEO, "es", actor="Juan", cuantos=3)
        en = redacta(PushReason.INVITE_LINK_ENTRY_REQUESTED, TORNEO, "en", actor="Juan", cuantos=3)

        assert es.cuerpo == "Juan y 2 más piden entrar en Copa"
        assert en.cuerpo == "Juan and 2 more ask to join Copa"
