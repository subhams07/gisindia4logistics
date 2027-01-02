"""Route, catchment and hub-network maps (PNG) for REST, the SDK, the CLI and MCP."""
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from server.models.insight_vocabulary import ToolInputError
from server.services.exceptions import DataUnavailableError, GISIndia4LogisticsError
from server.services.freight import resolve_port_capacity_aliases


def _draw(render, *args, **kwargs) -> dict[str, Any]:
    """Run a renderer of scripts/analyze, which does not know the server's errors, and name its refusals."""
    try:
        return render(*args, **kwargs)
    except (GISIndia4LogisticsError, ToolInputError):
        raise
    except ValidationError:  # A ValueError whose text repeats the input.
        raise ToolInputError("origin and destination must be coordinate, district, hub or place references.") from None
    except ValueError as error:
        raise ToolInputError(str(error)) from None
    except FileNotFoundError:
        raise DataUnavailableError("A layer this map needs is not available.") from None


def route_map(store, origin, destination, *, include_tolls: bool = True, include_dfc: bool = True,
              output_dir: Path, output_path: Path | None = None) -> dict[str, Any]:
    """A highway route with the toll plazas and freight corridors along it."""
    from scripts.analyze.plot_logistics_maps import render_route_map

    return _draw(render_route_map, store, origin=origin, destination=destination, include_tolls=include_tolls,
                 include_dfc=include_dfc, output_dir=output_dir, output_path=output_path)


def catchment_map(store, mode: str = "isochrone", *, hub_name: str | None = None, hub_kind: str = "auto",
                  scope: str = "commercial", alpha: float = 0.85, beta: float = 1.65,
                  custom_port_capacities: dict[str, float] | None = None, state: str | None = None,
                  output_dir: Path, output_path: Path | None = None) -> dict[str, Any]:
    """The drive-time bands of one port or MMLP, or the port each district falls to in the gravity model."""
    from scripts.analyze.plot_logistics_maps import render_isochrone_map, render_port_catchment_map

    if mode == "isochrone":
        if not hub_name or not str(hub_name).strip():
            raise ToolInputError("hub_name is required when mode='isochrone'.")
        return _draw(render_isochrone_map, store, hub_name=hub_name, hub_kind=hub_kind,
                     output_dir=output_dir, output_path=output_path)
    if mode == "hinterland":
        return _draw(render_port_catchment_map, store, scope=scope, alpha=alpha, beta=beta,
                     custom_port_capacities=resolve_port_capacity_aliases(custom_port_capacities), state=state,
                     output_dir=output_dir, output_path=output_path)
    raise ToolInputError("mode must be 'isochrone' or 'hinterland'.")


def hub_network_map(store, optimization: dict[str, Any], *, output_dir: Path,
                    output_path: Path | None = None) -> dict[str, Any]:
    """The hubs of an ``optimize_hub_locations`` result and the districts each one serves."""
    from scripts.analyze.plot_logistics_maps import render_hub_network_map

    if not isinstance(optimization, dict) or not optimization.get("assignments"):
        # Without them the renderer would join districts to hubs by straight line, not by the modelled drive.
        raise ToolInputError("The map needs the district assignments: run the optimizer with include_assignments=true.")
    return _draw(render_hub_network_map, store, optimization, output_dir=output_dir, output_path=output_path)
