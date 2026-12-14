"""La hora de la cola sin cobertura (`annotated_at`, ADR-066): con zona y razonable."""

from typing import Annotated

from pydantic import AfterValidator, AwareDatetime

PRIMER_ANNO, ULTIMO_ANNO = 2000, 2100


def _razonable(hora: AwareDatetime) -> AwareDatetime:
    """Entre los años 2000 y 2100: una fuera de rango es un error del cliente (422), no un 500."""
    if not PRIMER_ANNO <= hora.year <= ULTIMO_ANNO:
        raise ValueError("annotated_at must be between the years 2000 and 2100.")
    return hora


# Con zona (sin ella, 422) y entre 2000 y 2100
HoraDeLaCola = Annotated[AwareDatetime, AfterValidator(_razonable)]
