"""Two receive-only endpoints, action context, and saved capture regression."""
import os
import time

import pytest
from fastapi.testclient import TestClient

from tapline.model import CTRL_TO_DISP, DISP_TO_CTRL, SerialConfig
from tapline.server import create_app
from tapline.sources.base import SourceError
from tapline.sources.serial_source import SerialSource


@pytest.fixture
def client(tmp_path):
    app = create_app(project="UART-test", base=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8765") as http:
        yield http


def spec(a="COM5", b="COM6", link="ttl"):
    return {"source": "uart-tap", "link": link,
            "config": SerialConfig(a, 115200).to_json(),
            "config2": SerialConfig(b, 115200).to_json()}


def test_reject_missing_duplicate_and_non_ttl_without_opening_ports(client):
    for payload in (spec(b=""), spec(b="com5"), spec(link="rs232"), spec(link="rs485")):
        r = client.post("/api/start", json=payload)
        assert r.status_code == 400, r.text
    assert not client.get("/api/status").json()["running"]


async def test_serial_tap_cannot_write_even_if_called_directly():
    with pytest.raises(SourceError, match="receive-only"):
        await SerialSource(SerialConfig("COM5", 115200), receive_only=True).write(b"test")


def test_virtual_two_direction_capture_and_reopen(client):
    pty = pytest.importorskip("pty")
    m1, s1 = pty.openpty()
    m2, s2 = pty.openpty()
    try:
        assert client.post("/api/framing", json={"rule": {"kind": "fixed", "length": 4}}).status_code == 200
        assert client.post("/api/mode", json={"mode": "send"}).status_code == 200
        r = client.post("/api/start", json=spec(os.ttyname(s1), os.ttyname(s2)))
        assert r.status_code == 200, r.text
        status = r.json()
        assert status["passive_tap"] and status["mode"] == "sniff"
        assert status["tap_ports"] == {"controller": os.ttyname(s1), "display": os.ttyname(s2)}
        assert client.post("/api/mode", json={"mode": "send"}).status_code == 403
        assert client.post("/api/send", json={"hex":"AA"}).status_code == 403
        mark = client.post("/api/markers", json={"label": "Pressed UP"}).json()
        os.write(m2, b"\x65\x01\x02\x03")
        os.write(m1, b"\x5A\xA5\x01\x42")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if len(client.get("/api/frames").json()["items"]) == 2:
                break
            time.sleep(0.02)
        frames = client.get("/api/frames").json()["items"]
        assert {x["channel"]: x["hex"] for x in frames} == {
            CTRL_TO_DISP: "5A A5 01 42", DISP_TO_CTRL: "65 01 02 03"}
        assert client.get("/api/frames/0").status_code == 200
        assert client.get("/api/frames/50").status_code == 404
        near = client.get(f"/api/markers/{mark['index']}/nearby").json()
        assert {x["channel"]: x["count"] for x in near["directions"]} == {
            CTRL_TO_DISP: 1, DISP_TO_CTRL: 1}
        assert all(isinstance(x["frames"][0]["delta_ms"], float) for x in near["directions"])
        assert client.get("/api/markers/0/nearby?window=nan").status_code == 400

        stopped = client.post("/api/stop", json={}).json()
        assert stopped["rx_by_channel"] == {CTRL_TO_DISP: 4, DISP_TO_CTRL: 4}
        raw = client.get("/api/export/log.jsonl").text
        assert '"timestamp_basis": "host_receive"' in raw and '"config2":' in raw
        loaded = client.post("/api/sessions/load", json={"name": status["session"]}).json()
        assert loaded["rx_by_channel"] == stopped["rx_by_channel"]
        assert loaded["passive_tap"] and not loaded["running"]
        assert loaded["tap_ports"] == status["tap_ports"]
    finally:
        for fd in (m1, s1, m2, s2):
            os.close(fd)


def test_failed_second_adapter_releases_first(client, monkeypatch):
    from tapline import engine
    events = []
    class Probe:
        def __init__(self, cfg, channel, receive_only=False):
            self.port = cfg.port
            assert receive_only
        async def start(self):
            events.append(("open", self.port))
            if self.port == "COM6":
                raise SourceError("Adapter B unplugged")
        async def stop(self):
            events.append(("close", self.port))
    monkeypatch.setattr(engine, "SerialSource", Probe)
    r = client.post("/api/start", json=spec())
    assert r.status_code == 400 and "unplugged" in r.json()["error"]
    assert events == [("open", "COM5"), ("open", "COM6"), ("close", "COM5")]
