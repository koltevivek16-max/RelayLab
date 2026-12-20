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
    def __init__(self):
        self.data={}
        self.mutex=threading.Lock()

    def get(self,key):
        return self.data.get(key)

    def lock(self,key,**kwargs):
        return self.mutex

    def set(self,key,value,**kwargs):
        self.data[key]=value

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
        expect(page.locator('#recovery')).to_contain_text('Separate backup unconfirmed')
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
        expect(page.locator('#sample-result')).to_contain_text('Orders saved 1')
        page.click('#next') if page.is_enabled('#next') else page.click('#previous')
        page.click('.recent summary')
        expect(page.locator('#runs button')).to_have_count(6)
        page.locator('#runs button').nth(1).click()
        expect(page.locator('.timing')).to_have_count(2)
        page.click('#clear-runs')
        expect(page.locator('#runs button')).to_have_count(0)
        for width in [320,360,768,1024,1440]:
            page.set_viewport_size({'width':width,'height':800})
            expect(page.locator('a[href="/console"]').first).to_be_visible()
            expect(page.locator('.navlinks')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        assert page.request.get(origin+'/api/events').status==401
        assert page.request.get(origin+'/example.json?mode=other').status==400
        assert not errors, errors
        # Disposable local workspace. No remote requests or production credentials.
        context = browser.new_context(http_credentials={'username':'operator','password':secret})
        team = context.new_page()
        team.on('pageerror',lambda exc: errors.append(str(exc)))
        team.goto(origin+'/console')
        team.set_viewport_size({'width':360,'height':800})
        expect(team.locator('#manage')).to_be_visible()
        assert team.evaluate('document.documentElement.scrollWidth <= innerWidth')
        team.click('#manage')
        expect(team.locator('#operations')).to_contain_text('queued')
        team.click('#check-health')
        expect(team.locator('#operations')).to_contain_text('overdue')
        with team.expect_download() as usage:
            team.click('#usage-report')
        assert usage.value.path().read_text().strip()=='workspace_id,month_utc,events'
        billing=context.new_page()
        billing.set_viewport_size({'width':360,'height':800})
        billing.on('pageerror',lambda exc: errors.append(str(exc)))
        billing.goto(origin+'/billing')
        billing.select_option('#period','yearly')
        billing.get_by_text('Start test',exact=True).click()
        expect(billing.locator('#stats')).to_contain_text('active')
        billing.get_by_text('Simulate failure',exact=True).click()
        expect(billing.locator('#stats')).to_contain_text('past_due')
        billing.get_by_text('Retry payment',exact=True).click()
        expect(billing.locator('#stats')).to_contain_text('active')
        assert billing.evaluate('document.documentElement.scrollWidth <= innerWidth')
        with billing.expect_download() as invoice:
            billing.locator('#invoices button').first.click()
        assert 'SIMULATION ONLY' in invoice.value.path().read_text(encoding='utf8')
        billing.on('dialog',lambda d:d.accept())
        billing.get_by_text('Cancel subscription',exact=True).click()
        expect(billing.locator('#stats')).to_contain_text('cancelled')
        # Exercise hosted checkout rendering without contacting a payment service.
        simulated_gateway={'id':'sub_sample','status':'created','paid_count':0}
        def test_gateway(route):
            path=route.request.url.split('/manage/billing',1)[1]
            if path=='/razorpay/monthly/verify':
                route.fulfill(json={'verified':True,'amount':49900,'currency':'INR'})
            elif path=='/razorpay/monthly/checkout':
                route.fulfill(json={'url':'https://rzp.io/i/example'})
            elif path=='/razorpay' and route.request.method=='POST':
                data=route.request.post_data_json
                assert data['action']=='reconcile' and data['subscription_id']=='sub_sample'
                simulated_gateway.clear()
                simulated_gateway.update(id='sub_sample',status='created',paid_count=0)
                route.fulfill(json=simulated_gateway)
            else:
                route.fulfill(json={'simulation':{},'prices':{'monthly':49900,'yearly':499000},
                                    'gateway':{'monthly':simulated_gateway}})
        billing.route('**/manage/billing**',test_gateway)
        billing.reload()
        billing.get_by_text('Verify test plan',exact=True).click()
        expect(billing.locator('#gateway')).to_contain_text('Verified')
        billing.get_by_text('Get test checkout',exact=True).click()
        expect(billing.locator('#gateway a')).to_have_attribute('href','https://rzp.io/i/example')
        expect(billing.locator('#gateway a')).to_have_attribute('rel','noopener noreferrer')
        assert billing.evaluate('document.documentElement.scrollWidth <= innerWidth')
        simulated_gateway.clear()
        simulated_gateway.update(status='uncertain',reference='test-reference',revision='a'*24)
        billing.reload()
        expect(billing.locator('#gateway')).to_contain_text('Creation unconfirmed')
        expect(billing.get_by_text('create test subscription',exact=True)).to_have_count(0)
        billing.get_by_placeholder('sub_…').fill('sub_sample')
        billing.get_by_text('Recover test subscription',exact=True).click()
        expect(billing.locator('#message')).to_have_text('Test subscription recovered.')
        expect(billing.locator('#gateway')).to_contain_text('sub_sample')
        billing.close()
        team.fill('#signin [name=key]','rl_invalid')
        team.click('#signin button')
        expect(team.locator('#message')).to_contain_text('Invalid or revoked key')
        team.fill('#create [name=name]','Sample')
        team.fill('#create [name=target]','https://ci.invalid/hook')
        team.click('#create button')
        expect(team.locator('#value')).to_contain_text('invite_')
        code = team.inner_text('#value')
        with team.expect_download() as archive:
            team.click('#backup')
        assert archive.value.suggested_filename.endswith('.rlbackup')
        team.fill('#join [name=name]','Owner')
        team.fill('#join [name=code]',code)
        team.click('#join button')
        expect(team.locator('#title')).to_have_text('Sample')
        team.click('#hide')
        team.click('#pause-feed')
        expect(team.locator('#pause-feed')).to_have_attribute('aria-pressed','true')
        team.click('#format')
        assert '\n' in team.input_value('#push textarea')
        team.click('#push button')
        expect(team.locator('#stats')).to_contain_text('1 / 500')
        team.fill('#query','missing')
        expect(team.locator('#match-count')).to_have_text('0 of 1 shown')
        team.fill('#query','')
        team.click('#strip button')
        expect(team.locator('#jobs details')).to_have_attribute('open','')
        team.click('#pause-feed')
        team.fill('#grant [name=label]','Client')
        team.click('#grant button')
        expect(team.locator('#value')).to_contain_text('rl_')
        team.set_viewport_size({'width':360,'height':800})
        assert team.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors, errors
        browser.close()
        print('PASS: five recordings, controls, status, export and responsive layouts')
    finally:
        server.should_exit=True
        thread.join(10)
