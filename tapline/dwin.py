"""DWIN DGUS serial protocol: decode messages and build a table of the variable addresses in use.

Message: 5A A5 LEN CMD ..., LEN counts every byte after itself. An optional CRC-16 (Modbus, low byte
first) over CMD and data closes the message when the display is configured for it.

  82 addr data...          controller writes variables     answer: 82 4F 4B ("OK")
  83 addr count            controller asks for variables
  83 addr count data...    display sends variables (an answer, or on its own after a touch)
  80 / 81                  the same for registers, on older DGUS displays

A touch report and the answer to a read look identical, so both are called "report" here.
"""
from __future__ import annotations

import json
from pathlib import Path

from .checksums import ALGORITHMS

HEADER = b"\x5a\xa5"
FRAMING = {"kind": "length", "header": "5a a5", "len_offset": 2, "len_size": 1, "len_adjust": 0}
NAMES_FILE = "dwin_names.json"
MAX_DISTINCT = 24

# Addresses reserved by DGUS II (T5L displays). Older displays use registers instead.
SYSTEM = {
    0x0004: "System reset", 0x000F: "Firmware version", 0x0010: "Clock (read)", 0x0014: "Current page",
    0x0016: "Touch status", 0x0031: "Backlight now", 0x0082: "Backlight setting", 0x0084: "Page change",
    0x009C: "Clock (set)", 0x00A0: "Play sound", 0x00D4: "Simulated touch",
}
_crc16 = ALGORITHMS["crc16_modbus"]


def _words(b: bytes) -> list[int]:
    return [int.from_bytes(b[i:i + 2], "big") for i in range(0, len(b) - 1, 2)]


def text_of(b: bytes) -> str | None:
    """The data as text, if it looks like text (DWIN pads text with 00 or FF)."""
    t = b.rstrip(b"\x00\xff")
    if len(t) >= 2 and all(32 <= c < 127 for c in t) and any(chr(c).isalnum() for c in t):
        return t.decode("ascii")
    return None


def _page(addr: int | None, data: bytes, space: str) -> int | None:
    if space == "var" and addr == 0x0084 and len(data) >= 4 and data[:2] == b"\x5a\x01":
        return int.from_bytes(data[2:4], "big")
    if space == "var" and addr == 0x0014 and len(data) >= 2:
        return int.from_bytes(data[:2], "big")
    if space == "reg" and addr == 0x03 and len(data) >= 2:
        return int.from_bytes(data[:2], "big")
    return None


def decode(frame: bytes) -> dict | None:
    """Explain one message, or None if it isn't a complete DWIN message."""
    if len(frame) < 5 or frame[:2] != HEADER or frame[2] != len(frame) - 3:
        return None
    body = frame[3:]
    crc = len(body) >= 5 and _crc16(body[:-2]).to_bytes(2, "little") == body[-2:]
    if crc:
        body = body[:-2]
    cmd, rest = body[0], body[1:]
    out = {"cmd": cmd, "crc": crc, "space": "reg" if cmd in (0x80, 0x81) else "var"}
    if cmd in (0x80, 0x82) and rest == b"OK":
        return {**out, "kind": "ack", "summary": "Display: OK"}
    if cmd == 0x82 and len(rest) >= 4 and len(rest) % 2 == 0:
        kind, addr, data = "write", int.from_bytes(rest[:2], "big"), rest[2:]
    elif cmd == 0x80 and len(rest) >= 2:
        kind, addr, data = "write", rest[0], rest[1:]
    elif cmd == 0x83 and len(rest) == 3:
        kind, addr, data = "request", int.from_bytes(rest[:2], "big"), b""
        out["count"] = rest[2]
    elif cmd == 0x83 and len(rest) >= 5 and len(rest) == 3 + 2 * rest[2]:
        kind, addr, data = "report", int.from_bytes(rest[:2], "big"), rest[3:]
    elif cmd == 0x81 and len(rest) == 2:
        kind, addr, data = "request", rest[0], b""
        out["count"] = rest[1]
    elif cmd == 0x81 and len(rest) >= 3 and len(rest) == 2 + rest[1]:
        kind, addr, data = "report", rest[0], rest[2:]
    else:
        return None
    out.update(kind=kind, addr=addr, label=label(addr, out["space"]))
    where = out["label"]
    if kind == "request":
        out["summary"] = f"Ask {where} ×{out['count']}"
        return out
    out["data"] = data.hex(" ").upper()
    out["values"] = _words(data) if len(data) % 2 == 0 else list(data)
    out["text"] = text_of(data)
    page = _page(addr, data, out["space"])
    shown = f'"{out["text"]}"' if out["text"] else ", ".join(map(str, out["values"][:6])) + (
        " …" if len(out["values"]) > 6 else "")
    if page is not None:
        out["page"] = page
        shown = f"page {page}"
    out["summary"] = f"{'Write' if kind == 'write' else 'Display sends'} {where} = {shown}"
    return out


def label(addr: int, space: str = "var") -> str:
    return f"0x{addr:04X}" if space == "var" else f"register 0x{addr:02X}"


class Table:
    """Running summary per address. Only looks at messages that arrived since the last update."""

    def __init__(self):
        self._reset(None)

    def _reset(self, frames):
        self._frames, self._seen = frames, 0
        self.rows: dict[tuple, dict] = {}
        self.decoded = self.acks = self.crc = 0
        self.pages: list[dict] = []

    def update(self, frames: list) -> "Table":
        if frames is not self._frames or len(frames) < self._seen:
            self._reset(frames)  # new capture, other session, or the bytes were cut again
        for f in frames[self._seen:]:
            self._add(f)
        self._seen = len(frames)
        return self

    def _add(self, f):
        d = decode(f.data)
        if not d:
            return
        self.decoded += 1
        self.crc += d["crc"]
        if d["kind"] == "ack":
            self.acks += 1
            return
        r = self.rows.setdefault((d["space"], d["addr"]), {
            "space": d["space"], "addr": d["addr"], "label": d["label"], "write": 0, "request": 0, "report": 0,
            "changes": 0, "size": 0, "values": None, "text": None, "data": None, "distinct": [], "more": False})
        r[d["kind"]] += 1
        r["last_id"], r["last_t"] = f.id, f.t_start
        if d["kind"] == "request":
            r["size"] = r["size"] or d["count"]
            return
        if r["data"] is not None and r["data"] != d["data"]:
            r["changes"] += 1
        r.update(values=d["values"], text=d["text"], data=d["data"], size=len(d["values"]))
        if d["data"] not in r["distinct"]:
            if len(r["distinct"]) < MAX_DISTINCT:
                r["distinct"].append(d["data"])
            else:
                r["more"] = True
        if "page" in d and (not self.pages or self.pages[-1]["page"] != d["page"]):
            self.pages.append({"t": f.t_start, "page": d["page"], "id": f.id})

    def to_json(self, names: dict) -> dict:
        rows = []
        for (space, addr), r in sorted(self.rows.items()):
            system = SYSTEM.get(addr) if space == "var" else None
            rows.append({**r, "name": names.get(key(space, addr), ""), "system": system})
        return {"rows": rows, "total": self._seen, "decoded": self.decoded, "acks": self.acks, "crc": self.crc,
                "pages": self.pages[-50:]}


def key(space: str, addr: int) -> str:
    return f"{space}:{addr:04X}"


def load_names(root: Path | None) -> dict:
    try:
        d = json.loads((Path(root) / NAMES_FILE).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_name(root: Path, space: str, addr: int, name: str) -> dict:
    if space not in ("var", "reg") or not 0 <= addr <= 0xFFFF:
        raise ValueError("That isn't a DWIN address")
    names = load_names(root)
    name = " ".join(str(name).split())[:80]
    if name:
        names[key(space, addr)] = name
    else:
        names.pop(key(space, addr), None)
    tmp = Path(root) / (NAMES_FILE + ".tmp")
    tmp.write_text(json.dumps(dict(sorted(names.items())), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(Path(root) / NAMES_FILE)
    return names
