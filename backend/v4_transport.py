"""Shared transport and settlement for V5.1. Bounded general-review recovery before acceptance only."""

import asyncio
import time
from hashlib import sha256
from math import ceil

import httpx

from . import network_probe, studio, v4_meter
from .agents import bailian, chat_endpoint, compact, validate_url
from .page_image_cache import PageImages, SourceChanged
from .v4_images import encode_image, render


async def run_review(result, cfg, plan, paths, save, write, reserve, settle, originals):
    from .v5_review import review

    if (
        plan.get("engine") != "V5.1"
        or cfg.runtime.get("engine") != "V5.1"
        or plan.get("parent")
    ):
        raise ValueError("历史任务禁止派发")

    validate_url(cfg.url)
    transport = v4_meter.select(cfg, plan["estimate"])
    async with httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        event_hooks={"response": [network_probe.response_headers]},
    ) as http:
        client = Client(http, cfg, plan, paths, write, reserve, settle, originals)
        try:
            audit = await review(result, client, save, write)
            originals.check()
            return audit
        finally:
            client.page_images.close()


def forecast(c, s, ip, images, batch=1, count=0):
    op = s["reasoning"] + (s.get("outputLimit") or s["output"])
    return {
        "batch": batch,
        "pages": list(images),
        "images": list(images),
        "input": ip,
        "output": op,
        "tokens": ip + op,
        "cost": studio.cost(c, ip, op, s),
        "seconds": min(s["timeout"], ceil(6 + op / 90)),
        "requests": 1,
    }


def total(items):
    return {k: round(sum(x[k] for x in items), 9) for k in studio.RESOURCES}


class Client:
    def __init__(self, http, c, plan, paths, write, reserve, settle, originals=None):
        self.originals = originals
        self.page_images = PageImages(originals, c.runtime.get("generalOnly"))
        self.http, self.c, self.plan, self.paths = http, c, plan, paths
        self.write, self.reserve, self.settle = write, reserve, settle
        self.stages = {s["role"]: s for s in c.runtime["stages"]}
        from . import v5_transport
        from .v5_contract import REVISION, concurrency

        if plan.get("engine") != "V5.1" or c.runtime.get("engine") != "V5.1":
            raise ValueError("禁止派发历史合同")
        self.receipt_contract = REVISION
        self.build_packet = v5_transport.packet
        self.decode_answer = lambda raw, role, data, state: v5_transport.decode(
            raw, state
        )
        self.pool = asyncio.Semaphore(
            min(concurrency(), plan["estimate"]["concurrency"])
        )
        log = plan.get("_journal", {})
        self.start = log.get("start", time.monotonic()) - log.get("elapsed", 0)
        self.used = [
            dict(x, tokens=x["input"] + x["output"]) for x in log.get("usage", [])
        ]
        self.cache = log.get("answers", {})
        self.pending = {}
        self.blocked_provider = None
        self.requests = []
        self.sent = set()
        self.tail = {
            (s["role"], b["batch"]): b
            for s in plan["estimate"]["stages"]
            if s["role"] in ("核心", "结论", "分级")
            for b in s["batches"]
        }

    def trim_forecast(self, role, limit):
        # Only the advisory forecast changes. Never touch live tickets or usage.
        for key in list(self.tail):
            if key[0] == role and key[1] > limit:
                self.tail.pop(key)

    def image(self, k, clip):
        f, p = map(int, k.split("."))
        if not 1 <= f <= len(self.paths):
            raise ValueError("原件文件号无效")
        img = render(self.paths[f - 1], p)
        if isinstance(clip, dict):
            from PIL import Image

            w, h = img.size
            crops = [
                img.crop(
                    (
                        max(0, int(w * a) - 4),
                        max(0, int(h * b) - 4),
                        min(w, int(w * c) + 4),
                        min(h, int(h * d) + 4),
                    )
                )
                for a, b, c, d in clip[k]
            ]
            img = Image.new(
                "RGB",
                (max(x.width for x in crops), sum(x.height for x in crops)),
                "white",
            )
            offset = 0
            for crop in crops:
                img.paste(crop, (0, offset))
                offset += crop.height
        elif clip:
            w, h = img.size
            img = img.crop(
                (
                    max(0, int(w * clip[0]) - 8),
                    max(0, int(h * clip[1]) - 8),
                    min(w, int(w * clip[2]) + 8),
                    min(h, int(h * clip[3]) + 8),
                )
            )
        return encode_image(img), img.size

    async def call(self, role, data, labels, batch=1, clip=None, gaps=()):
        queued_at = time.time()
        queued = time.monotonic()
        async with self.pool:
            waited = time.monotonic() - queued
            state = dict(
                role=role,
                batch=batch,
                queuedAt=queued_at,
                scope="本包",
                state="未执行",
                settlement="未预留",
                poolWaitSeconds=round(waited, 6),
            )
            self.requests.append(state)
            begin = time.monotonic()
            try:
                with network_probe.scope():
                    return await self._send(
                        role, data, labels, batch, clip, gaps, waited
                    )
            except Exception as exc:
                if isinstance(
                    exc, (TimeoutError, httpx.TimeoutException)
                ) and state.get("sentAt"):
                    message = f"{role}请求超时（时限 {state['timeout']} 秒），未对用量未知的请求重发。供应商用量未知，保留预留。"
                    if role == "通用" and not self.c.runtime.get("generalOnly"):
                        message += "其余板块仍可能继续派发并产生费用。"
                    state.update(state="超时", reason=message)
                    raise ValueError(message) from exc
                if isinstance(exc, SourceChanged):
                    self.page_images.close()
                state["reason"] = (
                    str(exc)
                    if type(exc) == ValueError
                    and any(
                        w in str(exc)
                        for w in (
                            "授权",
                            "容量",
                            "重发",
                            "停止",
                            "HTTP",
                            "余额",
                            "确认",
                            "用量",
                        )
                    )
                    else type(exc).__name__
                )
                if state["state"] == "派发中":
                    state["state"] = "失败"
                raise
            finally:
                state["endedAt"] = time.time()
                state["elapsedSeconds"] = round(time.monotonic() - begin, 4)

    async def _post(self, role, body, timeout, state, record, ticket):
        # One reservation. Never replay a read/write timeout, partial answer
        # or an error carrying usage. Both attempts share the original deadline.
        for attempt in (1, 2):
            state["attempts"] = attempt
            try:
                response = await self.http.post(
                    chat_endpoint(self.c.url),
                    headers={"Authorization": "Bearer " + self.c.key} if self.c.key else {},
                    json=body, timeout=timeout, extensions=network_probe.extensions(),
                )
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
                network_probe.finish(exc)
                if role != "通用" or attempt == 2:
                    raise
                reason, delay = type(exc).__name__, 0.5
            except BaseException as exc:
                network_probe.finish(exc)
                raise
            else:
                network_probe.finish()
                if (role != "通用" or attempt == 2
                        or response.status_code not in (429, 503)):
                    return response
                try:
                    error = response.json()
                except (ValueError, RecursionError):
                    return response
                if (not isinstance(error, dict) or not error.get("error")
                        or error.get("choices") or error.get("usage")):
                    return response
                reason = f"HTTP {response.status_code}"
                seconds = response.headers.get("Retry-After", "1").strip()
                if not seconds.isdecimal() or len(seconds) > 3 or int(seconds) >= timeout:
                    return response
                delay = int(seconds)
            state["retryReason"] = reason
            record(role, "通用请求连接失败或服务暂拒，限一次重试", requestId=ticket,
                   reason=reason, delay=delay)
            await asyncio.sleep(delay)
            if self.originals:
                self.originals.check()

    async def _send(self, r, data, labels, batch, clip, gaps, waited=0):
        s = self.stages[r]
        if labels and (
            not self.plan.get("images")
            or not studio.can_image(self.c.runtime, r)
            or not set(labels) <= set(self.plan["estimate"]["imageScopes"][r])
        ):
            raise ValueError("原图范围未授权")
        if list(studio.capability_errors(s, bool(labels))):
            raise ValueError("模型能力未确认")

        urls, sizes, pdfs = {}, {}, set()
        state = next(
            x for x in reversed(self.requests) if x["role"] == r and x["batch"] == batch
        )
        if self.originals:
            self.originals.check()
        for k in labels:
            f, page = map(int, k.split("."))
            if not 1 <= f <= len(self.paths) or page < 1:
                raise ValueError("原件页号无效")
            path = self.paths[f - 1]
            if path.suffix.lower() == ".pdf":
                pdfs.add(path)
            try:
                urls[k], sizes[k] = self.page_images.get(
                    path, page, clip, lambda k=k: self.image(k, clip)
                )
            except SourceChanged:
                raise
            except Exception:
                if self.originals:
                    self.originals.check(pdfs)
                state.setdefault("missingImages", []).append(k)
        if labels and not urls:
            raise ValueError("本包原图全部不可读，未派发")
        labels = {k: labels[k] for k in urls}
        state["images"] = list(labels)
        # Keep declared membership intact. The image list records actual delivery.
        body, ip = self.build_packet(s, data, labels, sizes, urls)
        need = forecast(self.c, s, ip, labels, batch, len(data.get("问题", [])))
        signature = sha256(
            compact([self.receipt_contract, r, batch, body]).encode()
        ).hexdigest()
        # Verify once per PDF per packet, including before replaying a receipt.
        if self.originals:
            self.originals.check(pdfs)
        self.tail.pop((r, batch), None)
        if signature in self.cache:
            state.update(state="复用回执", settlement="已结算")
            return self.decode_answer(self.cache[signature], r, data, state)
        if self.blocked_provider:
            state.update(scope="服务", reason=self.blocked_provider)
            raise ValueError(self.blocked_provider)
        if (r, batch) in self.sent or any(
            x["role"] == r and x["batch"] == batch for x in self.used
        ):
            raise ValueError("已有回执，输入变化，禁止重发")
        hard_limits, capacity_alerts = studio.capacity_check(s, need)
        if capacity_alerts:
            state["capacityAlerts"] = capacity_alerts
        if hard_limits:
            raise ValueError("超出模型容量，未派发")
        tail = total(list(self.tail.values()))
        lim = self.c.runtime["limits"]
        demand = total([*self.used, *self.pending.values(), need, tail])
        remaining = lim["seconds"] - (time.monotonic() - self.start) - tail["seconds"]
        alerts = [
            k for k in ("requests", "tokens", "cost") if demand[k] > lim[k] + 1e-10
        ]
        if remaining < need["seconds"]:
            alerts.append("seconds")
        if self.plan["estimate"].get("measurementOnly") and not v4_meter.measuring(
            self.c
        ):
            raise ValueError("计量模拟器不可用")
        advisory = self.plan["estimate"].get("budgetPolicy") == "advisory-v1"
        if not advisory and alerts:
            if alerts[0] == "seconds":
                raise ValueError("授权时间不足以完成本次及收尾")
            raise ValueError(f"{alerts[0]} 余额不足以完成本次及收尾")
        timeout = s["timeout"] if advisory else min(remaining, s["timeout"])
        snapshot = {
            "role": r,
            "batch": batch,
            "images": list(labels),
            "dimensions": sizes,
            "clips": clip,
            "templateVersion": self.plan["engine"],
            "receiptContract": getattr(self, "receipt_contract", None),
            "remainingForecast": tail,
            "budgetAlerts": alerts,
            "poolWaitSeconds": round(waited, 6),
            "forecastWithTail": demand,
            "system": body["messages"][0]["content"],
            "user": compact(
                [
                    p["text"]
                    for p in body["messages"][1]["content"]
                    if p["type"] == "text"
                ]
            ),
            "originalDigests": {
                k: sha256(v.encode("ascii")).hexdigest() for k, v in urls.items()
            },
            "standardImageDigests": [
                sha256(uri.encode("ascii")).hexdigest()
                for _, uri, _ in data.get("_标准图", [])
            ],
            "finishReasonCaptured": True,
            "evidence": [
                {k: e.get(k) for k in ("规范键", "版本", "状态")}
                for e in data.get("证据", [])
            ],
            "gaps": list(gaps),
            "parameters": {k: v for k, v in body.items() if k != "messages"},
            "model": body["model"],
            "signature": signature,
            "estimatedInput": ip,
            "timeout": timeout,
        }
        if capacity_alerts:
            snapshot["capacityAlerts"] = capacity_alerts
        if r == "结论":
            snapshot["inputVersion"] = "conclusion-v4"
        ticket = self.reserve(need, r, snapshot)
        self.sent.add((r, batch))
        state.update(
            sentAt=time.time(),
            timeout=timeout,
            requestId=ticket,
            state="派发中",
            settlement="在途",
        )
        def record(*args, **fields):
            try:
                self.write(*args, **fields)
            except Exception as exc:
                if isinstance(exc, SourceChanged) or type(exc).__name__ == "Stopped":
                    raise
                state["receiptStorageFailed"] = True

        self.pending[ticket] = dict(need, role=r)
        start = time.monotonic()
        try:
            async with asyncio.timeout(timeout):
                resp = await self._post(r, body, timeout, state, record, ticket)
            state["httpStatus"] = resp.status_code
            if resp.status_code in (401, 402, 403):
                self.blocked_provider = (
                    f"服务鉴权或余额 HTTP {resp.status_code}，停止新增请求"
                )
                state.update(scope="服务")
            try:
                obj = resp.json()
            except (ValueError, RecursionError):
                obj = {}
            if not isinstance(obj, dict):
                obj = {}
            error = obj.get("error", obj)
            if isinstance(error, dict) and resp.status_code in (400, 413, 422):
                # Persist only the classification, never the third-party message.
                code = str(error.get("code", "")).lower()
                message = str(error.get("message", "")).lower()
                if code in (
                    "context_length_exceeded",
                    "input_length_exceeded",
                    "max_tokens_exceeded",
                ) or any(
                    marker in message
                    for marker in (
                        "maximum context length",
                        "range of input length should be [1,",
                        "range of max_tokens should be [1,",
                        "input length should be in range",
                        "input length exceeds",
                        "max_tokens should be in range",
                        "context length exceeded",
                        "context_length_exceeded",
                    )
                ):
                    state["capacityRejected"] = True
            if not resp.is_success:
                record(
                    r,
                    "供应商容量拒绝，未重发"
                    if state.get("capacityRejected")
                    else "供应商返回异常，未重发",
                    httpStatus=resp.status_code,
                    requestId=ticket,
                )
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            i, o = usage.get("prompt_tokens"), usage.get("completion_tokens")
            choices = obj.get("choices")
            choice = (
                choices[0]
                if isinstance(choices, list)
                and choices
                and isinstance(choices[0], dict)
                else {}
            )
            if not isinstance(choice.get("message"), dict):
                choice = {}
            raw = (
                (choice.get("message") or {}).get("content")
                if resp.is_success and not obj.get("error")
                else ""
            )
            if isinstance(choices, list) and len(choices) > 1:
                record(r, "附加响应原文", requestId=ticket, extraResponses=[
                    {"index": i, "content": (x.get("message") or {}).get("content"),
                     "finish": x.get("finish_reason")}
                    for i, x in enumerate(choices[1:], 1)
                    if isinstance(x, dict) and isinstance(x.get("message"), dict)
                ])
                state["extraChoices"] = len(choices) - 1
            if raw is not None and not isinstance(raw, str):
                record(r, "非文本响应", requestId=ticket, responseContent=raw)
                state["nonTextContent"] = True
            raw = raw if isinstance(raw, str) else ""
            state["receiptFinishReason"] = choice.get("finish_reason")
            try:
                answer, broken = self.decode_answer(raw, r, data, state)
            except (ValueError, RecursionError, OverflowError):
                answer, broken = {}, True
            if (
                type(i) == type(o) == int
                and min(i, o) >= 0
                and i + o > 0
                and usage.get("total_tokens", i + o) == i + o
            ):
                receipt = {
                    "role": r,
                    "batch": batch,
                    "input": i,
                    "output": o,
                    "tokens": i + o,
                    "cost": studio.cost(self.c, i, o, s),
                    "requests": 1,
                    "seconds": round(time.monotonic() - start, 3),
                    "model": body["model"],
                    "images": list(labels),
                    "estimatedInput": ip,
                    "structured": not broken,
                    "finishReason": choice.get("finish_reason"),
                    "poolWaitSeconds": round(waited, 6),
                    "budgetAlerts": alerts,
                    "inputPrice": s["inputPrice"],
                    "outputPrice": s["outputPrice"],
                    "reasoningTokens": usage["completion_tokens_details"].get(
                        "reasoning_tokens"
                    )
                    if isinstance(usage.get("completion_tokens_details"), dict)
                    else None,
                }
                thinking = receipt.get("reasoningTokens")
                visible = (
                    o - thinking
                    if type(thinking) is int and 0 <= thinking <= o
                    else None
                )
                receipt["visibleTokens"] = visible
                for key in ("receiptEquivalentDuplicates", "receiptDuplicateConflicts"):
                    if key in state:
                        receipt[key] = state[key]
                receipt["usageAlerts"] = [
                    name
                    for name, flag in (
                        ("输出超预估", o > need["output"]),
                        (
                            "总输出超参考值"
                            if "maxCompletion" in s.get("capacityAdvisory", ())
                            else "总输出超本地配置",
                            o > s["maxCompletion"],
                        ),
                        (
                            "上下文用量超参考值"
                            if "contextWindow" in s.get("capacityAdvisory", ())
                            else "上下文用量与容量不符",
                            i + o > s["contextWindow"],
                        ),
                    )
                    if flag
                ]
                hard = (
                    1_000_000
                    if body["model"] == "qwen3.8-flash" and bailian(self.c.url)
                    else s["contextWindow"]
                )
                receipt["reusable"] = bool(
                    raw
                    and not broken
                    and choice.get("finish_reason") == "stop"
                    and i + o <= hard
                )
                try:
                    self.settle(ticket, receipt, raw, signature)
                except Exception as exc:
                    if isinstance(exc, SourceChanged) or type(exc).__name__ == "Stopped":
                        raise
                    # A failed usage transaction must not consume the only
                    # copy of a returned answer. Do not retry or release funds.
                    state.update(state="回执保存异常", settlement="用量未知")
                    self.blocked_provider = "回执保存异常，停止新增请求"
                    record(r, "结算异常，保留原始回执", requestId=ticket,
                           reviewResponse=raw, finishReason=choice.get("finish_reason"))
                    return answer, True
                del self.pending[ticket]
                self.used.append(receipt)
                state.update(
                    settlement="已结算",
                    input=i,
                    output=o,
                    cost=receipt["cost"],
                    providerSeconds=receipt["seconds"],
                    alerts=receipt["usageAlerts"],
                )
                if i + o > hard:
                    broken = True
            if ticket in self.pending and raw:
                record(
                    r,
                    "用量未知的原始回执",
                    requestId=ticket,
                    reviewResponse=raw,
                    finishReason=choice.get("finish_reason"),
                )
            if not resp.is_success or obj.get("error"):
                if state.get("capacityRejected"):
                    raise ValueError(f"供应商容量拒绝 HTTP {resp.status_code}，未重发")
                raise ValueError(f"供应商请求失败 HTTP {resp.status_code}，未重发")
            if ticket in self.pending and not raw:
                raise ValueError("本包未返回有效内容及用量，保留预留")
            partial = broken or choice.get("finish_reason") != "stop"
            if choice.get("finish_reason") == "length":
                state["reason"] = "供应商回执截断（finish_reason=length），未自动重发。"
            elif r == "结论" and partial:
                state["reason"] = (
                    "⑤回执截断或结构异常，仅保留可解析的完整字段，未自动重发。"
                )
            if ticket not in self.pending and not partial and receipt["reusable"]:
                self.cache[signature] = raw
            state["state"] = "截断或结构异常" if partial else "已返回"
            return answer, partial
        finally:
            if ticket in self.pending:
                state["settlement"] = "用量未知"
                record(
                    r,
                    "本包用量未知，保留原预留且不重发",
                    requestId=ticket,
                    unsettled=True,
                    batch=batch,
                    seconds=round(time.monotonic() - start, 3),
                )
