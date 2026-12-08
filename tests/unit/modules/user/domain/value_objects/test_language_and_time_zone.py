"""
El idioma y la zona horaria de la cuenta (preferencias, ADR-064).

| Caso | Entrada                                   | Resultado                             |
|------|-------------------------------------------|---------------------------------------|
| L1   | «es», «en»                                | ese idioma                            |
| L2   | otro código exacto («fr», «ES», «es-ES»)  | InvalidLanguageError (sin repetirlo)  |
| L3   | de la web: «es», «EN», «es-ES», «en_GB»   | ese idioma                            |
| L4   | de la web: «fr», «», None, 3, muy largo   | None, sin fallar                      |
| Z1   | una zona IANA («Europe/Madrid», «UTC»)    | esa zona                              |
| Z2   | no existe, minúsculas, ruta, > 64, no str | InvalidTimeZoneError (sin repetirla)  |
"""

from zoneinfo import ZoneInfo

import pytest

from src.modules.user.domain.value_objects.language import InvalidLanguageError, Language
from src.modules.user.domain.value_objects.time_zone import InvalidTimeZoneError, TimeZone


class TestLanguage:
    @pytest.mark.parametrize(("codigo", "idioma"), [("es", Language.ES), ("en", Language.EN)])
    def test_from_code_supported_code_returns_the_language(self, codigo, idioma):
        """Given «es» o «en» / When se lee / Then ese idioma (L1)."""
        assert Language.from_code(codigo) is idioma

    @pytest.mark.parametrize("codigo", ["fr", "ES", "es-ES", "", " es"])
    def test_from_code_other_code_raises_without_echoing_it(self, codigo):
        """
        Given: Un código que no es exactamente «es» ni «en» (L2)
        When: Se lee
        Then: InvalidLanguageError, y el mensaje no lo repite
        """
        with pytest.raises(InvalidLanguageError) as error:
            Language.from_code(codigo)

        assert str(error.value) == "Unsupported language"

    @pytest.mark.parametrize(
        ("valor", "idioma"),
        [
            ("es", Language.ES),
            ("en", Language.EN),
            ("EN", Language.EN),
            ("es-ES", Language.ES),
            ("es-419", Language.ES),
            ("en_GB", Language.EN),
            (" en ", Language.EN),
        ],
    )
    def test_from_web_known_language_or_regional_tag_returns_it(self, valor, idioma):
        """Given lo que manda la web al darse de alta / When se lee / Then su idioma (L3)."""
        assert Language.from_web(valor) is idioma

    @pytest.mark.parametrize("valor", ["fr", "", "e", "esp", None, 3, ["es"], "es-" + "x" * 40])
    def test_from_web_unknown_value_returns_none_without_failing(self, valor):
        """
        Given: Algo que no es un idioma de la aplicación (L4)
        When: Se lee como el de un alta
        Then: None: el alta sigue sin idioma
        """
        assert Language.from_web(valor) is None


class TestTimeZone:
    @pytest.mark.parametrize(
        "nombre", ["Europe/Madrid", "America/Argentina/Buenos_Aires", "UTC", "Etc/GMT+3"]
    )
    def test_time_zone_known_iana_name_is_kept_with_its_zone(self, nombre):
        """Given una zona IANA que existe / When se crea / Then la guarda (Z1)."""
        zona = TimeZone(nombre)

        assert zona.value == nombre
        assert zona.zona == ZoneInfo(nombre)

    @pytest.mark.parametrize(
        "nombre",
        [
            "Europe/Atlantis",
            "europe/madrid",
            "../../etc/passwd",
            "/usr/share/zoneinfo/UTC",
            "localtime",
            "posixrules",
            "Factory",
            "posix/Europe/Madrid",
            "right/UTC",
            "",
            "A" * 65,
            None,
            42,
        ],
    )
    def test_time_zone_unknown_or_malformed_raises_without_echoing_it(self, nombre):
        """
        Given: Algo que no es una zona IANA conocida, con sus mayúsculas (Z2)
        When: Se crea
        Then: InvalidTimeZoneError, y el mensaje no la repite
        """
        with pytest.raises(InvalidTimeZoneError) as error:
            TimeZone(nombre)

        assert str(error.value) == "Unknown time zone"

    def test_time_zones_with_the_same_name_are_equal(self):
        """Given dos con el mismo nombre / Then iguales (un Value Object)."""
        assert TimeZone("Europe/Madrid") == TimeZone("Europe/Madrid")
