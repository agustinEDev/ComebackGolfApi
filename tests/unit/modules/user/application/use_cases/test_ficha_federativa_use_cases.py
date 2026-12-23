"""
«Confirma tu ficha» (23 dic 2026): las fichas de la RFEG que pueden ser del
usuario, confirmar una, desvincularla, y los refrescos de quien ya la confirmó.

La tabla de casos aprobada, por número:
 1 nombre idéntico sin ficha → como siempre       8 con ficha, cualquier refresco → por licencia
 2 un compatible → se le ofrece                   9 con ficha que ya no aparece → conserva todo
 3 varios compatibles → se le ofrecen todos      10 hándicap ilegible → no encontrado
 4 ninguno → lista vacía                         11 «No soy yo» → olvida la ficha
 5 la RFEG no responde → su error                12 país distinto de España → nada
 6 confirma → licencia y hándicap                14 borrado de cuenta (en los tests de la entidad)
 7 licencia que no es de las suyas → rechazo
"""

from unittest.mock import AsyncMock

import pytest

from src.modules.competition.application.services.refresco_rfeg import (
    RefrescoRfeg,
    ResultadoRefresco,
)
from src.modules.user.application.dto.user_dto import RefreshOwnHandicapRequestDTO
from src.modules.user.application.use_cases.confirm_rfeg_record_use_case import (
    ConfirmRfegRecordUseCase,
)
from src.modules.user.application.use_cases.list_rfeg_candidates_use_case import (
    ListRfegCandidatesUseCase,
)
from src.modules.user.application.use_cases.refresh_own_handicap_use_case import (
    RefreshOwnHandicapUseCase,
)
from src.modules.user.application.use_cases.unlink_rfeg_record_use_case import (
    UnlinkRfegRecordUseCase,
)
from src.modules.user.application.use_cases.update_multiple_handicaps_use_case import (
    UpdateMultipleHandicapsUseCase,
)
from src.modules.user.application.use_cases.update_user_handicap_use_case import (
    UpdateUserHandicapUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.handicap_errors import (
    FichaFederativaNoCompatibleError,
    HandicapNotFoundError,
    HandicapServiceUnavailableError,
)
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.domain.value_objects.ficha_federativa import (
    FichaFederativa,
    LicenciaFederativaNoValidaError,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.fakes.mock_handicap_service import MockHandicapService

LICENCIA = "GC01234567"
NOMBRE_DE_LA_FICHA = "LUCAS MARIA PRADO TORRES CALVO"


class BuzonQueApunta:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        return None


class RfegCaida(MockHandicapService):
    async def buscar_candidatos(self, full_name):
        raise HandicapServiceUnavailableError("caída")

    async def buscar_por_licencia(self, licencia):
        raise HandicapServiceUnavailableError("caída")


def _ficha(
    licencia: str = LICENCIA, nombre: str = NOMBRE_DE_LA_FICHA, handicap: float | None = 19.2
) -> FichaFederativa:
    return FichaFederativa(
        licencia=licencia,
        nombre=nombre,
        club="CLUB DE GOLF DE PRUEBA",
        federacion="FEDERACIÓN GALLEGA DE GOLF",
        handicap=handicap,
    )


async def _cuenta(uow, pais: str | None = "ES", licencia: str | None = None) -> User:
    usuario = User.create("Lucas", "Prado-Torres Calvo", "lucas@example.com", "V@l1dP@ss123!", pais)
    if licencia:
        usuario.confirma_ficha_federativa(licencia)
    async with uow:
        await uow.users.save(usuario)
        await uow.commit()
    return usuario


async def _guardado(uow, user_id) -> User:
    async with uow:
        return await uow.users.find_by_id(user_id)


class TestListarCandidatas:
    async def test_caso_2_una_compatible_se_le_ofrece_con_sus_datos(self):
        """Given una ficha con segundo nombre y sin guion, When pide candidatas, Then se la ofrecen."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(default=None, fichas=[_ficha()])

        respuesta = await ListRfegCandidatesUseCase(uow, rfeg).execute(usuario.id)

        assert [c.model_dump() for c in respuesta.candidates] == [
            {
                "licence": LICENCIA,
                "full_name": NOMBRE_DE_LA_FICHA,
                "club": "CLUB DE GOLF DE PRUEBA",
                "federation": "FEDERACIÓN GALLEGA DE GOLF",
                "handicap": 19.2,
            }
        ]

    async def test_caso_2_ofrecerla_no_guarda_nada(self):
        """Given una candidata, When se listan, Then la cuenta sigue sin ficha ni hándicap."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        await ListRfegCandidatesUseCase(
            uow, MockHandicapService(default=None, fichas=[_ficha()])
        ).execute(usuario.id)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence is None
        assert guardado.handicap is None

    async def test_caso_3_varias_compatibles_se_ofrecen_todas(self):
        """Given dos homónimos compatibles y una ficha ajena, When pide candidatas, Then las dos."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(
            default=None,
            fichas=[
                _ficha(),
                _ficha("CM00000002", "LUCAS PRADO TORRES CALVO", 30.1),
                _ficha("CM00000003", "MARTA PRADO TORRES CALVO", 8.0),
            ],
        )

        respuesta = await ListRfegCandidatesUseCase(uow, rfeg).execute(usuario.id)

        assert [c.licence for c in respuesta.candidates] == [LICENCIA, "CM00000002"]

    async def test_caso_4_ninguna_compatible_lista_vacia(self):
        """Given que la RFEG no tiene a nadie compatible, When pide candidatas, Then lista vacía."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(default=None, fichas=[_ficha(nombre="MARTA RUIZ SOTO")])

        respuesta = await ListRfegCandidatesUseCase(uow, rfeg).execute(usuario.id)

        assert respuesta.candidates == []

    async def test_caso_5_la_rfeg_no_responde_sube_el_error(self):
        """Given la RFEG caída, When pide candidatas, Then servicio no disponible (no lista vacía)."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        with pytest.raises(HandicapServiceUnavailableError):
            await ListRfegCandidatesUseCase(uow, RfegCaida()).execute(usuario.id)

    @pytest.mark.parametrize("pais", ["PT", None])
    async def test_caso_12_fuera_de_espana_no_se_pregunta_a_la_rfeg(self, pais):
        """Given una cuenta que no es de España, When pide candidatas, Then vacía y sin consultar."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, pais=pais)

        # Con la RFEG caída: si llegara a preguntar, este test fallaría
        respuesta = await ListRfegCandidatesUseCase(uow, RfegCaida()).execute(usuario.id)

        assert respuesta.candidates == []

    async def test_usuario_que_ya_no_existe_devuelve_none(self):
        """Given un id sin cuenta, When pide candidatas, Then None."""
        respuesta = await ListRfegCandidatesUseCase(
            InMemoryUnitOfWork(), MockHandicapService()
        ).execute(UserId.generate())

        assert respuesta is None


class TestConfirmarFicha:
    async def test_caso_6_confirma_guarda_la_licencia_y_el_handicap(self):
        """Given una ficha compatible, When la confirma, Then quedan su licencia y su hándicap."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(default=None, fichas=[_ficha()])

        respuesta = await ConfirmRfegRecordUseCase(uow, rfeg).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_licence == LICENCIA
        assert respuesta.handicap == pytest.approx(19.2)
        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence == LICENCIA
        assert guardado.handicap.value == pytest.approx(19.2)
        assert guardado.handicap_updated_at is not None

    async def test_caso_6_la_licencia_llega_en_minusculas_y_vale(self):
        """Given la licencia en minúsculas, When la confirma, Then es la misma ficha."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(default=None, fichas=[_ficha()])

        respuesta = await ConfirmRfegRecordUseCase(uow, rfeg).execute(usuario.id, " gc01234567 ")

        assert respuesta.rfeg_licence == LICENCIA

    async def test_caso_6_el_hueco_del_handicap_se_cierra_y_las_competiciones_se_enteran(self):
        """Given una cuenta sin hándicap, When confirma, Then cambia el número del icono y se avisa."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        buzon = BuzonQueApunta()
        al_encontrarlo = AsyncMock()

        await ConfirmRfegRecordUseCase(
            uow, MockHandicapService(default=None, fichas=[_ficha()]), al_encontrarlo, buzon
        ).execute(usuario.id, LICENCIA)

        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]
        al_encontrarlo.encontrado.assert_awaited_once_with(usuario.id, 19.2)

    async def test_caso_6_ficha_sin_handicap_legible_guarda_la_licencia_y_no_toca_el_handicap(self):
        """Given una ficha sin hándicap legible, When la confirma, Then licencia sí, hándicap intacto."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        async with uow:
            usuario.update_handicap(24.0)
            await uow.users.save(usuario)
            await uow.commit()
        al_encontrarlo = AsyncMock()
        buzon = BuzonQueApunta()

        respuesta = await ConfirmRfegRecordUseCase(
            uow,
            MockHandicapService(default=None, fichas=[_ficha(handicap=None)]),
            al_encontrarlo,
            buzon,
        ).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_licence == LICENCIA
        assert respuesta.handicap == pytest.approx(24.0)
        assert buzon.avisos == []
        al_encontrarlo.encontrado.assert_not_awaited()

    async def test_caso_7_licencia_de_una_ficha_no_compatible_se_rechaza(self):
        """Given la licencia de otro jugador, When intenta confirmarla, Then rechazo y nada guardado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(
            default=None, fichas=[_ficha(), _ficha("CM00000009", "MARTA RUIZ SOTO", 2.0)]
        )

        with pytest.raises(FichaFederativaNoCompatibleError):
            await ConfirmRfegRecordUseCase(uow, rfeg).execute(usuario.id, "CM00000009")

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence is None
        assert guardado.handicap is None

    async def test_caso_7_licencia_que_la_rfeg_no_devuelve_se_rechaza(self):
        """Given una licencia inventada, When intenta confirmarla, Then rechazo."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        with pytest.raises(FichaFederativaNoCompatibleError):
            await ConfirmRfegRecordUseCase(
                uow, MockHandicapService(default=None, fichas=[_ficha()])
            ).execute(usuario.id, "ZZ99999999")

    async def test_caso_7_licencia_sin_forma_se_rechaza_sin_preguntar_a_la_rfeg(self):
        """Given algo que no es una licencia, When intenta confirmarlo, Then rechazo sin consultar."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        # Con la RFEG caída: si llegara a preguntar, saldría el otro error
        with pytest.raises(LicenciaFederativaNoValidaError):
            await ConfirmRfegRecordUseCase(uow, RfegCaida()).execute(usuario.id, "GC-0123 4567")

    async def test_caso_5_la_rfeg_no_responde_no_guarda_nada(self):
        """Given la RFEG caída, When confirma, Then servicio no disponible y la cuenta sin ficha."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        with pytest.raises(HandicapServiceUnavailableError):
            await ConfirmRfegRecordUseCase(uow, RfegCaida()).execute(usuario.id, LICENCIA)

        assert (await _guardado(uow, usuario.id)).rfeg_licence is None

    @pytest.mark.parametrize("pais", ["PT", None])
    async def test_caso_12_fuera_de_espana_no_puede_confirmar(self, pais):
        """Given una cuenta que no es de España, When confirma, Then rechazo sin preguntar a la RFEG."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, pais=pais)

        with pytest.raises(FichaFederativaNoCompatibleError):
            await ConfirmRfegRecordUseCase(uow, RfegCaida()).execute(usuario.id, LICENCIA)

    async def test_confirmar_otra_ficha_sustituye_a_la_anterior(self):
        """Given una ficha ya confirmada, When confirma otra compatible, Then manda la nueva."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia="CM00000002")
        rfeg = MockHandicapService(default=None, fichas=[_ficha()])

        respuesta = await ConfirmRfegRecordUseCase(uow, rfeg).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_licence == LICENCIA

    async def test_usuario_que_ya_no_existe_devuelve_none(self):
        """Given un id sin cuenta, When confirma, Then None."""
        respuesta = await ConfirmRfegRecordUseCase(
            InMemoryUnitOfWork(), MockHandicapService(fichas=[_ficha()])
        ).execute(UserId.generate(), LICENCIA)

        assert respuesta is None


class TestNoSoyYo:
    async def test_caso_11_desvincula_la_ficha_y_deja_el_handicap(self):
        """Given una ficha confirmada con su hándicap, When dice «No soy yo», Then se va solo la ficha."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        await ConfirmRfegRecordUseCase(
            uow, MockHandicapService(default=None, fichas=[_ficha()])
        ).execute(usuario.id, LICENCIA)

        respuesta = await UnlinkRfegRecordUseCase(uow).execute(usuario.id)

        assert respuesta.rfeg_licence is None
        assert respuesta.handicap == pytest.approx(19.2)
        assert (await _guardado(uow, usuario.id)).rfeg_licence is None

    async def test_caso_11_tras_desvincular_vuelve_a_casar_por_nombre(self):
        """Given una ficha desvinculada, When refresca, Then se le busca otra vez por su nombre."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        await UnlinkRfegRecordUseCase(uow).execute(usuario.id)
        rfeg = MockHandicapService(default=None, fichas=[_ficha()])

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id)

        assert rfeg.licencias_consultadas == []

    async def test_sin_ficha_no_falla(self):
        """Given una cuenta sin ficha, When desvincula, Then sigue sin ficha y no falla."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)

        respuesta = await UnlinkRfegRecordUseCase(uow).execute(usuario.id)

        assert respuesta.rfeg_licence is None

    async def test_usuario_que_ya_no_existe_devuelve_none(self):
        """Given un id sin cuenta, When desvincula, Then None."""
        assert (
            await UnlinkRfegRecordUseCase(InMemoryUnitOfWork()).execute(UserId.generate()) is None
        )


class TestLosRefrescosConFichaConfirmada:
    """Caso 8: todos los caminos que preguntan a la RFEG casan por licencia."""

    async def test_caso_1_sin_ficha_y_nombre_identico_sigue_como_siempre(self):
        """Given una cuenta sin ficha cuyo nombre es idéntico, When actualiza, Then por nombre."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        rfeg = MockHandicapService(handicaps={"Lucas Prado-Torres Calvo": 7.7}, default=None)

        respuesta = await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id)

        assert respuesta.handicap == pytest.approx(7.7)
        assert respuesta.rfeg_licence is None
        assert rfeg.licencias_consultadas == []

    async def test_caso_8_el_boton_del_perfil_casa_por_licencia(self):
        """Given una ficha confirmada y un nombre que no es idéntico, When pulsa actualizar, Then la encuentra."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        rfeg = MockHandicapService(default=None, fichas=[_ficha(handicap=18.4)])

        respuesta = await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id)

        assert respuesta.handicap == pytest.approx(18.4)

    async def test_caso_8_el_refresco_al_entrar_casa_por_licencia(self):
        """Given una ficha confirmada, When entra en la app, Then se refresca y no hay que pedírselo."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        rfeg = MockHandicapService(default=None, fichas=[_ficha(handicap=18.4)])

        respuesta = await RefreshOwnHandicapUseCase(uow, rfeg).execute(
            RefreshOwnHandicapRequestDTO(user_id=usuario.id.value)
        )

        assert respuesta.needs_handicap is False
        assert respuesta.handicap == pytest.approx(18.4)

    async def test_caso_8_la_actualizacion_de_varios_casa_por_licencia(self):
        """Given una ficha confirmada, When un admin actualiza varios, Then cuenta como actualizado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        rfeg = MockHandicapService(default=None, fichas=[_ficha(handicap=18.4)])

        resultado = await UpdateMultipleHandicapsUseCase(uow, rfeg).execute([usuario.id])

        assert resultado["updated"] == 1
        assert (await _guardado(uow, usuario.id)).handicap.value == pytest.approx(18.4)

    async def test_caso_8_el_refresco_de_una_competicion_casa_por_licencia(self):
        """Given una ficha confirmada, When una competición refresca su hándicap, Then ACTUALIZADO."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        rfeg = MockHandicapService(default=None, fichas=[_ficha(handicap=18.4)])
        repo = AsyncMock()

        resultado = await RefrescoRfeg(rfeg, repo).consultar(usuario)

        assert resultado is ResultadoRefresco.ACTUALIZADO
        assert usuario.handicap.value == pytest.approx(18.4)
        assert rfeg.licencias_consultadas == [LICENCIA]

    async def test_caso_9_la_ficha_ya_no_aparece_conserva_handicap_y_licencia(self):
        """Given una ficha confirmada que la RFEG deja de devolver, When refresca, Then conserva todo."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        await ConfirmRfegRecordUseCase(
            uow, MockHandicapService(default=None, fichas=[_ficha()])
        ).execute(usuario.id, LICENCIA)

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, MockHandicapService(default=None)).execute(
                usuario.id
            )

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence == LICENCIA
        assert guardado.handicap.value == pytest.approx(19.2)

    async def test_caso_9_en_una_competicion_es_no_encontrado(self):
        """Given una ficha confirmada que ya no aparece, When la competición refresca, Then NO_ENCONTRADO."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        repo = AsyncMock()

        resultado = await RefrescoRfeg(MockHandicapService(default=None), repo).consultar(usuario)

        assert resultado is ResultadoRefresco.NO_ENCONTRADO
        repo.save.assert_not_awaited()

    async def test_caso_10_handicap_ilegible_es_no_encontrado_y_conserva_el_suyo(self):
        """Given una ficha confirmada con hándicap ilegible, When refresca, Then no encontrado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)
        async with uow:
            usuario.update_handicap(22.0)
            await uow.users.save(usuario)
            await uow.commit()
        rfeg = MockHandicapService(default=None, fichas=[_ficha(handicap=None)])

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).handicap.value == pytest.approx(22.0)

    async def test_caso_5_la_rfeg_no_responde_en_una_competicion_es_fallido(self):
        """Given una ficha confirmada y la RFEG caída, When la competición refresca, Then FALLIDO."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, licencia=LICENCIA)

        resultado = await RefrescoRfeg(RfegCaida(), AsyncMock()).consultar(usuario)

        assert resultado is ResultadoRefresco.FALLIDO
