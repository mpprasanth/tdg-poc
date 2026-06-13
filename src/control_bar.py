from __future__ import annotations
import os
import sys

from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QPushButton, QSlider, QLabel, QFrame, QSizePolicy,
)
from PySide6.QtCore import Qt, Signal, Slot, QSize
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics, QBrush

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import theme


# ── legend swatch painter ────────────────────────────────────────────────────

class _LegendWidget(QWidget):
    """Paints small line/ring swatches followed by text labels."""

    _ITEMS: list[tuple[str, str, str]] = [
        ("Planned", theme.COLOR_LOCAL_UP,    "dash"),
        ("Up",      theme.COLOR_LOCAL_UP,    "solid"),
        ("Down",    theme.COLOR_LOCAL_DOWN,  "solid"),
        ("Express", theme.COLOR_EXPRESS_UP,  "solid"),
        ("Now",     theme.COLOR_NOW,         "vline"),
        ("Meet",    theme.COLOR_NOW,         "ring"),
    ]
    _SW = 18   # swatch width (px)
    _GAP = 4   # swatch → text gap
    _SEP = 10  # item → item gap

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._font = QFont("Segoe UI", 9)
        fm = QFontMetrics(self._font)
        self._th = fm.height()
        self._widths = [self._SW + self._GAP + fm.horizontalAdvance(lbl)
                        for lbl, _, _ in self._ITEMS]
        total = sum(self._widths) + self._SEP * (len(self._ITEMS) - 1)
        self._w = total
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

    def sizeHint(self) -> QSize:
        return QSize(self._w, 20)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(self._font)

        cy = self.height() // 2
        x = 0

        for idx, (lbl, hex_col, style) in enumerate(self._ITEMS):
            col = QColor(hex_col)
            sw = self._SW

            if style == "dash":
                pen = QPen(col, 1.5, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.drawLine(x, cy, x + sw, cy)
            elif style == "solid":
                pen = QPen(col, 2.5, Qt.PenStyle.SolidLine)
                p.setPen(pen)
                p.drawLine(x, cy, x + sw, cy)
            elif style == "vline":
                pen = QPen(col, 2.5, Qt.PenStyle.SolidLine)
                p.setPen(pen)
                p.drawLine(x + sw // 2, cy - 7, x + sw // 2, cy + 7)
            elif style == "ring":
                pen = QPen(col, 1.5)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                r = 4
                cx_ = x + sw // 2
                p.drawEllipse(cx_ - r, cy - r, 2 * r, 2 * r)

            p.setPen(QColor(theme.TEXT_SECONDARY))
            p.drawText(x + sw + self._GAP, cy + self._th // 3, lbl)

            x += self._widths[idx] + self._SEP

        p.end()


# ── control bar ──────────────────────────────────────────────────────────────

_BAR_CSS = f"""
QWidget#ControlBar {{
    background-color: {theme.SURFACE};
    border-bottom: 1px solid {theme.BORDER};
}}
QPushButton {{
    background-color: {theme.PANEL};
    color: {theme.TEXT_PRIMARY};
    border: 1px solid {theme.BORDER};
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 12px;
    min-height: 26px;
}}
QPushButton:hover  {{ background-color: {theme.BORDER}; }}
QPushButton:pressed {{ background-color: {theme.ACCENT}; color: #000; }}
QLabel {{
    color: {theme.TEXT_SECONDARY};
    font-size: 11px;
    background: transparent;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {theme.BORDER};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {theme.ACCENT};
    border: none;
    width: 12px; height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}
QSlider::sub-page:horizontal {{
    background: {theme.ACCENT};
    border-radius: 2px;
}}
"""


class ControlBar(QWidget):
    """Horizontal strip with playback controls, speed, zoom, and legend."""

    play_pause_toggled = Signal(bool)   # True = now playing
    speed_changed      = Signal(float)  # 1–12
    fit_all_clicked    = Signal()
    zoom_in_clicked    = Signal()
    zoom_out_clicked   = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ControlBar")
        self._playing = True
        self._build_ui()
        self.setFixedHeight(46)
        self.setStyleSheet(_BAR_CSS)

    # ── build ─────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(6)

        # play / pause
        self._btn_play = QPushButton("⏸")
        self._btn_play.setFixedSize(34, 30)
        self._btn_play.setToolTip("Pause / resume time (Space)")
        self._btn_play.clicked.connect(self._toggle_play)
        row.addWidget(self._btn_play)

        row.addWidget(_vsep())

        # speed label + slider + readout
        row.addWidget(_lbl("Speed"))
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(1, 12)
        self._slider.setValue(4)
        self._slider.setFixedWidth(110)
        self._slider.setToolTip("Simulation playback speed (1× – 12×)")
        self._slider.valueChanged.connect(self._on_speed)
        row.addWidget(self._slider)

        self._lbl_speed = QLabel("×4")
        self._lbl_speed.setFixedWidth(26)
        self._lbl_speed.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._lbl_speed.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-size: 11px; background: transparent;")
        row.addWidget(self._lbl_speed)

        row.addWidget(_vsep())

        # fit / zoom
        btn_fit = QPushButton("⊡ Fit")
        btn_fit.setFixedHeight(30)
        btn_fit.setToolTip("Fit entire timetable in view")
        btn_fit.clicked.connect(self.fit_all_clicked)
        row.addWidget(btn_fit)

        btn_zi = QPushButton("+")
        btn_zi.setFixedSize(30, 30)
        btn_zi.setToolTip("Zoom in")
        btn_zi.clicked.connect(self.zoom_in_clicked)
        row.addWidget(btn_zi)

        btn_zo = QPushButton("−")
        btn_zo.setFixedSize(30, 30)
        btn_zo.setToolTip("Zoom out")
        btn_zo.clicked.connect(self.zoom_out_clicked)
        row.addWidget(btn_zo)

        row.addWidget(_vsep())

        # legend
        row.addWidget(_LegendWidget())

        # right-side: sim time + running count
        row.addStretch()
        row.addWidget(_vsep())

        self._lbl_time = QLabel("--:--")
        tf = QFont("Consolas", 15, QFont.Weight.Bold)
        tf.setStyleHint(QFont.StyleHint.Monospace)
        self._lbl_time.setFont(tf)
        self._lbl_time.setStyleSheet(f"color: {theme.ACCENT}; background: transparent;")
        self._lbl_time.setFixedWidth(60)
        self._lbl_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._lbl_time)

        self._lbl_running = QLabel("0 running")
        self._lbl_running.setFixedWidth(68)
        row.addWidget(self._lbl_running)

    # ── slots ─────────────────────────────────────────────────────────────────

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self._btn_play.setText("▶" if not self._playing else "⏸")
        self.play_pause_toggled.emit(self._playing)

    def _on_speed(self, val: int) -> None:
        self._lbl_speed.setText(f"×{val}")
        self.speed_changed.emit(float(val))

    @Slot(str, int)
    def update_display(self, time_str: str, running: int) -> None:
        self._lbl_time.setText(time_str)
        self._lbl_running.setText(f"{running} running")

    # ── properties ────────────────────────────────────────────────────────────

    @property
    def speed(self) -> float:
        return float(self._slider.value())

    @property
    def playing(self) -> bool:
        return self._playing


# ── helpers ──────────────────────────────────────────────────────────────────

def _vsep() -> QFrame:
    sep = QFrame()
    sep.setFrameShape(QFrame.Shape.VLine)
    sep.setStyleSheet(f"color: {theme.BORDER}; background: {theme.BORDER};")
    sep.setFixedWidth(1)
    return sep


def _lbl(text: str) -> QLabel:
    l = QLabel(text)
    l.setStyleSheet(f"color: {theme.TEXT_SECONDARY}; font-size: 11px; background: transparent;")
    return l
