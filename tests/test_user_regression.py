import csv
import io
import json
import os

import pytest

from test_ui_smoke import page, server


def tap_setup(pg):
    pty = pytest.importorskip("pty")
    master_a, slave_a = pty.openpty()
    master_b, slave_b = pty.openpty()
    def close():
        for fd in (master_a, slave_a, master_b, slave_b):
            os.close(fd)
    a, b = os.ttyname(slave_a), os.ttyname(slave_b)
    pg.route("**/api/ports", lambda r: r.fulfill(json={"ports": [{"device": a}, {"device": b}]}))
    pg.click("#tourSkip")
    pg.click('.tabs [data-tab="protocol"]')
    pg.fill("#projectNew", "user-journey")
    pg.click("#projectOpen")
    pg.wait_for_function("document.querySelector('#statusText').textContent.includes('user-journey')")
    use_fixed(pg, 4)
    pg.select_option("#source", "uart-tap")
    pg.click("#refreshPorts")
    pg.select_option("#tapController", a)
    pg.select_option("#tapDisplay", a)
    pg.click("#startBtn")
    pg.get_by_text("Choose different COM ports for the two TX lines").first.wait_for()
    assert not pg.locator("#startBtn").evaluate("(el) => el.classList.contains('running')")
    assert pg.is_disabled('#modeSeg [data-mode="send"]')
    pg.select_option("#tapDisplay", b)
    pg.click("#startBtn")
    pg.wait_for_selector("#startBtn.running")
    return master_a, master_b, close


def use_fixed(pg, size):
    pg.select_option("#frameKind", "fixed")
    pg.fill('#frameParams [data-k="length"]', str(size))
    with pg.expect_response(lambda r: r.url.endswith("/api/framing")) as applied:
        pg.click("#applyFraming")
    assert applied.value.ok


def test_user_capture_reopens_with_its_framing(page):
    pg, _ = page
    a, b, close = tap_setup(pg)
    try:
        pg.click("#markBtn")
        pg.fill("#markerLabel", "Fixture action")
        pg.keyboard.press("Enter")
        os.write(a, bytes.fromhex("E1 E2 E3 E4"))
        os.write(b, bytes.fromhex("A1 A2 A3 A4"))
        pg.wait_for_function("document.querySelectorAll('.frow').length === 2")
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
        pg.click('.tabs [data-tab="protocol"]')
        pg.wait_for_function("document.querySelector('#sessionSel').options.length >= 2")
        saved = pg.locator("#sessionSel option").nth(1).get_attribute("value")
        with pg.expect_download() as dl:
            pg.click("#logExport")
        blob = dl.value.path().read_text()
        records = [json.loads(line) for line in blob.splitlines()]
        assert {"ctrl→disp", "disp→ctrl"} <= {r.get("channel") for r in records}
        assert any(r.get("label") == "Fixture action" for r in records)
        # Reframe the active view, then start a separate capture with that rule.
        # Opening the first capture should preserve its own four-byte framing.
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn.running")
        pg.click("#settingsToggle")
        use_fixed(pg, 2)
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
        pg.select_option("#sessionSel", saved)
        pg.click("#sessionLoad")
        pg.get_by_text("Capture opened").first.wait_for()
        pg.wait_for_function("document.querySelectorAll('.frow').length >= 2")
        assert pg.locator(".frow").count() == 2
        assert pg.locator('#frameParams [data-k="length"]').input_value() == "4"
        assert set(pg.locator(".frow .hex").all_text_contents()) == {"E1 E2 E3 E4", "A1 A2 A3 A4"}
        assert "Fixture action" in pg.locator(".mrow").inner_text()
        with pg.expect_download() as csv_download:
            pg.get_by_role("link", name="Export messages (CSV)").click()
        rows = list(csv.DictReader(io.StringIO(csv_download.value.path().read_text())))
        assert {r["channel"]: r["hex"] for r in rows} == {
            "ctrl→disp": "E1 E2 E3 E4", "disp→ctrl": "A1 A2 A3 A4",
        }
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn.running")
        os.write(a, bytes.fromhex("21 22 23 24"))
        pg.wait_for_selector(".frow")
        assert pg.locator(".frow .hex").inner_text() == "21 22 23 24"
        with pg.expect_download() as fresh_log:
            pg.click("#logExport")
        meta = json.loads(fresh_log.value.path().read_text().splitlines()[0])
        assert meta["rule"] == {"kind": "fixed", "length": 4}
    finally:
        if pg.locator("#startBtn.running").is_visible():
            pg.click("#startBtn")
        close()


def test_find_results_cleared_when_starting_new_capture(page):
    pg, _ = page
    a, b, close = tap_setup(pg)
    try:
        os.write(a, bytes.fromhex("E1 E2 E3 E4"))
        os.write(b, bytes.fromhex("A1 A2 A3 A4"))
        pg.wait_for_function("document.querySelectorAll('.frow').length === 2")
        pg.select_option("#direction", "disp→ctrl")
        assert pg.locator(".frow").count() == 1
        pg.select_option("#direction", "")
        pg.click('.tabs [data-tab="find"]')
        pg.fill("#findQ", "161")
        pg.click("#findForm button")
        pg.locator("#findResults [data-go]").first.wait_for()
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn:not(.running)")
        pg.click("#startBtn")
        pg.wait_for_selector("#startBtn.running")
        # Frame IDs are reused. A hit for a prior capture can otherwise open an
        # unrelated frame in the new capture, highlighting an arbitrary byte.
        os.write(a, bytes.fromhex("23 24 25 26"))
        os.write(b, bytes.fromhex("33 34 35 36"))
        pg.wait_for_function("document.querySelectorAll('.frow').length === 2")
        assert pg.locator("#findResults [data-go]").count() == 0
    finally:
        if pg.locator("#startBtn.running").is_visible():
            pg.click("#startBtn")
        close()
