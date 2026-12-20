"""Drive the real UI in a browser against the simulator (no hardware)."""
import os
import socket
import threading
import time

import pytest
import uvicorn

playwright = pytest.importorskip("playwright.sync_api")

from tapline.server import create_app  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(project="UI", base=tmp_path_factory.mktemp("proj"))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    th.join(5)


@pytest.fixture
def page(server):
    with playwright.sync_playwright() as p:
        import glob
        exe = os.environ.get("TAPLINE_CHROMIUM") or (glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome") or [None])[0]
        try:
            b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        except Exception:
            b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e) + " @ " + (e.stack or "")[:300]))
        pg.on("response", lambda r: errors.append(f"HTTP {r.status} {r.request.method} {r.url}") if r.status >= 400 else None)
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.goto(server)
        yield pg, errors
        b.close()


def test_ui_flow(page, server, tmp_path):
    pg, errors = page
    # tour appears on first visit; skip it
    pg.wait_for_selector("#tour:not(.hidden)")
    pg.click("#tourSkip")
    assert pg.is_visible("#detectBtn")
    # framing: header + length
    pg.select_option("#frameKind", "length")
    pg.fill('#frameParams [data-k="header"]', "5A A5")
    pg.fill('#frameParams [data-k="len_offset"]', "2")
    pg.click("#applyFraming")
    pg.select_option("#source", "simulator")
    pg.click("#startBtn")
    pg.wait_for_selector(".frow", timeout=5000)
    pg.wait_for_function("document.querySelectorAll('.frow').length >= 4", timeout=8000)
    # marker with space
    pg.click("#frames")
    pg.keyboard.press("Space")
    pg.fill("#markerLabel", "shows 20.5")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".mrow")
    # find value
    pg.click('.tabs [data-tab="find"]')
    pg.fill("#findQ", "20.5")
    pg.click("#findForm button")
    pg.wait_for_selector("#findResults .result")
    pg.click("#findResults .result")
    pg.wait_for_selector("#cells .cell.hit")
    # name the field from the selection
    pg.click("#mkField")
    pg.fill("#ffName", "temp")
    pg.fill("#ffScale", "0.1")
    pg.fill("#ffType", "temperature")
    pg.click("#fieldForm button.primary")
    pg.wait_for_selector(".tname")
    # detect on the simulator
    pg.click("#startBtn")  # stop
    try:
        pg.wait_for_selector("#startBtn:not(.running)", timeout=4000)
    except Exception:
        pg.screenshot(path="/tmp/claude-0/-home-user/3dac1ff0-0b55-5287-b2c2-78ca9dc40088/scratchpad/fail.png")
        print("ERRORS", errors, pg.inner_text("#toasts"), pg.get_attribute("#startBtn", "class"))
        raise
    pg.click("#detectBtn")
    pg.wait_for_selector("#detOut .cand", timeout=15000)
    assert "115200 8N1" in pg.inner_text("#detOut .cand.best")
    pg.click("#detOut .cand.best button")
    # send mode: checklist then send
    pg.click("#startBtn")
    pg.wait_for_selector(".frow")
    pg.click('#modeSeg [data-mode="send"]')
    pg.wait_for_selector("#ckOk")
    for cb in pg.query_selector_all("#modalCard input[type=checkbox]"):
        cb.check()
    pg.click("#ckOk")
    pg.wait_for_selector("body.send-mode")
    pg.click('.tabs [data-tab="checksum"]')
    pg.click("#findCs")
    pg.wait_for_selector("#csOut .cand.best")
    assert "sum8" in pg.inner_text("#csOut .cand.best")
    pg.click("#csOut .cand.best button")
    pg.click('.tabs [data-tab="compose"]')
    pg.fill("#composeHex", "5A A5 00 30 32 00")  # wrong length + checksum: auto-fix repairs both
    pg.click("#sendBtn")
    pg.wait_for_selector(".chan.d2c", timeout=5000)
    pg.wait_for_selector("#verdictBox:not(.hidden)")
    pg.click('#verdictBox [data-ok="1"]')
    pg.wait_for_selector(".chan.sent")
    pg.screenshot(path=str(tmp_path / "ui-desktop.png"))
    pg.set_viewport_size({"width": 390, "height": 844})
    pg.screenshot(path=str(tmp_path / "ui-phone.png"), full_page=True)
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    pg.click("#startBtn")
    assert not errors, errors


def _fresh(pg):
    pg.wait_for_selector("#tour:not(.hidden)")
    pg.click("#tourSkip")


def test_load_older_shows_older_rows(page):
    pg, errors = page
    _fresh(pg)
    pg.evaluate("""() => {
      const t = Date.now() / 1000;
      S.frames = Array.from({length: 3000}, (_, i) => ({id: i, t_start: t + i, t_end: t + i, channel: "ctrl→disp", hex: "01 02", flags: [], type: null}));
      S.byId = new Map(S.frames.map(f => [f.id, f])); S.oldestLoaded = 0; renderAll();
    }""")
    first = lambda: int(pg.get_attribute("#rows .frow", "data-id"))
    assert first() == 1000
    pg.click("#loadOlder")
    assert first() == 0
    assert pg.is_visible("#follow") and not pg.is_checked("#follow")
    pg.check("#follow")  # back to live: newest rows again
    assert first() == 1000
    assert not errors, errors


def test_failed_start_keeps_captured_messages(page):
    pg, errors = page
    _fresh(pg)
    pg.select_option("#source", "simulator")
    if "running" in (pg.get_attribute("#startBtn", "class") or ""):
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
    pg.click("#startBtn")
    pg.wait_for_selector("#startBtn.running")
    pg.wait_for_function("document.querySelectorAll('.frow').length >= 2")
    pg.click("#startBtn")
    pg.wait_for_selector("#startBtn:not(.running)")
    pg.wait_for_timeout(300)
    n = pg.locator(".frow").count()
    assert n >= 2
    pg.evaluate("""() => { const o = new Option('/dev/missing-adapter', '/dev/missing-adapter'); document.querySelector('#source').add(o); }""")
    pg.select_option("#source", "/dev/missing-adapter")
    pg.click("#startBtn")
    pg.wait_for_selector(".toast.err")
    assert "not found" in pg.inner_text("#toasts")
    assert pg.locator(".frow").count() == n
    errors[:] = [e for e in errors if "400" not in e]  # the expected failed start
    assert not errors, errors


def _start(pg, source):
    if "running" in (pg.get_attribute("#startBtn", "class") or ""):
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
    pg.select_option("#source", source)
    pg.click("#startBtn")


def _send_mode(pg):
    pg.click('#modeSeg [data-mode="send"]')
    if pg.is_visible("#ckOk"):
        for cb in pg.query_selector_all("#modalCard input[type=checkbox]"):
            cb.check()
        pg.click("#ckOk")
    pg.wait_for_selector("body.send-mode")


def test_modbus_demo_builder_and_reply(page):
    pg, errors = page
    _fresh(pg)
    _start(pg, "sim-modbus")
    pg.wait_for_selector(".frow .mb")
    assert "Read holding registers" in pg.inner_text(".frow .mb")
    assert pg.locator(".chan.d2c").count() >= 1  # slave → master
    pg.click(".frow:nth-child(2)")
    pg.wait_for_selector("#decoded .card")
    _send_mode(pg)
    pg.click('.tabs [data-tab="compose"]')
    assert pg.is_visible("#modbusBox")
    pg.select_option("#mbFn", "6")
    pg.fill("#mbStart", "2")
    pg.fill("#mbQty", "250")
    pg.click("#mbBuild")
    pg.wait_for_function("document.querySelector('#composeHex').value.startsWith('01 06 00 02 00 FA')")
    pg.click("#sendBtn")
    pg.wait_for_selector("#replyBox .result")
    assert "Write single register" in pg.inner_text("#replyBox") or "write single register" in pg.inner_text("#replyBox")
    pg.click("#startBtn")
    assert not errors, errors


def test_logic_analyzer_and_can_demos_and_guides(page):
    pg, errors = page
    _fresh(pg)
    import shutil
    if shutil.which("sigrok-cli"):
        _start(pg, "sim-la:i2c")
        pg.wait_for_selector(".frow")
        pg.wait_for_function("[...document.querySelectorAll('.chan')].some(e => e.textContent.includes('I²C 0x48 read'))")
    pg.select_option("#source", "la-file")
    assert pg.is_visible("#laProto")
    pg.select_option("#laProto", "spi")
    pg.wait_for_function("document.querySelectorAll('#laPins select').length === 5")  # CLK MOSI MISO CS + mode
    _start(pg, "sim-can")
    pg.wait_for_function("[...document.querySelectorAll('.chan')].some(e => e.textContent.includes('CAN 0x100'))")
    _send_mode(pg)
    pg.click('.tabs [data-tab="compose"]')
    pg.check("#waitReply")
    pg.fill("#composeHex", "300#07")
    pg.click("#sendBtn")
    pg.wait_for_selector("#replyBox .result")
    assert "CAN 0x301" in pg.inner_text("#replyBox")
    # name a CAN field scoped to its ID
    pg.click('#modeSeg [data-mode="sniff"]')
    pg.click("#startBtn")
    pg.wait_for_selector("#startBtn:not(.running)")
    row = pg.locator(".frow", has=pg.locator(".chan", has_text="CAN 0x100")).first
    row.click()
    pg.wait_for_selector("#cells .cell")
    pg.click('#cells .cell[data-i="0"]')
    pg.click('#cells .cell[data-i="1"]', modifiers=["Shift"])
    pg.click("#mkField")
    assert pg.is_checked("#ffChan")
    pg.select_option("#ffKind", "u16be")
    pg.fill("#ffName", "rpm")
    pg.click("#fieldForm button.primary")
    pg.wait_for_selector(".tname")
    # Pico target + wiring guides
    pg.click('.tabs [data-tab="compose"]')
    pg.select_option("#target", "pico-i2c")
    assert pg.is_visible("#picoBox") and pg.is_visible("#picoAddr")
    pg.select_option("#source", "sim-modbus")
    pg.click("#wiringBtn")
    assert "RS-485" in pg.inner_text("#modalCard h3")
    pg.click('#modalCard [data-g="pico"]')
    assert "GP4" in pg.inner_text("#modalCard")
    pg.click("#modalCard [data-close]")
    pg.set_viewport_size({"width": 390, "height": 844})
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert not errors, errors


def test_uart_tap_activity_from_two_virtual_ports(page, tmp_path):
    pg, errors = page
    pty = pytest.importorskip("pty")
    m1, s1 = pty.openpty()
    m2, s2 = pty.openpty()
    a, b = os.ttyname(s1), os.ttyname(s2)
    pg.route("**/api/ports", lambda r: r.fulfill(json={"ports": [{"device": a}, {"device": b}]}))
    try:
        _fresh(pg)
        if pg.locator("#startBtn").evaluate("(e) => e.classList.contains('running')"):
            pg.click("#startBtn")
            pg.wait_for_selector("#startBtn:not(.running)")
        pg.select_option("#frameKind", "fixed")
        pg.fill('#frameParams [data-k="length"]', "4")
        pg.click("#applyFraming")
        pg.select_option("#source", "uart-tap")
        pg.click("#refreshPorts")
        pg.select_option("#tapController", a)
        pg.select_option("#tapDisplay", b)
        assert pg.is_disabled('#modeSeg [data-mode="send"]')
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn.running")
        assert pg.is_visible("#wireMap")
        assert a in pg.inner_text("#wireControllerPort") and b in pg.inner_text("#wireDisplayPort")
        # Editing an input for next time must not relabel an active capture.
        assert not pg.is_visible("#sourceGroup")
        pg.click("#settingsToggle")
        pg.select_option("#tapController", b)
        assert a in pg.inner_text("#wireControllerPort")
        pg.click("#settingsToggle")
        assert pg.is_disabled("#wireDisplayPacket")
        pg.click("#markBtn")
        pg.fill("#markerLabel", "Pressed UP")
        pg.keyboard.press("Enter")
        pg.wait_for_function("document.querySelector('#eventSelect').selectedIndex > 0")
        os.write(m2, bytes.fromhex("65 01 02 03"))
        os.write(m1, bytes.fromhex("5A A5 01 42"))
        pg.wait_for_selector(".frow .chan.d2c")
        pg.wait_for_selector(".frow .chan.c2d")
        pg.wait_for_function("document.querySelector('#countController').textContent === '4 B' && document.querySelector('#countDisplay').textContent === '4 B'")
        pg.select_option("#direction", "disp→ctrl")
        assert pg.locator(".frow").count() == 1
        assert "Display → Controller" in pg.inner_text(".frow")
        pg.select_option("#direction", "")
        pg.wait_for_selector("#wireDisplayPacket[data-event-frame]")
        pg.wait_for_selector("#wireControllerPacket[data-event-frame]")
        assert "65 01 02 03" in pg.inner_text("#wireDisplayPacket")
        assert "5A A5 01 42" in pg.inner_text("#wireControllerPacket")
        assert pg.inner_text("#scopeTitle") == "Pressed UP"
        assert "position is not time" in pg.inner_text("#wireMap figcaption")
        assert pg.locator("#eventPackets [data-event-frame]").count() == 2
        assert "Host receive times" in pg.inner_text("#eventScope")
        assert pg.locator("#modal").is_hidden()
        pg.locator("#wireDisplayPacket").press("Enter")
        pg.wait_for_selector("#inspect:not(.hidden)")
        assert "Display → Controller" in pg.inner_text("#inspMeta")
        assert pg.locator("#cells .cell .v").all_text_contents() == ["65", "01", "02", "03"]
        assert b in pg.inner_text("#wireInspectSource")
        pg.click('[data-scope-view="timeline"]')
        assert pg.is_visible("#eventLanes") and not pg.is_visible("#wireMap")
        pg.select_option("#eventWindow", "5")
        pg.wait_for_function("document.querySelector('#axisAfter').textContent === '+5 s'")
        pg.wait_for_selector("#controllerTrack [data-event-frame]")
        pg.locator("#controllerTrack [data-event-frame]").first.click()
        pg.wait_for_function("document.querySelector('#inspMeta').textContent.includes('Controller → Display')")
        assert pg.locator("#cells .cell .v").all_text_contents() == ["5A", "A5", "01", "42"]
        pg.click('[data-scope-view="wire"]')
        pg.select_option("#eventWindow", "1")
        pg.wait_for_selector("#wireDisplayPacket[data-event-frame]")
        pg.wait_for_selector("#wireControllerPacket[data-event-frame]")
        pg.wait_for_selector("#toasts .toast", state="hidden")
        for width in (1440, 820, 390):
            pg.set_viewport_size({"width": width, "height": 900})
            assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            pg.screenshot(path=str(tmp_path / f"wire-map-{width}.png"), full_page=True, animations="disabled")
        pg.set_viewport_size({"width": 1440, "height": 900})
        saved = pg.evaluate("S.status.session")
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
        pg.click('.tabs [data-tab="protocol"]')
        pg.select_option("#sessionSel", saved)
        pg.click("#sessionLoad")
        pg.wait_for_function("document.querySelector('#eventSelect').options.length === 2")
        pg.select_option("#eventSelect", "0")
        pg.wait_for_selector("#wireDisplayPacket[data-event-frame]")
        pg.wait_for_selector("#wireControllerPacket[data-event-frame]")
        assert a in pg.inner_text("#wireControllerPort")
        assert not errors, errors
    finally:
        for fd in (m1, s1, m2, s2):
            os.close(fd)
