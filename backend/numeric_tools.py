"""Independent deterministic simulations. Method applicability stays outside arithmetic."""

from decimal import Decimal, localcontext
from fractions import Fraction
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Number = Annotated[
    Decimal, Field(max_digits=40, decimal_places=20, allow_inf_nan=False)
]


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    basis: str = Field(
        min_length=1, max_length=160, description="采用依据及位置，试算必须注明假设"
    )


class Rounding(Trial):
    value: Number
    step: Number = Field(gt=0, description="修约间隔，如 0.01、0.5 或 5")
    mode: Literal["四舍五入", "四舍六入五成双"]


def round_value(spec: Rounding):
    # Exact rational tie test, followed by a single rounding operation.
    return {
        "raw": str(spec.value),
        "result": round_fraction(Fraction(spec.value), spec),
        "mode": spec.mode,
        "step": str(spec.step),
        "basis": spec.basis,
        "trial": True,
    }


def round_fraction(value, spec):
    ratio = abs(value) / Fraction(spec.step)
    q, r = divmod(ratio.numerator, ratio.denominator)
    if 2 * r > ratio.denominator or (
        2 * r == ratio.denominator and (spec.mode == "四舍五入" or q % 2)
    ):
        q += 1
    with localcontext() as ctx:
        ctx.prec = 100
        rounded = spec.step * (-q if value < 0 else q)
        return format(rounded, "f")


class OutlierCheck(Trial):
    values: list[Number] = Field(min_length=2, max_length=1000)
    center: Literal["平均值", "中位数"]
    deviation: Literal["相对百分比", "绝对差"]
    threshold: Number = Field(gt=0)
    comparison: Literal[">", ">="]
    strategy: Literal["仅标记", "同时剔除", "逐次剔除最偏离值"]
    max_remove: int = Field(ge=0, le=999)
    min_remaining: int = Field(ge=1, le=1000)


def decimal_text(value):
    with localcontext() as ctx:
        ctx.prec = 42
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def range_check(values, limit, comparison, unit, basis):
    """Check a method's replicate range without dropping observations."""
    if len(values) < 2 or limit < 0 or comparison not in ("<", "<="):
        raise ValueError("允许差须有至少两次测量、非负上限及明确比较符")
    if not all(isinstance(x, str) and x.strip() for x in (unit, basis)):
        raise ValueError("允许差须注明单位与适用依据")
    spread = max(values) - min(values)
    return dict(
        spread=decimal_text(spread),
        limit=decimal_text(limit),
        comparison=comparison,
        unit=unit,
        basis=basis,
        within=spread <= limit if comparison == "<=" else spread < limit,
    )


def screen(spec: OutlierCheck, *, exact=None):
    """Report original 1-based positions. Never remove a product failure by limit."""
    values = exact if exact is not None else spec.values
    active = {i: Fraction(x) for i, x in enumerate(values, 1)}
    history, removed = [], []

    def done(status):
        result = dict(
            status=status,
            basis=spec.basis,
            trial=True,
            rounds=history,
            proposedIndices=removed,
            values=[decimal_text(v) if exact is not None else str(v) for v in values],
        )
        if status == "完成":
            result.update(
                retainedIndices=list(active),
                mean=decimal_text(sum(active.values()) / len(active)),
            )
        return result

    if len(active) < spec.min_remaining:
        return done("样本数不足")
    while True:
        center = (
            sum(active.values()) / len(active)
            if spec.center == "平均值"
            else median(active.values())
        )
        relative = spec.deviation == "相对百分比"
        if relative and not center:
            return done("基准为零，无法计算相对偏差")
        scale = 100 / abs(center) if relative else 1
        delta = {i: abs(x - center) * scale for i, x in active.items()}
        threshold = Fraction(spec.threshold)
        outside = [
            i
            for i, d in delta.items()
            if d > threshold or (spec.comparison == ">=" and d == threshold)
        ]
        history.append(dict(center=decimal_text(center), outside=outside))
        if not outside:
            return done("完成")
        if spec.strategy == "仅标记":
            return done("存在超差值，未剔除")
        if spec.strategy == "逐次剔除最偏离值":
            worst = max(delta.values())
            outside = [i for i in outside if delta[i] == worst]
            if len(outside) != 1:
                return done("最偏离值并列，需确认取舍规则")
        if (
            len(removed) + len(outside) > spec.max_remove
            or len(active) - len(outside) < spec.min_remaining
        ):
            return done("超出允许剔除数量或剩余数量不足，按方法复核")
        for i in outside:
            del active[i]
            removed.append(i)
        if spec.strategy == "同时剔除":
            return done("完成")


TOOLS = {
    "round_value": (
        Rounding,
        round_value,
        "按指定间隔和规则一次修约，保留原始值和依据。",
    ),
    "screen_outliers": (
        OutlierCheck,
        screen,
        "按明确方法试算同组异常值。禁止按产品合格限值剔除，结果不裁定合格。",
    ),
}
