"""Requests of the planning studies and the result envelope they share (contract ``planning.v1``).

One envelope serves freight comparison, warehouse location, resilience and network planning, so every client
saves, exports and reopens a study in the same way. Field rules live here; analysis is in server/services/planning.
"""
from __future__ import annotations

from datetime import date
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from server.models.phase1 import DistrictLocation, LocationReference, ResponseMetadata, VehicleType
from server.models.schemas import CostParametersOverride

SCHEMA_VERSION = "planning.v1"
BASELINE = "baseline"
MAX_SCENARIOS = 5
MODES = ("road", "rail", "dfc")

# IDs are the user's own text: letter case and leading zeros matter, control characters and formulas do not belong in one.
LocalId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]+$")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Mode = Literal["road", "rail", "dfc"]
_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def dated(note: str) -> bool:
    """The note names a real calendar date in ISO form."""
    for text in _ISO_DATE.findall(note):
        try:
            date.fromisoformat(text)
            return True
        except ValueError:
            continue
    return False


class Strict(BaseModel):
    """Unknown fields and non-finite numbers are refused."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# --------------------------------------------------------------------------- #
# Result envelope
# --------------------------------------------------------------------------- #


class PlanningWarning(Strict):
    code: str
    message: str = Field(..., description="What was found")
    effect: str = Field(..., description="What it means for the decision")
    check: str = Field(..., description="What to check next")
    case_id: str | None = None
    row_id: str | None = None


class PlanningCase(Strict):
    case_id: str
    baseline_case_id: str | None = Field(None, description="The case this one is compared with; null for the baseline")
    status: Literal["complete", "partial", "unavailable"]
    changes: list[dict[str, Any]] = Field(default_factory=list, description="Inputs that differ from the baseline")
    rows: list[dict[str, Any]] = Field(default_factory=list)
    totals: dict[str, Any] = Field(default_factory=dict)
    exclusions: list[dict[str, Any]] = Field(default_factory=list)


class PlanningResult(Strict):
    schema_version: Literal["planning.v1"] = SCHEMA_VERSION
    operation: Literal["freight", "warehouses", "resilience", "network"]
    run_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$", description="Part of the name of every exported file")
    status: Literal["complete", "partial", "unavailable"]
    metadata: ResponseMetadata
    provenance: dict[str, Any]
    inputs: dict[str, Any]
    cases: list[PlanningCase]
    warnings: list[PlanningWarning] = Field(default_factory=list)


class SavedRun(Strict):
    """A study as saved on the user's machine: what was asked and what came out."""
    format: Literal["gisindia4logistics.planning-run"] = "gisindia4logistics.planning-run"
    format_version: Literal[1] = 1
    software_version: str
    saved_at: str
    request: dict[str, Any]
    result: PlanningResult


# --------------------------------------------------------------------------- #
# 3.2 · Freight comparison
# --------------------------------------------------------------------------- #


class RateOverrides(CostParametersOverride):
    """Cost inputs that replace a model default. Zero is a value where allowed; an unknown name is an error."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)

    def given(self) -> dict[str, float]:
        return {k: v for k, v in self.model_dump(exclude_unset=True).items() if v is not None}


class _FreightSettings(Strict):
    custom_parameters: RateOverrides = Field(default_factory=RateOverrides)
    rate_note: Note | None = Field(None, description="Where the changed rates come from, with a date (YYYY-MM-DD)")
    feeder_policy: Literal["published", "listed_distance", "user_distance"] | None = Field(
        None, description="Truck leg to the rail terminal: priced up to 100 km (published), in full, or your own km")
    feeder_km: float | None = Field(None, strict=True, ge=0, le=3000)
    feeder_note: Note | None = None
    max_transit_hours: float | None = Field(None, strict=True, gt=0, le=2000)

    @model_validator(mode="after")
    def _explained(self):
        if self.custom_parameters.given() and not (self.rate_note and dated(self.rate_note)):
            raise ValueError("rate_note with a date (YYYY-MM-DD) is required when a rate is changed")
        if self.feeder_policy == "user_distance" and (self.feeder_km is None or self.feeder_note is None):
            raise ValueError("feeder_km and feeder_note are required for user_distance")
        if self.feeder_policy != "user_distance" and (self.feeder_km is not None or self.feeder_note is not None):
            raise ValueError("feeder_km and feeder_note apply to user_distance only")
        return self


class FreightBaseline(_FreightSettings):
    """Settings every case starts from."""


class FreightScenario(_FreightSettings):
    """One changed case. What it leaves out is inherited from the baseline."""
    case_id: LocalId
    exclude_port_codes: list[str] = Field(default_factory=list, max_length=22)
    exclude_modes: list[Mode] = Field(default_factory=list, max_length=3)


class ConfirmedService(Strict):
    """A service you checked yourself. It is shown as your assumption, never as public evidence."""
    port_code: str = Field(..., max_length=100)
    mode: Literal["rail", "dfc"]
    confirmed_on: date
    note: Note


class FreightPlanRequest(Strict):
    origin: DistrictLocation
    tonnes_per_month: float = Field(..., strict=True, gt=0, le=1e9)
    cargo: str = Field("general", min_length=1, max_length=60)
    port_codes: list[str] | None = Field(None, min_length=1, max_length=44, description="Port codes or names; all 22 if omitted")
    modes: list[Mode] = Field(default_factory=lambda: list(MODES), min_length=1)
    evidence_policy: Literal["screen", "documented"] = "screen"
    objective: Literal["generalised_cost", "transit_time"] = "generalised_cost"
    baseline: FreightBaseline = Field(default_factory=FreightBaseline)
    scenarios: list[FreightScenario] = Field(default_factory=list, max_length=MAX_SCENARIOS)
    confirmed_services: list[ConfirmedService] = Field(default_factory=list, max_length=66)

    @field_validator("cargo")
    @classmethod
    def _cargo(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("cargo must not be blank")
        return " ".join(value.split()).casefold()

    @model_validator(mode="after")
    def _cases(self):
        unique_cases([s.case_id for s in self.scenarios])
        return self


def unique_cases(case_ids: list[str]) -> None:
    """``baseline`` is reserved, and two cases cannot share an ID."""
    folded = [c.casefold() for c in case_ids]
    if BASELINE in folded:
        raise ValueError("case_id 'baseline' is reserved")
    if len(set(folded)) != len(folded):
        raise ValueError("case_id must be unique")


# --------------------------------------------------------------------------- #
# 3.4 · Warehouse location
# --------------------------------------------------------------------------- #

MAX_CANDIDATES = 20
MAX_EXISTING = 5
MAX_DEMAND = 200
MAX_PAIRS = 5000


class SiteInput(Strict):
    site_id: LocalId
    location: LocationReference
    role: Literal["existing", "candidate", "mandatory", "excluded"] = "candidate"


class DemandInput(Strict):
    demand_id: LocalId
    location: LocationReference
    weight: float = Field(..., strict=True, gt=0, le=1e12)


WeightUnit = Literal["tonnes_per_month", "orders_per_month", "customers", "residents_proxy"]


class WarehousePlanRequest(Strict):
    sites: list[SiteInput] = Field(..., min_length=1, max_length=MAX_CANDIDATES + MAX_EXISTING)
    demand: list[DemandInput] = Field(..., min_length=1, max_length=MAX_DEMAND)
    weight_unit: WeightUnit
    weight_vintage: str | None = Field(None, max_length=60, description="Year or source of the counts; required for residents_proxy")
    new_site_count: int = Field(1, strict=True, ge=1, le=3)
    max_hours: float = Field(4.0, strict=True, gt=0, le=48)
    vehicle_type: VehicleType = VehicleType.MAV_20T
    locked_site_ids: list[LocalId] | None = Field(
        None, min_length=1, max_length=3, description="Evaluate exactly these new sites instead of searching for the best set")

    @model_validator(mode="after")
    def _consistent(self):
        roles = [s.role for s in self.sites]
        if len({s.site_id for s in self.sites}) != len(self.sites):
            raise ValueError("site_id must be unique")
        if len({d.demand_id for d in self.demand}) != len(self.demand):
            raise ValueError("demand_id must be unique")
        if roles.count("existing") > MAX_EXISTING or len(roles) - roles.count("existing") > MAX_CANDIDATES:
            raise ValueError(f"at most {MAX_CANDIDATES} candidate and {MAX_EXISTING} existing sites")
        if self.weight_unit == "residents_proxy" and not (self.weight_vintage and self.weight_vintage.strip()):
            raise ValueError("weight_vintage is required for residents_proxy")
        return self


# --------------------------------------------------------------------------- #
# 3.5 · Resilience and infrastructure
# --------------------------------------------------------------------------- #

MAX_FACILITIES = 25
MAX_RECORDS = 2000


class FacilityInput(Strict):
    facility_id: LocalId = Field(..., description="Your own ID, or a port's hub code such as PRT-013")
    location: LocationReference | None = Field(None, description="Not needed for a commercial port given by its code")


class SuppliedOption(Strict):
    """Hours and price you already know for one record and facility; no route is calculated for it."""
    facility_id: LocalId
    hours: float = Field(..., strict=True, ge=0, le=2000)
    cost_inr_per_tonne: float | None = Field(None, strict=True, ge=0, le=1e9, description="Only with cost_basis supplied")


class RecordInput(Strict):
    record_id: LocalId
    location: LocationReference | None = None
    weight: float = Field(1.0, strict=True, gt=0, le=1e12)
    assigned_facility_id: LocalId | None = None
    permitted_facility_ids: list[LocalId] | None = Field(
        None, min_length=1, description="All facilities if omitted; without a location, or with cost_basis supplied, those with an option")
    options: list[SuppliedOption] | None = Field(None, min_length=1)


class FacilityClosed(Strict):
    type: Literal["facility_closed"]
    facility_id: LocalId


class _RoadEvent(Strict):
    graph_fingerprint: str = Field(..., min_length=64, max_length=64, description="Of the network the sections were listed from")
    section_ids: list[str] = Field(..., min_length=1, max_length=200)


class RoadClosed(_RoadEvent):
    type: Literal["road_closed"]


class RoadSlowed(_RoadEvent):
    type: Literal["road_slowed"]
    speed_factor: float = Field(..., strict=True, gt=0, lt=1)


class OnwardService(Strict):
    """What you assume happens after the terminal. Without it only distances and times are compared."""
    destination: str = Field(..., min_length=2, max_length=100)
    truck_rate_inr_per_tonne_km: float = Field(4.20, strict=True, gt=0, le=1000)
    note: Note

    @field_validator("note")
    @classmethod
    def _dated(cls, value: str) -> str:
        if not dated(value):
            raise ValueError("the note needs a date (YYYY-MM-DD)")
        return value


class TerminalOpened(Strict):
    type: Literal["terminal_opened"]
    terminal_id: LocalId
    location: LocationReference
    cargo: list[str] = Field(..., min_length=1, max_length=20)
    direction: Literal["loading", "unloading", "both"] = "both"
    access: Literal["public", "restricted"] = "public"
    handling_inr_per_tonne: float | None = Field(None, strict=True, ge=0, le=1e6)
    onward_service: OnwardService | None = None
    existing: list[FacilityInput] | None = Field(
        None, min_length=1, max_length=MAX_FACILITIES, description="Terminals used today; the listed freight terminals if omitted")


class ExpresswayOpened(Strict):
    type: Literal["expressway_opened"]
    name: str = Field("Proposed road", min_length=1, max_length=100)
    alignment: list[tuple[float, float]] = Field(..., min_length=2, max_length=2000, description="[longitude, latitude] pairs in order")
    interchanges: list[tuple[float, float]] = Field(..., min_length=2, max_length=100, description="[longitude, latitude] of every access point")
    speed_kmh: float = Field(..., strict=True, gt=0, le=150)
    allowed_vehicles: list[VehicleType] | None = Field(None, min_length=1)
    toll_inr_per_km: float | None = Field(None, strict=True, ge=0, le=1000, description="Per truck; leave out if unknown")


ResilienceEvent = Annotated[FacilityClosed | RoadClosed | RoadSlowed | TerminalOpened | ExpresswayOpened, Field(discriminator="type")]


class ResilienceScenario(Strict):
    case_id: LocalId
    event: ResilienceEvent


class ResiliencePlanRequest(Strict):
    """One event per case, each compared with the same baseline: a saved study, your own records, or every district."""
    baseline_run: SavedRun | None = Field(None, description="A saved freight or warehouse run")
    baseline_run_case_id: LocalId | None = None
    facilities: list[FacilityInput] = Field(default_factory=list, max_length=MAX_FACILITIES)
    records: list[RecordInput] = Field(default_factory=list, max_length=MAX_RECORDS)
    all_districts: bool = Field(False, strict=True, description="Use every current district as a record of weight 1")
    weight_unit: Literal["tonnes_per_month", "orders_per_month", "customers", "residents_proxy", "districts"] = "tonnes_per_month"
    allocation_basis: Literal["observed", "user_assigned", "model_selected"] = "model_selected"
    adaptation: Literal["fixed", "best_permitted"] = "best_permitted"
    objective: Literal["transit_time", "generalised_cost"] = "transit_time"
    cost_basis: Literal["none", "road_model", "supplied"] = "none"
    custom_parameters: RateOverrides = Field(default_factory=RateOverrides)
    rate_note: Note | None = None
    cargo: str = Field("general", min_length=1, max_length=60)
    max_hours: float | None = Field(None, strict=True, gt=0, le=2000)
    vehicle_type: VehicleType = VehicleType.MAV_20T
    scenarios: list[ResilienceScenario] = Field(..., min_length=1, max_length=MAX_SCENARIOS)

    @model_validator(mode="after")
    def _consistent(self):
        unique_cases([s.case_id for s in self.scenarios])
        sources = [self.baseline_run is not None, bool(self.records), self.all_districts]
        if sum(sources) != 1:
            raise ValueError("give exactly one baseline: baseline_run, records or all_districts")
        for name, ids in (("facility_id", [f.facility_id for f in self.facilities]), ("record_id", [r.record_id for r in self.records])):
            if len(set(ids)) != len(ids):
                raise ValueError(f"{name} must be unique")
        if self.baseline_run is None:
            if self.objective == "generalised_cost" and self.cost_basis == "none":
                raise ValueError("cost_basis is required for the generalised_cost objective")
            if not self.facilities and any(s.event.type != "terminal_opened" for s in self.scenarios):
                raise ValueError("facilities are required unless every case opens a terminal")
        elif self.facilities:
            raise ValueError("facilities come from the saved run; leave them out")
        if (self.custom_parameters.given() or self.cost_basis == "supplied") and not (self.rate_note and dated(self.rate_note)):
            raise ValueError("rate_note with a date (YYYY-MM-DD) is required for your own rates")
        if self.all_districts:
            self.weight_unit = "districts"
        return self


class RoadSectionsRequest(Strict):
    """Which road sections to list: around one place, or along the modelled route between two."""
    near: LocationReference | None = None
    radius_km: float = Field(2.0, strict=True, gt=0, le=25)
    origin: LocationReference | None = None
    destination: LocationReference | None = None
    limit: int = Field(100, strict=True, ge=1, le=500)

    @model_validator(mode="after")
    def _one_way(self):
        if (self.near is None) == (self.origin is None and self.destination is None) or (self.origin is None) != (self.destination is None):
            raise ValueError("give either near, or both origin and destination")
        return self


# --------------------------------------------------------------------------- #
# 4.0 · Private network planning
# --------------------------------------------------------------------------- #

OPTIMISED = "optimised"
MAX_SHIPMENTS = 2000
MAX_NODES = 200
MAX_WAREHOUSES = 25
MAX_LANES = 5000
MAX_PATHS = 20_000
CHARGES = ("linehaul", "fuel", "tolls", "loading", "unloading", "handling", "insurance", "taxes", "inventory_time")
NODE_KINDS = ("source", "warehouse", "customer", "port")
SITE_STATUSES = ("existing", "candidate", "required_new", "excluded")
LANE_MODES = ("road", "rail", "dfc", "waterway", "sea", "air")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Cargo = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
_Positive = Annotated[float, Field(strict=True, gt=0, le=1e12)]
_Amount = Annotated[float, Field(strict=True, ge=0, le=1e12)]


class NetworkStudy(Strict):
    """One calendar month in INR. Every scenario inherits these values unless it changes them."""
    period: str = Field(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    assessment_date: date
    currency: Literal["INR"] = "INR"
    cost_basis: Literal["quoted", "generalised"]
    max_new_sites: int = Field(..., strict=True, ge=0, le=MAX_WAREHOUSES)
    allow_split: bool = Field(..., strict=True)
    require_full_service: bool = Field(True, strict=True)
    fixed_budget_inr_month: _Amount | None = None
    accept_expired_rates: bool = Field(False, strict=True, description="You reviewed the rates that ran out before the assessment date")
    accept_assumed_services: bool = Field(False, strict=True, description="You reviewed the lanes whose service is not confirmed")


class NetworkNode(Strict):
    node_id: LocalId
    kind: Literal["source", "warehouse", "customer", "port"]
    location: LocationReference


class NetworkWarehouse(Strict):
    node_id: LocalId
    status: Literal["existing", "candidate", "required_new", "excluded"]
    capacity_tonnes: _Positive
    fixed_inr_month: _Amount
    handling_inr_tonne: _Amount
    handling_hours: _Amount


class NetworkShipment(Strict):
    shipment_id: LocalId
    origin_id: LocalId
    destination_id: LocalId
    cargo: Cargo
    tonnes: _Positive
    max_hours: _Positive
    baseline_path_id: LocalId
    actual_total_inr: _Amount | None = None


class NetworkLane(Strict):
    lane_id: LocalId
    from_id: LocalId
    to_id: LocalId
    mode: Literal["road", "rail", "dfc", "waterway", "sea", "air"]
    cargo: Cargo
    capacity_tonnes: _Positive
    unit_cost_inr_tonne: _Amount
    hours: _Amount
    rate_source: Text
    rate_date: date
    included_charges: list[Literal["linehaul", "fuel", "tolls", "loading", "unloading", "handling", "insurance", "taxes", "inventory_time"]] = Field(
        ..., min_length=1)
    valid_until: date | None = None
    service: Literal["confirmed", "assumed"] | None = Field(None, description="Road counts as confirmed and other modes as assumed if omitted")


class NetworkPath(Strict):
    path_id: LocalId
    first_lane_id: LocalId
    second_lane_id: LocalId | None = None


class NetworkAlternative(Strict):
    shipment_id: LocalId
    port_node_id: LocalId


class CloseChange(Strict):
    """A lane, warehouse or port that cannot be used in this case."""
    type: Literal["close"]
    table: Literal["lanes", "nodes"]
    id: LocalId


class SetChange(Strict):
    """One new value for one row, or for the study when ``id`` is left out."""
    type: Literal["set"]
    table: Literal["lanes", "warehouses", "shipments", "study"]
    id: LocalId | None = None
    field: Literal["unit_cost_inr_tonne", "hours", "capacity_tonnes", "status", "fixed_inr_month", "handling_inr_tonne", "handling_hours",
                   "max_hours", "max_new_sites", "allow_split", "require_full_service", "fixed_budget_inr_month"]
    value: float | int | bool | str | None


class ScaleChange(Strict):
    """The same factor for every row of a table, or for the lanes of one mode."""
    type: Literal["scale"]
    table: Literal["lanes", "warehouses", "shipments"]
    field: Literal["unit_cost_inr_tonne", "hours", "capacity_tonnes", "fixed_inr_month", "handling_inr_tonne", "max_hours"]
    factor: float = Field(..., strict=True, gt=0, le=100)
    mode: Literal["road", "rail", "dfc", "waterway", "sea", "air"] | None = None


NetworkChange = Annotated[CloseChange | SetChange | ScaleChange, Field(discriminator="type")]


class NetworkScenario(Strict):
    case_id: LocalId
    changes: list[NetworkChange] = Field(..., min_length=1, max_length=200)
    note: Note | None = Field(None, description="Where a changed lane price or time comes from")


class NetworkPlanRequest(Strict):
    study: NetworkStudy
    nodes: list[NetworkNode] = Field(..., min_length=2, max_length=MAX_NODES)
    warehouses: list[NetworkWarehouse] = Field(default_factory=list, max_length=MAX_WAREHOUSES)
    shipments: list[NetworkShipment] = Field(..., min_length=1, max_length=MAX_SHIPMENTS)
    lanes: list[NetworkLane] = Field(..., min_length=1, max_length=MAX_LANES)
    paths: list[NetworkPath] = Field(..., min_length=1, max_length=MAX_PATHS)
    alternatives: list[NetworkAlternative] = Field(default_factory=list, max_length=MAX_SHIPMENTS * 5)
    scenarios: list[NetworkScenario] = Field(default_factory=list, max_length=MAX_SCENARIOS)
    compare_without_sites: list[LocalId] = Field(default_factory=list, max_length=5, description="Also solve the plan without each of these sites")
    solver_seconds: float = Field(120.0, strict=True, gt=0, le=3600, description="Time limit for each case")

    @model_validator(mode="after")
    def _cases(self):
        ids = [s.case_id for s in self.scenarios]
        unique_cases(ids)
        if OPTIMISED in {i.casefold() for i in ids}:
            raise ValueError("case_id 'optimised' is reserved")
        return self


# --------------------------------------------------------------------------- #
# Files that come in and go out
# --------------------------------------------------------------------------- #


class PlacesPreviewRequest(Strict):
    """The text of one CSV file. Its content is sent, never a path."""
    kind: Literal["sites", "demand", "facilities", "records"]
    content: str = Field(..., description="CSV text with a header line")
    mapping: dict[str, str] = Field(default_factory=dict, description='Column of the file that holds a field, e.g. {"weight": "MT per month"}')


class NetworkFilesRequest(Strict):
    """The texts of study.json and the CSV files of a network study, by file name."""
    files: dict[str, str]
    mapping: dict[str, dict[str, str]] = Field(default_factory=dict, description="Column names by file and field")
    scenarios: list[Any] = Field(default_factory=list, max_length=MAX_SCENARIOS, description="As in a network plan request")
    compare_without_sites: list[Any] = Field(default_factory=list, max_length=5)
    solver_seconds: float = Field(120.0, strict=True, gt=0, le=3600)


class ExportRequest(Strict):
    """A study to take away: a saved run, or a request with its result."""
    kind: Literal["private", "shared"] = Field(..., description="private has every input; shared only measures without names, places or rates")
    format: Literal["zip", "page", "map"] = Field("zip", description="All files as a ZIP archive, just the page to read and print, or the maps of a private study as JSON")
    run: SavedRun | None = None
    request: dict[str, Any] | None = None
    result: PlanningResult | None = None

    @model_validator(mode="after")
    def _one_study(self):
        if (self.run is None) == (self.request is None or self.result is None) or (self.run is not None and (self.request or self.result)):
            raise ValueError("give either run, or request and result")
        if self.format == "map" and self.kind == "shared":
            raise ValueError("a map names every place, so it cannot be shared; ask for kind private")
        return self
