# TDG — Train Time–Distance Graph

A live, animated railway stringline (time–distance) diagram built with Python and PySide6.
Planned journeys are drawn as dashed lines; as the simulation runs the actual track
(shifted by delay) grows in real time, head dots follow each train, and the NOW line
sweeps across the chart.

---

## Requirements

- Python 3.10 or newer
- PySide6 (Qt 6 bindings) — the only runtime dependency

---

## Setup (Windows PowerShell)

```powershell
# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt
```

> **Every new terminal** that runs part of this project must activate the venv first:
> ```powershell
> .\.venv\Scripts\Activate.ps1
> ```

---

## Running

You need **two terminals**, both with the venv activated.

**Terminal 1 — feed simulator**

```powershell
python feed\simulator.py --speed 4
```

`--speed` sets simulation seconds per real second (default `4.0`).
The simulator listens on `127.0.0.1:9000` and broadcasts a JSON snapshot every 500 ms.

**Terminal 2 — viewer**

```powershell
python -m src.main
```

The viewer starts and connects to the simulator automatically.
It also works without the simulator (planned lines are visible; live elements appear
once a feed is connected).

---

## Controls

| Control | Action |
|---|---|
| **⏸ / ▶** button | Pause / resume the local clock |
| **Speed slider** (1–12) | Display playback speed multiplier |
| **⊡ Fit** | Fit the entire timetable into the viewport |
| **+  −** | Zoom in / out around the viewport centre |
| **Wheel** | Zoom toward the cursor |
| **Left-drag** | Pan |
| **Hover** a train line or dot | Tooltip: label, delay, status, nearest station |

The chart auto-scrolls horizontally to keep the NOW line at ~70 % of the viewport width.
After a manual zoom (wheel) the "re-fit on resize" behaviour is suspended until **Fit** is
clicked again.

---

## File structure

```
tdg-poc/
  data/
    timetable.json        planned timetable (hot-reloadable — see below)
  feed/
    simulator.py          standalone NDJSON feed producer
  src/
    control_bar.py        top control strip (play/pause, speed, zoom, legend)
    feed_client.py        TCP reader in a QThread; emits feedMessage(dict)
    main.py               QApplication, MainWindow, file-watcher
    model.py              dataclasses + JSON loader
    tdg_scene.py          QGraphicsScene: static planned lines + live items
    tdg_view.py           QGraphicsView: pan/zoom/scroll/tooltip
    theme.py              dark control-room colour palette + Qt stylesheet
  requirements.txt
```

---

## JSON contracts

### 1 — Planned timetable: `data/timetable.json`

Loaded once at startup (and again on hot-reload).

```jsonc
{
  "section": {
    "name":      "string",          // display name of the line
    "base_time": "HH:MM:SS",        // wall-clock time at scene x = 0
    "stations": [
      {
        "id":          "string",    // unique key, referenced by stop.station_id
        "name":        "string",    // display label
        "distance_km": 0.0          // distance from the first station
      }
      // ordered from distance_km = 0 upward; determines the y-axis
    ]
  },
  "trains": [
    {
      "id":        "string",        // unique key, matched by the live feed
      "label":     "string",        // short display code shown in tooltips
      "direction": "up" | "down",
      "category":  "local" | "express",
      "stops": [
        {
          "station_id": "string",   // must match a section.stations[].id
          "arr": "HH:MM:SS" | null, // null at the origin terminus
          "dep": "HH:MM:SS" | null  // null at the destination terminus
        }
        // in journey order; at least 2 stops required
      ]
    }
  ]
}
```

**Constraints the app relies on:**

- `stations` must be ordered by `distance_km` ascending; the first is plotted at y = 0.
- `base_time` anchors the x-axis: a stop time of `base_time` maps to x = 0.
- Stop times may extend past midnight (`base_time` + elapsed seconds, not calendar-wrapped).
- `train.id` is the join key between the timetable and the live feed.

---

### 2 — Live feed: NDJSON on TCP port 9000

The feed is **newline-delimited JSON** (one JSON object per line, `\n`-terminated) sent
over a plain TCP connection. The client (`FeedClient`) reconnects automatically if the
server closes the connection.

Two message types are defined.

#### `snapshot` — full state of all active trains

Sent by the simulator every 500 ms (real time). Replace your entire live-state cache with
the contents of `trains`.

```jsonc
{
  "type":     "snapshot",
  "sim_time": "HH:MM:SS",   // current simulation wall-clock time
  "trains": [
    {
      "id":             "string",                         // matches timetable train.id
      "delay_seconds":  0.0,                              // positive = late
      "distance_km":    0.0,                              // current position on the line
      "status":         "scheduled" | "running" | "arrived"
    }
    // only trains within 3 min of their scheduled window are included
  ]
}
```

#### `update` — single-train differential update (optional)

Use for high-frequency position updates without resending the full train list.
The receiver merges the payload into its live-state cache for the named train.

```jsonc
{
  "type":          "update",
  "sim_time":      "HH:MM:SS",
  "train_id":      "string",
  "delay_seconds": 0.0,
  "distance_km":   0.0,
  "status":        "scheduled" | "running" | "arrived"
}
```

**Field semantics:**

| Field | Unit | Notes |
|---|---|---|
| `sim_time` | `HH:MM:SS` | Used to drive the NOW line and the clock readout |
| `delay_seconds` | seconds | The viewer shifts the actual polyline right by this amount |
| `distance_km` | km | Position along the line; used for the head dot y-coordinate |
| `status` | enum | `running` trains get a head dot; others are hidden |

A producer may send only `snapshot` messages, only `update` messages, or a mix.
The viewer handles both independently.

---

## Connecting a real feed

`feed/simulator.py` is just **one producer** of the NDJSON contract above.
To drive the viewer from a real Train Management System or GTFS-RT source, write a
thin adapter that:

1. Connects to (or polls) your customer's data source.
2. Translates each position report into either a `snapshot` or an `update` message.
3. Opens a TCP server on `127.0.0.1:9000` (or reconfigure `_HOST` / `_PORT` in
   `src/feed_client.py`) and streams newline-terminated JSON to the viewer.

**No UI changes are needed.** The viewer only knows about the NDJSON contract; it is
agnostic to whether the producer is a simulator, a GTFS-RT bridge, a TMS WebSocket
relay, or a file replay.

### Typical adapter skeleton

```python
import json, socket, time

server = socket.socket(); server.bind(("127.0.0.1", 9000)); server.listen(1)
conn, _ = server.accept()

while True:
    trains = fetch_from_tms()          # your integration here
    msg = {
        "type":     "snapshot",
        "sim_time": current_hhmms(),
        "trains": [
            {
                "id":            t.trip_id,
                "delay_seconds": t.delay,
                "distance_km":   t.km_from_origin,
                "status":        t.status,   # "scheduled" | "running" | "arrived"
            }
            for t in trains
        ],
    }
    conn.sendall((json.dumps(msg) + "\n").encode())
    time.sleep(0.5)
```

### GTFS-RT mapping notes

| GTFS-RT field | Feed field |
|---|---|
| `VehiclePosition.current_status` | `status` (`IN_TRANSIT_TO` → `running`, etc.) |
| `TripUpdate.StopTimeUpdate.departure.delay` | `delay_seconds` |
| Interpolated from shape + `current_stop_sequence` | `distance_km` |
| `header.timestamp` | `sim_time` |

---

## Hot-reloading the timetable

The viewer watches `data/timetable.json` with `QFileSystemWatcher`.
**Save the file while the app is running** and the planned lines will redraw within ~100 ms
without restarting.

This works with any editor that writes the file in place or replaces it atomically
(VS Code, Notepad++, vim, etc.).  The watcher re-subscribes automatically if the file
is replaced rather than modified in place.

To load a different timetable file, point `DATA_PATH` in `src/main.py` at it, or
pass the path as a command-line argument (not yet wired, but `load_timetable(path)`
accepts any path).
