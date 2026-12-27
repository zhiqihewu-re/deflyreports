"""Read-only method supplements and edition-local text prioritisation."""

import json
import re
import unicodedata
from collections import defaultdict

from psycopg2 import Error, sql

from .standards import norm, read, trial_codes
from .v5_method_sources import REFERENCE, section_layout


def _flat(s):
    return re.sub(
        r"[\s()（）—－-]+", "", unicodedata.normalize("NFKC", str(s or ""))
    ).casefold()


def _trials(items):
    result = defaultdict(list)
    for item in items:
        for t in item.get("试验项目", []):
            topic = t.get("项目名称", "").strip()
            method = t.get("试验方法", "").strip()
            for code in trial_codes(t):
                key = (topic, method)
                if topic and key not in result[code]:
                    result[code].append(key)
    return result


def _topic(name):
    full = _flat(re.split(r"[（(]", name)[0])
    short = full.removesuffix("含量").removesuffix("试验")
    return short if len(short) >= 2 else full


def _matches(method, title):
    s = _flat(title)
    # Keep generic variant qualifiers; a missing '法' is common in section titles.
    label = re.sub(r"^.*(?:方孔筛|圆孔筛)", "", method)
    return any(
        len(x) >= 2 and x in s
        for x in (
            _flat(label).removesuffix("法"),
            *re.findall(r"基准法|代用法", method),
        )
    )


def _direct(topic, value):
    key = _topic(topic)
    return bool(key) and (
        _flat(value).startswith(key)
        or any(_flat(x) == key for x in re.findall(r"[（(]([^）)]+)[）)]", value))
    )


def method_sections(code, layout, items):
    """Prioritize named measurements without treating readings as method names."""
    headings, bodies = layout
    edition = norm(code)
    labels = defaultdict(set)
    branches = defaultdict(set)
    for item in items:
        for trial in item.get("试验项目", []):
            if edition not in trial_codes(trial):
                continue
            name = _flat(re.split(r"[（(]", trial.get("项目名称", ""), maxsplit=1)[0])
            if not name:
                continue
            terms = labels[name]
            if trial.get("试验方法"):
                branches[name].add(trial["试验方法"])
            # A column may carry its unit or group/age suffix. These labels
            # are retrieval hints only, never new projects or method variants.
            for key in [*trial.get("测定子项", []), *trial.get("相关参数及条件", {})]:
                label = _flat(re.split(r"[（(_]", key, maxsplit=1)[0])
                if len(label) >= 2:
                    terms.add(label)

    roots = defaultdict(list)
    for i, (_, title) in headings.items():
        match = re.fullmatch(r"(.+?)(?:的)?(?:测定|试验|检验|检测)方法", _flat(title))
        if match and match[1] in labels:
            roots[match[1]].append(i)
    # A label is only a ranking hint inside a unique method section. A
    # similarly named step in an alternative method must not be promoted.
    selected = []
    for name, matches in roots.items():
        if len(matches) != 1:
            continue
        i = matches[0]
        prefix = headings[i][0] + "."
        branch, first, rest = [], [], []
        j = bodies[i][-1] + 1
        active = ""
        while j in headings and headings[j][0].startswith(prefix):
            number, title = headings[j]
            stem = re.sub(r"(?:的)?(?:测定|试验|检验|检测)$", "", _flat(title))
            if any(_matches(m, title) for m in branches[name]):
                active = number
            if active and (number == active or number.startswith(active + ".")):
                branch.append(j)
            elif stem in labels[name]:
                first.append(j)
            else:
                rest.append(j)
            j = bodies[j][-1] + 1
        selected.extend([i, *branch, *first, *rest])
    return [piece for i in dict.fromkeys(selected) for piece in bodies[i]]


def prioritize(code, blocks, items):
    """Original numbered bodies only; include associated clauses, never a second edition."""
    trials = _trials(items).get(norm(code), [])
    if not trials:
        return []
    headings, bodies = section_layout(blocks)
    numbers = defaultdict(list)
    for i, (number, title) in headings.items():
        numbers[number].append(i)
    common = [
        i
        for i, (num, title) in headings.items()
        if num.count(".") <= 1
        and re.fullmatch(
            r"(?:试样|样品|试件)(?:的)?(?:制备|制取|准备)|空白试验|一般要求|通用要求|修约|数值修约|试验前准备工作|试验条件|试验环境|结果的?修约|恒量",
            _flat(title),
        )
    ]
    main = []
    for name, method in trials:
        keyword = _topic(name)
        if not keyword:
            continue
        candidates = [
            i for i, (n, title) in headings.items() if keyword in _flat(title)
        ]
        exact = [i for i in candidates if _matches(method, headings[i][1])]
        if exact:
            candidates = [i for i in exact if _direct(name, headings[i][1])] or exact
        elif len(candidates) > 1:
            candidates = [
                i
                for i in candidates
                if _flat(headings[i][1]) in {keyword, _flat(name), keyword + "的测定"}
            ]
        # A product document may have both a shared methods chapter and a
        # separately headed requirement. Keep both in the priority budget.
        candidates.extend(
            i
            for i, (_, title) in headings.items()
            if _flat(title)
            in {keyword + "性能", keyword + "要求", keyword + "试验要求"}
            and i not in candidates
        )
        for i in candidates:
            main.append(i)
            prefix = headings[i][0] + "."
            child = [k for k, (n, t) in headings.items() if n.startswith(prefix)]
            main.extend(
                sorted(
                    child,
                    key=lambda k: (
                        not re.search("计算|结果|空白|修约|试样|步骤", headings[k][1])
                    ),
                )
            )
    # Restrict common sections to those preceding applicable methods, not other tests.
    anchors = [
        i for i in common if "." not in headings[i][0] or (main and i < min(main))
    ]
    for i in list(anchors):
        if "." not in headings[i][0]:
            anchors.extend(
                k
                for k, (n, t) in headings.items()
                if n.startswith(headings[i][0] + ".")
                and re.search("制备|空白|修约|恒量|允许差|试验条件|试样|称量", t)
            )
    indices = list(dict.fromkeys([*anchors, *main]))
    links = []
    for i in indices:
        for j in bodies[i]:
            body = blocks[j]["原文"]
            for ref in REFERENCE.findall(body) + re.findall(
                r"(?:采用|符合|依据)\s*(\d+(?:\.\d+)+)\s*(?=中|的|规定)", body
            ):
                if len(numbers[ref]) == 1:
                    links.append(numbers[ref][0])
        # A related test can be referenced by name instead of a clause
        # number. Only attach a sibling source table actually named in text.
        number, title = headings[i]
        if "." in number and title.endswith(("性能", "要求")):
            stem = re.sub("性能$|要求$", "", _flat(title))
            text = _flat(" ".join(blocks[j]["原文"] for j in bodies[i])).replace(
                stem, ""
            )
            for k, (n, t) in headings.items():
                if k == i or n.rpartition(".")[0] != number.rpartition(".")[0]:
                    continue
                name = re.sub("性能$|要求$", "", _flat(t))
                if (
                    len(name) >= 2
                    and name + "试验" in text
                    and any("<table" in blocks[j]["原文"].lower() for j in bodies[k])
                ):
                    links.append(k)
    return [blocks[k] for i in dict.fromkeys([*indices, *links]) for k in bodies[i]]


# All columns used here are source data. Do not attach internal IDs, file paths, or
# records from unrelated projects merely because the edition matches.
FIELD_NAMES = [
    "test_name",
    "indicator_name",
    "parameter_name",
    "test_item",
    "indicator_item",
    "test_method",
    "method_variant",
    "unit",
    "sample_name",
    "sample_type",
    "test_condition",
    "test_temperature",
    "grade",
    "cement_type",
    "nominal_diameter",
    "test_temp",
    "formula",
    "formula_supplement",
    "rounding_rule",
    "average_rounding_rule",
    "tolerance",
    "intra_lab_tolerance",
]


def _fetch(d, query, args, limit, gaps, key):
    d.execute(query, (*args, limit + 1))
    rows = d.fetchall()
    if len(rows) > limit:
        gaps.append(key + " 结构化候选超过检索容量")
        return []
    return [
        {k: str(v) for k, v in row.items() if v is not None and str(v).strip()}
        for row in rows
    ]


def _select(rows, topic, method, fields, formula=False):
    key = _topic(topic)
    relevant = [r for r in rows if key and any(key in _flat(r.get(k)) for k in fields)]
    if not relevant:
        return [], False
    exact = [
        r
        for r in relevant
        if _matches(method, r.get("test_method", "") + r.get("method_variant", ""))
    ]
    if exact:
        direct = [r for r in exact if any(_direct(topic, r.get(k, "")) for k in fields)]
        exact = direct or exact
        if formula and len({r.get("test_method") for r in exact}) > 1:
            return [], True
        return exact, False
    if formula:
        # A different named method cannot be substituted just because the project matches.
        unnamed = [
            r
            for r in relevant
            if not r.get("test_method")
            and not r.get("method_variant")
            and any(_topic(r.get(k, "")) == key for k in fields)
        ]
        return unnamed, len(
            {r.get("test_method") for r in relevant}
        ) > 1 and not unnamed
    names = {r.get("test_method", "") for r in relevant}
    if len(names) == 1 and not any(re.search(r"[—–]|代用法|基准法", n) for n in names):
        return relevant, False
    return [], len(names) > 1


def _edition(d, code, trials, rows, gaps):
    d.execute(
        "select std_code,table_schema,table_name from std.standard_table_ref where table_exists and replace(upper(std_code),' ','')=%s limit 2",
        (code,),
    )
    refs = d.fetchall()
    if len(refs) != 1:
        if refs:
            gaps.append(code + " 方法标准登记不唯一")
        return
    r = refs[0]
    schema, name, raw = r["table_schema"], r["table_name"], r["std_code"]
    d.execute(
        "select column_name from information_schema.columns where table_schema=%s and table_name=%s",
        (schema, name),
    )
    available = {x["column_name"] for x in d.fetchall()}
    cols = [k for k in FIELD_NAMES if k in available]
    keys = [
        k
        for k in (
            "indicator_name",
            "parameter_name",
            "test_item",
            "indicator_item",
            "test_name",
        )
        if k in cols
    ]
    patterns = list(
        dict.fromkeys(
            "%"
            + _topic(t).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            + "%"
            for t, m in trials
            if _topic(t)
        )
    )
    if not patterns:
        return
    formulas = []
    if keys and any(
        k in cols
        for k in (
            "formula",
            "formula_supplement",
            "rounding_rule",
            "tolerance",
            "average_rounding_rule",
            "intra_lab_tolerance",
        )
    ):
        query = sql.SQL("select distinct {} from {} where {} limit %s").format(
            sql.SQL(",").join(map(sql.Identifier, cols)),
            sql.Identifier(schema, name),
            sql.SQL(" or ").join(
                sql.SQL("{}::text ilike any(%s)").format(sql.Identifier(k))
                for k in keys
            ),
        )
        formulas = _fetch(d, query, [patterns] * len(keys), 192, gaps, code)
    devices = _fetch(
        d,
        "select distinct test_method,parameter_name,equipment_name,equipment_requirement,equipment_standard_code from std.equipment_lookup where std_code=%s and (parameter_name ilike any(%s) or test_method ilike any(%s)) limit %s",
        (raw, patterns, patterns),
        192,
        gaps,
        code,
    )
    steps = _fetch(
        d,
        "select distinct test_method,test_steps::text from std.test_steps_lookup where std_code=%s and test_method ilike any(%s) limit %s",
        (raw, patterns),
        48,
        gaps,
        code,
    )
    rounding = _fetch(
        d,
        "select clause,indicator_pattern,places,step,mode,note from std.rounding_clause_rules where standard_no=%s limit %s",
        (raw,),
        48,
        gaps,
        code,
    )
    for topic, method in trials:
        rules = [
            row
            for row in rounding
            if not row.get("indicator_pattern")
            or _flat(row["indicator_pattern"]) in _flat(topic)
        ]
        calc, amb = _select(formulas, topic, method, keys, True)
        equip, de = _select(devices, topic, method, ["parameter_name", "test_method"])
        proc, st = _select(steps, topic, method, ["test_method"])
        if amb or de or st:
            gaps.append(code + " " + topic + " 方法候选不唯一，未采用未匹配项")
        if not any((rules, calc, equip, proc)):
            continue
        row = {"标准号": code, "关联项目": topic, "记录方法": method, "出处": {}}
        for k, values, src in [
            ("公式及条件", calc, schema + "." + name),
            ("修约", rules, "std.rounding_clause_rules"),
            ("步骤", proc, "std.test_steps_lookup"),
            ("设备", equip, "std.equipment_lookup"),
        ]:
            if values:
                row[k] = sorted(
                    values,
                    key=lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True),
                )
                row["出处"][k] = src
        rows.append(row)


def methods(items):
    rows, gaps = [], []
    for i, (code, trials) in enumerate(_trials(items).items()):
        if i >= 12:
            gaps.append("部分方法标准超出检索容量")
            break
        if not re.search(r"-\d{4}$", code):
            gaps.append(code + " 方法标准未明确版本")
            continue
        try:
            with read() as d:
                _edition(d, code, trials, rows, gaps)
        except (Error, OSError):
            gaps.append(code + " 方法结构化查询失败")
    return rows, list(dict.fromkeys(gaps))
