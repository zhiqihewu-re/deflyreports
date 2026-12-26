"""Keep the model result intact and expose the state of the recorded value."""


def record_result(row):
    raw = row.get("记录表原值", "").strip()
    state = (
        raw
        if raw in ("原件空白", "未取得", "不可辨认")
        else ("有值" if raw else "未取得")
    )
    return dict(
        row,
        记录表原值=row.get("记录表原值") if state == "有值" else None,
        原值状态=state,
    )
