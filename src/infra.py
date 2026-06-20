from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, Signal


@dataclass
class Node:
    id: str
    name: str
    distance_km: float
    capacity: int


@dataclass
class Block:
    start_node_id: str
    end_node_id: str
    capacity: int
    label: str  # "<start name> – <end name>", set by loader


@dataclass
class Location:
    kind: str       # "node" | "block"
    capacity: int
    id: str = ""    # node only
    name: str = ""  # node only
    label: str = "" # block only


class Network:
    """Infrastructure model: nodes ordered by distance + blocks keyed by (start, end)."""

    def __init__(self, nodes: list[Node], blocks: dict[tuple[str, str], Block]) -> None:
        self.nodes: list[Node] = sorted(nodes, key=lambda n: n.distance_km)
        self.blocks: dict[tuple[str, str], Block] = blocks
        self._node_map: dict[str, Node] = {n.id: n for n in self.nodes}

    def node(self, node_id: str) -> Optional[Node]:
        return self._node_map.get(node_id)

    def locate(self, distance_km: float, tol: float = 0.05) -> Optional[Location]:
        """Return the infrastructure element at distance_km, or None if out of range."""
        if not self.nodes:
            return None
        if distance_km < self.nodes[0].distance_km - tol:
            return None
        if distance_km > self.nodes[-1].distance_km + tol:
            return None

        for n in self.nodes:
            if abs(n.distance_km - distance_km) <= tol:
                return Location(kind="node", id=n.id, name=n.name, capacity=n.capacity)

        for i in range(len(self.nodes) - 1):
            n1, n2 = self.nodes[i], self.nodes[i + 1]
            if n1.distance_km < distance_km < n2.distance_km:
                block = self.blocks.get((n1.id, n2.id))
                if block:
                    return Location(kind="block", label=block.label, capacity=block.capacity)

        return None


def _load_network(nodes_path: str, blocks_path: str) -> Network:
    with open(nodes_path, encoding="utf-8") as f:
        nodes_raw = json.load(f)["nodes"]
    with open(blocks_path, encoding="utf-8") as f:
        blocks_raw = json.load(f)["blocks"]

    nodes = [
        Node(id=n["id"], name=n["name"], distance_km=n["distance_km"], capacity=n["capacity"])
        for n in nodes_raw
    ]
    node_map = {n.id: n for n in nodes}
    sorted_nodes = sorted(nodes, key=lambda n: n.distance_km)

    adjacent_pairs = {
        (sorted_nodes[i].id, sorted_nodes[i + 1].id)
        for i in range(len(sorted_nodes) - 1)
    }

    blocks: dict[tuple[str, str], Block] = {}
    for b in blocks_raw:
        sid, eid = b["start_node_id"], b["end_node_id"]
        if sid not in node_map:
            raise ValueError(f"Block references unknown node: {sid!r}")
        if eid not in node_map:
            raise ValueError(f"Block references unknown node: {eid!r}")
        if (sid, eid) not in adjacent_pairs:
            raise ValueError(
                f"Block ({sid!r}, {eid!r}) does not connect adjacent nodes by distance"
            )
        label = f"{node_map[sid].name} – {node_map[eid].name}"
        blocks[(sid, eid)] = Block(
            start_node_id=sid, end_node_id=eid, capacity=b["capacity"], label=label
        )

    return Network(nodes=nodes, blocks=blocks)


class InfrastructureSource(QObject):
    """Loads nodes.json + blocks.json; emits infrastructureChanged on reload."""

    infrastructureChanged: Signal = Signal(object)  # payload: Network

    def __init__(self, nodes_path: str, blocks_path: str, parent=None) -> None:
        super().__init__(parent)
        self._nodes_path = nodes_path
        self._blocks_path = blocks_path

    def load(self) -> Network:
        """Initial synchronous load — does not emit signal."""
        return _load_network(self._nodes_path, self._blocks_path)

    def reload(self) -> None:
        """Re-read JSON and emit infrastructureChanged with the refreshed Network."""
        network = _load_network(self._nodes_path, self._blocks_path)
        self.infrastructureChanged.emit(network)
