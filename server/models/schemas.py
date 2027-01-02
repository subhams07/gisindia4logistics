"""
server/models/schemas.py
Pydantic data validation schemas for GIS4Logistics API.
"""

import math
from typing import Any, Dict, Literal, Optional, Union
from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict

from server.models.phase1 import LocationReference


# --- Administrative Schemas ---
class StateSummary(BaseModel):
    state: str
    state_code: Optional[int] = None
    district_count: int
    village_count: int
    pop_2011_total: Optional[int] = None
    pop_2026_projected_total: Optional[int] = None


class DistrictSummary(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    state: str
    state_code: Optional[int] = None
    district: Optional[str] = None
    district_code: Optional[int] = None
    pop_2011: Optional[int] = None
    pop_2026_projected: Optional[int] = None
    area_sqkm: Optional[float] = None
    subdistrict_count: Optional[int] = None


class DistrictScorecard(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    state: str
    district: Optional[str] = None
    district_code: Optional[int] = None
    pop_2011: Optional[int] = None
    pop_2026_projected: Optional[int] = None
    is_island: bool = False
    
    # Proximity metrics
    nearest_highway_km: Optional[float] = None
    nearest_toll_plaza: Optional[Dict[str, Any]] = None
    nearest_rail_station: Optional[Dict[str, Any]] = None
    nearest_freight_terminal: Optional[Dict[str, Any]] = None
    nearest_port: Optional[Dict[str, Any]] = None
    nearest_icd: Optional[Dict[str, Any]] = None
    nearest_mmlp: Optional[Dict[str, Any]] = None
    
    # Catchment shares
    share_villages_within_10km_rail: Optional[float] = None
    share_villages_within_25km_rail: Optional[float] = None
    share_villages_within_50km_icd: Optional[float] = None


class VillageItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    state: str
    district: Optional[str] = None
    village: Optional[str] = None
    village_code: Optional[Union[int, str]] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    dist_rail_station_km: Optional[float] = None
    dist_icd_km: Optional[float] = None
    dist_port_km: Optional[float] = None
    dist_air_cargo_km: Optional[float] = None


# --- Hub Schemas ---
class HubItem(BaseModel):
    hub_code: Optional[str] = Field(None, description="Repository-assigned stable hub identifier, e.g. 'ICD-003' (not an official code)")
    unlocode: Optional[str] = Field(None, description="UN/LOCODE (major ports only)")
    name: str
    hub_type: str
    state: str
    city: str
    latitude: float
    longitude: float
    coord_precision: Optional[str] = Field(None, description="What the point represents: site, station, village, town, city (approximate) or unverified")
    operator: Optional[str] = None
    capacity_notes: Optional[str] = None
    source_url: Optional[str] = None


class RailStationItem(BaseModel):
    station_code: str
    station_name: str
    state: Optional[str] = None
    zone: Optional[str] = None
    division: Optional[str] = None
    category: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class TollPlazaItem(BaseModel):
    toll_id: Optional[str] = None
    osm_node_id: Optional[int] = None
    name: str
    toll_type: str
    nh_number: Optional[str] = None
    state: Optional[str] = None
    district: Optional[str] = None
    latitude: float
    longitude: float
    booth_count: Optional[int] = None
    source_url: Optional[str] = None


class NearestFacilitiesRequest(BaseModel):
    model_config = ConfigDict(validate_assignment=True)
    latitude: float = Field(..., ge=-90, le=90, description="Latitude of query location")
    longitude: float = Field(..., ge=-180, le=180, description="Longitude of query location")
    top_k: int = Field(3, ge=1, le=10, description="Number of nearest facilities per category")


# --- Simulation Schemas ---
class CostParametersOverride(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    road_linehaul_rate: Optional[float] = Field(3.30, ge=0, description="Road linehaul rate INR/tonne-km")
    road_handling_cost: Optional[float] = Field(140.0, ge=0, description="Road handling INR/tonne")
    toll_cost_per_plaza: Optional[float] = Field(340.0, ge=0, description="Toll fee per plaza INR")
    truck_payload_tons: Optional[float] = Field(20.0, gt=0, description="Vehicle capacity in MT; independent of shipment weight")
    toll_spacing_km: Optional[float] = Field(65.0, gt=0, description="Average km between tolls")
    
    rail_base_class_rate: Optional[float] = Field(1.55, ge=0, description="IR Base class rate factor")
    rail_first_mile_rate: Optional[float] = Field(4.20, ge=0, description="Feeder trucking rate INR/tonne-km")
    rail_first_mile_handling: Optional[float] = Field(120.0, ge=0, description="First-mile goods shed handling INR/tonne")
    rail_handling_and_siding: Optional[float] = Field(220.0, ge=0, description="Rail terminal handling INR/tonne")
    rail_commercial_speed_kmh: Optional[float] = Field(25.0, gt=0, description="Average rail speed km/h")
    rail_yard_detention_hours: Optional[float] = Field(12.0, ge=0, description="Rail marshalling delay hours")
    
    dfc_linehaul_rate: Optional[float] = Field(1.12, ge=0, description="DFC linehaul rate INR/tonne-km")
    dfc_handling_cost: Optional[float] = Field(180.0, ge=0, description="DFC terminal handling INR/tonne")
    dfc_commercial_speed_kmh: Optional[float] = Field(60.0, gt=0, description="DFC timetable speed km/h")
    dfc_yard_transfer_hours: Optional[float] = Field(3.0, ge=0, description="DFC transfer delay hours")
    
    inventory_holding_rate: Optional[float] = Field(7.50, ge=0, description="Working capital delay cost INR/tonne-hour")

    road_co2_g_per_tkm: Optional[float] = Field(101.0, ge=0, description="Road CO2 emission factor g/tonne-km (NITI Aayog & RMI 2021)")
    rail_co2_g_per_tkm: Optional[float] = Field(11.5, ge=0, description="Conventional rail CO2 emission factor g/tonne-km (NITI Aayog & RMI 2021)")
    dfc_co2_g_per_tkm: Optional[float] = Field(9.5, ge=0, description="DFC CO2 emission factor g/tonne-km (electrified heavy-haul double-stack assumption)")


class FreightCostSimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    origin_district: Optional[str] = Field(None, description="Origin district name, e.g. 'Pune' or 'Indore'")
    origin_district_code: Optional[int] = Field(None, gt=0, description="LGD District Code, e.g. 490 (Pune)")
    origin_state: str | None = Field(None, description="State used to disambiguate the origin district")
    target_port: Optional[str] = Field(None, description="Commercial port name, alias or code. Defaults to the fastest of the 22 ports by modelled road time.")
    payload_tons: Optional[float] = Field(20.0, gt=0, description="Shipment weight in metric tonnes")
    custom_parameters: Optional[CostParametersOverride] = None

    @model_validator(mode="after")
    def require_origin(self):
        for field in ("origin_district", "origin_state", "target_port"):
            value = getattr(self, field)
            if value is not None and not value.strip():
                raise ValueError(f"{field} must not be blank")
        if not self.origin_district and self.origin_district_code is None:
            raise ValueError("origin_district or origin_district_code is required")
        return self


class ModalCostBreakdown(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    cost_per_ton_inr: float
    total_shipment_cost_inr: float
    transit_time_hours: float
    co2_kg_per_ton: float = 0.0
    total_co2_kg: float = 0.0


class FreightCostSimulationResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    origin_district: str
    state: str
    target_port: str
    road_distance_km: float
    road: ModalCostBreakdown
    conventional_rail: ModalCostBreakdown
    dfc_rail: Optional[ModalCostBreakdown] = None
    dfc_station_warnings: list[str] = Field(default_factory=list)
    optimal_mode: str
    modal_shift_savings_per_ton_inr: float
    modal_shift_savings_total_inr: float
    modal_shift_savings_pct: float
    co2_savings_kg_per_ton: float = 0.0
    co2_savings_total_kg: float = 0.0
    co2_savings_pct: float = 0.0
    break_even_distance_km: Optional[float] = Field(
        ..., description="Shortest highway km at which rail or DFC costs no more than road: 0 = at any distance, null = never")


class PortGravitySimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alpha: Optional[float] = Field(0.85, ge=0, le=10, description="Port capacity sensitivity exponent")
    beta: Optional[float] = Field(1.65, ge=0, le=10, description="Distance decay friction exponent")
    scope: Literal["commercial", "major"] = Field(
        "commercial",
        description="Port universe: 'commercial' (22 ports: 12 IPA major + 10 non-major) or 'major' (12 IPA major ports only)",
    )
    custom_port_capacities: Optional[Dict[str, float]] = Field(None, description="Custom capacity in MT for specific ports")

    @field_validator("custom_port_capacities")
    @classmethod
    def validate_capacities(cls, value: Optional[Dict[str, float]]) -> Optional[Dict[str, float]]:
        if value is not None and any(not math.isfinite(capacity) or capacity <= 0 for capacity in value.values()):
            raise ValueError("custom port capacities must be finite and greater than zero")
        return value


class PortMarketShareItem(BaseModel):
    port_name: str
    captured_districts_count: int
    market_share_districts_pct: float
    captured_population_cr: float


class CustomHubCandidate(BaseModel):
    """User-supplied warehouse/hub candidate site for the hub-location optimizer."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(..., min_length=1, max_length=200, description="Display name for the custom candidate site")
    latitude: float = Field(..., ge=-90.0, le=90.0, description="WGS84 latitude")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="WGS84 longitude")
    state: Optional[str] = Field(None, max_length=200, description="Optional Indian state/UT name")

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


POOLS_HELP = "Candidate facility pools. Default: ['mmlps', 'icds'], or none when custom_candidates are given"
OWN_SITES_HELP = ("Your own sites ({name, latitude, longitude, state?}). Without candidate_pools only these are compared; "
                  "name pools to add their facilities")
FIXED_HUBS_HELP = "Candidates that belong to the solution in any case, by name, such as an existing depot ('ICD Dadri')"


class HubOptimizationRequest(BaseModel):
    """Request body for multi-hub logistics site selection (greedy + Teitz-Bart)."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    num_hubs: int = Field(3, ge=1, le=10, description="Number of hubs to select (1-10)")
    candidate_pools: Optional[list[Literal["mmlps", "icds", "ports", "industrial_estates", "industrial_nodes"]]] = Field(
        None,
        description=POOLS_HELP,
    )
    custom_candidates: Optional[list[CustomHubCandidate]] = Field(None, description=OWN_SITES_HELP)
    objective: Literal["p_median", "max_coverage"] = Field(
        "p_median",
        description="Optimization objective: 'p_median' (minimize weighted drive hours) or 'max_coverage' (maximize demand within target_hours)",
    )
    target_hours: float = Field(12.0, gt=0.0, le=100.0, description="Drive-time coverage threshold in hours")
    weight_by: Literal["pop_2026_projected", "pop_2011", "uniform"] = Field(
        "pop_2026_projected",
        description="District demand weighting scheme",
    )
    demand_states: Optional[list[str]] = Field(None, description="Restrict demand districts to these states/UTs")
    candidate_states: Optional[list[str]] = Field(None, description="Restrict candidate hubs to these states/UTs")
    fixed_hubs: Optional[list[str]] = Field(None, description=FIXED_HUBS_HELP)
    include_assignments: bool = Field(False, description="Include per-district hub assignments in the response")


class RouteMapRequest(BaseModel):
    """Request body for rendering a static highway route PNG map."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    origin: LocationReference
    destination: LocationReference
    include_tolls: bool = Field(True, description="Overlay OSM toll plazas within 1 km of the route")
    include_dfc: bool = Field(True, description="Overlay nearby Dedicated Freight Corridor alignments")


class CatchmentMapRequest(BaseModel):
    """Request body for rendering either a hub drive-time isochrone or a port hinterland gravity map."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["isochrone", "hinterland"] = Field(
        "isochrone",
        description="'isochrone' (nested drive-time bands for one port/MMLP) or 'hinterland' (live Huff gravity catchment map)",
    )
    hub_name: Optional[str] = Field(
        None,
        max_length=200,
        description="Required when mode='isochrone': name, alias, hub_code, or UN/LOCODE of one of the 22 ports or 20 MMLPs",
    )
    hub_kind: Literal["auto", "port", "mmlp"] = Field("auto", description="Filter isochrone lookup to 'port', 'mmlp', or 'auto'")
    scope: Literal["commercial", "major"] = Field(
        "commercial",
        description="Port universe for mode='hinterland': 'commercial' (22 ports) or 'major' (12 IPA major ports)",
    )
    alpha: float = Field(0.85, ge=0.0, le=10.0, description="Port capacity sensitivity exponent (mode='hinterland')")
    beta: float = Field(1.65, ge=0.0, le=10.0, description="Distance decay friction exponent (mode='hinterland')")
    custom_port_capacities: Optional[Dict[str, float]] = Field(
        None,
        description="Optional capacity overrides in MT keyed by port name, alias, or UN/LOCODE (mode='hinterland')",
    )
    state: Optional[str] = Field(None, max_length=200, description="Optional state/UT zoom filter (mode='hinterland')")

    @field_validator("custom_port_capacities")
    @classmethod
    def validate_capacities(cls, value: Optional[Dict[str, float]]) -> Optional[Dict[str, float]]:
        if value is not None and any(not math.isfinite(capacity) or capacity <= 0 for capacity in value.values()):
            raise ValueError("custom port capacities must be finite and greater than zero")
        return value

    @model_validator(mode="after")
    def require_hub_for_isochrone(self) -> "CatchmentMapRequest":
        if self.mode == "isochrone" and not (self.hub_name and self.hub_name.strip()):
            raise ValueError("hub_name is required when mode='isochrone'")
        if self.hub_name is not None and not self.hub_name.strip():
            raise ValueError("hub_name must not be blank")
        return self
