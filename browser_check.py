"""Optional end-to-end check. Requires Playwright and Chromium."""
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from relay.server import Lab

with tempfile.TemporaryDirectory() as tmp, Lab(Path(tmp)/'browser.sqlite') as lab, sync_playwright() as pw:
    threading.Thread(target=lab.serve_forever, daemon=True).start()
    lab.start_workers()
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={'width':1280,'height':900})
    errors = []
    page.on('pageerror',lambda err: errors.append(str(err)))
    page.goto(f'http://127.0.0.1:{lab.server_port}')
    def send(mode):
        page.select_option('#mode',mode)
        page.click('#send button:first-of-type')
    send('lost')
    expect(page.locator('#trace')).to_contain_text('Duplicate ignored',timeout=7000)
    page.click('#duplicate')
    expect(page.locator('#notice')).to_contain_text('Same key')
    send('offline')
    expect(page.locator('#replay')).to_be_visible(timeout=15000)
    page.click('#replay')
    expect(page.locator('#trace')).to_contain_text('Replays 1')
    send('healthy')
    send('flaky')
    expect(page.locator('.row .delivered')).to_have_count(4,timeout=9000)
    expect(page.locator('#metrics strong').last).to_have_text('4')
    page.locator('.row').last.click()
    expect(page.locator('#trace')).to_contain_text('Duplicate ignored')
    with page.expect_download() as saved:
        page.click('#export')
    import json
    assert json.loads(saved.value.path().read_text())['attempts']==2
    send('rejected')
    expect(page.locator('#trace')).to_contain_text('HTTP 422')
    page.select_option('#filter','dead')
    expect(page.locator('.row')).to_have_count(1)
    page.select_option('#filter','')
    expect(page.locator('.row')).to_have_count(5)
    page.click('#pause')
    expect(page.locator('#status')).to_have_text('Updates paused')
    page.fill('#search','Healthy')
    expect(page.locator('.row')).to_have_count(1)
    page.fill('#search','')
    page.click('#pause')
    expect(page.locator('#status')).to_have_text('Server online')
    expect(page.locator('#bars div')).to_have_count(30)
    page.screenshot(path='docs/console.png',full_page=True)
    page.set_viewport_size({'width':360,'height':800})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not errors, errors
    print('PASS • all scenarios, deduplication, replay, trace, phone width')
    browser.close()
    lab.shutdown()
