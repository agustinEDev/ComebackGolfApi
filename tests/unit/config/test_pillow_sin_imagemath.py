"""
La excepción del aviso de Pillow en Dependency Review se apoya en que no se usa `ImageMath`.

| Caso | Situación                                         | Resultado                             |
|------|---------------------------------------------------|---------------------------------------|
| P1   | Todo el Python que va en la imagen                | Ninguno nombra `ImageMath`            |
| P2   | Pillow sube de la 13.0.0 con la excepción puesta  | Falla: mirar si lo corrige y quitarla |
| P3   | La versión fijada y la del lock                   | La misma: se mira la que se instala   |
| P4   | Pasa la fecha de revisión con la excepción puesta | Falla: revisar el aviso               |

El aviso GHSA-rr9w-vmjp-9cg9 (22 dic 2026) afecta a `PIL.ImageMath` en Pillow <= 13.0.0 y no
tiene versión corregida. Si alguien empieza a usar `ImageMath`, si Pillow sube de versión o si
pasan meses sin que nadie lo mire, la excepción deja de estar justificada y este test lo dice.
"""

import re
from datetime import UTC, date, datetime
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[3]
AVISO = "GHSA-rr9w-vmjp-9cg9"
ULTIMA_AFECTADA = (13, 0, 0)
# Como las excepciones de `.trivyignore.yaml`: ninguna se queda sin fecha
REVISAR_ANTES_DE = date(2027, 3, 31)


def _exceptuados() -> list[str]:
    """Los avisos que el paso de Dependency Review deja pasar, estén en una línea o en varias."""
    workflow = yaml.safe_load(
        (RAIZ / ".github/workflows/ci_cd_pipeline.yml").read_text(encoding="utf-8")
    )
    pasos = [paso for job in workflow["jobs"].values() for paso in job.get("steps", [])]
    (revision,) = [p for p in pasos if "dependency-review-action" in str(p.get("uses", ""))]
    return re.findall(r"GHSA-[\w-]+", str(revision["with"].get("allow-ghsas", "")))


def _pillow(fichero: str) -> tuple[int, ...]:
    """La versión de Pillow que fija un fichero de requisitos, como números."""
    texto = (RAIZ / fichero).read_text(encoding="utf-8")
    fijada = re.search(r"^pillow==([\d.]+)", texto, re.MULTILINE | re.IGNORECASE)
    assert fijada is not None, f"{fichero} no fija Pillow"
    return tuple(int(n) for n in fijada.group(1).split("."))


def test_p1_no_shipped_code_uses_imagemath():
    """
    Given: todo el Python que va en la imagen (`main.py`, `src/`, `scripts/`, `alembic/`)
    When: se busca `ImageMath`, la parte de Pillow a la que afecta el aviso exceptuado
    Then: no lo nombra ninguno
    """
    carpetas = ("src", "scripts", "alembic")
    ficheros = [RAIZ / "main.py", *(f for c in carpetas for f in (RAIZ / c).rglob("*.py"))]

    # Ni por su nombre ni por el módulo en C que lleva debajo
    con_imagemath = [
        str(f.relative_to(RAIZ))
        for f in ficheros
        if re.search(r"ImageMath|_imagingmath", f.read_text(encoding="utf-8"))
    ]

    assert con_imagemath == []


def test_p2_bumping_pillow_asks_to_drop_the_exception():
    """
    Given: el aviso exceptuado y la versión de Pillow que se instala (la del lock)
    When: Pillow pasa de la 13.0.0, la última que el aviso da por afectada
    Then: falla y dice qué hacer; quitar la excepción antes de tiempo no molesta
    """
    version = _pillow("requirements.lock")

    assert AVISO not in _exceptuados() or version <= ULTIMA_AFECTADA, (
        f"Pillow está en {'.'.join(map(str, version))}: mira si esa versión corrige {AVISO} y "
        "quita su `allow-ghsas` del workflow (o sube `ULTIMA_AFECTADA` si sigue afectada)"
    )


def test_p3_the_pin_and_the_lock_agree_on_pillow():
    """
    Given: `requirements.txt` y `requirements.lock`
    When: se lee de cada uno la versión de Pillow
    Then: es la misma: la que vigila P2 es la que de verdad se instala
    """
    assert _pillow("requirements.txt") == _pillow("requirements.lock")


def test_p4_the_exception_has_a_review_date():
    """
    Given: el aviso exceptuado
    When: llega su fecha de revisión y sigue en el workflow
    Then: falla: hay que mirar si Pillow ya lo ha corregido, y quitarla o darle otra fecha
    """
    assert AVISO not in _exceptuados() or datetime.now(UTC).date() <= REVISAR_ANTES_DE, (
        f"La excepción de {AVISO} lleva puesta desde el 22 dic 2026: mira si Pillow ya lo "
        "corrige (issue #211) y quítala, o dale otra fecha en `REVISAR_ANTES_DE`"
    )
