"""
El aviso fijo «Confirma tu ficha federativa» en los caminos que preguntan a la
RFEG (ADR-070, caso 13 de la tabla): se enciende cuando la RFEG CONTESTA y no
le tiene, nunca cuando no responde; se apaga al encontrarle, al confirmar una
ficha o con «No estoy federado»; y mueve el número del icono solo cuando cambia
lo que cuenta.
"""

import copy
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.competition.application.services.refresco_rfeg import (
    RefrescoRfeg,
    ResultadoRefresco,
)
from src.modules.user.application.dto.user_dto import (
    RefreshOwnHandicapRequestDTO,
    RegisterUserRequestDTO,
    UpdateProfileRequestDTO,
)
from src.modules.user.application.use_cases.confirm_rfeg_record_use_case import (
    ConfirmRfegRecordUseCase,
)
from src.modules.user.application.use_cases.declare_not_federated_use_case import (
    DeclareNotFederatedUseCase,
)
from src.modules.user.application.use_cases.refresh_own_handicap_use_case import (
    RefreshOwnHandicapUseCase,
)
from src.modules.user.application.use_cases.register_user_use_case import RegisterUserUseCase
from src.modules.user.application.use_cases.update_multiple_handicaps_use_case import (
    UpdateMultipleHandicapsUseCase,
)
from src.modules.user.application.use_cases.update_profile_use_case import UpdateProfileUseCase
from src.modules.user.application.use_cases.update_user_handicap_manually_use_case import (
    UpdateUserHandicapManuallyUseCase,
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
    AVISO_APAGADO,
    AVISO_PENDIENTE,
    FichaFederativa,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.fakes.mock_handicap_service import MockHandicapService

NOMBRE = "Lucas Prado-Torres Calvo"
LICENCIA = "GC01234567"


class BuzonQueApunta:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        return None


class RfegCaida(MockHandicapService):
    async def search_handicap(self, full_name):
        raise HandicapServiceUnavailableError("caída")


def _no_le_tiene() -> MockHandicapService:
    return MockHandicapService(default=None)


def _le_tiene(handicap: float = 14.1) -> MockHandicapService:
    return MockHandicapService(handicaps={NOMBRE: handicap}, default=None)


async def _cuenta(
    uow, pais: str | None = "ES", handicap: float | None = None, aviso: str | None = None
) -> User:
    usuario = User.create("Lucas", "Prado-Torres Calvo", "lucas@example.com", "V@l1dP@ss123!", pais)
    if handicap is not None:
        usuario.update_handicap(handicap)
        # Puesto ayer: el refresco al entrar solo pregunta si no se actualizó hoy
        usuario._handicap_updated_at = None
    if aviso in (AVISO_PENDIENTE, AVISO_APAGADO):
        usuario.federacion_no_lo_encontro(a_peticion_suya=False)
    if aviso == AVISO_APAGADO:
        usuario.declara_no_federado()
    async with uow:
        await uow.users.save(usuario)
        await uow.commit()
    return usuario


async def _guardado(uow, user_id) -> User:
    async with uow:
        return await uow.users.find_by_id(user_id)


async def _entra(uow, rfeg, usuario, buzon=None):
    caso = RefreshOwnHandicapUseCase(uow, rfeg, None, buzon or BuzonQueApunta())
    return await caso.execute(RefreshOwnHandicapRequestDTO(user_id=usuario.id.value))


class TestElRefrescoAlEntrar:
    async def test_caso_13_no_encontrado_enciende_el_aviso_y_no_asigna_nada(self):
        """Given un español con hándicap a mano, When entra y la RFEG no le tiene, Then aviso pendiente."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        buzon = BuzonQueApunta()

        respuesta = await _entra(uow, _no_le_tiene(), usuario, buzon)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice == AVISO_PENDIENTE
        assert guardado.handicap.value == pytest.approx(20.0)
        assert respuesta.needs_handicap is True
        # Tenía hándicap: ahora su hándicap pide atención, y el número cambia
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_caso_13_sin_handicap_el_numero_no_se_mueve(self):
        """Given un español sin hándicap, When la RFEG no le tiene, Then aviso pendiente y sin BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        buzon = BuzonQueApunta()

        await _entra(uow, _no_le_tiene(), usuario, buzon)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_PENDIENTE
        # Ya contaba una (sin hándicap): las dos cosas cuentan una sola vez
        assert buzon.avisos == []

    async def test_caso_13_ya_pendiente_no_vuelve_a_avisar(self):
        """Given el aviso ya pendiente, When entra otro día y sigue sin aparecer, Then nada nuevo."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        await _entra(uow, _no_le_tiene(), usuario, buzon)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_PENDIENTE
        assert buzon.avisos == []

    async def test_la_rfeg_no_responde_no_enciende_nada(self):
        """Given la RFEG caída, When entra, Then no se le enciende el aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        buzon = BuzonQueApunta()

        respuesta = await _entra(uow, RfegCaida(), usuario, buzon)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
        assert respuesta.needs_handicap is True
        assert buzon.avisos == []

    async def test_no_estoy_federado_el_refresco_no_lo_vuelve_a_encender(self):
        """Given «No estoy federado», When entra y la RFEG sigue sin tenerle, Then sigue apagado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_APAGADO)
        buzon = BuzonQueApunta()

        await _entra(uow, _no_le_tiene(), usuario, buzon)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO
        assert buzon.avisos == []

    async def test_encontrado_apaga_el_aviso_y_mueve_el_numero(self):
        """Given el aviso pendiente, When entra y la RFEG ya le tiene, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        respuesta = await _entra(uow, _le_tiene(14.1), usuario, buzon)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice is None
        assert guardado.handicap.value == pytest.approx(14.1)
        assert respuesta.needs_handicap is False
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_fuera_de_espana_no_se_enciende(self):
        """Given una cuenta de otro país, When entra, Then ni se pregunta ni hay aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, pais="PT")

        await _entra(uow, _no_le_tiene(), usuario)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None


class TestElBotonDelPerfil:
    async def test_no_encontrado_sin_manual_enciende_el_aviso_aunque_de_error(self):
        """Given un español, When pulsa actualizar y no aparece, Then 404 PERO el aviso queda guardado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        buzon = BuzonQueApunta()

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, _no_le_tiene(), None, buzon).execute(usuario.id)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice == AVISO_PENDIENTE
        assert guardado.handicap.value == pytest.approx(20.0)
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_no_encontrado_con_manual_guarda_el_manual_y_enciende_el_aviso(self):
        """Given sin hándicap, When no aparece y da uno a mano, Then manual guardado y aviso pendiente."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        buzon = BuzonQueApunta()
        al_encontrarlo = AsyncMock()

        respuesta = await UpdateUserHandicapUseCase(
            uow, _no_le_tiene(), al_encontrarlo, buzon
        ).execute(usuario.id, manual_handicap=23.5)

        assert respuesta.handicap == pytest.approx(23.5)
        assert respuesta.rfeg_record_pending is True
        # Antes pedía atención (sin hándicap) y ahora también (el aviso): no cambia
        assert buzon.avisos == []
        al_encontrarlo.encontrado.assert_not_awaited()

    async def test_no_estoy_federado_si_lo_pide_el_se_vuelve_a_encender(self):
        """Given «No estoy federado», When pulsa actualizar y sigue sin aparecer, Then pendiente otra vez."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_APAGADO)

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, _no_le_tiene()).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_PENDIENTE

    async def test_encontrado_apaga_el_aviso(self):
        """Given el aviso pendiente, When pulsa actualizar y aparece, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)

        respuesta = await UpdateUserHandicapUseCase(uow, _le_tiene()).execute(usuario.id)

        assert respuesta.rfeg_record_pending is False
        assert (await _guardado(uow, usuario.id)).rfeg_notice is None

    async def test_la_rfeg_no_responde_no_enciende_nada(self):
        """Given la RFEG caída, When pulsa actualizar, Then error de servicio y sin aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)

        with pytest.raises(HandicapServiceUnavailableError):
            await UpdateUserHandicapUseCase(uow, RfegCaida()).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None

    async def test_fuera_de_espana_no_encontrado_no_enciende_nada(self):
        """Given una cuenta de otro país, When no aparece, Then 404 y sin aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, pais="PT", handicap=20.0)

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, _no_le_tiene()).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None


class TestLaActualizacionDeVarios:
    async def test_no_encontrado_enciende_el_aviso(self):
        """Given un español con hándicap, When un admin actualiza varios y no aparece, Then pendiente."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        buzon = BuzonQueApunta()

        stats = await UpdateMultipleHandicapsUseCase(uow, _no_le_tiene(), None, buzon).execute(
            [usuario.id]
        )

        assert stats["no_handicap_found"] == 1
        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_PENDIENTE
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_no_estoy_federado_se_respeta(self):
        """Given «No estoy federado», When un admin actualiza varios, Then sigue apagado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_APAGADO)

        await UpdateMultipleHandicapsUseCase(uow, _no_le_tiene()).execute([usuario.id])

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO

    async def test_encontrado_apaga_el_aviso(self):
        """Given el aviso pendiente, When un admin actualiza varios y aparece, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)

        await UpdateMultipleHandicapsUseCase(uow, _le_tiene()).execute([usuario.id])

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None

    async def test_la_rfeg_no_responde_no_enciende_nada(self):
        """Given la RFEG caída, When un admin actualiza varios, Then error contado y sin aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)

        stats = await UpdateMultipleHandicapsUseCase(uow, RfegCaida()).execute([usuario.id])

        assert stats["errors"] == 1
        assert (await _guardado(uow, usuario.id)).rfeg_notice is None


class TestLaCompeticion:
    async def test_encontrado_apaga_el_aviso(self):
        """Given el aviso pendiente, When una competición refresca y aparece, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)

        resultado = await RefrescoRfeg(_le_tiene(), AsyncMock()).consultar(usuario)

        assert resultado is ResultadoRefresco.ACTUALIZADO
        assert usuario.rfeg_notice is None

    async def test_no_encontrado_no_toca_el_perfil(self):
        """Given sin aviso, When una competición refresca y no aparece, Then ni lo enciende ni guarda."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        repo = AsyncMock()

        resultado = await RefrescoRfeg(_no_le_tiene(), repo).consultar(usuario)

        assert resultado is ResultadoRefresco.NO_ENCONTRADO
        assert usuario.rfeg_notice is None
        repo.save.assert_not_awaited()


class TestConfirmarYNoEstoyFederado:
    async def test_confirmar_apaga_el_aviso_y_mueve_el_numero_una_vez(self):
        """Given hándicap a mano y aviso pendiente, When confirma su ficha, Then se apaga y un BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()
        ficha = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=19.2)

        respuesta = await ConfirmRfegRecordUseCase(
            uow, MockHandicapService(default=None, fichas=[ficha]), None, buzon
        ).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_record_pending is False
        assert respuesta.handicap == pytest.approx(19.2)
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_confirmar_ficha_sin_handicap_y_sin_handicap_propio_sigue_pidiendo_atencion(self):
        """Given sin hándicap y aviso pendiente, When confirma una ficha sin hándicap legible, Then sin BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()
        ficha = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=None)

        respuesta = await ConfirmRfegRecordUseCase(
            uow, MockHandicapService(default=None, fichas=[ficha]), None, buzon
        ).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_record_pending is False
        assert respuesta.handicap is None
        assert buzon.avisos == []

    async def test_no_estoy_federado_apaga_el_aviso_y_mueve_el_numero(self):
        """Given hándicap a mano y aviso pendiente, When dice «No estoy federado», Then apagado y BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        respuesta = await DeclareNotFederatedUseCase(uow, buzon).execute(usuario.id)

        assert respuesta.rfeg_record_pending is False
        assert respuesta.handicap == pytest.approx(20.0)
        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_no_estoy_federado_sin_handicap_no_mueve_el_numero(self):
        """Given sin hándicap y aviso pendiente, When dice «No estoy federado», Then apagado, sin BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        await DeclareNotFederatedUseCase(uow, buzon).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO
        assert buzon.avisos == []

    async def test_no_estoy_federado_usuario_que_no_existe_devuelve_none(self):
        """Given un id sin cuenta, When dice «No estoy federado», Then None."""
        assert (
            await DeclareNotFederatedUseCase(InMemoryUnitOfWork()).execute(UserId.generate())
            is None
        )


class TestElAlta:
    @staticmethod
    async def _alta(rfeg, pais: str | None = "ES", manual: float | None = None):
        paises = AsyncMock()
        paises.exists.return_value = True
        caso = RegisterUserUseCase(InMemoryUnitOfWork(), paises, rfeg, security_audit=MagicMock())
        return await caso.execute(
            RegisterUserRequestDTO(
                accept_terms=True,
                email="lucas@example.com",
                password="V@l1dP@ss123!",
                first_name="Lucas",
                last_name="Prado-Torres Calvo",
                country_code=pais,
                manual_handicap=manual,
            )
        )

    async def test_espanol_que_la_rfeg_no_tiene_nace_con_el_aviso(self):
        """Given un alta de España, When la RFEG no le tiene, Then nace con el aviso pendiente."""
        respuesta = await self._alta(_no_le_tiene(), manual=25.0)

        assert respuesta.rfeg_record_pending is True
        assert respuesta.handicap == pytest.approx(25.0)

    async def test_espanol_que_la_rfeg_tiene_nace_sin_aviso(self):
        """Given un alta de España, When la RFEG le tiene, Then sin aviso."""
        respuesta = await self._alta(_le_tiene(9.9))

        assert respuesta.rfeg_record_pending is False
        assert respuesta.handicap == pytest.approx(9.9)

    async def test_con_la_rfeg_caida_nace_sin_aviso(self):
        """Given un alta de España, When la RFEG no responde, Then sin aviso: no se sabe nada de él."""
        respuesta = await self._alta(RfegCaida())

        assert respuesta.rfeg_record_pending is False

    async def test_de_otro_pais_nace_sin_aviso(self):
        """Given un alta de otro país, When se registra, Then sin aviso."""
        respuesta = await self._alta(_no_le_tiene(), pais="PT")

        assert respuesta.rfeg_record_pending is False


FICHA_SIN_HANDICAP = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=None)


async def _con_ficha(uow, usuario: User) -> User:
    usuario.confirma_ficha_federativa(LICENCIA)
    async with uow:
        await uow.users.save(usuario)
        await uow.commit()
    return usuario


class TestFichaConfirmadaSinHandicapLegible:
    """La RFEG LE TIENE, pero su ficha no trae hándicap: eso no es «no le encuentra»."""

    @staticmethod
    def _rfeg() -> MockHandicapService:
        return MockHandicapService(default=None, fichas=[FICHA_SIN_HANDICAP])

    async def test_el_refresco_al_entrar_no_enciende_el_aviso(self):
        """Given ficha confirmada sin hándicap, When entra, Then sigue sin aviso y sin BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))
        buzon = BuzonQueApunta()

        respuesta = await _entra(uow, self._rfeg(), usuario, buzon)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
        assert respuesta.needs_handicap is True
        assert buzon.avisos == []

    async def test_el_boton_del_perfil_no_enciende_el_aviso(self):
        """Given ficha confirmada sin hándicap, When pulsa actualizar, Then 404 sin hablar del nombre."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow))

        with pytest.raises(HandicapNotFoundError) as error:
            await UpdateUserHandicapUseCase(uow, self._rfeg()).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
        # Se buscó por licencia: ni se culpa al nombre ni se repite en el mensaje
        assert "Lucas" not in str(error.value)
        assert "ficha federativa" in str(error.value)

    async def test_el_boton_apaga_un_aviso_que_estuviera_encendido(self):
        """Given ficha sin hándicap y aviso pendiente, When pulsa actualizar con manual, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow))
        usuario.federacion_no_lo_encontro(a_peticion_suya=False)
        async with uow:
            await uow.users.save(usuario)
            await uow.commit()

        respuesta = await UpdateUserHandicapUseCase(uow, self._rfeg()).execute(
            usuario.id, manual_handicap=18.0
        )

        assert respuesta.rfeg_record_pending is False
        assert respuesta.handicap == pytest.approx(18.0)

    async def test_la_actualizacion_de_varios_no_enciende_el_aviso(self):
        """Given ficha confirmada sin hándicap, When un admin actualiza varios, Then sin aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))
        buzon = BuzonQueApunta()

        stats = await UpdateMultipleHandicapsUseCase(uow, self._rfeg(), None, buzon).execute(
            [usuario.id]
        )

        assert stats["no_handicap_found"] == 1
        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
        assert buzon.avisos == []

    async def test_caso_9_si_la_ficha_desaparece_si_se_enciende(self):
        """Given ficha confirmada, When la RFEG ya no la devuelve, Then aviso pendiente y licencia intacta."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))

        await _entra(uow, MockHandicapService(default=None), usuario)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice == AVISO_PENDIENTE
        assert guardado.rfeg_licence == LICENCIA


class TestUnAdminPorOtro:
    async def test_no_reenciende_el_aviso_de_quien_dijo_no_estoy_federado(self):
        """Given «No estoy federado», When un ADMIN le actualiza y no aparece, Then sigue apagado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_APAGADO)

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, _no_le_tiene()).execute(
                usuario.id, lo_pide_el=False
            )

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO

    async def test_si_enciende_el_de_quien_no_lo_habia_apagado(self):
        """Given sin aviso, When un admin le actualiza y no aparece, Then pendiente."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, _no_le_tiene()).execute(
                usuario.id, lo_pide_el=False
            )

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_PENDIENTE


class TestLaCarreraDelRefresco:
    """Lo que la RFEG dijo de la cuenta de ANTES no se apunta en la de ahora."""

    @staticmethod
    def _rfeg_durante_la_que(uow, usuario: User, cambio) -> MockHandicapService:
        class Rfeg(MockHandicapService):
            async def search_handicap(self, full_name):
                # Mientras la RFEG contesta, el jugador hace otra cosa en otra petición
                async with uow:
                    actual = await uow.users.find_by_id(usuario.id)
                    cambio(actual)
                    await uow.users.save(actual)
                    await uow.commit()

        return Rfeg(default=None)

    async def test_si_confirmo_su_ficha_mientras_tanto_no_se_enciende(self):
        """Given un refresco por nombre en curso, When confirma su ficha, Then el aviso no se enciende."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        rfeg = self._rfeg_durante_la_que(
            uow, usuario, lambda u: u.confirma_ficha_federativa(LICENCIA)
        )
        buzon = BuzonQueApunta()

        await _entra(uow, rfeg, usuario, buzon)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice is None
        assert guardado.rfeg_licence == LICENCIA
        assert buzon.avisos == []

    async def test_si_cambio_su_nombre_mientras_tanto_no_se_enciende(self):
        """Given un refresco por nombre en curso, When cambia su nombre, Then el aviso no se enciende."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        rfeg = self._rfeg_durante_la_que(
            uow, usuario, lambda u: u.update_profile(first_name="Lucas Maria")
        )

        await _entra(uow, rfeg, usuario)

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None


class TestConfirmarPorLicencia:
    async def test_se_confirma_aunque_no_salga_entre_las_candidatas(self):
        """Given un nombre tan común que su ficha no está entre las candidatas, When confirma por licencia, Then vale."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        ficha = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=19.2)

        class SoloPorLicencia(MockHandicapService):
            async def buscar_candidatos(self, full_name):
                return []

        respuesta = await ConfirmRfegRecordUseCase(
            uow, SoloPorLicencia(default=None, fichas=[ficha])
        ).execute(usuario.id, LICENCIA)

        assert respuesta.rfeg_licence == LICENCIA
        assert respuesta.handicap == pytest.approx(19.2)

    async def test_la_ficha_de_otro_nombre_se_rechaza_aunque_la_licencia_exista(self):
        """Given una licencia real de otra persona, When la confirma, Then rechazo y nada guardado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        ajena = FichaFederativa(LICENCIA, "MARTA SOLER VIDAL", handicap=5.0)

        with pytest.raises(FichaFederativaNoCompatibleError):
            await ConfirmRfegRecordUseCase(
                uow, MockHandicapService(default=None, fichas=[ajena])
            ).execute(usuario.id, LICENCIA)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence is None
        assert guardado.handicap is None


class TestElNumeroAlCambiarElPerfil:
    @staticmethod
    def _paises():
        paises = AsyncMock()
        paises.exists.return_value = True
        return paises

    async def test_cambiar_el_apellido_apaga_el_aviso_y_mueve_el_numero(self):
        """Given hándicap a mano y aviso pendiente, When cambia su apellido, Then un BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        await UpdateProfileUseCase(uow, self._paises(), buzon).execute(
            str(usuario.id.value), UpdateProfileRequestDTO(last_name="Prado Torres")
        )

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_cambiar_el_apellido_sin_aviso_no_mueve_el_numero(self):
        """Given sin aviso, When cambia su apellido, Then ningún BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        buzon = BuzonQueApunta()

        await UpdateProfileUseCase(uow, self._paises(), buzon).execute(
            str(usuario.id.value), UpdateProfileRequestDTO(last_name="Prado Torres")
        )

        assert buzon.avisos == []

    async def test_poner_el_handicap_a_mano_con_el_aviso_encendido_no_mueve_el_numero(self):
        """Given sin hándicap y aviso pendiente, When pone el hándicap a mano, Then sigue contando una."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        await UpdateUserHandicapManuallyUseCase(uow, buzon).execute(usuario.id, 22.0)

        assert buzon.avisos == []

    async def test_cambiar_el_handicap_a_mano_con_el_aviso_encendido_tampoco(self):
        """Given hándicap a mano y aviso pendiente, When lo cambia a mano, Then ningún BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        buzon = BuzonQueApunta()

        await UpdateUserHandicapManuallyUseCase(uow, buzon).execute(usuario.id, 22.0)

        assert buzon.avisos == []

    async def test_poner_el_handicap_a_mano_sin_aviso_si_lo_mueve(self):
        """Given sin hándicap y sin aviso, When pone el hándicap a mano, Then un BADGE."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, pais="PT")
        buzon = BuzonQueApunta()

        await UpdateUserHandicapManuallyUseCase(uow, buzon).execute(usuario.id, 22.0)

        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]


class TestLasCarrerasAlGuardar:
    """Tercera revisión: lo leído antes de la llamada de red no vale para escribir después."""

    @staticmethod
    def _rfeg_que_da(handicap, uow, usuario: User, cambio) -> MockHandicapService:
        class Rfeg(MockHandicapService):
            async def search_handicap(self, full_name):
                async with uow:
                    actual = await uow.users.find_by_id(usuario.id)
                    cambio(actual)
                    await uow.users.save(actual)
                    await uow.commit()
                return handicap

        return Rfeg(default=None)

    async def test_el_refresco_no_guarda_el_handicap_del_homonimo_si_confirmo_su_ficha(self):
        """Given un refresco por nombre en curso, When confirma su ficha, Then el hándicap del homónimo no se guarda."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=12.3)
        rfeg = self._rfeg_que_da(
            24.0, uow, usuario, lambda u: u.confirma_ficha_federativa(LICENCIA)
        )
        al_encontrarlo = AsyncMock()

        respuesta = await RefreshOwnHandicapUseCase(
            uow, rfeg, al_encontrarlo, BuzonQueApunta()
        ).execute(RefreshOwnHandicapRequestDTO(user_id=usuario.id.value))

        guardado = await _guardado(uow, usuario.id)
        assert guardado.handicap.value == pytest.approx(12.3)
        assert respuesta.handicap == pytest.approx(12.3)
        assert respuesta.needs_handicap is False
        al_encontrarlo.encontrado.assert_not_awaited()

    async def test_el_boton_no_enciende_el_aviso_si_confirmo_su_ficha_mientras_tanto(self):
        """Given «Actualizar» por nombre en curso sin resultado, When confirma su ficha, Then sin aviso."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        rfeg = self._rfeg_que_da(
            None, uow, usuario, lambda u: u.confirma_ficha_federativa(LICENCIA)
        )

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice is None
        assert guardado.rfeg_licence == LICENCIA

    async def test_el_boton_no_pisa_no_estoy_federado_dicho_mientras_tanto(self):
        """Given un admin actualizando, When el jugador dice «No estoy federado», Then sigue apagado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        rfeg = self._rfeg_que_da(None, uow, usuario, lambda u: u.declara_no_federado())

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, rfeg).execute(usuario.id, lo_pide_el=False)

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO

    async def test_el_boton_no_guarda_el_handicap_si_cambio_su_nombre_mientras_tanto(self):
        """Given «Actualizar» por nombre en curso con resultado, When cambia su nombre, Then no se guarda."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        rfeg = self._rfeg_que_da(
            9.9, uow, usuario, lambda u: u.update_profile(first_name="Lucas Maria")
        )
        al_encontrarlo = AsyncMock()

        with pytest.raises(HandicapNotFoundError):
            await UpdateUserHandicapUseCase(uow, rfeg, al_encontrarlo).execute(usuario.id)

        assert (await _guardado(uow, usuario.id)).handicap.value == pytest.approx(20.0)
        al_encontrarlo.encontrado.assert_not_awaited()

    async def test_confirmar_se_rechaza_si_cambio_su_nombre_mientras_tanto(self):
        """Given una confirmación en curso, When cambia su nombre a uno que no casa, Then rechazo y nada guardado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow)
        ficha = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=19.2)

        class Rfeg(MockHandicapService):
            async def buscar_por_licencia(self, licencia):
                async with uow:
                    # Una copia, como la daría la BD a otra petición: el caso de uso
                    # sigue con la suya, que aún lleva el nombre de antes
                    actual = copy.deepcopy(await uow.users.find_by_id(usuario.id))
                    actual.update_profile(first_name="Marta")
                    await uow.users.save(actual)
                    await uow.commit()
                return ficha

        with pytest.raises(FichaFederativaNoCompatibleError):
            await ConfirmRfegRecordUseCase(uow, Rfeg(default=None)).execute(usuario.id, LICENCIA)

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_licence is None
        assert guardado.handicap is None


class TestElRefrescoDiceElAviso:
    async def test_la_respuesta_lleva_el_aviso_recien_encendido(self):
        """Given un español que la RFEG no tiene, When entra, Then la respuesta ya dice que el aviso está encendido."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)

        respuesta = await _entra(uow, _no_le_tiene(), usuario)

        assert respuesta.rfeg_record_pending is True

    async def test_la_respuesta_lleva_el_aviso_recien_apagado(self):
        """Given el aviso pendiente, When entra y la RFEG le tiene, Then la respuesta dice que ya no."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)

        respuesta = await _entra(uow, _le_tiene(), usuario)

        assert respuesta.rfeg_record_pending is False


class TestLoQueDijoCodeRabbit:
    @staticmethod
    def _rfeg_durante_la_que(uow, usuario: User, cambio, handicap=None, fichas=()):
        class Rfeg(MockHandicapService):
            async def _cambia(self):
                async with uow:
                    actual = copy.deepcopy(await uow.users.find_by_id(usuario.id))
                    cambio(actual)
                    await uow.users.save(actual)
                    await uow.commit()

            async def search_handicap(self, full_name):
                await self._cambia()
                return handicap

            async def buscar_por_licencia(self, licencia):
                await self._cambia()
                return await super().buscar_por_licencia(licencia)

        return Rfeg(default=None, fichas=list(fichas))

    async def test_el_refresco_apaga_el_aviso_viejo_si_le_tiene_sin_handicap(self):
        """Given ficha confirmada y un aviso pendiente de antes, When entra y la RFEG le tiene sin hándicap, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))
        usuario.federacion_no_lo_encontro(a_peticion_suya=False)
        async with uow:
            await uow.users.save(usuario)
            await uow.commit()
        buzon = BuzonQueApunta()

        respuesta = await _entra(
            uow, MockHandicapService(default=None, fichas=[FICHA_SIN_HANDICAP]), usuario, buzon
        )

        guardado = await _guardado(uow, usuario.id)
        assert guardado.rfeg_notice is None
        assert guardado.handicap.value == pytest.approx(20.0)
        assert respuesta.rfeg_record_pending is False
        assert [a.kind for a in buzon.avisos] == [PushKind.BADGE]

    async def test_el_refresco_no_guarda_si_dejo_espana_mientras_tanto(self):
        """Given un refresco en curso, When cambia su país (mismo nombre y licencia), Then no se guarda el hándicap."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        rfeg = self._rfeg_durante_la_que(
            uow, usuario, lambda u: u.update_profile(country_code_str="PT"), handicap=9.9
        )

        await _entra(uow, rfeg, usuario)

        assert (await _guardado(uow, usuario.id)).handicap.value == pytest.approx(20.0)

    async def test_si_falla_el_guardado_del_aviso_el_refresco_contesta_lo_que_sabia(self):
        """Given que guardar el aviso falla, When entra, Then responde con lo de antes, sin leer la entidad."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0)
        caso = RefreshOwnHandicapUseCase(uow, _no_le_tiene(), None, BuzonQueApunta())
        uow.users.find_by_id_for_update = AsyncMock(side_effect=RuntimeError("sin BD"))

        respuesta = await caso.execute(RefreshOwnHandicapRequestDTO(user_id=usuario.id.value))

        assert respuesta.needs_handicap is True
        assert respuesta.handicap == pytest.approx(20.0)
        assert respuesta.rfeg_record_pending is False

    async def test_el_lote_no_pisa_no_estoy_federado_dicho_mientras_tanto(self):
        """Given un lote de admin en curso, When el jugador dice «No estoy federado», Then sigue apagado."""
        uow = InMemoryUnitOfWork()
        usuario = await _cuenta(uow, handicap=20.0, aviso=AVISO_PENDIENTE)
        rfeg = self._rfeg_durante_la_que(uow, usuario, lambda u: u.declara_no_federado())

        await UpdateMultipleHandicapsUseCase(uow, rfeg).execute([usuario.id])

        assert (await _guardado(uow, usuario.id)).rfeg_notice == AVISO_APAGADO

    async def test_el_lote_no_guarda_el_handicap_de_una_ficha_que_acaba_de_dejar(self):
        """Given un lote preguntando por su licencia, When pulsa «No soy yo», Then el hándicap de esa ficha no se guarda."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))
        ficha = FichaFederativa(LICENCIA, "LUCAS MARIA PRADO TORRES CALVO", handicap=5.0)
        rfeg = self._rfeg_durante_la_que(
            uow, usuario, lambda u: u.desvincula_ficha_federativa(), fichas=[ficha]
        )
        al_encontrarlo = AsyncMock()

        stats = await UpdateMultipleHandicapsUseCase(uow, rfeg, al_encontrarlo).execute(
            [usuario.id]
        )

        guardado = await _guardado(uow, usuario.id)
        assert guardado.handicap.value == pytest.approx(20.0)
        assert guardado.rfeg_licence is None
        assert stats["updated"] == 0
        al_encontrarlo.encontrado.assert_not_awaited()

    async def test_el_lote_apaga_el_aviso_viejo_si_le_tiene_sin_handicap(self):
        """Given ficha confirmada y aviso pendiente, When el lote la encuentra sin hándicap, Then se apaga."""
        uow = InMemoryUnitOfWork()
        usuario = await _con_ficha(uow, await _cuenta(uow, handicap=20.0))
        usuario.federacion_no_lo_encontro(a_peticion_suya=False)
        async with uow:
            await uow.users.save(usuario)
            await uow.commit()

        await UpdateMultipleHandicapsUseCase(
            uow, MockHandicapService(default=None, fichas=[FICHA_SIN_HANDICAP])
        ).execute([usuario.id])

        assert (await _guardado(uow, usuario.id)).rfeg_notice is None
