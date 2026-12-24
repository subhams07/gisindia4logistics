"""Freight cost and port gravity simulation (logic in server/services/freight.py)."""
from typing import List

from fastapi import APIRouter, Depends

from server.dependencies import DataStore, get_data_store
from server.models.schemas import (
    FreightCostSimulationRequest, FreightCostSimulationResponse, PortGravitySimulationRequest, PortMarketShareItem,
)
from server.services import freight

router = APIRouter(prefix="/simulate", tags=["Freight Simulation & Optimization"])


@router.post("/freight-cost", response_model=FreightCostSimulationResponse)
def simulate_freight_cost(req: FreightCostSimulationRequest, store: DataStore = Depends(get_data_store)):
    """Simulate end-to-end freight cost (Road vs Rail vs DFC) for any district with custom economic parameters."""
    return freight.simulate_freight_cost(req, store)


@router.post("/port-gravity", response_model=List[PortMarketShareItem])
def simulate_port_gravity(req: PortGravitySimulationRequest, store: DataStore = Depends(get_data_store)):
    """Simulate national port market contestability and captured hinterland population under custom parameters."""
    return freight.simulate_port_gravity(req, store)
