"""Operator-only simulations and opt-in Razorpay TEST subscriptions.
No production keys, workspace mutations, customer details or live payments.
"""
import base64
import http.client
import json
import os
import re
import secrets
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from .server import STATIC

# Illustrative prices in paise, independent of service entitlements.
PRICES = {'monthly': 49900, 'yearly': 499000}
TTL = 86400


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['start','renew','fail','recover','cancel','reset']
    period: Literal['monthly','yearly'] = 'monthly'
    revision: str = Field(pattern='^[a-f0-9]{24}$|^new$')


class GatewayAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['create','refresh','cancel','reconcile','dismiss']
    period: Literal['monthly','yearly']
    revision: str = Field(pattern='^[a-f0-9]{24}$|^new$')
    subscription_id: str | None = Field(default=None, pattern='^sub_[a-zA-Z0-9]{1,80}$')


def advance(state, request):
    action = request.action
    old = state.get('status','empty')
    if action == 'reset':
        return {}
    allowed = {'empty':('start',),'cancelled':('start',),
               'active':('renew','fail','cancel'),'past_due':('recover','cancel')}
    if action not in allowed.get(old,()):
        raise HTTPException(409,'Unavailable for the current subscription state.')
    if action=='start':
        state = dict(period=request.period,invoices=[])
    if action=='cancel':
        return {**state,'status':'cancelled'}
    history = list(state['invoices'])
    if action=='recover':
        history[-1] = {**history[-1],'paid':True}
    else:
        if len(history)>=36:
            raise HTTPException(409,'Reset the simulation after 36 invoices.')
        history.append(dict(number=len(history)+1,amount=PRICES[state['period']],paid=action!='fail'))
    return {**state,'status':'past_due' if action=='fail' else 'active','invoices':history}


def plans():
    if not re.fullmatch('rzp_test_[A-Za-z0-9]+',os.getenv('RAZORPAY_TEST_KEY_ID','')) or not os.getenv('RAZORPAY_TEST_KEY_SECRET'):
        return {}
    values={p:os.getenv('RAZORPAY_TEST_'+p.upper()+'_PLAN','') for p in PRICES}
    return {p:v for p,v in values.items() if re.fullmatch('plan_[a-zA-Z0-9]+',v)}


def provider(method,path,body=None):
    key=os.getenv('RAZORPAY_TEST_KEY_ID','')
    if not plans():
        raise HTTPException(503,'Test mode is not configured.')
    auth=base64.b64encode((key+':'+os.environ['RAZORPAY_TEST_KEY_SECRET']).encode()).decode()
    conn=http.client.HTTPSConnection('api.razorpay.com',timeout=6)
    try:
        conn.request(method,'/v1/'+path,json.dumps(body) if body is not None else None,
                     {'Content-Type':'application/json','Authorization':'Basic '+auth})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError
        data=json.loads(response.read(65537))
        if not isinstance(data,dict):
            raise ValueError
        return data
    except (OSError,http.client.HTTPException,ValueError):
        raise HTTPException(502,'Check the Razorpay test dashboard before trying again.') from None
    finally:
        conn.close()


def verify_plan(period,plan):
    detail=provider('GET','plans/'+plan)
    item=detail.get('item')
    if (detail.get('id')!=plan or detail.get('period')!=period or detail.get('interval')!=1
            or not isinstance(item,dict) or item.get('currency')!='INR'
            or item.get('amount')!=PRICES[period]):
        raise HTTPException(409,'Test plan ID, currency, amount or interval does not match.')


def gateway(current,request,remember=None):
    period=request.period
    plan=plans().get(period)
    if not plan:
        raise HTTPException(503,'Configure a Razorpay test plan first.')
    if request.action=='dismiss':
        if current.get('status')!='uncertain':
            raise HTTPException(409,'There is no uncertain creation to dismiss.')
        # Operator explicitly checked the provider dashboard. No provider record is changed.
        return {}
    reference=current.get('reference')
    if request.action=='create':
        if current.get('status') not in (None,'cancelled','completed','expired'):
            if current.get('status')=='uncertain':
                raise HTTPException(409,'Resolve the previous test creation before starting another.')
            raise HTTPException(409,'A test subscription already exists.')
        verify_plan(period,plan)
        reference=secrets.token_hex(12)
        if remember is not None:
            remember(dict(status='uncertain',reference=reference))
        result=provider('POST','subscriptions',dict(plan_id=plan,customer_notify=False,
                        total_count=12 if period=='monthly' else 2,quantity=1,
                        notes={'relaylab_reference':reference}))
    elif request.action=='reconcile':
        if current.get('status')!='uncertain' or not reference or not request.subscription_id:
            raise HTTPException(409,'An uncertain creation and test subscription ID are required.')
        verify_plan(period,plan)
        result=provider('GET','subscriptions/'+request.subscription_id)
        if result.get('id')!=request.subscription_id:
            raise HTTPException(502,'Mismatched test subscription.')
    else:
        sid=current.get('id','')
        if not re.fullmatch('sub_[a-zA-Z0-9]+',sid):
            raise HTTPException(409,'No test subscription.')
        path='subscriptions/'+sid
        result=(provider('POST',path+'/cancel',{'cancel_at_cycle_end':False})
                if request.action=='cancel' else provider('GET',path))
        if result.get('id')!=sid:
            raise HTTPException(502,'Mismatched test subscription.')
    count=result.get('paid_count',0)
    if (not isinstance(result.get('id'),str) or not re.fullmatch('sub_[a-zA-Z0-9]+',result['id'])
            or result.get('plan_id')!=plan or type(count) is not int or count<0
            or result.get('status') not in ('created','authenticated','active','pending','halted',
                                             'paused','cancelled','completed','expired')):
        raise HTTPException(502,'Unexpected test response.')
    if request.action in ('create','reconcile'):
        notes=result.get('notes')
        if (not isinstance(notes,dict) or notes.get('relaylab_reference')!=reference
                or result.get('quantity')!=1
                or result.get('total_count')!=(12 if period=='monthly' else 2)):
            raise HTTPException(409,'Test subscription does not match the recorded creation. Check your test dashboard.')
    return dict(id=result['id'],status=result['status'],paid_count=count,
                **({'reference':reference} if reference else {}))


def install(app,cache,operator,write_access):
    def read(name):
        try:
            return json.loads(cache.get('relay:test:'+name) or '{}')
        except Exception:
            raise HTTPException(503,'Sandbox storage unavailable.') from None

    def update(name,request,fn):
        key='relay:test:'+name
        try:
            with cache.lock(key+':lock',timeout=45,blocking_timeout=1):
                state=read(name)
                if request.revision!=state.get('revision','new'):
                    raise HTTPException(409,'The report changed. Refresh before continuing.')
                def save(result):
                    result['revision']=secrets.token_hex(12)
                    if name.startswith('gateway:'):
                        # Provider records outlive 24-hour local simulations.
                        if not cache.set(key,json.dumps(result)):
                            raise HTTPException(503,'Could not confirm test subscription storage.')
                    else:
                        cache.set(key,json.dumps(result),ex=TTL)
                if name.startswith('gateway:'):
                    # A durable-in-cache marker precedes the remote write. A lost
                    # reply leaves the marker so retry cannot silently create another.
                    result=fn(state,request,save)
                else:
                    result=fn(state,request)
                save(result)
                return result
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503,'Check the test dashboard and refresh before retrying.') from None

    @app.get('/billing')
    def page(_=Depends(operator)):
        return FileResponse(STATIC/'billing.html')

    @app.get('/billing.js')
    def script(_=Depends(operator)):
        return FileResponse(STATIC/'billing.js',media_type='text/javascript')

    @app.get('/manage/billing')
    def report(_=Depends(operator)):
        return dict(simulation=read('simulation'),prices=PRICES,
                    gateway={p:read('gateway:'+p) for p in plans()})

    @app.post('/manage/billing')
    def simulate(item:Action,_=Depends(write_access)):
        return update('simulation',item,advance)

    @app.post('/manage/billing/razorpay/{period}/{operation}')
    def inspect_test(period:Literal['monthly','yearly'], operation:Literal['verify','checkout'],
                     _=Depends(write_access)):
        plan=plans().get(period)
        if not plan:
            raise HTTPException(503,'Configure a Razorpay test plan first.')
        verify_plan(period,plan)
        if operation=='verify':
            return {'verified':True,'amount':PRICES[period],'currency':'INR'}
        # Fetch a fresh provider link only on request. Never persist it in Redis.
        state=read('gateway:'+period)
        sid=state.get('id','')
        if state.get('status')!='created' or not re.fullmatch('sub_[a-zA-Z0-9]+',sid):
            raise HTTPException(409,'Refresh the test subscription before checkout.')
        remote=provider('GET','subscriptions/'+sid)
        url=remote.get('short_url')
        if (remote.get('id')!=sid or remote.get('plan_id')!=plan or remote.get('status')!='created'
                or remote.get('quantity')!=1 or not isinstance(url,str)
                or not re.fullmatch(r'https://rzp[.]io(?:/[-_a-zA-Z0-9]+){1,4}',url)):
            raise HTTPException(409,'Checkout unavailable. Check your Razorpay test dashboard.')
        return {'url':url}

    @app.post('/manage/billing/razorpay')
    def test_subscription(item:GatewayAction,_=Depends(write_access)):
        return update('gateway:'+item.period,item,gateway)
