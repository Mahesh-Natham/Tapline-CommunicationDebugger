"""DWIN DGUS serial protocol: decode messages and build a map of the display interface.

Message: 5A A5 LEN CMD ..., LEN counts every byte after itself. An optional CRC-16 (Modbus, low byte
first) over CMD and data closes the message when the display is configured for it.

  82 addr data...          controller writes variables     answer: 82 4F 4B ("OK")
  83 addr count            controller asks for variables
  83 addr count data...    display sends variables: the answer to a read, or on its own after a touch
  80 / 81                  the same for registers, on older DGUS displays

On one wire a touch and an answer look identical. With both wires captured, a display message that
follows a read of the same address from the other side is an answer; anything else is a touch.
"""
from __future__ import annotations

import json
import statistics
import time
from bisect import bisect_left, bisect_right
from collections import Counter, deque
from pathlib import Path

from .checksums import ALGORITHMS

HEADER = b"\x5a\xa5"
FRAMING = {"kind": "length", "header": "5a a5", "len_offset": 2, "len_size": 1, "len_adjust": 0}
NAMES_FILE = "dwin_names.json"
MAX_DISTINCT = 24
ANSWER_WINDOW = 1.0   # seconds from a read to the display's answer
LABEL_WINDOW = 30.0   # longest a mark may come after the touch it names

# Addresses reserved by DGUS II (T5L displays). Older displays use registers instead.
SYSTEM = {
    0x0004: "System reset", 0x000F: "Firmware version", 0x0010: "Clock (read)", 0x0014: "Current page",
    0x0016: "Touch status", 0x0031: "Backlight now", 0x0082: "Backlight setting", 0x0084: "Page change",
    0x009C: "Clock (set)", 0x00A0: "Play sound", 0x00D4: "Simulated touch",
}
COLOURS = {0x0000: "black", 0xFFFF: "white", 0xF800: "red", 0x07E0: "green", 0x001F: "blue", 0xFFE0: "yellow",
           0xF81F: "magenta", 0x07FF: "cyan", 0xFD20: "orange", 0x8410: "grey"}
_crc16 = ALGORITHMS["crc16_modbus"]


def _words(b: bytes) -> list[int]:
    return [int.from_bytes(b[i:i + 2], "big") for i in range(0, len(b) - 1, 2)]


def _printable(t: str) -> bool:
    return all(32 <= ord(c) < 127 for c in t)


def text_of(b: bytes) -> str | None:
    """The data as text if it looks like text, "" for a blank text box, None for numbers.

    DWIN text ends at 00 or FF FF; Unicode text (two bytes per character, high byte first) is also read."""
    if len(b) >= 4 and len(b) % 2 == 0 and all(b[i] == 0 for i in range(0, len(b), 2) if b[i + 1] not in (0, 0xFF)):
        wide = b.decode("utf-16-be", "replace").split("\x00")[0].rstrip("\uffff")
        if len(wide) >= 2 and _printable(wide) and any(c.isalnum() for c in wide):
            return wide
    t = b.split(b"\x00")[0].split(b"\xff\xff")[0].rstrip(b"\xff")
    if len(t) >= 2 and all(32 <= c < 127 for c in t):
        s = t.decode("ascii")
        if any(c.isalnum() for c in s):
            return s
        if not s.strip() and len(t) >= 4:
            return ""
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
    if cmd == 0x82 and len(rest) >= 3:  # whole words normally; this charger also writes odd byte counts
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
    out["summary"] = f"{'Write' if kind == 'write' else 'Display sends'} {where} = {show(out)}"
    if page is not None:
        out["page"] = page
        out["summary"] = f"{'Write' if kind == 'write' else 'Display sends'} {where} = page {page}"
    return out


def show(d: dict) -> str:
    """Values as a person reads them: text in quotes, a single word also in hex."""
    if d.get("text") == "":
        return f"blank text ({len(d['data'].split())} bytes)"
    if d.get("text"):
        return f'"{d["text"]}"'
    v = d.get("values") or []
    if len(v) == 1:
        return f"{v[0]} (0x{v[0]:04X})"
    return ", ".join(map(str, v[:6])) + (" …" if len(v) > 6 else "")


def label(addr: int, space: str = "var") -> str:
    return f"0x{addr:04X}" if space == "var" else f"register 0x{addr:02X}"


def key(space: str, addr: int) -> str:
    return f"{space}:{addr:04X}"


def code_key(space: str, addr: int, data: str) -> str:
    return f"{key(space, addr)}={data.replace(' ', '')}"


class Table:
    """Running map of the interface. Only looks at messages that arrived since the last update."""

    def __init__(self):
        self._reset(None)

    def _reset(self, frames):
        self._frames, self._seen = frames, 0
        self.rows: dict[tuple, dict] = {}
        self.decoded = self.acks = self.crc = 0
        self.pages: list[dict] = []
        self.channels: Counter = Counter()
        self._asked: dict[tuple, tuple[float, str]] = {}

    def update(self, frames: list) -> "Table":
        if frames is not self._frames or len(frames) < self._seen:
            self._reset(frames)  # new capture, other session, or the bytes were cut again
        for f in frames[self._seen:]:
            self._add(f)
        self._seen = len(frames)
        return self

    def _row(self, d: dict) -> dict:
        return self.rows.setdefault((d["space"], d["addr"]), {
            "space": d["space"], "addr": d["addr"], "label": d["label"], "write": 0, "request": 0, "answer": 0,
            "touch": 0, "report": 0, "changes": 0, "size": 0, "max_bytes": 0, "values": None, "text": None,
            "data": None, "distinct": [], "more": False, "lo": None, "hi": None, "pages": [], "codes": {},
            "first_t": None, "_iv": deque(maxlen=64), "_last_t": None, "_kinds": set()})

    def _add(self, f):
        d = decode(f.data)
        if not d:
            return
        self.decoded += 1
        self.crc += d["crc"]
        self.channels[f.channel] += 1
        if d["kind"] == "ack":
            self.acks += 1
            return
        r = self._row(d)
        where = (d["space"], d["addr"])
        r["last_id"], r["last_t"] = f.id, f.t_start
        r["first_t"] = r["first_t"] or f.t_start
        page_now = self.pages[-1]["page"] if self.pages else None
        if page_now is not None and page_now not in r["pages"]:
            r["pages"].append(page_now)
        if d["kind"] == "request":
            r["request"] += 1
            r["size"] = r["size"] or d["count"]
            self._asked[where] = (f.t_start, f.channel)
            return
        kind = d["kind"]
        if kind == "report":
            asked = self._asked.get(where)
            answered = asked and f.t_start - asked[0] <= ANSWER_WINDOW and asked[1] != f.channel
            kind = "answer" if answered else "touch"
            if answered:
                del self._asked[where]
            r["report"] += 1
        r[kind] += 1
        r["_kinds"].add(kind)
        if r["_last_t"] is not None:
            r["_iv"].append(f.t_start - r["_last_t"])
        r["_last_t"] = f.t_start
        if r["data"] is not None and r["data"] != d["data"]:
            r["changes"] += 1
        nbytes = len(d["data"].split())
        r.update(values=d["values"], text=d["text"], data=d["data"], size=len(d["values"]),
                 max_bytes=max(r["max_bytes"], nbytes))
        if d["values"] and d["text"] is None:
            r["lo"] = d["values"][0] if r["lo"] is None else min(r["lo"], d["values"][0])
            r["hi"] = d["values"][0] if r["hi"] is None else max(r["hi"], d["values"][0])
        if d["data"] not in r["distinct"]:
            if len(r["distinct"]) < MAX_DISTINCT:
                r["distinct"].append(d["data"])
            else:
                r["more"] = True
        if kind == "touch":
            c = r["codes"].setdefault(d["data"], {"data": d["data"], "values": d["values"], "count": 0, "times": []})
            c["count"] += 1
            c["times"] = (c["times"] + [f.t_start])[-50:]
        if "page" in d and (not self.pages or self.pages[-1]["page"] != d["page"]):
            self.pages.append({"t": f.t_start, "page": d["page"], "id": f.id, "by": kind})

    def to_json(self, names: dict, markers=()) -> dict:
        marks = sorted((m.t, m.label) for m in markers)
        touches = sorted(t for r in self.rows.values() for c in r["codes"].values() for t in c["times"])

        # A mark names the last touch before it (people type the name a few seconds late), as long as
        # no other mark came in between and it isn't more than LABEL_WINDOW after that touch.
        named = {}
        for mt, lbl in marks:
            i = bisect_right(touches, mt) - 1
            if i >= 0 and mt - touches[i] <= LABEL_WINDOW:
                named.setdefault(touches[i], lbl)

        def mark_after(t):
            return named.get(t)

        rows = []
        for (space, addr), r in sorted(self.rows.items()):
            iv = list(r["_iv"])
            period = statistics.median(iv) if len(iv) >= 3 and r["_kinds"] - {"touch"} else None
            codes = []
            for c in r["codes"].values():
                seen = Counter(lbl for lbl in map(mark_after, c["times"]) if lbl)
                codes.append({"data": c["data"], "values": c["values"], "count": c["count"],
                              "name": names.get(code_key(space, addr, c["data"]), ""),
                              "marks": [lbl for lbl, _ in seen.most_common(3)]})
            rows.append({k: v for k, v in r.items() if not k.startswith("_")} | {
                "name": names.get(key(space, addr), ""), "system": SYSTEM.get(addr) if space == "var" else None,
                "period": period, "role": role(r), "type": kind_of(r), "codes": codes,
                "colour": COLOURS.get(r["values"][0]) if r["values"] and len(r["values"]) == 1 and r["text"] is None else None})
        return {"rows": rows, "total": self._seen, "decoded": self.decoded, "acks": self.acks, "crc": self.crc,
                "pages": self.pages[-50:], "channels": dict(self.channels),
                "two_wires": len([c for c in self.channels if not c.startswith("sent")]) >= 2}


def role(r: dict) -> str:
    parts = []
    if r["write"]:
        parts.append("controller writes")
    if r["request"]:
        parts.append("controller reads")
    if r["answer"]:
        parts.append("display answers")
    if r["touch"]:
        parts.append("touch input")
    return " + ".join(parts) or "seen"


def kind_of(r: dict) -> str:
    if r["text"] is not None or r["max_bytes"] >= 8 and r["text"] == "":
        return f"text, up to {r['max_bytes']} bytes"
    if r["size"] == 1:
        return "number (1 word)"
    if r["size"] == 2:
        return "2 words (number or 32-bit)"
    return f"{r['size']} words" if r["size"] else "unknown"


def line_report(data: bytes) -> dict:
    """What a few seconds of one wire says about which side is talking on it."""
    from .framing import StreamFramer, rule_from_json
    from .model import Chunk
    framer = StreamFramer(rule_from_json(FRAMING))
    frames = framer.feed(Chunk(0.0, "x", data)) + framer.flush()
    kinds = Counter(d["kind"] for d in map(decode, (f.data for f in frames)) if d)
    sample = next((decode(f.data)["summary"] for f in frames if decode(f.data)), "")
    if not data:
        verdict = "quiet"
    elif kinds["write"] or kinds["request"]:
        verdict = "controller"
    elif kinds["report"] or kinds["ack"]:
        verdict = "display"
    else:
        verdict = "not_dwin"
    return {"bytes": len(data), "messages": sum(kinds.values()), "kinds": dict(kinds), "verdict": verdict,
            "sample": sample, "preview": data[:24].hex(" ").upper()}


def load_names(root: Path | None) -> dict:
    try:
        d = json.loads((Path(root) / NAMES_FILE).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_name(root: Path, space: str, addr: int, name: str, code: str | None = None) -> dict:
    if space not in ("var", "reg") or not 0 <= addr <= 0xFFFF:
        raise ValueError("That isn't a DWIN address")
    if code is not None and not all(c in "0123456789abcdefABCDEF " for c in code):
        raise ValueError("A button code is hex bytes")
    names = load_names(root)
    k = code_key(space, addr, code.upper()) if code is not None else key(space, addr)
    name = " ".join(str(name).split())[:80]
    if name:
        names[k] = name
    else:
        names.pop(k, None)
    tmp = Path(root) / (NAMES_FILE + ".tmp")
    tmp.write_text(json.dumps(dict(sorted(names.items())), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(Path(root) / NAMES_FILE)
    return names


def spec(table: dict, meta: dict) -> dict:
    """Everything a new display project needs to stay compatible with the existing controller."""
    rows = table["rows"]
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"), **meta, "two_wires": table["two_wires"],
        "frame": {"header": "5A A5", "crc16": bool(table["crc"]), "ack_from_display": bool(table["acks"])},
        "variables": [{
            "address": r["label"], "name": r["name"] or r["system"] or "", "role": r["role"], "type": r["type"],
            "words": r["size"], "every_s": round(r["period"], 2) if r["period"] else None,
            "range": [r["lo"], r["hi"]] if r["lo"] is not None else None, "pages": r["pages"],
            "examples": r["distinct"][:6], "last_text": r["text"], "colour": r["colour"],
            "counts": {k: r[k] for k in ("write", "request", "answer", "touch")}} for r in rows],
        "buttons": [{"address": r["label"], "code": c["data"], "value": c["values"][0] if c["values"] else None,
                     "name": c["name"] or (c["marks"][0] if c["marks"] else ""), "marks": c["marks"], "count": c["count"]}
                    for r in rows for c in r["codes"]],
        "pages": table["pages"],
    }


def spec_markdown(s: dict) -> str:
    out = ["# Display interface specification", "",
           f"Measured by Tapline from {s.get('source') or 'a capture'} on {s['generated']}. Project: {s.get('project') or '—'}.",
           "", "## Link", "",
           f"- Frame: `5A A5 LEN CMD …`, LEN counts the bytes after it. CRC-16: {'yes' if s['frame']['crc16'] else 'no'}.",
           f"- Display confirms writes with `82 4F 4B`: {'yes' if s['frame']['ack_from_display'] else 'not seen'}.",
           f"- Both directions captured: {'yes' if s.get('two_wires') else 'no, so touches and answers cannot be told apart'}.",
           "", "## Buttons (touch codes sent by the display)", ""]
    if s["buttons"]:
        out += ["| Address | Code | Value | Name | Times |", "|---|---|---|---|---|"]
        out += [f"| {b['address']} | `{b['code']}` | {b['value']} | {b['name'] or '?'} | {b['count']} |" for b in s["buttons"]]
    else:
        out.append("None seen.")
    out += ["", "## Variables", "", "| Address | Name | Role | Type | Every | Range or text | Pages |",
            "|---|---|---|---|---|---|---|"]
    for v in s["variables"]:
        shown = f'"{v["last_text"]}"' if v["last_text"] else ("blank" if v["last_text"] == "" else
                (f"{v['range'][0]}–{v['range'][1]}" if v["range"] else ""))
        if v["colour"]:
            shown += f" ({v['colour']}?)"
        every = f"{v['every_s']} s" if v["every_s"] else ""
        pages = ", ".join(map(str, v["pages"]))
        out.append(f"| {v['address']} | {v['name'].replace('|', '/')} | {v['role']} | {v['type']} | {every} | "
                   f"{shown.replace('|', '/')} | {pages} |")
    out += ["", "## Page changes", ""]
    out += [f"- page {p['page']} ({p['by']})" for p in s["pages"]] or ["None seen."]
    out += ["", "Values are seen values, not limits. Unnamed items still need a test to confirm what they do.", ""]
    return "\n".join(out)
