"""Exceptions shared by the data pipeline and the server.

They live here, not under server/, so the Stage 4 producers import no server
code: a server or version change then needs no Stage 4 rerun.
"""


class GISIndia4LogisticsError(Exception):
    """Base domain exception for all GISIndia4Logistics operations."""


class DataIntegrityError(GISIndia4LogisticsError):
    """Stored graph or source data is invalid; adapters map this to 503.

    Distinct from supported but impossible routes (422). Messages must not expose
    local paths or classify failure semantics through their text.
    """
