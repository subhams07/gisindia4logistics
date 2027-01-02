"""What every planning study shares: run IDs, provenance, warnings, progress with cancellation, and the envelope."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import date
import functools
import json
import math
from pathlib import Path
import threading
from typing import Any
import uuid

from pydantic import BaseModel, ValidationError

from server.models.insight_vocabulary import ToolInputError, input_problems, schema_words
from server.models.planning import PlanningCase, PlanningResult, PlanningWarning
from server.services.exceptions import GISIndia4LogisticsError

# Codes of the known messages, so that a client can match on them. Text belongs to the place that raises the warning.
BOUNDARY_NOTE = "Indicative boundaries, not an authoritative Survey of India certification."


class StudyCancelled(GISIndia4LogisticsError):
    """The person stopped the study; nothing was saved."""


@contextmanager
def as_saved() -> Iterator[None]:
    """For whatever reads a saved study. Its rows and totals are free tables, so a field can be missing from a file that somebody changed."""
    try:
        yield
    except (ToolInputError, GISIndia4LogisticsError):
        raise
    except (ArithmeticError, AttributeError, LookupError, RuntimeError, StopIteration, TypeError, ValueError):
        raise ToolInputError("This saved study is damaged or was changed. Run the study again.") from None


class Progress:
    """Reports ``(stage, done, total)`` and stops the study at the next step after ``cancel()``."""

    def __init__(self, report: Callable[[str, int, int], None] | None = None):
        self._report = report
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def step(self, stage: str, done: int, total: int) -> None:
        if self.cancelled:
            raise StudyCancelled("The study was cancelled.")
        if self._report is not None:
            self._report(stage, done, total)


def validated(model: type[BaseModel], request: Any) -> Any:
    """The request as a fresh instance; its fields are named in the error, its values never are."""
    if isinstance(request, BaseModel):
        request = request.model_dump(mode="python", exclude_unset=True, warnings=False)
    try:
        return model.model_validate(request)
    except ValidationError as error:
        raise ToolInputError(explain(error, model)) from None


@functools.lru_cache(maxsize=32)
def _vocabulary(model: type[BaseModel]) -> frozenset[str]:
    return schema_words(model.model_json_schema())


def explain(error: ValidationError, model: type[BaseModel], limit: int = 8) -> str:
    """Field paths and rules of a validation error, without any of the input."""
    return "Request input is invalid. " + input_problems(error, _vocabulary(model), limit)


def warning(code: str, message: str, effect: str, check: str, *, case_id: str | None = None,
            row_id: str | None = None) -> PlanningWarning:
    return PlanningWarning(code=code, message=message, effect=effect, check=check, case_id=case_id, row_id=row_id)


def finite(value: Any) -> float | None:
    """A Python float, or None for a missing or non-finite value. Never zero in place of a gap."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def quantity(value: float) -> str:
    """A quantity as it was entered: no exponent, nothing cut off, and no rounding noise."""
    return f"{value:,.15g}"


def rupees_apart(gap: float) -> str:
    """The size of a difference in price. Below one rupee the paise count, and a difference is never shown as none."""
    size = abs(gap)
    return "₹0" if size == 0 else "less than ₹0.01" if size < 0.01 else f"₹{size:.2f}" if size < 1 else f"₹{size:,.0f}"


def delta(scenario: float | None, baseline: float | None) -> dict[str, float | None]:
    """Scenario minus baseline; the percentage is null for a zero or missing baseline."""
    if scenario is None or baseline is None:
        return {"absolute": None, "percent": None}
    change = scenario - baseline
    return {"absolute": change, "percent": 100.0 * change / baseline if baseline else None}


@functools.lru_cache(maxsize=4)
def _stage4_manifest(path: str, mtime_ns: int) -> dict[str, Any]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stage4_run(store) -> str | None:
    """The ID of the published Stage 4 run whose tables a study read."""
    path = Path(store.data_dir) / "analysis" / "producer_manifest.json"
    return _stage4_manifest(str(path), path.stat().st_mtime_ns).get("run_id") if path.is_file() else None


def overall(statuses: Iterable[str]) -> str:
    """``complete`` when every case is, ``unavailable`` when none could be evaluated."""
    seen = set(statuses)
    if seen == {"complete"}:
        return "complete"
    return "unavailable" if seen <= {"unavailable"} else "partial"


def envelope(operation: str, store, *, inputs: dict[str, Any], cases: list[PlanningCase], provenance: dict[str, Any],
             warnings: Iterable[PlanningWarning] = (), limitations: Iterable[str] = (), status: str | None = None) -> PlanningResult:
    from server.services import routing_facade

    metadata = routing_facade.metadata_for_store(store)
    metadata = metadata.model_copy(update={"limitations": [*metadata.limitations, *limitations]})
    return PlanningResult(
        operation=operation, run_id=uuid.uuid4().hex, status=status or overall(c.status for c in cases), metadata=metadata,
        provenance={"reference_date": date.today().isoformat(), **provenance},
        inputs=inputs, cases=cases, warnings=list(warnings),
    )
