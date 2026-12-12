"""
Ningún caso de uso que encola avisos al móvil se monta en producción sin su buzón (ADR-063).

Los casos de uso que causan avisos reciben el buzón con `SIN_AVISOS` por defecto, para
que sus tests de siempre no cambien. El riesgo de ese defecto es olvidarlo al cablear:
el caso de uso funcionaría y los avisos no saldrían nunca, sin un solo error. Este test
mira cada construcción en la composition root (`src/config`) y exige que le pase el buzón,
por nombre o por posición.
"""

import ast
import importlib
import inspect
import pkgutil
from pathlib import Path

import src.modules

RAIZ = Path(__file__).resolve().parents[3]
CONFIG = RAIZ / "src" / "config"


def _clases_con_buzon() -> dict[str, int]:
    """Cada clase de aplicación con un parámetro `buzon`, y su posición (sin `self`)."""
    clases: dict[str, int] = {}
    for modulo in pkgutil.walk_packages(src.modules.__path__, "src.modules."):
        if ".application." not in modulo.name:
            continue
        cargado = importlib.import_module(modulo.name)
        for nombre, clase in inspect.getmembers(cargado, inspect.isclass):
            if clase.__module__ != cargado.__name__:
                continue
            parametros = list(inspect.signature(clase.__init__).parameters)
            if "buzon" in parametros:
                clases[nombre] = parametros.index("buzon") - 1
    return clases


def _construcciones(clases: dict[str, int]) -> list[tuple[str, int, ast.Call]]:
    """(fichero, línea, llamada) de cada construcción de esas clases en src/config."""
    llamadas = []
    for fichero in sorted(CONFIG.rglob("*.py")):
        for nodo in ast.walk(ast.parse(fichero.read_text(encoding="utf-8"))):
            if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Name):
                if nodo.func.id in clases:
                    llamadas.append((str(fichero.relative_to(RAIZ)), nodo.lineno, nodo))
    return llamadas


def test_every_production_wiring_passes_a_buzon():
    """
    Given: Los casos de uso que encolan avisos (los que tienen `buzon`)
    When: Se mira cada sitio de la composition root que los construye
    Then: Todos le pasan el buzón, por nombre o por posición
    """
    clases = _clases_con_buzon()
    sin_buzon = [
        f"{fichero}:{linea} {llamada.func.id}"  # type: ignore[attr-defined]
        for fichero, linea, llamada in _construcciones(clases)
        if not any(k.arg == "buzon" for k in llamada.keywords)
        and len(llamada.args) <= clases[llamada.func.id]  # type: ignore[attr-defined]
    ]

    assert clases, "no se encontró ningún caso de uso con buzón"
    assert sin_buzon == []


def test_the_guard_sees_the_known_ones():
    """Given el guardián / Then conoce los casos de uso que publican y las amistades."""
    clases = _clases_con_buzon()

    assert {
        "PublishCompetitionNoticesUseCase",
        "SendFriendRequestUseCase",
        "MarkFeedAsSeenUseCase",
        "StartQuickMatchUseCase",
        "SubmitHoleScoreUseCase",
        # Las invitaciones y la competición entera (la PR que sigue a la #131)
        "RespondToInvitationUseCase",
        "CancelInvitationUseCase",
        # Quitar a un inscrito retira sus invitaciones y encola su número (ADR-066)
        "RemoveEnrolledPlayerUseCase",
        "CloseEnrollmentsUseCase",
        "CancelCompetitionUseCase",
        "AssignTeamsUseCase",
        "RevertCompetitionStatusUseCase",
        # Reabrir y empezar (decisión del dueño del 5 dic 2026)
        "ReopenEnrollmentsUseCase",
        "UpdateCompetitionUseCase",
        "StartCompetitionUseCase",
        "UndoTeamsUseCase",
        "ConfigureScheduleUseCase",
        "NameCaptainsUseCase",
        "FillCaptainUseCase",
        "CompleteCompetitionUseCase",
        "RevertCompetitionToInProgressUseCase",
        "HandleEnrollmentUseCase",
        "RequestEnrollmentUseCase",
    } <= set(clases)
