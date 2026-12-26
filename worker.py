"""Single-owner wrapper. Only the original R7 dispatcher may recover and claim jobs."""
import asyncio,fcntl,signal,threading,queue,time,os
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.orm import Session
import redis
from runtime import store,checkdb,secret
from backend import jobs

signals=queue.Queue(maxsize=1)
@event.listens_for(Session,'before_flush')
def changed(s,*_):
    if any(isinstance(x,store.Job) for x in s.dirty) or any(isinstance(x,store.Event) for x in s.new):
        s.info['committed_change']=True
@event.listens_for(Session,'after_rollback')
def discard(s):
    s.info.pop('committed_change',None)
@event.listens_for(Session,'after_commit')
def notify(s):
    if s.info.pop('committed_change',False):
        try:signals.put_nowait(True)
        except queue.Full:pass

def publish():
    client=redis.Redis(host='redis',password=secret('cache'),socket_connect_timeout=0.4,socket_timeout=0.5)
    while True:
        signals.get()
        try:client.publish('review.changed','1')
        except Exception:time.sleep(1)

async def run():
    stopped=asyncio.Event()
    loop=asyncio.get_running_loop()
    for sig in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(sig,stopped.set)
    threading.Thread(target=publish,daemon=True).start()
    dispatcher=asyncio.create_task(jobs.dispatcher())
    print('Worker owns R7 dispatcher | PostgreSQL queue | safe startup recovery',flush=True)
    try:
        while not stopped.is_set():
            if dispatcher.done():
                dispatcher.result()
                raise RuntimeError('dispatcher stopped')
            if await asyncio.to_thread(checkdb):
                Path('/tmp/worker.heartbeat').touch()
            try:await asyncio.wait_for(stopped.wait(),4)
            except asyncio.TimeoutError:pass
    finally:
        dispatcher.cancel()
        await asyncio.gather(dispatcher,return_exceptions=True)
        print('Worker stopped claiming jobs, awaiting executor shutdown',flush=True)

if __name__=='__main__':
    # Keep the lock through interpreter shutdown, including outstanding executor threads.
    owner=open('/opt/hj/.runtime/r7-dispatcher.lock','a')
    fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
    asyncio.run(run())
