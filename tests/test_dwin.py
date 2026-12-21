import json
import time

import pytest
from fastapi.testclient import TestClient

from tapline import dwin as D
from tapline.checksums import ALGORITHMS
from tapline.framing import StreamFramer, rule_from_json
from tapline.model import Chunk, Frame
from tapline.server import create_app
from tapline.sources.simulator import sim_bytes

WRITE = "5A A5 05 82 10 00 00 64"
ACK = "5A A5 03 82 4F 4B"
ASK = "5A A5 04 83 10 00 01"
ANSWER = "5A A5 06 83 10 00 01 00 64"
TOUCH = "5A A5 06 83 20 01 01 00 05"
PAGE = "5A A5 07 82 00 84 5A 01 00 03"
TEXT = "5A A5 0B 82 30 00 53 49 4C 4F 56 00 FF FF"


def h(s):
    return bytes.fromhex(s)


def with_crc(s):
    b = bytearray(h(s))
    b[2] += 2
    return bytes(b) + ALGORITHMS["crc16_modbus"](bytes(b[3:])).to_bytes(2, "little")


def test_each_kind():
    w = D.decode(h(WRITE))
    assert (w["kind"], w["addr"], w["values"], w["crc"]) == ("write", 0x1000, [100], False)
    assert D.decode(h(ACK))["kind"] == "ack"
    a = D.decode(h(ASK))
    assert (a["kind"], a["addr"], a["count"]) == ("request", 0x1000, 1)
    r = D.decode(h(ANSWER))
    assert (r["kind"], r["addr"], r["values"]) == ("report", 0x1000, [100])
    assert D.decode(h(PAGE))["page"] == 3
    t = D.decode(h(TEXT))
    assert t["text"] == "SILOV" and t["addr"] == 0x3000


@pytest.mark.parametrize("s", [WRITE, ACK, ASK, ANSWER, TOUCH, PAGE, TEXT])
def test_crc_variant_means_the_same(s):
    plain, crc = D.decode(h(s)), D.decode(with_crc(s))
    assert crc.pop("crc") is True and plain.pop("crc") is False
    assert crc == plain


def test_older_register_commands():
    assert D.decode(h("5A A5 04 80 03 00 07"))["page"] == 7
    assert D.decode(h("5A A5 03 81 03 02"))["kind"] == "request"
    r = D.decode(h("5A A5 05 81 03 02 00 07"))
    assert (r["kind"], r["space"], r["page"]) == ("report", "reg", 7)


@pytest.mark.parametrize("s", ["", "5A A5", "5A A5 05 82 10 00 00", "5A A5 03 82 10 00", "AA 55 03 82 4F 4B",
                               "5A A5 06 83 10 00 02 00 64", "5A A5 04 10 01 02 03", "5A A5 02 83 10"])
def test_broken_or_foreign_messages_are_not_dwin(s):
    assert D.decode(h(s)) is None


def test_the_display_demo_is_not_mistaken_for_dwin():
    framer = StreamFramer(rule_from_json(D.FRAMING))
    frames = [f for c in sim_bytes(5) for f in framer.feed(Chunk(0, "x", c if isinstance(c, bytes) else c.data))] \
        if not isinstance(sim_bytes(5), bytes) else framer.feed(Chunk(0, "x", sim_bytes(5)))
    assert frames and not any(D.decode(f.data) for f in frames)


def test_table_counts_changes_and_restarts_after_reframing():
    t = D.Table()
    frames = [Frame(i, float(i), float(i), "ctrl→disp", h(s), set()) for i, s in enumerate(
        [WRITE, ACK, WRITE, "5A A5 05 82 10 00 00 65", ASK, ANSWER, PAGE, TOUCH])]
    t.update(frames[:0])
    live = []
    for f in frames:  # grows like a live capture
        live.append(f)
        t.update(live)
    out = t.to_json({"var:1000": "Voltage"})
    row = next(r for r in out["rows"] if r["addr"] == 0x1000)
    assert (row["write"], row["request"], row["report"], row["changes"], row["name"]) == (3, 1, 1, 2, "Voltage")
    assert row["distinct"] == ["00 64", "00 65"]
    assert (out["total"], out["decoded"], out["acks"]) == (8, 8, 1)
    assert [p["page"] for p in out["pages"]] == [3]
    assert next(r for r in out["rows"] if r["addr"] == 0x84)["system"] == "Page change"
    assert t.update(list(frames[:1])).to_json({})["decoded"] == 1


def test_api_on_a_saved_capture(tmp_path):
    sessions = tmp_path / "Bench" / "sessions"
    sessions.mkdir(parents=True)
    t0 = time.time()
    # bytes arrive in awkward pieces, as a USB adapter delivers them, with noise first
    stream = b"\x00\x7f" + b"".join(h(s) for s in (WRITE, PAGE, TEXT, "5A A5 05 82 10 00 00 C8"))
    lines = [{"type": "meta", "created": t0}]
    lines += [{"type": "chunk", **Chunk(t0 + i / 1000, "ctrl→disp", stream[i:i + 7]).to_json()}
              for i in range(0, len(stream), 7)]
    (sessions / "a.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    with TestClient(create_app(project="Bench", base=tmp_path), base_url="http://127.0.0.1:8765") as c:
        assert c.post("/api/sessions/load", json={"name": "a.jsonl"}).status_code == 200
        assert c.put("/api/framing", json={"rule": D.FRAMING}).status_code == 200
        out = c.get("/api/dwin").json()
        assert out["framed"] and out["decoded"] == 4
        assert {r["label"]: r["values"] for r in out["rows"]}["0x1000"] == [200]
        assert c.post("/api/dwin/name", json={"space": "var", "addr": 0x1000, "name": "Voltage"}).status_code == 200
        assert c.post("/api/dwin/name", json={"space": "var", "addr": 70000, "name": "x"}).status_code == 400
        assert c.get("/api/dwin").json()["rows"][1]["name"] == "Voltage"
        csv = c.get("/api/export/dwin.csv").text
        assert "0x1000" in csv and "Voltage" in csv and "SILOV" in csv
        assert c.post("/api/dwin/name", json={"space": "var", "addr": 0x1000, "code": "00 C8", "name": "Two hundred"}).status_code == 200
        assert "| 0x1000 | Voltage |" in c.get("/api/export/dwin-spec.md").text
        assert c.get("/api/export/dwin-spec.json").json()["variables"][1]["name"] == "Voltage"
        report = c.get("/api/export/ai.md").text
        assert "DWIN variables" in report and "Voltage" in report


def frames_of(*items):
    """items: (time, channel, hex)"""
    return [Frame(i, t, t, ch, h(s), set()) for i, (t, ch, s) in enumerate(items)]


def test_two_wires_tell_answers_from_touches_and_marks_name_the_buttons():
    from tapline.model import Marker
    fs = frames_of((1.0, "ctrl→disp", ASK), (1.05, "disp→ctrl", ANSWER),    # read and its answer
                   (5.0, "disp→ctrl", "5A A5 06 83 10 00 01 2C 01"),          # touch, no read before it
                   (9.0, "disp→ctrl", "5A A5 06 83 10 00 01 01 84"),
                   (20.0, "disp→ctrl", "5A A5 06 83 10 00 01 2C 01"))
    marks = [Marker(6.0, "Log Data"), Marker(9.5, "Back"), Marker(60.0, "too late")]
    out = D.Table().update(fs).to_json({"var:1000=0184": "Back button"}, marks)
    (row,) = out["rows"]
    assert (row["request"], row["answer"], row["touch"], row["role"]) == (1, 1, 3, "controller reads + display answers + touch input")
    codes = {c["data"]: c for c in row["codes"]}
    assert codes["2C 01"]["count"] == 2 and codes["2C 01"]["marks"] == ["Log Data"]
    assert codes["01 84"]["name"] == "Back button" and out["two_wires"]
    spec = D.spec(out, {"source": "test"})
    assert {b["code"]: b["name"] for b in spec["buttons"]} == {"2C 01": "Log Data", "01 84": "Back button"}
    md = D.spec_markdown(spec)
    assert "| 0x1000 | `2C 01` | 11265 | Log Data | 2 |" in md and "Both directions captured: yes" in md


def test_one_wire_counts_display_messages_as_touches():
    out = D.Table().update(frames_of((1.0, "ctrl→disp", ASK), (1.05, "ctrl→disp", ANSWER))).to_json({})
    assert out["rows"][0]["touch"] == 1 and not out["two_wires"]


def test_text_kinds_and_timing_seen_on_the_charger():
    clock = "5A A5 1B 82 40 00 " + "32 30 30 30 2D 30 31 2D 30 31 20 30 30 3A 33 33 3A 33 35 20 00 84 80 E0"
    blank = "5A A5 19 82 15 A0 " + "20 " * 20 + "FF FF"
    wide = "5A A5 0B 82 31 00 00 53 00 49 00 4C 00 4F"
    assert D.decode(h(clock))["text"] == "2000-01-01 00:33:35 "
    assert D.decode(h(blank))["text"] == "" and "blank text (22 bytes)" in D.decode(h(blank))["summary"]
    assert D.decode(h(wide))["text"] == "SILO"
    assert D.decode(h("5A A5 05 82 75 83 F8 00"))["summary"] == "Write 0x7583 = 63488 (0xF800)"
    fs = frames_of(*[(t * 0.5, "ctrl→disp", "5A A5 05 82 75 83 " + ("F8 00" if t % 2 else "00 00")) for t in range(10)])
    (row,) = D.Table().update(fs).to_json({})["rows"]
    assert row["period"] == 0.5 and row["type"] == "number (1 word)" and (row["lo"], row["hi"]) == (0, 0xF800)
    assert row["colour"] in ("red", "black")


def test_button_names_are_saved_per_code(tmp_path):
    D.save_name(tmp_path, "var", 0x1000, "Log Data", "2c 01")
    D.save_name(tmp_path, "var", 0x1000, "Button")
    assert D.load_names(tmp_path) == {"var:1000": "Button", "var:1000=2C01": "Log Data"}
    with pytest.raises(ValueError):
        D.save_name(tmp_path, "var", 0x1000, "x", "zz")


def test_line_report_tells_which_side_is_on_the_wire():
    assert D.line_report(b"")["verdict"] == "quiet"
    assert D.line_report(h(WRITE) + h(TEXT))["verdict"] == "controller"
    assert D.line_report(h(TOUCH))["verdict"] == "display"
    assert D.line_report(bytes(range(0, 250, 7)))["verdict"] == "not_dwin"


def test_port_check_listens_on_every_adapter(tmp_path, monkeypatch):
    import tapline.server as srv
    lines = {"COM10": h(TOUCH), "COM11": h(WRITE) * 3}
    monkeypatch.setattr(srv, "list_ports", lambda: [{"device": p} for p in lines] + [{"device": "COM9"}])

    async def fake_read(cfg, seconds, min_bytes=64, max_s=1.5):
        if cfg.port == "COM9":
            raise OSError("Access is denied")
        assert cfg.baud == 9600 and max_s == seconds
        return lines[cfg.port], 0
    monkeypatch.setattr(srv, "read_window", fake_read)
    with TestClient(create_app(project="Bench", base=tmp_path), base_url="http://127.0.0.1:8765") as c:
        r = c.post("/api/ports/check", json={"seconds": 2, "config": {"baud": 9600}}).json()
    got = {p["port"]: p["verdict"] for p in r["ports"]}
    assert got == {"COM10": "display", "COM11": "controller", "COM9": "error"} and r["config"] == "9600 8N1"


def test_write_with_an_odd_number_of_bytes_is_still_a_write():
    d = D.decode(h("5A A5 08 82 28 50 00 00 00 FF FF"))
    assert d["kind"] == "write" and d["addr"] == 0x2850 and d["data"] == "00 00 00 FF FF"


def test_a_late_mark_names_the_last_touch_before_it():
    from tapline.model import Marker
    fs = frames_of((0.0, "disp→ctrl", "5A A5 06 83 10 00 01 01 84"), (14.0, "disp→ctrl", "5A A5 06 83 10 00 01 2C 01"))
    out = D.Table().update(fs).to_json({}, [Marker(0.5, "gun"), Marker(25.8, "home")])
    assert {c["data"]: c["marks"] for c in out["rows"][0]["codes"]} == {"01 84": ["gun"], "2C 01": ["home"]}
