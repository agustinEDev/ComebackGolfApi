"""
Las reglas para comparar el nombre de una cuenta con el de una ficha de la RFEG.

El caso que las trajo (23 dic 2026): la cuenta dice «Nombre Apellido-Apellido X»
y la ficha «NOMBRE SEGUNDO APELLIDO APELLIDO X». El buscador de la federación la
devolvía, y la comparación de nombre idéntico la descartaba.
"""

import pytest

from src.modules.user.domain.services.nombre_federativo import (
    es_compatible,
    mismo_nombre,
    normalizar_para_comparar,
    palabras_del_nombre,
)


class TestPalabrasDelNombre:
    def test_palabras_guion_separa_como_un_espacio(self):
        """Given un apellido con guion, When se trocea, Then son dos palabras."""
        assert palabras_del_nombre("Lucas Prado-Torres Calvo") == [
            "LUCAS",
            "PRADO",
            "TORRES",
            "CALVO",
        ]

    def test_palabras_tildes_fuera_y_enie_dentro(self):
        """Given tildes y una eñe, When se trocea, Then se van las tildes y la eñe se queda."""
        assert palabras_del_nombre("  José   Muñoz  ") == ["JOSE", "MUÑOZ"]

    def test_palabras_coma_y_apostrofo_no_son_palabras(self):
        """Given `APELLIDOS, NOMBRE` y un apóstrofo, When se trocea, Then solo quedan palabras."""
        assert palabras_del_nombre("O'Donnell Ruiz, Ana") == ["O", "DONNELL", "RUIZ", "ANA"]

    def test_palabras_nombre_vacio_no_da_ninguna(self):
        """Given un nombre vacío, When se trocea, Then no hay palabras."""
        assert palabras_del_nombre("") == []


class TestEsCompatible:
    def test_compatible_segundo_nombre_de_mas_y_guion(self):
        """Given el caso real, When se compara, Then la ficha es compatible."""
        assert es_compatible("Lucas Prado-Torres Calvo", "LUCAS MARIA PRADO TORRES CALVO")

    def test_compatible_nombre_identico(self):
        """Given el mismo nombre, When se compara, Then también es compatible."""
        assert es_compatible("Ana Ruiz Soto", "ANA RUIZ SOTO")

    def test_compatible_orden_apellidos_nombre(self):
        """Given la ficha en `APELLIDOS, NOMBRE`, When se compara, Then el orden no cuenta."""
        assert es_compatible("Ana Ruiz Soto", "RUIZ SOTO, ANA")

    def test_compatible_tildes_a_un_solo_lado(self):
        """Given tildes solo en la cuenta, When se compara, Then es compatible."""
        assert es_compatible("José García López", "JOSE GARCIA LOPEZ")

    def test_no_compatible_si_a_la_cuenta_le_sobra_una_palabra(self):
        """Given una palabra de la cuenta que la ficha no tiene, When se compara, Then no."""
        assert not es_compatible("Ana Maria Ruiz Soto", "ANA RUIZ SOTO")

    def test_no_compatible_otro_apellido(self):
        """Given un homónimo de nombre y primer apellido, When se compara, Then no."""
        assert not es_compatible("Ana Ruiz Soto", "ANA RUIZ VEGA")

    def test_no_compatible_penia_con_pena(self):
        """Given `Peña` y `Pena`, When se compara, Then son apellidos distintos."""
        assert not es_compatible("Luis Peña Gil", "LUIS PENA GIL")
        assert not es_compatible("Luis Pena Gil", "LUIS PEÑA GIL")

    def test_no_compatible_palabra_repetida_que_la_ficha_trae_una_vez(self):
        """Given `García García`, When la ficha trae un solo García, Then no es compatible."""
        assert not es_compatible("Eva García García", "EVA GARCIA LOPEZ")
        assert es_compatible("Eva García García", "EVA GARCIA GARCIA")

    @pytest.mark.parametrize("nombre", ["", "   ", "García", "-"])
    def test_no_compatible_con_menos_de_dos_palabras(self, nombre):
        """Given un nombre de una palabra o vacío, When se compara, Then nunca es compatible."""
        assert not es_compatible(nombre, "ANA GARCIA LOPEZ")

    def test_no_compatible_ficha_sin_nombre(self):
        """Given una ficha sin nombre, When se compara, Then no es compatible."""
        assert not es_compatible("Ana Ruiz", "")

    def test_no_compatible_palabra_que_solo_es_prefijo(self):
        """Given `Ana` y una ficha `ANABEL`, When se compara, Then cuentan palabras enteras."""
        assert not es_compatible("Ana Ruiz", "ANABEL RUIZ")


class TestMismoNombre:
    def test_mismo_nombre_tildes_y_mayusculas_no_cuentan(self):
        """Given tildes y mayúsculas distintas, When se compara, Then es el mismo."""
        assert mismo_nombre("Agustín Estévez", "AGUSTIN ESTEVEZ")

    def test_mismo_nombre_un_segundo_nombre_ya_no_es_el_mismo(self):
        """Given un segundo nombre de más, When se compara, Then no es idéntico."""
        assert not mismo_nombre("Lucas Prado Torres", "LUCAS MARIA PRADO TORRES")

    def test_mismo_nombre_el_guion_no_es_un_espacio(self):
        """Given un guion, When se compara idéntico, Then sigue sin casar (no se asigna solo)."""
        assert not mismo_nombre("Lucas Prado-Torres", "LUCAS PRADO TORRES")

    def test_mismo_nombre_ficha_vacia_nunca_casa(self):
        """Given una ficha sin nombre y una cuenta vacía, When se compara, Then no casa."""
        assert not mismo_nombre("", "")

    def test_normalizar_conserva_la_enie_ya_descompuesta(self):
        """Given una eñe descompuesta (n + U+0303), When se normaliza, Then sale como eñe."""
        assert normalizar_para_comparar("Mun\u0303oz") == "Muñoz"
