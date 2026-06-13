"""Dark control-room colour palette for TDG."""

BACKGROUND       = "#0d0f14"
SURFACE          = "#161921"
PANEL            = "#1e2230"
BORDER           = "#2a2f3e"
TEXT_PRIMARY     = "#e8eaf0"
TEXT_SECONDARY   = "#8a90a0"
ACCENT           = "#4fc3f7"

# Train category colours  (up=blue, down=coral, express=teal)
COLOR_LOCAL_UP     = "#64b5f6"   # blue
COLOR_LOCAL_DOWN   = "#ff8a65"   # coral
COLOR_EXPRESS_UP   = "#4db6ac"   # teal
COLOR_EXPRESS_DOWN = "#80cbc4"   # lighter teal
COLOR_NOW          = "#ffb300"   # amber – real-time track

# Grid / axis colours
GRID_MAJOR       = "#2a2f3e"
GRID_MINOR       = "#1a1f2a"
STATION_LINE     = "#3a4055"
TIME_TICK        = "#3a4055"

# Qt stylesheet for the main window
STYLESHEET = f"""
QMainWindow, QWidget {{
    background-color: {BACKGROUND};
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}}
QMenuBar {{
    background-color: {SURFACE};
    color: {TEXT_PRIMARY};
    border-bottom: 1px solid {BORDER};
}}
QMenuBar::item:selected {{
    background-color: {PANEL};
}}
QStatusBar {{
    background-color: {SURFACE};
    color: {TEXT_SECONDARY};
    border-top: 1px solid {BORDER};
}}
QScrollBar:vertical, QScrollBar:horizontal {{
    background: {SURFACE};
    width: 8px;
    height: 8px;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {BORDER};
    border-radius: 4px;
}}
QToolTip {{
    background-color: {PANEL};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    padding: 5px 8px;
    font-size: 11px;
    border-radius: 4px;
}}
"""


def train_color(direction: str, category: str) -> str:
    if category == "express":
        return COLOR_EXPRESS_UP if direction == "up" else COLOR_EXPRESS_DOWN
    return COLOR_LOCAL_UP if direction == "up" else COLOR_LOCAL_DOWN
