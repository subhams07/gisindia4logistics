"""
gisindia4logistics.cli
Command-line interface for GISIndia4Logistics.
"""

import sys
import argparse


def _invalid_cli_input():
    from pydantic import ValidationError
    return ValidationError.from_exception_data("CLI input", [])


def _require_data_or_exit():
    """Refuse to start a long-running server that cannot serve anything."""
    from gisindia4logistics.data_root import DataNotFoundError, require_data_root
    try:
        require_data_root()
    except DataNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


def _warn_if_data_missing():
    """MCP initialize/tools/list work without data, so only warn on stderr."""
    from gisindia4logistics.data_root import PUBLIC_MESSAGE, data_root_available
    if not data_root_available():
        print(f"warning: {PUBLIC_MESSAGE}", file=sys.stderr)


def _load_env_file(path):
    """Load KEY=value lines (e.g. .env) before any setting is read.

    Variables already set in the environment win over the file. python-dotenv
    comes with pydantic-settings, so this needs no extra install.
    """
    from pathlib import Path

    from dotenv import load_dotenv
    if not Path(path).is_file():
        print(f"error: env file not found: {path}", file=sys.stderr)
        raise SystemExit(1)
    load_dotenv(path, override=False)


def cmd_serve(args):
    """Launch the FastAPI REST API Server (REST API and MCP over HTTP at /mcp)."""
    if args.env_file:
        _load_env_file(args.env_file)
    _require_data_or_exit()
    import uvicorn
    from server.config import settings
    host = args.host if args.host is not None else settings.HOST
    port = args.port if args.port is not None else settings.PORT
    print(f"Starting GISIndia4Logistics REST API Server on http://{host}:{port} ...")
    print(f"OpenAPI documentation available at http://{host}:{port}/docs")
    uvicorn.run("server.app:app", host=host, port=port, reload=args.reload)


def cmd_mcp(args):
    """Launch the Model Context Protocol (MCP) stdio JSON-RPC tool server."""
    _warn_if_data_missing()
    from mcp_server.server import run_stdio_server
    run_stdio_server()


def _route_end(text):
    """'lat,lon', or a location reference as JSON."""
    import json

    def reject_constant(value):
        raise ValueError("Non-finite JSON input")

    try:
        if text.lstrip().startswith("{"):
            return json.loads(text, parse_constant=reject_constant)
        latitude, longitude = map(float, text.split(","))
        return latitude, longitude
    except (ValueError, TypeError):
        raise _invalid_cli_input() from None


def cmd_route(args):
    """Plan a strategic highway route and print a summary, or the full result as JSON."""
    from gisindia4logistics.sdk import plan_highway_route
    result = plan_highway_route(_route_end(args.origin), _route_end(args.dest), args.vehicle,
                                geometry_detail=args.geometry)
    if args.json or args.geometry != "none":
        import json
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return
    tolls, quality = result["toll_estimate"], result["route_quality"]
    print("\n" + "=" * 60)
    print("  HIGHWAY SHORTEST-PATH ROUTE & TOLL SUMMARY")
    print("=" * 60)
    print(f"  From             : {result['origin']['canonical_name']}")
    print(f"  To               : {result['destination']['canonical_name']}")
    print(f"  Driving Distance : {result['distance_km']:.1f} km")
    print(f"  Transit Duration : {result['drive_time_formatted']} ({result['drive_time_hours']:.2f} hrs)")
    print(f"  Vehicle Class    : {args.vehicle}")
    print(f"  Estimated Plazas : {tolls['plaza_count']} (distance-based heuristic)")
    print(f"  Estimated Toll   : INR {tolls['cost_inr']:,.2f}")
    print(f"  Toll Method      : {tolls['method']}")
    print(f"  Routing Scope    : {result['routing_scope']}")
    print(f"  Route Quality    : {quality['quality']}")
    for warning in quality["warnings"]:
        print(f"  Warning          : {warning}")
    for limitation in result["metadata"]["limitations"]:
        print(f"  Limitation       : {limitation}")
    print("=" * 60 + "\n")


def cmd_cost(args):
    """Run intermodal freight cost simulation and optimization."""
    from gisindia4logistics.sdk import calculate_freight_cost
    res = calculate_freight_cost(
        origin_district=args.origin,
        origin_district_code=args.origin_code,
        origin_state=args.state,
        target_port=args.port,
        payload_tons=args.payload,
        truck_payload_tons=args.truck_payload,
        road_linehaul_rate=args.road_rate,
        rail_base_class_rate=args.rail_rate,
        inventory_holding_rate=args.inventory_rate,
        dfc_linehaul_rate=args.dfc_rate,
        toll_cost_per_plaza=args.toll_cost
    )

    port_name = res.get('target_port', 'Target Port')
    print("\n" + "=" * 60)
    print(f"  FREIGHT COST OPTIMIZATION: {res['origin_district'].upper()} ({res.get('state', '')}) -> {port_name}")
    print("=" * 60)
    print(f"  Payload Weight   : {args.payload:.1f} Tonnes")
    print(f"  Road Distance    : {res.get('road_distance_km', 0.0):.1f} km")
    print("-" * 60)
    print(f"  1. Road Trucking : INR {res['road']['cost_per_ton_inr']:,.2f} / tonne (Total: INR {res['road']['total_shipment_cost_inr']:,.2f})")
    print(f"  2. Conventional  : INR {res['conventional_rail']['cost_per_ton_inr']:,.2f} / tonne (Total: INR {res['conventional_rail']['total_shipment_cost_inr']:,.2f})")
    if res.get('dfc_rail'):
        print(f"  3. DFC Rail      : INR {res['dfc_rail']['cost_per_ton_inr']:,.2f} / tonne (Total: INR {res['dfc_rail']['total_shipment_cost_inr']:,.2f})")
    print("-" * 60)
    print(f"  OPTIMAL MODE     : {res['optimal_mode'].upper()}")
    print(f"  MODAL SAVINGS    : {res['modal_shift_savings_pct']:.1f}% (INR {res['modal_shift_savings_per_ton_inr']:,.2f} / tonne)")
    break_even = res.get('break_even_distance_km')
    print(f"  BREAK-EVEN DIST  : {'rail never undercuts road' if break_even is None else f'{break_even:.0f} km'}")
    print("=" * 60 + "\n")


def cmd_district(args):
    """Print a district scorecard, with state disambiguation when needed."""
    import json

    from gisindia4logistics.sdk import get_district

    print(json.dumps(get_district(args.identifier, state=args.state), ensure_ascii=False, indent=2, allow_nan=False))


def cmd_plot_villages(args):
    """Plot village accessibility maps."""
    from gisindia4logistics.data_root import DataNotFoundError
    from gisindia4logistics.sdk import plot_villages
    from server.services.exceptions import InvalidLocationError, LocationNotFoundError
    try:
        res = plot_villages(
            state=args.state,
            district=args.district,
            metric=args.metric,
            output_format=args.format,
            output_path=args.output
        )
    except DataNotFoundError:
        raise
    except (ValueError, FileNotFoundError, InvalidLocationError, LocationNotFoundError) as exc:
        # Unknown state/district, unsupported metric or output path: a user error, not a crash.
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    print(f"Successfully generated maps for {res['villages_count']} villages in {args.district}, {res['state']}:")
    for key, p in res["outputs"].items():
        print(f"  [{key.split('_')[0].upper()}] -> {p}")


def cmd_audit(args):
    """Run data integrity audit."""
    from scripts.audit.audit_all import main as audit_main
    sys.argv = ["audit_all.py"] + (["--fast"] if args.fast else [])
    audit_main()


def cmd_search(args):
    """Search places, districts, industrial estates, hubs, stations and toll plazas."""
    import json
    from gisindia4logistics.sdk import search_places
    print(json.dumps(search_places(args.query, place_type=args.type, state=args.state, limit=args.limit),
                     ensure_ascii=False, indent=2, allow_nan=False))


def cmd_locate(args):
    """Reverse-geocode a latitude,longitude coordinate."""
    import json
    from gisindia4logistics.sdk import locate_point
    print(json.dumps(locate_point(args.latitude, args.longitude), ensure_ascii=False, indent=2, allow_nan=False))


def cmd_rank(args):
    """Rank districts by a registered logistics metric."""
    import json
    from gisindia4logistics.sdk import rank_districts
    print(json.dumps(rank_districts(args.metric, state=args.state, order=args.order, limit=args.limit),
                     ensure_ascii=False, indent=2, allow_nan=False))


def cmd_ports(args):
    """Show port options, hinterland and modal split for a district."""
    import json
    from gisindia4logistics.sdk import get_port_options
    print(json.dumps(get_port_options(args.district, state=args.state),
                     ensure_ascii=False, indent=2, allow_nan=False))


def cmd_tolls(args):
    """Route plus matched OpenStreetMap toll plazas along the highway path."""
    import json
    from gisindia4logistics.sdk import route_toll_plazas
    print(json.dumps(route_toll_plazas(_route_end(args.origin), _route_end(args.dest), args.vehicle,
                                       buffer_m=args.buffer_m),
                     ensure_ascii=False, indent=2, allow_nan=False))


def _dispatch(args):
    if args.command in {"route", "cost", "district", "search", "locate", "rank", "ports", "tolls"}:
        from server.models.insight_vocabulary import ToolInputError
        from server.services.error_contract import route_error_contract
        from server.services.exceptions import ServiceError
        from gisindia4logistics.data_root import DataNotFoundError
        try:
            args.func(args)
        except Exception as exc:
            if isinstance(exc, DataNotFoundError):
                raise
            if isinstance(exc, ToolInputError):
                print(f"error: {exc}", file=sys.stderr)
                raise SystemExit(2) from None
            contract = route_error_contract(exc)
            message = str(exc) if isinstance(exc, ServiceError) else contract["message"]
            print(f"error: {message}", file=sys.stderr)
            raise SystemExit(2 if contract['status'] in {400, 404, 409, 422} else 1) from None
    else:
        args.func(args)


def main():
    parser = argparse.ArgumentParser(
        prog="gisindia4logistics",
        description="GISIndia4Logistics — Open Geospatial & Multimodal Freight Intelligence CLI"
    )
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # serve
    p_serve = subparsers.add_parser("serve", help="Start the FastAPI REST API Server")
    p_serve.add_argument("--host", type=str, default=None,
                         help="Host address (default: $GIS4LOGISTICS_HOST or 0.0.0.0)")
    p_serve.add_argument("--port", type=int, default=None,
                         help="Port number (default: $GIS4LOGISTICS_PORT or 8000)")
    p_serve.add_argument("--reload", action="store_true", help="Enable auto-reload for dev")
    p_serve.add_argument("--env-file", default=None, metavar="PATH",
                         help="Load settings such as GIS4LOGISTICS_MCP_API_KEYS from a KEY=value file "
                              "(e.g. .env); variables already set in the environment take precedence")
    p_serve.set_defaults(func=cmd_serve)

    # mcp
    p_mcp = subparsers.add_parser("mcp", help="Start the Model Context Protocol (MCP) JSON-RPC tool server")
    p_mcp.set_defaults(func=cmd_mcp)

    # route
    vehicles = ["LMV", "LCV", "2_AXLE_TRUCK", "MAV_20T", "7_AXLE_OVERSIZED"]
    p_route = subparsers.add_parser("route", help="Calculate strategic highway route and heuristic toll estimates")
    end = "'lat,lon' (e.g. 18.5204,73.8567) or a location reference as JSON"
    p_route.add_argument("--origin", required=True, help=end)
    p_route.add_argument("--dest", required=True, help=end)
    p_route.add_argument("--vehicle", default="MAV_20T", choices=vehicles, help="Vehicle class")
    p_route.add_argument("--json", action="store_true", help="Print the full result as JSON")
    p_route.add_argument("--geometry", default="none", choices=["none", "full", "simplified"],
                         help="Include the route line (implies --json)")
    p_route.set_defaults(func=cmd_route)

    # cost
    p_cost = subparsers.add_parser("cost", help="Calculate intermodal freight cost (Road vs Rail vs DFC)")
    p_cost.add_argument("--origin", type=str, help="Origin district name (e.g. 'Indore', 'Pune'); name or code required")
    p_cost.add_argument("--origin-code", type=int, help="Origin LGD district code")
    p_cost.add_argument("--state", type=str, help="Origin state for disambiguation")
    p_cost.add_argument("--truck-payload", type=float, help="Vehicle capacity in tonnes (default: 20; independent of shipment)")
    p_cost.add_argument("--rail-rate", type=float, help="IR base class rate factor")
    p_cost.add_argument("--inventory-rate", type=float, help="Inventory holding rate INR/tonne-hour")
    p_cost.add_argument("--port", "--target-port", dest="port", type=str, help="Destination port name (e.g. 'Jawaharlal Nehru Port (JNPT/Navi Mumbai)', 'Paradip Port')")
    p_cost.add_argument("--payload", type=float, default=20.0, help="Payload in tonnes (default: 20.0)")
    p_cost.add_argument("--road-rate", type=float, help="Road linehaul rate INR/t-km")
    p_cost.add_argument("--dfc-rate", type=float, help="DFC linehaul rate INR/t-km")
    p_cost.add_argument("--toll-cost", type=float, help="Toll cost per plaza in INR")
    p_cost.set_defaults(func=cmd_cost)

    p_district = subparsers.add_parser("district", help="Get a district scorecard by name or LGD code")
    p_district.add_argument("identifier", help="District name or LGD code")
    p_district.add_argument("--state", help="State used to disambiguate the district")
    p_district.set_defaults(func=cmd_district)

    # search
    p_search = subparsers.add_parser("search", help="Search places, districts, industrial estates, hubs, stations and toll plazas")
    p_search.add_argument("query", nargs="?", default=None, help="Place name, alias or code")
    p_search.add_argument("--type", default="any", help="Place type filter (default: any)")
    p_search.add_argument("--state", default=None, help="State/UT filter (required for villages)")
    p_search.add_argument("--limit", type=int, default=10, help="Maximum results (default: 10)")
    p_search.set_defaults(func=cmd_search)

    # locate
    p_locate = subparsers.add_parser("locate", help="Reverse-geocode a latitude/longitude onto Survey of India layers")
    p_locate.add_argument("latitude", type=float, help="Latitude (WGS84)")
    p_locate.add_argument("longitude", type=float, help="Longitude (WGS84)")
    p_locate.set_defaults(func=cmd_locate)

    # rank
    p_rank = subparsers.add_parser("rank", help="Rank districts nationally or within a state by a registered metric")
    p_rank.add_argument("metric", help="Registered metric key (e.g. port_drive_time_hours, rail_village_share_10km)")
    p_rank.add_argument("--state", default=None, help="Limit to one state/UT")
    p_rank.add_argument("--order", choices=["best", "worst"], default="best", help="Sort order (default: best)")
    p_rank.add_argument("--limit", type=int, default=10, help="Number of districts (default: 10)")
    p_rank.set_defaults(func=cmd_rank)

    # ports
    p_ports = subparsers.add_parser("ports", help="Show port options, hinterland and modal split for a district")
    p_ports.add_argument("district", help="District name or LGD code")
    p_ports.add_argument("--state", default=None, help="State to disambiguate")
    p_ports.set_defaults(func=cmd_ports)

    # tolls
    p_tolls = subparsers.add_parser("tolls", help="Highway route plus matched OpenStreetMap toll plazas along it")
    p_tolls.add_argument("--origin", required=True, help=end)
    p_tolls.add_argument("--dest", required=True, help=end)
    p_tolls.add_argument("--vehicle", default="MAV_20T", choices=vehicles, help="Vehicle class")
    p_tolls.add_argument("--buffer-m", type=float, default=200.0, help="Match buffer in metres (25-500, default: 200)")
    p_tolls.set_defaults(func=cmd_tolls)

    # plot-villages
    p_plot = subparsers.add_parser("plot-villages", help="Generate interactive HTML or PNG village accessibility maps")
    p_plot.add_argument("--state", type=str, required=True, help="State name (e.g. 'Haryana')")
    p_plot.add_argument("--district", type=str, required=True, help="District name (e.g. 'Ambala')")
    p_plot.add_argument("--metric", type=str, default="dist_rail_station_km", help="Accessibility metric")
    p_plot.add_argument("--format", type=str, choices=["html", "png", "both"], default="html", help="Map format")
    p_plot.add_argument("--output", type=str, help="Custom output path")
    p_plot.set_defaults(func=cmd_plot_villages)

    # audit
    p_audit = subparsers.add_parser("audit", help="Run the full 652-check national spatial data integrity audit (use --fast to skip geometry/recomputation)")
    p_audit.add_argument("--fast", action="store_true", help="Run fast verification")
    p_audit.set_defaults(func=cmd_audit)

    args = parser.parse_args()
    if hasattr(args, "func"):
        from gisindia4logistics.data_root import DataNotFoundError
        try:
            _dispatch(args)
        except DataNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
