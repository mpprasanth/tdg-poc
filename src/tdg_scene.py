from __future__ import annotations
import os
import sys
from typing import Optional

from PySide6.QtWidgets import QGraphicsScene, QGraphicsPathItem, QGraphicsLineItem, QGraphicsEllipseItem
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QPen, QColor, QPainterPath, QBrush

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src.model import Timetable, time_str_to_seconds
from src import theme

PIXELS_PER_MINUTE: float = 8.0
PIXELS_PER_KM: float = 11.0

_HEAD_R: float = 6.0
_RING_R: float = 9.5
_MEET_R: float = 5.0
_DATA_TRAIN_ID = 0   # QGraphicsItem.data() key for train id


def _abs_secs(time_str: str) -> int:
    h, m, s = time_str.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def _seg_intersect(
    p1: QPointF, p2: QPointF, p3: QPointF, p4: QPointF
) -> Optional[QPointF]:
    dx12 = p2.x() - p1.x(); dy12 = p2.y() - p1.y()
    dx34 = p4.x() - p3.x(); dy34 = p4.y() - p3.y()
    denom = dx12 * dy34 - dy12 * dx34
    if abs(denom) < 1e-9:
        return None
    dx13 = p3.x() - p1.x(); dy13 = p3.y() - p1.y()
    t = (dx13 * dy34 - dy13 * dx34) / denom
    u = (dx13 * dy12 - dy13 * dx12) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return QPointF(p1.x() + t * dx12, p1.y() + t * dy12)
    return None


def _polyline_intersects(pts1: list[QPointF], pts2: list[QPointF]) -> list[QPointF]:
    result: list[QPointF] = []
    for i in range(len(pts1) - 1):
        for j in range(len(pts2) - 1):
            pt = _seg_intersect(pts1[i], pts1[i + 1], pts2[j], pts2[j + 1])
            if pt is not None:
                result.append(pt)
    return result


def _clip_at_x(pts: list[QPointF], x_max: float) -> list[QPointF]:
    result: list[QPointF] = []
    for i, p in enumerate(pts):
        if p.x() <= x_max:
            result.append(p)
        else:
            if i > 0 and pts[i - 1].x() < x_max:
                prev = pts[i - 1]
                t = (x_max - prev.x()) / (p.x() - prev.x())
                result.append(QPointF(x_max, prev.y() + t * (p.y() - prev.y())))
            break
    return result


def _pt_seg_dist2(p: QPointF, a: QPointF, b: QPointF) -> float:
    """Squared distance from point p to segment a-b."""
    dx = b.x() - a.x(); dy = b.y() - a.y()
    if dx == 0.0 and dy == 0.0:
        return (p.x() - a.x()) ** 2 + (p.y() - a.y()) ** 2
    t = max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / (dx * dx + dy * dy)))
    rx = a.x() + t * dx - p.x(); ry = a.y() + t * dy - p.y()
    return rx * rx + ry * ry


class TDGScene(QGraphicsScene):
    """
    Scene coordinate system
    ────────────────────────
    x = (abs_seconds - base_secs) * PIXELS_PER_MINUTE / 60
    y = distance_km * PIXELS_PER_KM   (0 = top station)
    """

    def __init__(self, timetable: Timetable) -> None:
        super().__init__()
        self.timetable = timetable
        self.station_map = {s.id: s for s in timetable.section.stations}
        self._base_secs: int = _abs_secs(timetable.section.base_time)

        self.station_y_scene: dict[str, float] = {}
        self.time_ticks_x: list[tuple[str, float]] = []

        self._train_wps: dict[str, list[tuple[float, float]]] = {}
        self._train_planned_pts: dict[str, list[QPointF]] = {}

        self._y_min: float = 0.0
        self._y_max: float = 0.0

        # dynamic items
        self._now_line: Optional[QGraphicsLineItem] = None
        self._actual_paths: dict[str, QGraphicsPathItem] = {}
        self._head_items: dict[str, tuple[QGraphicsEllipseItem, QGraphicsEllipseItem]] = {}

        # last-computed actual polyline points (used for tooltip proximity)
        self._actual_pts: dict[str, list[QPointF]] = {}

        self._build()
        self._precompute_meets()
        self._create_live_items()

    # ── coordinate helpers ───────────────────────────────────────────────────

    def secs_to_sx(self, abs_secs: float) -> float:
        return (abs_secs - self._base_secs) * PIXELS_PER_MINUTE / 60.0

    def sx(self, time_str: str) -> float:
        return time_str_to_seconds(time_str, self.timetable.section.base_time) * PIXELS_PER_MINUTE / 60.0

    def sy(self, distance_km: float) -> float:
        return distance_km * PIXELS_PER_KM

    def _interpolate_km(self, train_id: str, eff_secs: float) -> float:
        wps = self._train_wps[train_id]
        if eff_secs <= wps[0][0]:
            return wps[0][1]
        if eff_secs >= wps[-1][0]:
            return wps[-1][1]
        for i in range(len(wps) - 1):
            t0, d0 = wps[i]; t1, d1 = wps[i + 1]
            if t0 <= eff_secs <= t1:
                frac = (eff_secs - t0) / (t1 - t0) if t1 > t0 else 1.0
                return d0 + frac * (d1 - d0)
        return wps[-1][1]

    # ── tooltip helpers ──────────────────────────────────────────────────────

    def nearest_station_name(self, km: float) -> str:
        stations = self.timetable.section.stations
        return min(stations, key=lambda s: abs(s.distance_km - km)).name

    def nearest_train_at(self, scene_pos: QPointF, threshold: float) -> Optional[str]:
        """
        Return train_id of the actual polyline nearest to scene_pos within
        threshold scene-units, or None.  Used as fallback when itemAt() misses.
        """
        best_tid: Optional[str] = None
        best_d2 = threshold * threshold
        for tid, pts in self._actual_pts.items():
            if len(pts) < 2:
                continue
            for i in range(len(pts) - 1):
                d2 = _pt_seg_dist2(scene_pos, pts[i], pts[i + 1])
                if d2 < best_d2:
                    best_d2 = d2
                    best_tid = tid
        return best_tid

    # ── static build ─────────────────────────────────────────────────────────

    def _build(self) -> None:
        tt = self.timetable
        sec = tt.section
        base_secs = self._base_secs

        all_elapsed = [
            _abs_secs(t) - base_secs
            for tr in tt.trains
            for s in tr.stops
            for t in (s.arr, s.dep)
            if t is not None
        ]
        t_max = int((max(all_elapsed) // 300 + 2) * 300)

        x_min = 0.0
        x_max = t_max * PIXELS_PER_MINUTE / 60.0
        self._y_min = self.sy(sec.stations[0].distance_km)
        self._y_max = self.sy(sec.stations[-1].distance_km)

        st_pen = QPen(QColor(theme.STATION_LINE)); st_pen.setWidthF(1.0); st_pen.setCosmetic(True)
        for station in sec.stations:
            y = self.sy(station.distance_km)
            self.station_y_scene[station.id] = y
            self.addLine(x_min, y, x_max, y, st_pen).setZValue(-2)

        minor_pen = QPen(QColor(theme.TIME_TICK)); minor_pen.setWidthF(1.0); minor_pen.setCosmetic(True)
        major_pen = QPen(QColor(theme.GRID_MAJOR)); major_pen.setWidthF(1.0); major_pen.setCosmetic(True)

        t = 0
        while t <= t_max:
            x = t * PIXELS_PER_MINUTE / 60.0
            pen = major_pen if t % 3600 == 0 else minor_pen
            self.addLine(x, self._y_min, x, self._y_max, pen).setZValue(-2)
            total = base_secs + t
            h = (total // 3600) % 24
            m = (total % 3600) // 60
            self.time_ticks_x.append((f"{h:02d}:{m:02d}", x))
            t += 300

        for train in tt.trains:
            self._add_planned_line(train)

        self.setSceneRect(-5.0, -15.0, x_max + 30.0, self._y_max + 40.0)

    def _add_planned_line(self, train) -> None:
        base_secs = self._base_secs
        points: list[QPointF] = []
        wps: list[tuple[float, float]] = []

        for stop in train.stops:
            station = self.station_map[stop.station_id]
            km = station.distance_km
            y = self.sy(km)

            for t_str in (stop.arr, stop.dep):
                if t_str is None:
                    continue
                abs_t = _abs_secs(t_str)
                x = (abs_t - base_secs) * PIXELS_PER_MINUTE / 60.0
                pt = QPointF(x, y)
                wp = (float(abs_t), km)
                if not points or points[-1].x() != pt.x() or points[-1].y() != pt.y():
                    points.append(pt)
                if not wps or wps[-1] != wp:
                    wps.append(wp)

        self._train_planned_pts[train.id] = points
        self._train_wps[train.id] = wps

        if len(points) < 2:
            return

        path = QPainterPath()
        path.moveTo(points[0])
        for pt in points[1:]:
            path.lineTo(pt)

        color = QColor(theme.train_color(train.direction, train.category))
        color.setAlphaF(0.45)
        pen = QPen(color); pen.setWidthF(1.5); pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        self.addPath(path, pen).setZValue(1)

    # ── meet / overtake rings (once) ─────────────────────────────────────────

    def _precompute_meets(self) -> None:
        meet_pen = QPen(QColor(theme.COLOR_NOW)); meet_pen.setWidthF(1.5); meet_pen.setCosmetic(True)
        no_brush = QBrush(Qt.BrushStyle.NoBrush)

        trains = self.timetable.trains
        for i in range(len(trains)):
            for j in range(i + 1, len(trains)):
                t1, t2 = trains[i], trains[j]
                if t1.direction == t2.direction and t1.category == t2.category:
                    continue
                pts1 = self._train_planned_pts.get(t1.id, [])
                pts2 = self._train_planned_pts.get(t2.id, [])
                if len(pts1) < 2 or len(pts2) < 2:
                    continue
                for pt in _polyline_intersects(pts1, pts2):
                    r = _MEET_R
                    self.addEllipse(
                        pt.x() - r, pt.y() - r, 2 * r, 2 * r, meet_pen, no_brush,
                    ).setZValue(4)

    # ── live items (once) ─────────────────────────────────────────────────────

    def _create_live_items(self) -> None:
        now_pen = QPen(QColor(theme.COLOR_NOW)); now_pen.setWidthF(2.0); now_pen.setCosmetic(True)
        self._now_line = self.addLine(0, self._y_min, 0, self._y_max, now_pen)
        self._now_line.setZValue(10)
        self._now_line.setVisible(False)

        no_brush = QBrush(Qt.BrushStyle.NoBrush)

        for train in self.timetable.trains:
            color = QColor(theme.train_color(train.direction, train.category))

            act_pen = QPen(color); act_pen.setWidthF(2.0); act_pen.setCosmetic(True)
            act = self.addPath(QPainterPath(), act_pen, no_brush)
            act.setZValue(3)
            act.setVisible(False)
            act.setData(_DATA_TRAIN_ID, train.id)   # for tooltip lookup
            self._actual_paths[train.id] = act

            ring_pen = QPen(QColor(theme.BACKGROUND)); ring_pen.setWidthF(2.5); ring_pen.setCosmetic(True)
            ring = self.addEllipse(0, 0, 2 * _RING_R, 2 * _RING_R, ring_pen, no_brush)
            ring.setZValue(5)
            ring.setVisible(False)
            ring.setData(_DATA_TRAIN_ID, train.id)

            dot = self.addEllipse(
                0, 0, 2 * _HEAD_R, 2 * _HEAD_R,
                QPen(Qt.PenStyle.NoPen), QBrush(color),
            )
            dot.setZValue(6)
            dot.setVisible(False)
            dot.setData(_DATA_TRAIN_ID, train.id)

            self._head_items[train.id] = (ring, dot)

    # ── live update (~30 fps) ────────────────────────────────────────────────

    def update_live(self, live_state: dict, sim_now_secs: float) -> int:
        """Mutate dynamic items; returns count of running trains."""
        sx_now = self.secs_to_sx(sim_now_secs)

        self._now_line.setLine(sx_now, self._y_min, sx_now, self._y_max)
        self._now_line.setVisible(True)

        running = 0

        for train in self.timetable.trains:
            state = live_state.get(train.id)
            ring, dot = self._head_items[train.id]

            if state is None:
                self._actual_paths[train.id].setVisible(False)
                ring.setVisible(False); dot.setVisible(False)
                self._actual_pts[train.id] = []
                continue

            delay = float(state.get("delay_seconds", 0.0))
            status = str(state.get("status", "scheduled"))
            dx = delay * PIXELS_PER_MINUTE / 60.0

            # actual polyline: planned shifted right by delay, clipped to NOW
            planned = self._train_planned_pts.get(train.id, [])
            if len(planned) >= 2:
                actual_pts = [QPointF(p.x() + dx, p.y()) for p in planned]
                clipped = _clip_at_x(actual_pts, sx_now)
                self._actual_pts[train.id] = clipped   # cache for tooltip
                if len(clipped) >= 2:
                    path = QPainterPath()
                    path.moveTo(clipped[0])
                    for p in clipped[1:]:
                        path.lineTo(p)
                    self._actual_paths[train.id].setPath(path)
                    self._actual_paths[train.id].setVisible(True)
                else:
                    self._actual_paths[train.id].setVisible(False)
            else:
                self._actual_pts[train.id] = []
                self._actual_paths[train.id].setVisible(False)

            if status == "running":
                running += 1
                km = state.get("distance_km")
                if km is None:
                    km = self._interpolate_km(train.id, sim_now_secs - delay)
                cx = sx_now; cy = self.sy(float(km))
                ring.setRect(cx - _RING_R, cy - _RING_R, 2 * _RING_R, 2 * _RING_R)
                dot.setRect(cx - _HEAD_R, cy - _HEAD_R, 2 * _HEAD_R, 2 * _HEAD_R)
                ring.setVisible(True); dot.setVisible(True)
            else:
                ring.setVisible(False); dot.setVisible(False)

        return running
