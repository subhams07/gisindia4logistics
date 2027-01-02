"""What a form or a script can offer before a study: ports, rates with their defaults, limits and blank files."""
from __future__ import annotations

from typing import Any

from server.models import planning as model
from server.models.phase1 import VehicleType
from server.models.planning import RateOverrides


def options(store) -> dict[str, Any]:
    from server.services.planning import brief, exports, freight, network, place_import
    from server.services.planning.contract import stage4_run

    defaults = freight.effective_rates({})
    schema = RateOverrides.model_json_schema()["properties"]

    def bound(name: str, key: str) -> Any:
        return next((part[key] for part in schema[name].get("anyOf", [schema[name]]) if key in part), None)

    return {
        "operations": ["freight", "warehouses", "resilience", "network"],
        "stage4_run_id": stage4_run(store),
        "ports": [{"port_code": p.code, "name": p.name} for p in freight.ports().values()],
        "modes": brief.MODE,
        "vehicle_types": [v.value for v in VehicleType],
        "rates": [{"name": name, "label": brief.words(name), "description": schema[name]["description"], "default": defaults[name],
                   "above_zero": bound(name, "exclusiveMinimum") is not None} for name in schema if name in defaults],
        "weight_units": brief.UNIT,
        "export_kinds": exports.KINDS,
        "limits": {"scenarios": model.MAX_SCENARIOS, "candidates": model.MAX_CANDIDATES, "existing_sites": model.MAX_EXISTING, "demand": model.MAX_DEMAND,
                   "facilities": model.MAX_FACILITIES, "records": model.MAX_RECORDS, "shipments": model.MAX_SHIPMENTS, "lanes": model.MAX_LANES,
                   "warehouses": model.MAX_WAREHOUSES, "nodes": model.MAX_NODES, "paths": model.MAX_PATHS, "routes": model.MAX_PAIRS,
                   "eligible_combinations": network.MAX_OPTIONS, "exclusion_details": network.MAX_EXCLUSION_DETAILS},
        "place_columns": {kind: place_import.columns(kind) for kind in place_import.KINDS},
    }


def templates() -> dict[str, dict[str, str]]:
    """Blank files by name, and a small made-up network study to try."""
    from server.services.planning import network_import, place_import

    return {"places": {f"{kind}.csv": place_import.template(kind) for kind in place_import.KINDS}, "network": network_import.templates(),
            "network_example": network_import.example()}
