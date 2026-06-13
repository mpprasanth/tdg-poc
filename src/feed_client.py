from __future__ import annotations

import json
import logging
import socket
import threading
import time

from PySide6.QtCore import QObject, Signal, Slot

log = logging.getLogger(__name__)

_HOST = "127.0.0.1"
_PORT = 9000
_RETRY_DELAY = 2.0   # seconds between reconnect attempts
_SOCK_TIMEOUT = 1.0  # socket read timeout so we can check _running regularly


class FeedClient(QObject):
    """
    Reads newline-delimited JSON from a TCP feed server in its own QThread.

    The feedMessage signal is emitted for every parsed line.  Because this
    object is moved to a worker thread, Qt automatically queues the signal
    delivery to any slot in a different thread — main-thread slots are safe
    to connect directly.

    Thread safety
    ─────────────
    live_state is written from the worker thread and read from any thread.
    A threading.Lock guards all accesses so callers see a consistent dict.
    """

    feedMessage: Signal = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._running: bool = True
        self._lock = threading.Lock()
        self._live: dict[str, dict] = {}

    # ── public API ────────────────────────────────────────────────────────────

    @property
    def live_state(self) -> dict[str, dict]:
        """Snapshot of the latest known state for every train."""
        with self._lock:
            return dict(self._live)

    def stop(self) -> None:
        """Signal the worker loop to exit on its next timeout cycle (~1 s)."""
        self._running = False

    # ── thread entry point ────────────────────────────────────────────────────

    @Slot()
    def run(self) -> None:
        """
        Called via QThread.started.  Loops forever: connect → read → retry.
        A ConnectionRefusedError (simulator not running) is treated as
        temporary; the loop sleeps _RETRY_DELAY seconds then tries again.
        """
        while self._running:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(_SOCK_TIMEOUT)
                sock.connect((_HOST, _PORT))
                log.info("Feed connected to %s:%d", _HOST, _PORT)
                self._read_loop(sock)
            except ConnectionRefusedError:
                log.debug("Feed server not available, retry in %.0fs", _RETRY_DELAY)
            except OSError as exc:
                log.warning("Feed socket error: %s", exc)
            finally:
                try:
                    sock.close()
                except OSError:
                    pass

            if self._running:
                # Sleep in short steps so stop() is noticed quickly
                deadline = time.monotonic() + _RETRY_DELAY
                while self._running and time.monotonic() < deadline:
                    time.sleep(0.1)

        log.info("FeedClient stopped")

    # ── private ───────────────────────────────────────────────────────────────

    def _read_loop(self, sock: socket.socket) -> None:
        buf = ""
        while self._running:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue   # check _running and wait for more data
            except OSError:
                break      # connection dropped

            if not chunk:
                log.info("Feed server closed connection")
                break

            buf += chunk.decode("utf-8", errors="replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.strip()
                if line:
                    self._process(line)

    def _process(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            log.warning("Malformed JSON from feed: %s  (%.60r)", exc, line)
            return

        self._apply_to_live_state(msg)
        self.feedMessage.emit(msg)   # queued across thread boundary automatically

    def _apply_to_live_state(self, msg: dict) -> None:
        sim_time = msg.get("sim_time", "")
        with self._lock:
            if msg.get("type") == "snapshot":
                for t in msg.get("trains", []):
                    self._live[t["id"]] = {
                        "delay_seconds": t["delay_seconds"],
                        "distance_km":   t["distance_km"],
                        "status":        t["status"],
                        "sim_time":      sim_time,
                    }
            elif msg.get("type") == "update":
                tid = msg.get("train_id")
                if tid:
                    self._live[tid] = {
                        "delay_seconds": msg["delay_seconds"],
                        "distance_km":   msg["distance_km"],
                        "status":        msg["status"],
                        "sim_time":      sim_time,
                    }
