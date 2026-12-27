"""Read-only exact-version product lookups. No reported result or limit is a selector."""

import json
import re
import time
from collections import defaultdict
from unicodedata import normalize

from psycopg2 import Error, sql

from .standards import applicability, read, retrieval_codes

NAMES = (
    "indicator_name",
    "test_item",
    "indicator_item",
    "parameter_name",
    "harmful_factor_name",
)
VALUES = ("indicator_value", "corresponding_requirement", "result_evaluation")
# Structural columns that are not applicability dimensions.
META = set(VALUES) | {
    "id",
    "created_at",
    "updated_at",
    "source_file",
    "test_standard",
    "remark",
    "formula",
    "formula_supplement",
    "rounding_rule",
    "average_rounding_rule",
    "intra_lab_tolerance",
    "tolerance",
    "unit",
    "cement_grade",
    "grade_diameter",
    "test_name",
    "test_method",
    "std_code",
    "standard_code",
    "source_row_number",
    "row",
    "indicator_key",
    "section_number",
    "method_note",
    "table_note",
    "note",
    "remarks",
    "result_representation",
    "result_expression",
    "average_calculation",
    "allowable_deviation",
    "inter_lab_tolerance",
    "judgment_rule",
    "correction_factor",
    "supplement",
    "_ord",
}
LIMIT = 5000
CAP = 12000


def key(s):
    t = normalize("NFKC", s).upper().replace("·", "").replace("•", "")
    t = re.sub(r"(\d)天", r"\1D", t)
    return re.sub(r"[\s()\[\]（）]", "", t)


def has(needle, hay):
    # Do not resolve 42.5R to 42.5, 13d to 3d or 16 mm to 6 mm.
    if not needle:
        return False
    left = (
        r"(?<![\d.])"
        if needle[0].isdigit()
        else r"(?<![A-Z])"
        if needle[0].isascii() and needle[0].isalpha()
        else ""
    )
    right = r"(?![A-Z0-9.])" if re.match(r"[0-9A-Z]", needle[-1]) else ""
    return bool(re.search(left + re.escape(needle) + right, hay))


def active(x):
    return x is not None and str(x).strip() not in ("", "—", "-", "/")


def lookup(d, code, chars, words):
    d.execute(
        """select table_schema, table_name, std_code from std.standard_table_ref
    where table_exists and replace(upper(std_code),' ','')=%s limit 2""",
        (code,),
    )
    refs = d.fetchall()
    if len(refs) != 1:
        return None, "未取得唯一的同版本标准表"
    ref = refs[0]
    loc = ref["table_schema"], ref["table_name"]
    d.execute(
        """select column_name from information_schema.columns
        where table_schema=%s and table_name=%s order by ordinal_position""",
        loc,
    )
    columns = [r["column_name"] for r in d.fetchall()]
    name = next((k for k in NAMES if k in columns), None)
    if not name or not set(VALUES).intersection(columns):
        return None, "缺少可识别的指标或判定列"
    # Some catalogs store many subitems together under a performance heading.
    # Search only names from the report, never operator/value pairs or supplied limits.
    predicates = [
        sql.SQL("left(btrim({}::text),1)=any(%s)").format(sql.Identifier(name))
    ]
    params = [sorted(chars)]
    if words:
        for column in (name, *(k for k in VALUES if k in columns)):
            predicates.append(
                sql.SQL("{}::text ilike any(%s)").format(sql.Identifier(column))
            )
            params.append(["%" + w + "%" for w in sorted(words)[:80]])
    d.execute(
        sql.SQL("select * from {} where ({}) limit %s").format(
            sql.Identifier(*loc), sql.SQL(" OR ").join(predicates)
        ),
        (*params, LIMIT + 1),
    )
    records = d.fetchall()
    if len(records) > LIMIT:
        return None, "候选指标行超出查询容量"
    index = defaultdict(list)
    for r in records:
        n = key(str(r[name]))
        if n:
            index[n].append(r)
    return (name, index, ".".join(loc)), None


def selector(text):
    return key(applicability(str(text)))


def terms(p):
    title = " ".join(selector(p.get(k, "")) for k in ("项目名称", "子项名称"))
    return re.findall(r"[\u4e00-\u9fff]{3,}", title)


def descriptive(value):
    # Numeric test qualifiers (e.g. percentage, duration) must survive symbol removal.
    return "".join(re.findall(r"[\u4e00-\u9fff]+", value)).removesuffix("含量")


def similar(name, title, sample):
    left, right = descriptive(name), descriptive(title)
    if min(len(left), len(right)) < 2:
        return False
    # Strip a repeated sample prefix, not direction/quantity qualifiers.
    if sample:
        left = left.removeprefix("整根" + sample).removeprefix(sample)
    if re.findall(r"\d+(?:\.\d+)?(?:%|D)", name) != re.findall(
        r"\d+(?:\.\d+)?(?:%|D)", title
    ):
        return False
    if left in {right, right + "的最大值", right + "的最小值"}:
        return True
    # Retain original qualifiers in the source. A more specific label may
    # supply a candidate, never an equivalence between opposing qualifiers.
    if len(right) >= 4 and left in {"上" + right, "下" + right}:
        return True
    if len(left) >= 4 and len(right) >= 4:

        def label(value):
            return re.sub(r"(?<=.)允许(?=偏差)|(?<=.)下(?=总)|的", "", value)

        if label(left) == label(right):
            return True
    # Technical names with different wording remain candidate sources only.
    return (
        len(left) == len(right) >= 7
        and left[:4] == right[:4]
        and left[-1] == right[-1]
        and all(
            token in left
            for token in ("最大", "最小", "上限", "下限")
            if token in right
        )
        and all(
            token in right
            for token in ("最大", "最小", "上限", "下限")
            if token in left
        )
    )


def within_clause(row, title):
    # A compound requirement may separate portions of the name by other text.
    text = key(" ".join(str(row.get(k) or "") for k in VALUES))
    label = descriptive(title)
    if len(label) < 3 or len(text) < 16:
        return False
    if label in text:
        return True
    head, join, tail = label.rpartition("和")
    return (
        len(label) >= 6
        and label[:3] in text
        and (
            label[-3:] in text
            or bool(
                join
                and len(tail) >= 2
                and tail in text
                and len(head) >= 4
                and head[-4:-2] in text
            )
        )
    )


def group_condition(row, project, fields):
    """The row itself must identify one member of a combined indicator."""

    # Only an independent project label is evidence of row ownership. A
    # mention in a method, limit or explanatory note is insufficient.
    def normalized(value):
        return re.sub(r"(\d)°C±(?=\d+(?:\.\d+)?°C)", r"\1±", value)

    for field in ("condition_1", "condition_2"):
        text = key(str(row.get(field) or "")).removeprefix("试验项目:")
        label, _, qualifier = text.partition(",")
        if label != project:
            continue
        if {normalized(v) for v in fields if active(v)} == (
            {normalized(qualifier)} if qualifier else set()
        ):
            return field
    return None


def dimension(value):
    value = re.sub(r"(?<=\d)[xX*](?=\d)", "×", value)
    return re.sub(
        r"(?<![.\d])(\d+)\.(\d+)(?![.\d])",
        lambda m: m[0].rstrip("0").rstrip("."),
        value,
    )


def structure_matches(v, context):
    if re.fullmatch("所有(?:结构|直径|规格|型号)", v):
        return True
    alternatives = v.split("/") if re.fullmatch(r"[\d×A-Z]+(?:/[\d×A-Z]+)+", v) else [v]
    return any(has(dimension(a), dimension(t)) for a in alternatives for t in context)


def sample_value(field, value):
    """Preserve an explicit size unit printed in the field label."""
    if re.search("条件|用途|环境", field):
        return selector(value)
    v = key(str(value))
    unit = re.search(r"\((mm|cm|μm|m)\)", normalize("NFKC", field), re.IGNORECASE)
    if unit and re.fullmatch(r"\d+(?:\.\d+)?", v):
        return v + key(unit[1])
    return v


def specification(value):
    """Rejoin a field's labelled measurement and unit on the lookup copy."""
    text = normalize("NFKC", str(value))
    text = re.sub(
        r"(?P<label>直径|厚度|长度|宽度|高度|尺寸|规格|粒径|孔径)\s*\((?P<unit>mm|cm|μm|m)\)"
        r"\s*[:=]?\s*(?P<number>\d+(?:\.\d+)?)(?=\s*(?:$|[,;、]|[\u4e00-\u9fff]))",
        r"\g<label>\g<number>\g<unit>",
        text,
        flags=re.IGNORECASE,
    )
    return key(text)


def coded_type(value, sample, fields):
    """The catalog may store the full type name and its code in one cell."""
    parts = re.fullmatch(r"([\u4e00-\u9fff]+)([A-Z]+)", value)
    if not parts:
        return None
    full, code = parts.groups()
    # Match a whole designation, including codes with a common stem.
    supplied = {
        token
        for field in fields
        for token in re.findall(r"(?<![A-Z])[A-Z]{2,}(?![A-Z])", field)
        if token.startswith(code[0])
    }
    if supplied:
        return supplied == {code} and (
            not active(sample)
            or sample in (full, value, code)
            or len(sample) >= 4
            and full.endswith(sample)
        )
    return sample in (full, value, code)


def label_without_unit(text, unit):
    """A repeated display unit does not change a subitem identity."""
    if not active(unit):
        return selector(text)
    text = normalize("NFKC", str(text))
    return selector(re.sub(r"\(\s*" + re.escape(unit) + r"\s*\)\s*$", "", text))


def age_candidate(name, row, title, ages):
    """A longer name can be a candidate if the cited row documents the requested age."""
    if not (len(ages) == 1 and len(title) >= 4 and name.endswith(title)):
        return False
    prefix = name[: -len(title)]
    if not re.fullmatch(r"[\u4e00-\u9fff]{1,3}", prefix) or re.search(
        "非|反|逆|上|下|最大|最小", prefix
    ):
        return False
    detail = key(str(row.get("formula_supplement") or ""))
    return set(re.findall(r"(?<![\d.])\d+D(?![A-Z])", detail)) == ages


def scope_options(rows, sample_fields, trial_fields):
    """Limit conditional candidates when the input names a catalog option."""
    options = defaultdict(set)
    for row in rows:
        for k, x in row.items():
            if (
                k.endswith("_type")
                and k not in ("cement_type", "sample_type")
                and active(x)
            ):
                options[k].add(key(str(x)))
    for k, variants in options.items():
        # A report may cover several uses. Preserve only those explicitly
        # selected for this test when applicable.
        selected = {v for v in variants if structure_matches(v, trial_fields)}
        options[k] = selected or {
            v for v in variants if structure_matches(v, sample_fields)
        }
    return options


def select_rows(table, item, p):
    name, index, loc = table
    unit = normalize("NFKC", str(p.get("单位", ""))).strip()
    a, b = (label_without_unit(p.get(k, ""), unit) for k in ("项目名称", "子项名称"))
    ab = a + b
    plain = re.split(r"[（(]", applicability(str(p.get("项目名称", ""))))[0]
    raw_condition = re.split(
        r"技术指标|报告限值|检测结果|实测值", str(p.get("相关条件", ""))
    )[0]
    condition = selector(raw_condition)
    sample = key(str(item.get("样品名称", "")))
    targets = {
        a,
        b,
        ab,
        key(plain) + b,
        key(plain),
        b + condition,
        a + condition,
        ab + condition,
    }
    ages = set(re.findall(r"(?<![\d.])\d+D(?![A-Z])", a + " " + b + " " + condition))
    if len(ages) > 1:
        return [], "项目含多个龄期"
    for age in ages:
        targets.update((key(plain) + age, b + age))
    matches = sorted(t for t in targets if t in index)
    # A subtest explicitly named by the table takes precedence over a
    # separate parent heading. Keep the combined key when one exists.
    if b and b in matches:
        matches = [t for t in matches if b in t]
    composite = False
    grouped = False
    from_age = False
    if not matches:
        matches = [n for n in index if similar(n, a, sample)]
        if not matches and ages:
            names = [
                n
                for n, rows in index.items()
                if any(age_candidate(n, r, a, ages) for r in rows)
            ]
            if len(names) == 1:
                matches = names
                from_age = True
        if not matches:
            # Preserve the tolerance of an explicit test temperature.
            # Other comparisons and reported values remain excluded.
            group_fields = [
                v
                if re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:°C)?±\d+(?:\.\d+)?°C", v)
                else cleaned
                for v, cleaned in (
                    (key(str(p.get("子项名称", ""))), b),
                    (key(raw_condition), condition),
                )
            ]
            matches = [
                n
                for n, rows in index.items()
                if len(a) >= 3
                and a in re.split("[、与]", n)
                and any(group_condition(r, a, group_fields) for r in rows)
            ]
            grouped = bool(matches)
        if not matches:
            composite = True
            matches = [
                n
                for n, rows in index.items()
                if any(within_clause(row, a) for row in rows)
            ]
    if not matches:
        return [], "缺少同名项目或子项"
    # A specific item (e.g. strength plus age) has priority over its generic family.
    named = [k for k in matches if not any(k != z and has(k, z) for z in matches)]
    spec = specification(item.get("规格型号", ""))
    grade = key(str(item.get("等级", "")))
    values = [
        specification(sample_value(field, x))
        for field, x in item.get("其他重要信息", {}).items()
        if re.search(
            "类别|品种|规格|等级|牌号|型号|尺寸|直径|条件|环境|级配|厚度|材料|代号|类型|筛孔|公称|用途|连接方式|焊接方式",
            field,
        )
        and not re.search("设备|仪器|夹具|压头|量具|模具", field)
    ]
    variants = {spec} | {
        specification(x)
        for field, x in item.get("其他重要信息", {}).items()
        if re.fullmatch("品种|类别|类型|样品类别|样品类型|产品类型|产品类别", field)
    }
    qualified = {
        v + sample for v in variants if active(v) and len(v) >= 2 and len(sample) >= 3
    }
    sample_fields = [
        sample,
        spec,
        grade,
        sample + spec,
        sample + grade,
        *values,
        *(key(x) for x in re.split(r"[\s,，、；;]+", str(item.get("规格型号", "")))),
    ]
    # A dimension tuple is not evidence of a particular nominal diameter.
    diameter_fields = [
        t
        for t in (sample, spec, grade, *values)
        if not re.search(r"\d(?:MM|CM)?[×X*~\-]\d", t)
    ]
    if spec in diameter_fields:
        diameter_fields.extend(
            key(x) for x in re.split(r"[\s,，、；;]+", str(item.get("规格型号", "")))
        )
    context = [
        *sample_fields,
        b,
        condition,
        a,
        *(
            key(x)
            for x in re.split(
                r"[\s,，、；;]+",
                condition,
            )
        ),
    ]
    unique = {}
    by_scope = defaultdict(set)
    uncertain = composite or not any(t in index for t in targets)
    for n in named:
        known = scope_options(index[n], sample_fields, [a, b, condition])
        explicit = (
            qualified.intersection(
                key(str(r["sample_name"]))
                for r in index[n]
                if active(r.get("sample_name"))
            )
            if qualified
            else set()
        )
        if len(explicit) > 1:
            return [], "样品品种不唯一"
        for r in index[n]:
            matched_field = None
            if grouped:
                matched_field = group_condition(r, a, group_fields)
                if not matched_field:
                    continue
            if not any(str(r.get(k) or "").strip() or r.get(k) == 0 for k in VALUES):
                continue
            if composite and not within_clause(r, a):
                continue
            if from_age and not age_candidate(n, r, a, ages):
                continue
            if (
                active(unit)
                and active(r.get("unit"))
                and normalize("NFKC", str(r["unit"])).strip() != unit
            ):
                continue
            good = True
            conditions = []
            unknown = False
            for k, x in r.items():
                if k == name or k == matched_field or k in META or not active(x):
                    continue
                v = key(str(x))
                if (
                    k in ("strength_grade", "grade")
                    and active(grade)
                    and not (
                        k == "grade" and active(r.get("joint_grade")) and has(v, spec)
                    )
                    and grade != v
                    and not has(v, grade)
                ):
                    good = False
                    break
                if k == "strength_grade" and re.fullmatch(r"\d+\.\d+[A-Z]*", v):
                    explicit = re.findall(r"\d+\.\d+[A-Z]*", spec)
                    if explicit and v not in explicit:
                        good = False
                        break
                if k == "cement_type":
                    matches_type = coded_type(v, sample, (sample, spec, grade, *values))
                    if matches_type:
                        continue
                    if matches_type is False:
                        good = False
                        break
                if k == "code" and active(r.get("sample_type")):
                    # A type label can identify a catalog code. Never ignore a
                    # supplied code for a different variant of this family.
                    family = v.partition("-")[0]
                    if structure_matches(
                        key(r["sample_type"]), sample_fields
                    ) and not any(family + "-" in t for t in sample_fields):
                        continue
                if k == "sample_name" and explicit:
                    # A separate, explicit variety can precede the sample
                    # name in the catalog. Never infer it from test data.
                    if v not in explicit:
                        good = False
                        break
                    continue
                if (
                    k == "sample_name"
                    and v != sample
                    and len(sample) >= 3
                    and v.endswith(sample)
                    and active(r.get("sample_type"))
                    and structure_matches(key(r["sample_type"]), sample_fields)
                ):
                    conditions.append((k, v))
                    unknown = True
                    continue
                if k == "nominal_size" and re.fullmatch(
                    r"\d+(?:\.\d+)?~\d+(?:\.\d+)?", v
                ):
                    ranges = {
                        dimension(x)
                        for field in sample_fields
                        for x in re.findall(
                            r"(?<![\d.])(\d+(?:\.\d+)?[-~～–—]\d+(?:\.\d+)?)MM(?![A-Z])",
                            field,
                        )
                    }
                    if ranges:
                        if {re.sub(r"[-～–—]", "~", x) for x in ranges} == {
                            dimension(v)
                        }:
                            conditions.append((k, v))
                            unknown = True
                            continue
                        good = False
                        break
                if composite and k == "sample_name" and len(v) >= 2 and v in sample:
                    continue
                if (
                    k == "sample_name"
                    and len(sample) >= 4
                    and v != sample
                    and v.endswith(sample)
                ):
                    # A shortened sample name is only a candidate. All
                    # independent grade and dimension columns still apply.
                    conditions.append((k, v))
                    unknown = True
                    continue
                if k.endswith("_use"):
                    if not any(
                        v.replace("拌和", "拌合") in t.replace("拌和", "拌合")
                        for t in context
                    ):
                        good = False
                        break
                    continue
                if k.endswith("_type") and k not in ("cement_type", "sample_type"):
                    choices = known.get(k)
                    if choices and v not in choices:
                        good = False
                        break
                    conditions.append((k, v))
                    if not choices or len(choices) != 1:
                        unknown = True
                    continue
                # A fixture or test angle is not the sample size or grade.
                fields = sample_fields if k == "grade" else context
                if k == "nominal_diameter":
                    fields = diameter_fields
                if not structure_matches(v, fields):
                    good = False
                    break
            if good:
                raw = json.dumps(
                    {
                        k: v
                        for k, v in r.items()
                        if k not in ("id", "source_file", "created_at", "updated_at")
                        and v is not None
                    },
                    ensure_ascii=False,
                    default=str,
                    separators=(",", ":"),
                )
                by_scope[(n, tuple(conditions))].add(raw)
                uncertain |= unknown
                unique[raw] = {"出处": loc + " · " + str(r[name]), "原文": raw}
    if not unique:
        return [], "品种、等级、规格、单位或条件未唯一匹配"
    for rows in by_scope.values():
        if len(rows) > 1:
            # A table may repeat the same requirement with distinct rounding
            # notes. Keep both originals, never collapse different limits.
            if (
                len(rows) > 16
                or len(
                    {
                        json.dumps(
                            {
                                k: v
                                for k, v in json.loads(raw).items()
                                if k not in ("rounding_rule", "average_rounding_rule")
                            },
                            sort_keys=True,
                        )
                        for raw in rows
                    }
                )
                > 1
            ):
                return [], "适用条件不唯一"
            uncertain = True
    if composite and len(unique) > 1:
        # If multiple clauses mention the same observation, prefer the one
        # independently covering the rest of this report's indicator family.
        family = {selector(q.get("项目名称", "")) for q in item.get("检测项目", [])}
        scores = {
            raw: sum(within_clause(json.loads(raw), t) for t in family)
            for raw in unique
        }
        best = max(scores.values())
        unique = {raw: b for raw, b in unique.items() if scores[raw] == best}
        uncertain |= len(unique) > 1
    if len(unique) > 16:
        return [], "适用条件过多，未选取部分候选"
    if uncertain:
        for block in unique.values():
            block["出处"] += " · 分条件候选"
    return [unique[k] for k in sorted(unique)], None


def product(items):
    groups = defaultdict(list)
    gaps = []
    found = []
    for item in items:
        for raw in item.get("判定依据", []):
            for code in retrieval_codes(normalize("NFKC", str(raw))):
                if not re.search(r"-\d{4}$", code):
                    gaps.append(code + " 缺少明确版本")
                elif item.get("检测项目"):
                    scoped = [p for p in item["检测项目"] if "_codes" not in p or code in p["_codes"]]
                    if scoped:
                        groups[code].append(dict(item, 检测项目=scoped))
    if not groups:
        return [], list(dict.fromkeys(gaps))
    started = time.monotonic()
    remaining = CAP
    try:
        with read() as d:
            for i, (code, reports) in enumerate(groups.items()):
                if i >= 12 or time.monotonic() - started > 4:
                    gaps.append("部分产品标准超出检索容量")
                    break
                work = [(r, p) for r in reports for p in r["检测项目"]]
                text = "".join(
                    applicability(str(p.get(k, "")))
                    for _, p in work
                    for k in ("项目名称", "子项名称")
                )
                words = {
                    t for _, p in work for w in terms(p) for t in (w, w[:3], w[-3:])
                }
                table, error = lookup(
                    d, code, set(text + key(text) + text.lower()), words
                )
                if error:
                    gaps.append(code + " " + error)
                    continue
                blocks = {}
                for report, p in work:
                    if time.monotonic() - started > 4:
                        gaps.append(code + " 结构化指标检索时间不足")
                        break
                    found_rows, why = select_rows(table, report, p)
                    if why:
                        gaps.append(
                            code
                            + " "
                            + str(p.get("项目名称", ""))
                            + " "
                            + str(p.get("子项名称", ""))
                            + " "
                            + why
                        )
                    additions = {
                        b["原文"]: b for b in found_rows if b["原文"] not in blocks
                    }
                    cost = sum(
                        len(raw) + len(b["出处"]) for raw, b in additions.items()
                    )
                    if cost > remaining:
                        gaps.append(code + " 结构化指标资料超出容量")
                        continue
                    remaining -= cost
                    blocks.update(additions)
                if blocks:
                    found.append(
                        {
                            "标准号": code,
                            "原文片段": list(blocks.values()),
                            "引用来源": ["报告侧引用"],
                        }
                    )
    except (Error, OSError):
        gaps.append("结构化产品标准库未取得完整结果")
    return found, list(dict.fromkeys(gaps))
