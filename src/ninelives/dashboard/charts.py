"""The graphs of the Grafana board, for the dashboard page.

The board file says what to draw, so the two always show the same thing.
"""

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2

SPAN_SECONDS = 15 * 60
STEP_SECONDS = 5


class ChartsUnavailable(Exception):
    """Prometheus did not answer."""


@dataclass(frozen=True)
class Series:
    label: str
    color: str
    values: list[float | None]  # One per step. None where nothing was measured.


@dataclass(frozen=True)
class Chart:
    title: str
    about: str
    unit: str
    stacked: bool
    series: list[Series]


@dataclass(frozen=True)
class Charts:
    start: int
    step: int
    charts: list[Chart]


class ChartReader:
    def __init__(self, prometheus: httpx2.Client, board: Path, clock: Callable[[], float]) -> None:
        self._prometheus = prometheus
        panels = json.loads(board.read_text(encoding="utf-8"))["panels"]
        self._panels = [panel for panel in panels if panel["type"] == "timeseries"]
        self._clock = clock

    def read(self) -> Charts:
        # Whole steps, so that the points do not wander from one look to the next.
        end = int(self._clock()) // STEP_SECONDS * STEP_SECONDS
        start = end - SPAN_SECONDS
        return Charts(start, STEP_SECONDS, [self._chart(p, start, end) for p in self._panels])

    def _chart(self, panel: dict[str, Any], start: int, end: int) -> Chart:
        fields = panel["fieldConfig"]
        colors = {
            override["matcher"]["options"]: override["properties"][0]["value"]["fixedColor"]
            for override in fields["overrides"]
        }
        return Chart(
            title=panel["title"],
            about=panel["description"],
            unit=fields["defaults"]["unit"],
            stacked=fields["defaults"]["custom"]["stacking"]["mode"] == "normal",
            series=[
                Series(
                    target["legendFormat"],
                    colors[target["legendFormat"]],
                    self._values(target["expr"], start, end),
                )
                for target in panel["targets"]
            ],
        )

    def _values(self, query: str, start: int, end: int) -> list[float | None]:
        ask: dict[str, str | int] = {
            "query": query,
            "start": start,
            "end": end,
            "step": STEP_SECONDS,
        }
        try:
            answer = self._prometheus.get("/api/v1/query_range", params=ask)
            answer.raise_for_status()
        except httpx2.HTTPError as error:
            raise ChartsUnavailable(f"Prometheus does not answer: {error}") from error
        values: list[float | None] = [None] * ((end - start) // STEP_SECONDS + 1)
        for line in answer.json()["data"]["result"][:1]:
            for time, value in line["values"]:
                number = float(value)
                if math.isfinite(number):
                    values[(int(time) - start) // STEP_SECONDS] = number
        return values
