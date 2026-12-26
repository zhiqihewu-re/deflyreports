"""Decimal arithmetic only. Model-proposed operations have a small finite vocabulary."""

from decimal import Decimal as D, ROUND_HALF_UP, ROUND_HALF_EVEN, localcontext
from typing import Literal
from pydantic import BaseModel, Field
import re
from math import prod


def num(v):
    s = str(v).strip().replace("−", "-")
    if re.fullmatch(r"[+-]?\d{1,16}(?:\.\d{1,12})?", s):
        return D(s)


def judge(x, limit):
    v = num(x)
    if v is None:
        return "非简单限值"
    t = (
        limit.replace(" ", "")
        .replace("％", "%")
        .replace("～", "~")
        .replace("≧", "≥")
        .replace("≦", "≤")
    )
    a = r"([+-]?\d+(?:\.\d+)?)"
    m = re.fullmatch(r"(≥|≤|>=|<=|>|<|=)" + a + r"%?", t)
    if m:
        op, y = m[1], D(m[2])
        ok = {
            "≤": v <= y,
            "<=": v <= y,
            "≥": v >= y,
            ">=": v >= y,
            ">": v > y,
            "<": v < y,
            "=": v == y,
        }[op]
    elif m := re.fullmatch(a + r"([~±至-])" + a + r"%?", t):
        lo, hi = D(m[1]), D(m[3])
        if m[2] == "±":
            lo, hi = lo - hi, lo + hi
        ok = lo <= v <= hi
    else:
        return "非简单限值"
    return "合格" if ok else "不合格"


class Formula(BaseModel):
    operation: Literal[
        "平均",
        "差值",
        "绝对差",
        "比值",
        "百分比",
        "总和",
        "乘积",
        "相对偏差",
        "单位换算",
    ]
    values: list[D] = Field(min_length=1)
    places: int = Field(ge=0, le=10, default=3)
    rounding: Literal["四舍五入", "四舍六入五成双"] | None = None
    unit: str = ""
    target: str = ""
    exclude_pct: D | None = Field(default=None, gt=0, le=100)
    max_remove: int = Field(default=0, ge=0)


def calculate(f: Formula):
    with localcontext() as ctx:
        ctx.prec = 42
        v = list(f.values)
        if any(not x.is_finite() or abs(x.adjusted()) > 30 for x in v):
            raise ValueError("数值越界")
        if (
            f.operation in {"差值", "绝对差", "比值", "相对偏差", "百分比"}
            and len(v) != 2
        ):
            raise ValueError("该运算需要两个数")
        if f.operation == "单位换算" and len(v) != 1:
            raise ValueError("每次换算一个数值")
        removed = []
        if f.operation == "平均" and f.exclude_pct:
            while True:
                avg = sum(v) / len(v)
                outside = [
                    y for y in v if abs(y - avg) * 100 > abs(avg) * f.exclude_pct
                ]
                if len(outside) + len(removed) > f.max_remove:
                    return {
                        "error": "超出允许剔除数量",
                        "removed": removed,
                        "均值": str(avg),
                        "同时超出": list(map(str, outside)),
                    }
                x = max(v, key=lambda y: abs(y - avg))
                if abs(x - avg) * 100 <= abs(avg) * f.exclude_pct:
                    break
                if len(removed) >= f.max_remove or len(v) < 2:
                    return {"error": "超出允许剔除数量", "removed": removed}
                removed.append(str(x))
                v.remove(x)

        def convert():
            import pint

            if not all(
                re.fullmatch(r"[a-zA-Z0-9/%²³*]{1,14}", z) for z in [f.unit, f.target]
            ):
                raise ValueError("无效单位")
            return D(
                str(
                    pint.UnitRegistry()
                    .Quantity(float(v[0]), f.unit)
                    .to(f.target)
                    .magnitude
                )
            )

        y = {
            "平均": lambda: sum(v) / len(v),
            "差值": lambda: v[0] - v[1],
            "绝对差": lambda: abs(v[0] - v[1]),
            "比值": lambda: v[0] / v[1],
            "百分比": lambda: 100 * v[0] / v[1],
            "总和": lambda: sum(v),
            "乘积": lambda: prod(v, start=D(1)),
            "相对偏差": lambda: abs(v[0] - v[1]) / abs(v[1]) * 100,
            "单位换算": convert,
        }[f.operation]()
        return {
            "raw": str(y),
            "result": (
                format(y, f".{f.places}f")
                if y.as_tuple().exponent >= -f.places
                else str(y)
            )
            if not f.rounding
            else str(
                y.quantize(
                    D(1).scaleb(-f.places),
                    rounding=ROUND_HALF_UP
                    if f.rounding == "四舍五入"
                    else ROUND_HALF_EVEN,
                )
            ),
            "removed": removed,
        }
