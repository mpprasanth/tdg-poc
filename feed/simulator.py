#!/usr/bin/env python3
"""
TDG feed simulator — standalone TCP server.

Loads data/timetable.json, runs a simulated clock starting at base_time,
and broadcasts a JSON snapshot every 500 ms to a connected client.

Usage:
    python feed/simulator.py [--speed SPEED] [--host HOST] [--port PORT]

    --speed   sim seconds per real second (default 4.0)
    --host    bind address (default 127.0.0.1)
    --port    TCP port      (default 9000)
"""
from __future__ import annotations

import argparse
import json
import random
import socket
import time
from pathlib import Path


# ── helpers ───────────────────────────────────────────────────────────────────

def _parse_t(s: str) -> int:
    """'HH:MM:SS' → absolute seconds."""
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


def _fmt_t(secs: float) -> str:
    """Absolute seconds → 'HH:MM:SS'."""
    s = int(secs) % 86400
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


# ── waypoint builder ──────────────────────────────────────────────────────────

def _build_waypoints(stops: list[dict], station_km: dict[str, float]) -> list[tuple[int, float]]:
    """
    Returns a sorted list of (abs_time_secs, distance_km) waypoints.

    For each stop we add:
      • arr point  (if arr is not None)
      • dep point  (if dep is not None AND different from arr — the dwell)
    Duplicate consecutive points are suppressed.
    """
    wps: list[tuple[int, float]] = []
    for stop in stops:
        km = station_km[stop["station_id"]]
        for key in ("arr", "dep"):
            t_str = stop.get(key)
            if t_str is None:
                continue
            pt = (_parse_t(t_str), km)
            if not wps or wps[-1] != pt:
                wps.append(pt)
    return wps


# ── position interpolation ────────────────────────────────────────────────────

def _position_at(wps: list[tuple[int, float]], eff_t: float) -> tuple[float, str]:
    """
    Interpolate distance_km at effective time eff_t.

    Returns (distance_km, status) where status is one of:
        'scheduled' — not yet at first waypoint
        'running'   — between first and last waypoint
        'arrived'   — past last waypoint
    """
    if not wps:
        return 0.0, "scheduled"

    if eff_t < wps[0][0]:
        return wps[0][1], "scheduled"

    if eff_t >= wps[-1][0]:
        return wps[-1][1], "arrived"

    # Walk segments; flat segments (same distance) represent dwells
    for i in range(len(wps) - 1):
        t0, d0 = wps[i]
        t1, d1 = wps[i + 1]
        if t0 <= eff_t <= t1:
            dt = t1 - t0
            frac = (eff_t - t0) / dt if dt > 0 else 1.0
            return d0 + frac * (d1 - d0), "running"

    return wps[-1][1], "arrived"


# ── delay model ───────────────────────────────────────────────────────────────

def _assign_delay_profiles(trains: list[dict]) -> dict[str, float]:
    """
    Returns {train_id: max_delay_seconds}.

    ~45 % of trains receive a delay that grows linearly from 0 at departure
    to max_delay at scheduled arrival.  Delay assignment is deterministic
    (seeded by train id) so the same run always produces the same profile.
    """
    profiles: dict[str, float] = {}
    for t in trains:
        rng = random.Random(t["id"])
        if rng.random() < 0.45:
            profiles[t["id"]] = float(rng.randint(45, 180))
        else:
            profiles[t["id"]] = 0.0
    return profiles


# ── simulation state ──────────────────────────────────────────────────────────

def _build_train_table(raw: dict) -> tuple[int, dict[str, dict]]:
    """
    Returns (base_time_secs, {train_id: train_record}).

    Each train_record has:
        waypoints   list of (abs_time, km)
        first_t     absolute seconds of first event
        last_t      absolute seconds of last event
        max_delay   float seconds
    """
    base_t = _parse_t(raw["section"]["base_time"])
    station_km = {s["id"]: s["distance_km"] for s in raw["section"]["stations"]}
    delay_profiles = _assign_delay_profiles(raw["trains"])

    table: dict[str, dict] = {}
    for t in raw["trains"]:
        wps = _build_waypoints(t["stops"], station_km)
        if len(wps) < 2:
            continue
        table[t["id"]] = {
            "id":        t["id"],
            "waypoints": wps,
            "first_t":   wps[0][0],
            "last_t":    wps[-1][0],
            "max_delay": delay_profiles[t["id"]],
        }
    return base_t, table


def _snapshot_trains(trains: dict[str, dict], sim_t: float) -> list[dict]:
    """
    Compute the state of every train visible at sim_t and return a list
    of train dicts for the snapshot payload.

    A train is included if it is scheduled/running or arrived within the
    last 3 minutes (so the front-end can animate it fading out).
    """
    entries: list[dict] = []
    for tr in trains.values():
        # Filter: not yet in view, or finished long ago
        if sim_t < tr["first_t"] - 180:   # more than 3 min before departure
            continue
        if sim_t > tr["last_t"] + 180:    # more than 3 min after arrival
            continue

        # Delay grows linearly from 0 at departure to max_delay at arrival
        journey = tr["last_t"] - tr["first_t"]
        if journey > 0 and tr["max_delay"] > 0:
            progress = max(0.0, min(1.0, (sim_t - tr["first_t"]) / journey))
            delay = tr["max_delay"] * progress
        else:
            delay = 0.0

        eff_t = sim_t - delay
        dist, status = _position_at(tr["waypoints"], eff_t)

        entries.append({
            "id":            tr["id"],
            "delay_seconds": round(delay, 1),
            "distance_km":   round(dist, 4),
            "status":        status,
        })
    return entries


# ── TCP server loop ───────────────────────────────────────────────────────────

def _serve(conn: socket.socket, base_t: int, trains: dict[str, dict], speed: float) -> None:
    """Drive one connected client until it disconnects."""
    tick = 0.5          # real seconds per iteration
    sim_step = tick * speed
    sim_t = float(base_t)
    msg_count = 0

    while True:
        t0 = time.monotonic()
        sim_t += sim_step

        active = _snapshot_trains(trains, sim_t)
        payload = json.dumps({
            "type":     "snapshot",
            "sim_time": _fmt_t(sim_t),
            "trains":   active,
        }) + "\n"

        conn.sendall(payload.encode("utf-8"))
        msg_count += 1

        elapsed = time.monotonic() - t0
        wait = tick - elapsed
        if wait > 0:
            time.sleep(wait)


def main() -> None:
    parser = argparse.ArgumentParser(description="TDG feed simulator")
    parser.add_argument("--speed", type=float, default=4.0,
                        help="simulation speed multiplier (default 4.0)")
    parser.add_argument("--host",  default="127.0.0.1")
    parser.add_argument("--port",  type=int, default=9000)
    args = parser.parse_args()

    # Resolve timetable path relative to this script's location
    timetable_path = Path(__file__).parent.parent / "data" / "timetable.json"
    with open(timetable_path, encoding="utf-8") as f:
        raw = json.load(f)

    base_t, trains = _build_train_table(raw)

    delayed = sum(1 for t in trains.values() if t["max_delay"] > 0)
    print(f"Loaded {len(trains)} trains  ({delayed} with delays)")
    print(f"Base time : {_fmt_t(base_t)}   Speed : {args.speed}x real-time")

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(1)
    print(f"Listening on {args.host}:{args.port}  (Ctrl-C to stop)\n")

    while True:
        conn, addr = server.accept()
        print(f"Client connected from {addr[0]}:{addr[1]}")
        try:
            _serve(conn, base_t, trains, args.speed)
        except (BrokenPipeError, ConnectionResetError):
            print("Client disconnected")
        except Exception as exc:
            print(f"Serve error: {exc}")
        finally:
            conn.close()


if __name__ == "__main__":
    main()
