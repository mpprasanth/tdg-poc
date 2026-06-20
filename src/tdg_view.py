from __future__ import annotations
import os
import sys

from PySide6.QtWidgets import QGraphicsView, QGraphicsItem
from PySide6.QtCore import Qt, QPointF, QRectF, QRect, QTimer
from PySide6.QtGui import (
    QPainter, QColor, QFont, QFontMetrics, QWheelEvent, QMouseEvent,
)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import theme
from src.tdg_scene import TDGScene

_LABEL_X    = 5       # left offset for station name labels (viewport px)
_MIN_TICK_GAP = 32    # min viewport px between time-tick labels before skipping


class TDGView(QGraphicsView):

    def __init__(self, scene: TDGScene, parent=None) -> None:
        super().__init__(scene, parent)
        self._tdg = scene
        self._panning = False
        self._pan_last = QPointF()
        self._fit_mode = True          # re-fit on resize until user zooms
        self._live_state: dict = {}    # shadow of MainWindow's live_state for tooltips

        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
        )
        self.setBackgroundBrush(QColor(theme.BACKGROUND))
        self.setFrameStyle(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        # enable hover tracking so mouseMoveEvent fires without a button held
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    # ── public API ───────────────────────────────────────────────────────────

    def fit_content(self) -> None:
        self.fitInView(self._tdg.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_fit_mode(self, on: bool) -> None:
        self._fit_mode = on
        if on:
            self.fit_content()

    def swap_scene(self, scene: TDGScene) -> None:
        """Replace the scene (hot-reload) and re-fit."""
        self._tdg = scene
        self.setScene(scene)
        self.set_fit_mode(True)

    def zoom_step(self, factor: float) -> None:
        """Zoom in (factor > 1) or out (factor < 1) around the viewport centre."""
        self._fit_mode = False
        centre = self.mapToScene(self.viewport().rect().center())
        self.scale(factor, factor)
        after = self.mapToScene(self.viewport().rect().center())
        d = after - centre
        self.translate(d.x(), d.y())

    def update_live(self, live_state: dict, sim_now_secs: float) -> int:
        """Called ~30 fps from MainWindow._tick().  Returns running-train count."""
        self._live_state = live_state
        running = self._tdg.update_live(live_state, sim_now_secs)
        if not self._panning:
            self._scroll_now_to_70pct(self._tdg.secs_to_sx(sim_now_secs))
        self.viewport().update()
        return running

    # ── auto-scroll ──────────────────────────────────────────────────────────

    def _scroll_now_to_70pct(self, sx_now: float) -> None:
        vp_w = self.viewport().width()
        target_vp_x = vp_w * 0.70
        now_vp_x = self.mapFromScene(QPointF(sx_now, 0.0)).x()
        delta = int(now_vp_x - target_vp_x)
        if abs(delta) > 1:
            hsb = self.horizontalScrollBar()
            hsb.setValue(hsb.value() + delta)

    # ── tooltip ───────────────────────────────────────────────────────────────

    def _tooltip_for_train(self, train_id: str) -> str:
        from PySide6.QtWidgets import QToolTip

        state = self._live_state.get(train_id)
        train = next((t for t in self._tdg.timetable.trains if t.id == train_id), None)
        if train is None or state is None:
            return ""

        delay = float(state.get("delay_seconds", 0.0))
        status = str(state.get("status", "?"))
        km     = float(state.get("distance_km") or 0.0)

        if delay >= 1.0:
            m = int(delay) // 60
            s = int(delay) % 60
            delay_str = f"+{m}:{s:02d}"
        else:
            delay_str = "on time"

        nearest = self._tdg.nearest_node_name(km)
        cat = f"{train.direction} {train.category}"

        return (
            f"<b>{train.label}</b>&nbsp;&nbsp;<span style='color:{theme.TEXT_SECONDARY}'>{cat}</span><br>"
            f"Delay:&nbsp; <b>{delay_str}</b><br>"
            f"Status: {status}<br>"
            f"Near:&nbsp;&nbsp; {nearest}"
        )

    def _update_tooltip(self, vp_pos, global_pos) -> None:
        from PySide6.QtWidgets import QToolTip

        scene_pos = self.mapToScene(vp_pos)
        scale = self.transform().m11()
        threshold = 8.0 / scale if scale > 0 else 8.0

        # 1. Head dot / ring hit (z ≥ 5) → live-state tooltip
        item = self.itemAt(vp_pos)
        if item is not None and item.data(0) and item.zValue() >= 5:
            tid = item.data(0)
            text = self._tooltip_for_train(tid)
            if text:
                QToolTip.showText(global_pos, text, self, QRect(), 10000)
                return

        # 2. Proximity to planned or actual lines → line tooltip
        result = self._tdg.nearest_line_at(scene_pos, threshold)
        if result is not None:
            text = self._tdg.build_line_tooltip(scene_pos, result[0], result[1])
            QToolTip.showText(global_pos, text, self, QRect(), 10000)
        else:
            QToolTip.hideText()

    # ── zoom (wheel toward cursor) ────────────────────────────────────────────

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._fit_mode = False
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        cursor_before = self.mapToScene(event.position().toPoint())
        self.scale(factor, factor)
        cursor_after = self.mapToScene(event.position().toPoint())
        d = cursor_after - cursor_before
        self.translate(d.x(), d.y())

    # ── pan (left-drag) ───────────────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._panning = True
            self._pan_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            d = event.position() - self._pan_last
            self._pan_last = event.position()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - int(d.x())
            )
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - int(d.y())
            )
            event.accept()
        else:
            self._update_tooltip(
                event.position().toPoint(),
                event.globalPosition().toPoint(),
            )
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._panning:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    # ── resize (re-fit if fit_mode is on) ────────────────────────────────────

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit_mode:
            QTimer.singleShot(0, self.fit_content)

    # ── viewport-pinned overlays ──────────────────────────────────────────────

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawForeground(painter, rect)

        painter.save()
        painter.resetTransform()   # (0,0) = viewport top-left

        vp_w = self.viewport().width()
        vp_h = self.viewport().height()

        font = QFont("Segoe UI", 9)
        painter.setFont(font)
        fm = QFontMetrics(font)
        text_h = fm.height()

        bg_color = QColor(theme.BACKGROUND); bg_color.setAlphaF(0.88)
        primary   = QColor(theme.TEXT_PRIMARY)
        secondary = QColor(theme.TEXT_SECONDARY)

        # ── node labels pinned to left edge ─────────────────────────────────
        for node in self._tdg.network.nodes:
            y_s = self._tdg.node_y_scene[node.id]
            y_v = self.mapFromScene(QPointF(0.0, y_s)).y()

            if y_v < -text_h or y_v > vp_h + text_h:
                continue

            text = node.name
            tw = fm.horizontalAdvance(text)
            baseline = int(y_v) + text_h // 4

            painter.fillRect(1, baseline - text_h + 2, tw + 8, text_h + 1, bg_color)
            painter.setPen(primary)
            painter.drawText(_LABEL_X, baseline, text)

        # ── time labels pinned to bottom edge ────────────────────────────────
        bottom_baseline = vp_h - 5
        prev_right = -9999

        for label, x_s in self._tdg.time_ticks_x:
            x_v = self.mapFromScene(QPointF(x_s, 0.0)).x()
            if x_v < -40 or x_v > vp_w + 40:
                continue

            tw = fm.horizontalAdvance(label)
            x_text = int(x_v) - tw // 2

            if x_text < prev_right + _MIN_TICK_GAP:
                continue
            prev_right = x_text + tw

            painter.fillRect(x_text - 2, bottom_baseline - text_h, tw + 4, text_h + 3, bg_color)
            painter.setPen(secondary)
            painter.drawText(x_text, bottom_baseline, label)

        painter.restore()
