import logging
import sys
import os
import time

from PySide6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget
from PySide6.QtCore import QThread, QTimer, QFileSystemWatcher, Slot

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.theme import STYLESHEET
from src.model import load_timetable, time_str_to_seconds
from src.infra import InfrastructureSource, Network
from src.tdg_scene import TDGScene
from src.tdg_view import TDGView
from src.control_bar import ControlBar
from src.feed_client import FeedClient

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s  %(levelname)-7s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

_DATA_DIR    = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "data"))
NETWORK_PATH = os.path.join(_DATA_DIR, "network.json")
NODES_PATH   = os.path.join(_DATA_DIR, "nodes.json")
BLOCKS_PATH  = os.path.join(_DATA_DIR, "blocks.json")

_LOG_INTERVAL = 2.0
_ZOOM_STEP    = 1.30


class MainWindow(QMainWindow):
    def __init__(self, timetable, network: Network, infra_source: InfrastructureSource) -> None:
        super().__init__()
        self._network = network
        self._infra_source = infra_source
        self.setWindowTitle(f"TDG — {timetable.section.name}")
        self.resize(1280, 760)

        scene = TDGScene(timetable, network)
        self.view = TDGView(scene)
        self.ctrl = ControlBar()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.ctrl)
        layout.addWidget(self.view)
        self.setCentralWidget(central)

        self.statusBar().showMessage(
            f"Section: {timetable.section.name}  |  "
            f"Nodes: {len(network.nodes)}  |  "
            f"Blocks: {len(network.blocks)}  |  "
            f"Trains: {len(timetable.trains)}  |  "
            "Scroll to pan · Wheel to zoom · Hover a train for info"
        )

        # live state
        self._live_state: dict[str, dict] = {}
        self._sim_secs: float    = 0.0
        self._last_msg_real: float = 0.0
        self._speed_override: float = float(self.ctrl.speed)
        self._paused: bool = False

        self._last_log_t: float = 0.0
        self._msg_count: int    = 0

        # wire control bar
        self.ctrl.play_pause_toggled.connect(self._on_play_pause)
        self.ctrl.speed_changed.connect(self._on_speed_changed)
        self.ctrl.fit_all_clicked.connect(self._on_fit_all)
        self.ctrl.zoom_in_clicked.connect(lambda: self.view.zoom_step(_ZOOM_STEP))
        self.ctrl.zoom_out_clicked.connect(lambda: self.view.zoom_step(1.0 / _ZOOM_STEP))

        # ~30 fps animation timer
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        # wire infrastructure hot-reload
        infra_source.infrastructureChanged.connect(self._on_infra_changed)

        self._setup_feed()
        self._setup_file_watcher()

    # ── animation tick ────────────────────────────────────────────────────────

    @Slot()
    def _tick(self) -> None:
        if self._paused or self._last_msg_real <= 0.0:
            return
        elapsed = min(time.monotonic() - self._last_msg_real, 5.0)
        sim_now = self._sim_secs + elapsed * self._speed_override

        running = self.view.update_live(self._live_state, sim_now)

        total = int(sim_now) % 86400
        time_str = f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
        self.ctrl.update_display(time_str, running)

    # ── control bar handlers ──────────────────────────────────────────────────

    @Slot(bool)
    def _on_play_pause(self, playing: bool) -> None:
        self._paused = not playing
        if playing and self._last_msg_real > 0.0:
            self._last_msg_real = time.monotonic()

    @Slot(float)
    def _on_speed_changed(self, speed: float) -> None:
        self._speed_override = speed

    @Slot()
    def _on_fit_all(self) -> None:
        self.view.set_fit_mode(True)

    # ── infrastructure hot-reload ────────────────────────────────────────────

    @Slot(object)
    def _on_infra_changed(self, network: Network) -> None:
        self._network = network
        self.view.scene().rebuild_infra(network)
        log.info(
            "Infrastructure hot-reloaded — %d nodes, %d blocks",
            len(network.nodes), len(network.blocks),
        )
        self.statusBar().showMessage(
            f"Infrastructure reloaded — {len(network.nodes)} nodes, "
            f"{len(network.blocks)} blocks"
        )

    # ── timetable hot-reload ─────────────────────────────────────────────────

    def _setup_file_watcher(self) -> None:
        watched = [NETWORK_PATH, NODES_PATH, BLOCKS_PATH]
        self._watcher = QFileSystemWatcher(watched, self)
        self._watcher.fileChanged.connect(self._on_file_changed)

    @Slot(str)
    def _on_file_changed(self, path: str) -> None:
        if path not in self._watcher.files():
            self._watcher.addPath(path)
        if path == NETWORK_PATH:
            QTimer.singleShot(100, lambda: self._reload_timetable(path))
        else:
            QTimer.singleShot(100, self._infra_source.reload)

    def _reload_timetable(self, path: str) -> None:
        try:
            tt = load_timetable(path)
        except Exception as exc:
            log.warning("Timetable hot-reload failed: %s", exc)
            return
        old_scene = self.view.scene()
        self.view.swap_scene(TDGScene(tt, self._network))
        if old_scene:
            old_scene.deleteLater()
        n = len(tt.trains)
        log.info("Timetable hot-reloaded — %d trains", n)
        self.statusBar().showMessage(
            f"Timetable reloaded — {n} trains  |  "
            "Hover a train for info"
        )

    # ── feed wiring ───────────────────────────────────────────────────────────

    def _setup_feed(self) -> None:
        self._feed_thread = QThread(self)
        self._feed_client = FeedClient()
        self._feed_client.moveToThread(self._feed_thread)

        self._feed_thread.started.connect(self._feed_client.run)
        self._feed_client.feedMessage.connect(self._on_feed_message)
        self._feed_thread.finished.connect(self._feed_client.deleteLater)

        self._feed_thread.start()
        log.info("Feed thread started (app works without simulator)")

    # ── feed message handler (main thread) ────────────────────────────────────

    @Slot(dict)
    def _on_feed_message(self, msg: dict) -> None:
        self._msg_count += 1

        sim_time_str = msg.get("sim_time", "")
        if sim_time_str:
            try:
                h, m, s = sim_time_str.split(":")
                new_secs = int(h) * 3600 + int(m) * 60 + int(s)
                now_real = time.monotonic()
                self._sim_secs      = float(new_secs)
                self._last_msg_real = now_real
            except (ValueError, AttributeError):
                pass

        if msg.get("type") == "snapshot":
            self._live_state = {t["id"]: t for t in msg.get("trains", [])}
        elif msg.get("type") == "update":
            tid = msg.get("train_id")
            if tid:
                self._live_state[tid] = {
                    "delay_seconds": msg.get("delay_seconds", 0),
                    "distance_km":   msg.get("distance_km", 0),
                    "status":        msg.get("status", "scheduled"),
                }

        now = time.monotonic()
        if now - self._last_log_t >= _LOG_INTERVAL:
            self._last_log_t = now
            sim_time = msg.get("sim_time", "?")
            if msg.get("type") == "snapshot":
                trains    = msg.get("trains", [])
                n_running = sum(1 for t in trains if t["status"] == "running")
                n_delayed = sum(1 for t in trains if t["delay_seconds"] > 0)
                log.info(
                    "Feed snapshot  sim_time=%-8s  trains=%d  "
                    "running=%d  delayed=%d  (total msgs=%d)",
                    sim_time, len(trains), n_running, n_delayed, self._msg_count,
                )
            elif msg.get("type") == "update":
                log.info(
                    "Feed update    sim_time=%-8s  train=%s  "
                    "delay=%.0fs  dist=%.1f km  status=%s",
                    sim_time, msg.get("train_id"),
                    msg.get("delay_seconds", 0), msg.get("distance_km", 0),
                    msg.get("status"),
                )

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def closeEvent(self, event) -> None:
        self._timer.stop()
        log.info("Shutting down feed thread …")
        self._feed_client.stop()
        self._feed_thread.quit()
        self._feed_thread.wait(3000)
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.view.fit_content)


def main():
    infra_source = InfrastructureSource(NODES_PATH, BLOCKS_PATH)
    network = infra_source.load()
    timetable = load_timetable(NETWORK_PATH)

    sec = timetable.section
    base = sec.base_time
    print(f"\nSection : {sec.name}")
    print(f"Base time: {base}")
    print(f"Nodes ({len(network.nodes)}):")
    for n in network.nodes:
        print(f"  {n.id:5s}  {n.name:<20s}  {n.distance_km:5.1f} km  capacity={n.capacity}")
    print(f"\nBlocks ({len(network.blocks)}):")
    for (sid, eid), b in network.blocks.items():
        print(f"  {b.label}  capacity={b.capacity}")

    print(f"\nTrains ({len(timetable.trains)}):")
    for tr in timetable.trains:
        first = next((s.dep or s.arr for s in tr.stops if s.dep or s.arr), "?")
        last  = next((s.arr or s.dep for s in reversed(tr.stops) if s.arr or s.dep), "?")
        elapsed = time_str_to_seconds(last, base) - time_str_to_seconds(first, base)
        print(f"  {tr.label:6s} {tr.direction:4s} {tr.category:7s}  "
              f"{first} -> {last}  ({elapsed//60:.0f} min, {len(tr.stops)} stops)")

    # quick smoke-test of locate()
    print("\nlocate() smoke test:")
    for km in (0.0, 2.0, 4.0, 12.0, 16.0, 36.0, 40.0):
        loc = network.locate(km)
        print(f"  {km:5.1f} km -> {loc}")
    print()

    app = QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)

    window = MainWindow(timetable, network, infra_source)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
