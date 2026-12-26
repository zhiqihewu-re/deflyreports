import asyncio
import json
import time

from .store import END


def frame(event, body):
    return f"event: {event}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


async def stream(store, key, since, limit=1800, authorized=None):
    started = time.monotonic()
    heartbeat = started
    if authorized and not await asyncio.to_thread(authorized):
        return
    status, events = await asyncio.to_thread(store.snapshot, key)
    stages = {}
    for ev in events:
        if ev["type"] in ("stage_progress", "stage_done"):
            done = ev["type"] == "stage_done"
            stages[ev["stage"]] = {
                "done": done,
                "progress": 1.0 if done else ev["data"]["progress"],
            }
    yield frame(
        "snap",
        {
            "type": "snap",
            "stage_stream": stages,
            "since": since,
            "events_seq": events[-1]["seq"] if events else 0,
            "task_status": status,
        },
    )
    while True:
        if authorized and not await asyncio.to_thread(authorized):
            return
        for ev in events:
            if ev["seq"] > since:
                since = ev["seq"]
                yield frame("evt", ev)
        if status in END:
            yield frame("done", {"status": status})
            return
        now = time.monotonic()
        if now - started >= limit:
            yield frame("done", {"status": "timeout", "msg": "事件流会话超时"})
            return
        if now >= heartbeat:
            yield ": hb\n\n"
            heartbeat = now + 15
        await asyncio.sleep(1)
        status, events = await asyncio.to_thread(store.snapshot, key)
