"""Freight cost and port gravity simulation (logic in server/services/freight.py)."""
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from server.dependencies import DataStore, get_data_store
from server.models.phase1 import LocationReference
from server.models.schemas import (
    CostParametersOverride, FreightCostSimulationRequest, FreightCostSimulationResponse,
    HubOptimizationRequest, PortGravitySimulationRequest, PortMarketShareItem,
)
from server.services import freight, hub_optimizer

router = APIRouter(prefix="/simulate", tags=["Freight Simulation & Optimization"])


class ODFreightCostRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    origin: LocationReference
    destination: LocationReference
    payload_tons: float = Field(20.0, gt=0)
    custom_parameters: Optional[CostParametersOverride] = None


@router.post("/freight-cost", response_model=FreightCostSimulationResponse)
def simulate_freight_cost(req: FreightCostSimulationRequest, store: DataStore = Depends(get_data_store)):
    """Simulate end-to-end freight cost (Road vs Rail vs DFC) for any district with custom economic parameters."""
    return freight.simulate_freight_cost(req, store)


@router.post("/freight-cost/od")
def simulate_od_freight_cost(req: ODFreightCostRequest, store: DataStore = Depends(get_data_store)):
    """Simulate Road vs Conventional Rail vs DFC freight cost between any two routable Indian locations."""
    params = req.custom_parameters.model_dump(mode="python") if req.custom_parameters is not None else None
    return freight.simulate_od_freight_cost(
        origin=req.origin.model_dump(mode="python"),
        destination=req.destination.model_dump(mode="python"),
        payload_tons=req.payload_tons,
        custom_parameters=params,
        store=store,
    )


@router.post("/port-gravity", response_model=List[PortMarketShareItem])
def simulate_port_gravity(req: PortGravitySimulationRequest, store: DataStore = Depends(get_data_store)):
    """Simulate national port market contestability and captured hinterland population under custom parameters."""
    return freight.simulate_port_gravity(req, store)


@router.post("/hub-locations")
def optimize_hub_locations(req: HubOptimizationRequest, store: DataStore = Depends(get_data_store)):
    """Select well-placed warehouse/DC sites over India's National Highway graph (greedy + Teitz-Bart: a good set, not a proven best one)."""
    return hub_optimizer.optimize_hub_locations(store, **req.model_dump(mode="python"))
