"""API process only. Database authority and cryptographic key stay inside this project."""
import asyncio
import contextlib
import os
from pathlib import Path
from urllib.parse import quote
import redis.asyncio as aioredis
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

def secret(name):
    return Path('/run/secrets',name).read_text().strip()

if os.environ.get('DEFLY_STANDALONE')!='1' or not Path('/.dockerenv').exists():
    raise RuntimeError('container-only entry point')
mock_review = os.environ.get('DEFLY_DEVELOPMENT_MOCK') == '1'
if mock_review and os.environ.get('DEFLY_SESSION_COOKIE') != 'defly_development_session':
    raise RuntimeError('mock reviews require the development environment')
os.environ.update(
    METRA_DATABASE_URL='postgresql+psycopg2://defly:'+quote(secret('pg'),safe='')+'@postgres:5432/defly_review',
    METRA_DEV_LOCAL='0',METRA_USERS='',METRA_MASTER_KEY='',
    METRA_LOCAL_MODELS='127.0.0.1:4000' if mock_review else '',B2_LOCAL='no',
    STD_APP_RO_PASSWORD=secret('standard'))
from backend import store,accounts,main,v4_meter
assert store.db.url.host=='postgres' and store.db.url.database=='defly_review'
assert v4_meter.transport is None and accounts.COOKIE in (
    'defly_stack_session', 'defly_production_session', 'defly_development_session'
)
if mock_review:
    v4_meter.enable_development_mock()

# Workers publish an empty invalidation only after a database commit. SSE always
# authenticates and rereads its own authorized job. Lost signals fall back to polling.
class Ticks:
    def __init__(self):
        self.tick=asyncio.Event()
    async def wait(self):
        try:await asyncio.wait_for(self.tick.wait(),1)
        except asyncio.TimeoutError:pass
    async def listen(self):
        backoff=1
        while True:
            try:
                async with aioredis.Redis(host='redis',password=secret('cache'),socket_connect_timeout=1,health_check_interval=20) as client:
                    async with client.pubsub() as listener:
                        await listener.subscribe('review.changed')
                        print('API notification listener ready',flush=True)
                        backoff=1
                        async for msg in listener.listen():
                            if msg['type']=='message':
                                previous=self.tick
                                self.tick=asyncio.Event()
                                previous.set()
            except Exception:
                print('notification unavailable, polling continues',flush=True)
                await asyncio.sleep(backoff)
                backoff=min(30,backoff*2)

def checkdb():
    with store.db.connect() as conn:
        return conn.scalar(text('select 1'))==1

@contextlib.asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(main.upgrade,store.db)
    with Session(store.db) as s,s.begin():
        accounts.setup(s)
        if not s.scalar(select(accounts.User.id).limit(1)):
            accounts.register(s,'owner',secret('initial'),'local','admin')
    from backend.integration.company import configure
    await asyncio.to_thread(configure, store.db)
    ticks=Ticks()
    main.app.state.notification=ticks
    subscription=asyncio.create_task(ticks.listen())
    print('API ready | execution disabled | PostgreSQL',flush=True)
    try:yield
    finally:
        subscription.cancel()
        with contextlib.suppress(asyncio.CancelledError):await subscription

from backend.integration.mounted import Integration
fixtures = {'https://files.invalid/defly-demo.txt': (
    b'Defly synthetic inspection report for tenant dispatch tests. No customer data.\n',
    'text/plain',
)} if mock_review else None
integration = Integration(Path('/opt/hj/.runtime/company-integration-v5'), fixtures=fixtures)

@contextlib.asynccontextmanager
async def combined(app):
    async with lifespan(app), integration.running():
        yield

main.app.router.lifespan_context=combined
async def app(scope,receive,send):
    if scope['type']=='http':
        path=scope['path']
        if path.startswith('/api/integration/'):
            return await integration(scope,receive,send)
        if path=='/healthz':
            return await JSONResponse({'role':'api','dispatcher':False},status_code=200 if await asyncio.to_thread(checkdb) else 503)(scope,receive,send)
        if scope['method']!='GET' and path.startswith(('/api/library/builds/','/api/library/publish/')):
            return await JSONResponse({'detail':'共享规范索引只读'},403)(scope,receive,send)
    return await main.app(scope,receive,send)
