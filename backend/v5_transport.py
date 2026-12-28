"""V5 packet sizing and format recovery. Request settlement stays in the shared client."""

from . import studio, v4_meter, v5_contract as contract
from .agents import compact


def packet(stage, data, labels, sizes, urls=None):
    role = stage["role"]
    prompt = contract.PROMPTS[role]
    allowed = {
        "通用": set(),
        "框架": set(),
        "技术": {"审查资料", "待核量", "补充任务", "记录试验参数", "方法规范", "_标准图"},
        "核心": {"审查资料", "技术复算结果", "报告核心数据", "核算结果", "支撑资料", "用途未确定的关联资料", "关联说明", "判定资料", "_标准图"},
        "结论": {"报告总结论", "逐项审查", "已发现问题"},
        "分级": {"问题"},
    }
    if set(data) - allowed[role] or (labels and role in ("结论", "分级")):
        raise ValueError("请求超出阶段范围")
    payload = {k: v for k, v in data.items() if k != "_标准图"}
    parts = [{"type": "text", "text": compact(payload)}] if payload else []
    for key in labels:
        parts.extend(
            (
                {"type": "text", "text": f"页ID {key}"},
                {
                    "type": "image_url",
                    "image_url": {"url": urls[key] if urls is not None else ""},
                },
            )
        )
    source_sizes = {}
    for index, (label, uri, size) in enumerate(data.get("_标准图", [])):
        source_sizes[f"规范图{index}"] = size
        parts.extend(
            (
                {"type": "text", "text": label},
                {
                    "type": "image_url",
                    "image_url": {"url": uri if urls is not None else ""},
                },
            )
        )
    parameters = contract.parameters(stage)
    if role == "技术" and data.get("补充任务"):
        prompt, shape = contract.supplement_spec(data["补充任务"])
        parameters["response_format"]["json_schema"]["schema"] = contract.schema(shape)
    model_data = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": parts},
    ]
    sizing = [part for part in parts if part["type"] == "text"]
    sizing.append(parameters["response_format"])
    tokens = studio.input_tokens(
        stage,
        prompt,
        compact(sizing),
        [*labels, *source_sizes],
        {**sizes, **source_sizes},
    )
    return dict(**parameters, messages=model_data), tokens


def decode(raw, diagnostics=None):
    """Recover closed values only, including issues in a truncated technical block."""
    import json

    text = raw.strip()
    if text.startswith(("```json\n", "```\n")) and text.endswith("```"):
        text = text.partition("\n")[2][:-3].strip()
    decoder = json.JSONDecoder()
    conflicts = set()
    repeated = set()

    def pairs(values, path):
        result = {}
        occurrences = {}
        for key, value in values:
            if key not in result:
                result[key] = value
                continue
            original = result[key]
            if key not in occurrences:
                occurrences[key] = [original]
            occurrences[key].append(value)
            (repeated if original == value else conflicts).add(key)
        for key, versions in occurrences.items():
            if diagnostics is not None:
                diagnostics.setdefault("duplicateFields", []).append(
                    {"path": list(path), "field": key, "values": versions}
                )
            if all(isinstance(x, list) for x in versions) and key not in (
                "适用项目", "审查归属", "相关项目ID"
            ):
                result[key] = [item for x in versions for item in x]
            elif key in ("问题项", "问题说明", "问题描述", "依据", "结论问题", "结论说明") and all(
                isinstance(x, str) for x in versions
            ):
                result[key] = "\n".join(versions)
            elif any(x != versions[0] for x in versions[1:]):
                # Conflicting addresses cannot authorize a new destination.
                result[key] = None
        return result

    def consume(s, depth=0, path=()):
        if depth > 32:
            return None, "", False
        s = s.lstrip()
        if not s.startswith(("[", "{")):
            try:
                value, end = decoder.raw_decode(s)
                return value, s[end:], True
            except ValueError:
                return None, "", False
        obj = s.startswith("{")
        end = "}" if obj else "]"
        items = []
        s = s[1:].lstrip()
        if s.startswith(end):
            return ({} if obj else []), s[1:], True
        while s:
            if obj:
                try:
                    key, n = decoder.raw_decode(s)
                except ValueError:
                    break
                s = s[n:].lstrip()
                if not isinstance(key, str) or not s.startswith(":"):
                    break
                s = s[1:].lstrip()
            value, s, closed = consume(s, depth + 1, (*path, key) if obj else path)
            s = s.lstrip()
            if not closed:
                if obj and isinstance(value, (list, dict)):
                    items.append((key, value))
                break
            if not s and isinstance(value, (int, float)):
                break
            items.append((key, value) if obj else value)
            if s.startswith(end):
                return (pairs(items, path) if obj else items), s[1:], True
            if not s.startswith(","):
                break
            s = s[1:].lstrip()
        return (pairs(items, path) if obj else items), s, False

    answer, tail, closed = consume(text)
    if diagnostics is not None:
        if conflicts:
            diagnostics["receiptDuplicateConflicts"] = sorted(conflicts)
        if repeated:
            diagnostics["receiptEquivalentDuplicates"] = sorted(repeated)
    if not isinstance(answer, dict):
        if diagnostics is not None:
            diagnostics["unexpectedRoot"] = True
        return {}, True
    return answer, bool(not closed or tail.strip() or conflicts or repeated)


def wall_seconds(rows, capacity):
    """Earliest available slot, with dependencies matching review.pipeline."""
    from heapq import heapreplace

    stages = {x["role"]: x["batches"] for x in rows}
    slots = [0] * max(1, capacity)

    def submit(role, ready):
        end = ready
        for batch in stages.get(role, ()):
            stop = max(ready, slots[0]) + batch["seconds"]
            heapreplace(slots, stop)
            end = max(end, stop)
        return end

    general = submit("通用", 0)
    extraction = submit("框架", 0)
    records = submit("技术", extraction)
    reports = submit("核心", records)
    ready = max(general, reports)
    return max(submit("结论", reports), submit("分级", ready))


def estimate(c, info, pages):
    from .v4_transport import forecast, total

    rt = c.runtime
    labels = info["labels"]
    available = [key for key in labels if key in pages]
    only = rt["generalOnly"]
    records = [key for key in available if labels[key] == "记录"]
    scopes = {
        role: [] if role in ("分级", "结论") else available
        for role in (("通用", "分级") if only else contract.EXAMPLES)
    }
    warnings = []
    errors = []
    rows = []
    estimated_technical_batches = 0
    if not available:
        errors.append("无可用原图")
    for stage in rt["stages"]:
        role = stage["role"]
        if role not in scopes:
            continue
        keys = scopes[role]
        if role in ("技术", "核心"):
            chunks = [[page] for page in keys]
        elif role == "结论":
            chunks = [[] for _ in scopes["核心"]]
        else:
            chunks = [keys]
        if not chunks:
            continue
        if role == "技术":
            estimated_technical_batches = len(chunks)
        batches = []
        for number, chunk in enumerate(chunks or [[]], 1):
            body, tokens = packet(stage, {}, {k: "" for k in chunk}, info["imageSizes"])
            tokens += {"技术": 6000, "核心": 8000, "结论": 2500, "分级": 1000}.get(
                role, 0
            )
            batches.append(forecast(c, stage, tokens, chunk, number))
        history = rt.get("durations", {}).get(role)
        if type(history) in (int, float) and 0 < history < float("inf"):
            for row in batches:
                row["seconds"] = history
        obstacles = list(studio.capability_errors(stage, bool(keys)))
        if keys and not studio.can_image(rt, role):
            obstacles.append(role + "未确认读图能力")
        (errors if only and role == "通用" else warnings).extend(obstacles)
        checks = [studio.capacity_check(stage, batch) for batch in batches]
        warnings.extend(
            dict.fromkeys(role + msg for _, alerts in checks for msg in alerts)
        )
        rows.append(
            dict(batches[0], **total(batches))
            | dict(
                role=role,
                model=stage["model"],
                batches=batches,
                capacityAdvisory=stage.get("capacityAdvisory", []),
                parameters={
                    name: value for name, value in body.items() if name != "messages"
                },
                **{
                    k: stage[k]
                    for k in (
                        "timeout",
                        "reasoning",
                        "contextWindow",
                        "maxCompletion",
                        "capabilitySource",
                    )
                },
            )
        )
    totals = total(rows)
    tail = total([r for r in rows if r["role"] in ("核心", "结论", "分级")])
    cumulative = totals["seconds"]
    limit = contract.concurrency()
    initial = [r for r in rows if r["role"] in ("通用", "框架")]
    totals["seconds"] = wall_seconds(rows, limit)
    minimum = total(initial)
    report_count = len(scopes.get("核心", []))
    return dict(
        **totals,
        durations=rt.get("durations", {}),
        engine="V5.1",
        cumulativeSeconds=cumulative,
        concurrency=contract.concurrency(),
        imageScopes=scopes,
        execution="parallel",
        base=totals,
        closing=tail,
        stages=rows,
        groups=records,
        batches=estimated_technical_batches,
        pages=pages,
        url=c.url,
        preset=rt["preset"],
        groupRange=[0, 0 if only else len(available)],
        requestRange=[minimum["requests"], totals["requests"]],
        reportRange=[0, report_count],
        costRange=[minimum["cost"], totals["cost"]] if all(row["cost"] > 0 for row in rows) else [],
        timeRange=[wall_seconds(initial, limit), totals["seconds"]],
        exceeds=errors,
        measurementOnly=v4_meter.measuring(c),
        budgetPolicy="advisory-v1",
        warnings=warnings,
        assumptions="低端只计首批请求。高端按可用页分别估计记录组和报告份数，所有可用页在两个阶段均预留估算空间。实际按独立文书合并续页，每份报告分别核对，①③④有正式问题时统一分级，⑤并行核对并自行分类。区间仅供参考。",
    )
