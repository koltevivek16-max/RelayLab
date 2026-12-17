"""Exercise the public explorer and operator boundary against an isolated ASGI server."""
import json
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright, expect
from relay.api import create_app
from relay.store import Store


class LocalHealth:
    def ping(self):
        return True

    def eval(self,*args):
        return 1,60

    def close(self):
        pass


with tempfile.TemporaryDirectory() as temp, socket.socket() as sock, sync_playwright() as pw:
    sock.bind(('127.0.0.1',0))
    origin = 'http://127.0.0.1:' + str(sock.getsockname()[1])
    secret = secrets.token_hex(24)
    app = create_app(Store(Path(temp)/'test.sqlite'),LocalHealth(),secret,public_status=True)
    server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
    thread = threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    try:
        for i in range(100):
            if server.started:
                break
            time.sleep(.1)
        assert server.started
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width':1366,'height':900})
        errors = []
        page.on('pageerror',lambda exc: errors.append(str(exc)))
        page.goto(origin)
        expect(page.locator('#summary')).to_have_text('All systems online')
        expect(page.locator('#play')).to_be_enabled(timeout=10000)
        page.keyboard.press('Space')
        expect(page.locator('#play')).to_have_attribute('aria-label','Play')
        page.click('#reset')
        expect(page.locator('#seek')).to_have_value('0')
        page.select_option('#speed','2')
        page.click('#play')
        expect(page.locator('#result')).to_have_text('Delivered',timeout=9000)
        expect(page.locator('#blocked')).to_have_text('1')
        page.emulate_media(reduced_motion='reduce')
        for mode, attempts, saved in [('healthy',1,1),('flaky',3,1),('offline',4,0),('rejected',1,0),('lost',2,1)]:
            page.click(f'[data-mode="{mode}"]')
            expect(page.locator('#attempts')).to_have_text(str(attempts),timeout=18000)
            expect(page.locator('#saved')).to_have_text(str(saved))
            with page.expect_download() as download:
                page.click('#download')
            data = json.loads(download.value.path().read_text())
            assert data['mode']==mode and data['attempts']==attempts
            assert 'id' not in data
            page.locator('#timeline button').first.click()
            expect(page.locator('#seek')).to_have_value('0')
        page.click('#pin')
        page.fill('#price','845')
        page.click('#run')
        expect(page.locator('#run-info')).to_contain_text('Test complete',timeout=18000)
        expect(page.locator('#amount')).to_have_text('₹845')
        expect(page.locator('.timing')).to_have_count(2)
        page.click('#pin')
        expect(page.locator('.timing')).to_have_count(1)
        for width in [320,360,768,1024,1440]:
            page.set_viewport_size({'width':width,'height':800})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        assert page.request.get(origin+'/api/events').status==401
        assert page.request.get(origin+'/example.json?mode=other').status==400
        assert not errors, errors
        browser.close()
        print('PASS: five recordings, controls, status, export and responsive layouts')
    finally:
        server.should_exit=True
        thread.join(10)
