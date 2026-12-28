"""Expose stage milestones without publishing source documents or private traces."""
def mirror(queue, key, job):
    from ..v51_coverage import ROLES
    audit = (job.result or {}).get("professionalReview") or {}
    for r in audit.get("requestStates", []):
        if not isinstance(r, dict):
            continue
        role, batch = r.get("role"), r.get("batch", 1)
        if (role not in ROLES and role != "分级") or type(batch) is not int:
            continue
        state = r.get("state")
        label = {"派发中":"已派发", "已返回":"已取得结果", "复用回执":"已取得结果",
                 "超时":"等待超时", "截断或结构异常":"结果待核对", "失败":"调用失败"}.get(state)
        if label:
            queue.public_log(key, f"{role}/{batch}/{label}", f"{role}第{batch}组 · {label}")
