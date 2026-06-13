from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Station:
    id: str
    name: str
    distance_km: float


@dataclass
class Stop:
    station_id: str
    arr: Optional[str]  # "HH:MM:SS" or None
    dep: Optional[str]  # "HH:MM:SS" or None


@dataclass
class Train:
    id: str
    label: str
    direction: str   # "up" | "down"
    category: str    # "local" | "express"
    stops: list[Stop] = field(default_factory=list)


@dataclass
class Section:
    name: str
    base_time: str   # "HH:MM:SS"
    stations: list[Station] = field(default_factory=list)


@dataclass
class Timetable:
    section: Section
    trains: list[Train] = field(default_factory=list)


def time_str_to_seconds(time_str: str, base_time: str) -> float:
    """Return elapsed seconds from base_time for a given HH:MM:SS string."""
    def parse(t: str) -> int:
        h, m, s = t.split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)
    return parse(time_str) - parse(base_time)


def load_timetable(path: str) -> Timetable:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    sec_raw = raw["section"]
    stations = [
        Station(id=s["id"], name=s["name"], distance_km=s["distance_km"])
        for s in sec_raw["stations"]
    ]
    section = Section(
        name=sec_raw["name"],
        base_time=sec_raw["base_time"],
        stations=stations,
    )

    trains: list[Train] = []
    for t in raw["trains"]:
        stops = [
            Stop(station_id=st["station_id"], arr=st["arr"], dep=st["dep"])
            for st in t["stops"]
        ]
        trains.append(Train(
            id=t["id"],
            label=t["label"],
            direction=t["direction"],
            category=t["category"],
            stops=stops,
        ))

    return Timetable(section=section, trains=trains)
