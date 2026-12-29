from contextlib import contextmanager
from functools import lru_cache
import re, json
from time import monotonic
import unicodedata
import httpx
from psycopg2 import connect, sql
from psycopg2.extras import RealDictCursor
from .config import env, BGE, MIL, host_url

DASH = str.maketrans({ch: "-" for ch in "—－–−﹣‐‑"})
# Some regional standards separate the jurisdiction/type and sequence with
# another hyphen. Keep that separator in the catalog key, not in the year.
_LOCAL_PREFIX = r"DB[A-Z]{0,3}\d{2,3}/[A-Z]{1,6}\s*-"
_CODE_PREFIX = r"(?:[A-Z]{2,6}\d{0,2}|[QT])(?:/[A-Z]{1,6})?"
CODE = re.compile(
    rf"(?<![A-Za-z])((?:{_LOCAL_PREFIX}|{_CODE_PREFIX})"
    r"\s*[A-Z]?\s*\d{1,7}(?:\.\d+)*(?:-\d{4}(?!\d))?)",
    re.I,
)


def norm(s):
    return re.sub(r"\s", "", s.translate(DASH)).upper()


def codes(s):
    return list(
        dict.fromkeys(
            norm(k) for k in CODE.findall(s.translate(DASH)) if not re.search(r"^\d", k)
        )
    )


# Retrieval only. The version audit still sees original citations, including
# incomplete, unregistered and incorrectly written editions.
_REF = re.compile(
    rf"(?<![A-Za-z0-9/])(?P<prefix>(?i:{_LOCAL_PREFIX})|"
    r"(?:[A-Za-z]{2,6}\d{0,2}|[QTqt])(?:/[A-Za-z]{1,12})?)"
    r"\s*(?:[A-Za-z]\s*)?\d{1,7}(?:\.\d+)*(?P<year>-\d{4})?(?![A-Za-z0-9]|[.-]\d)"
)


def retrieval_codes(value, *, prose=False):
    """Explicit references can lack an edition. In prose require structural evidence."""
    text = unicodedata.normalize("NFKC", str(value or "")).translate(DASH)
    text = re.sub(r"\s*([/-])\s*", r"\1", text)
    result = []
    for m in _REF.finditer(text):
        prefix = m["prefix"].upper().rstrip("0123456789")
        if prose and not m["year"] and "/" not in prefix:
            # Bare letters and numbers in method names may be compounds,
            # grades, or specimen IDs. Retain only recognizable families.
            if prefix not in ("GB", "JGJ", "JTG", "JTS", "ISO", "IEC", "CECS"):
                continue
        code = norm(m[0])
        if code not in result:
            result.append(code)
    return result


def trial_codes(trial):
    refs = [k for raw in trial.get("引用规范", []) for k in retrieval_codes(raw)]
    # The lookup copy has already resolved prose citations. An empty list
    # here can mean that the cited version was invalid for the test date.
    if trial.get("_resolved"):
        return list(dict.fromkeys(refs))
    return list(dict.fromkeys(refs)) or retrieval_codes(
        trial.get("试验方法"), prose=True
    )


_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d+)?"
_LIMIT = re.compile(
    r"(?:[<>≤≥≧≦=±]+|不(?:得|应)?(?:大于|小于|高于|低于|超过|少于)|至少|至多|大于|小于|高于|低于|限值|下限|上限)"
    rf"[\s:<>≤≥≧≦=]*{_NUMBER}(?:\s*[~至-]\s*{_NUMBER})?(?:\s*(?:%|‰|[a-zA-Zμ]+(?:/[a-zA-Zμ]+)?))?"
)


def applicability(value):
    """A search-only projection. Never edit the extracted report or use its filled limits."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _LIMIT.sub(" ", text)
    if re.fullmatch(rf"\s*{_NUMBER}(?:\s*[~至-]\s*{_NUMBER})?\s*(?:%|‰)?\s*", text):
        return ""
    return " ".join(text.split())


def _remaining_ms(deadline):
    ms = int((deadline - monotonic()) * 1000)
    if ms < 1:
        raise TimeoutError("规范题名补查超时")
    return ms


@contextmanager
def read(deadline=None):
    timeout = 5000 if deadline is None else _remaining_ms(deadline)
    c = connect(
        host=env("STD_PG_HOST", "127.0.0.1"),
        dbname=env("STD_PG_DATABASE", "report_std"),
        port=env("STD_PG_PORT", 5433),
        user="std_app_ro",
        password=env("STD_APP_RO_PASSWORD"),
        connect_timeout=4 if deadline is None else 2,  # libpq minimum
        options=f"-c default_transaction_read_only=on -c statement_timeout={timeout}",
        cursor_factory=RealDictCursor,
    )
    try:
        with c.cursor() as d:
            if deadline is not None:
                d.execute("select set_config('statement_timeout', %s, true)",
                          (str(_remaining_ms(deadline)),))
            yield d
    finally:
        c.rollback()
        c.close()


def search(q):
    with read() as d:
        d.execute(
            "select std_code,std_name,implement_date::text,replaced_code,is_current,is_superseded,table_exists from std.standard_version where replace(upper(std_code),' ','') like %s or std_name like %s order by std_code limit 60",
            ("%" + norm(q) + "%", "%" + q + "%"),
        )
        return d.fetchall()


def title_key(name):
    text = unicodedata.normalize("NFKC", name or "")
    return re.sub(r"[\s《》]", "", text).upper()


def title_candidates(title, deadline):
    """Exact titles only. A fourth match signals overflow, never uniqueness."""
    with read(deadline) as d:
        d.execute(
            """select std_code from std.standard_version
               where regexp_replace(upper(normalize(std_name, NFKC)), '[[:space:]《》]', '', 'g')=%s
               order by std_code limit 4""",
            (title_key(title),),
        )
        codes = [norm(r["std_code"]) for r in d.fetchall()]
    if not codes or len(codes) > 3:
        return codes, {}
    return codes, histories(codes, deadline=deadline)


def histories(codes, *, deadline=None):
    """Resolve exact cited families plus predecessors and successors in one local query."""
    families = sorted({re.sub(r"-[0-9]{4}$", "", norm(k)) for k in codes})
    rows = {k: [] for k in families}
    if not rows:
        return rows
    with read(deadline) as d:
        d.execute(
            """
          with cited as (
            select replaced_code from std.standard_version
            where regexp_replace(replace(upper(std_code),' ',''),'-[0-9]{4}$','')=any(%s)
          )
          select std_code,std_name,implement_date::text,replaced_code,is_current,is_superseded,table_exists
          from std.standard_version
          where regexp_replace(replace(upper(std_code),' ',''),'-[0-9]{4}$','')=any(%s)
          or regexp_replace(replace(upper(replaced_code),' ',''),'-[0-9]{4}$','')=any(%s)
          or replace(upper(std_code),' ','') in (select replace(upper(replaced_code),' ','') from cited)
          order by implement_date,std_code
        """,
            (families, families, families),
        )
        records = d.fetchall()
        predecessors = {}
        for r in records:
            key = re.sub(r"-[0-9]{4}$", "", norm(r["std_code"]))
            if key in rows and r["replaced_code"]:
                predecessors.setdefault(norm(r["replaced_code"]), set()).add(key)
        for r in records:
            for family in predecessors.get(norm(r["std_code"]), set()) | {
                re.sub(r"-[0-9]{4}$", "", norm(r[k] or ""))
                for k in ("std_code", "replaced_code")
            }:
                if family in rows:
                    rows[family].append(dict(r))
    return rows


def version(code, day):
    def family(raw):
        return re.sub(r"(?<=\d)-[0-9]{4}$", "", norm(raw))

    base = family(code)
    candidates = [r for r in search(base) if family(r["std_code"]) == base]
    match = next((r for r in candidates if norm(r["std_code"]) == norm(code)), {})
    active = max(
        (
            r
            for r in candidates
            if day and r["implement_date"] and r["implement_date"] <= day
        ),
        key=lambda r: r["implement_date"],
        default={},
    )
    status = "未收录"
    if base == norm(code):
        status = "缺年份"
    elif match:
        if not day or not match["implement_date"]:
            status = "未载日期"
        elif match["implement_date"] > day:
            status = "试验时未实施"
        elif active and norm(active["std_code"]) != norm(code):
            status = "存在更新版本"
        else:
            status = "日期匹配"
    return dict(
        code=code,
        date=day,
        state=status,
        at=active.get("std_code"),
        citedEffectiveDate=match.get("implement_date"),
        activeEffectiveDate=active.get("implement_date"),
        **match,
    )


def lookup(code, keyword=""):
    with read() as d:
        d.execute(
            "select table_schema,table_name,std_code from std.standard_table_ref where replace(upper(std_code),' ','')=%s and table_exists limit 1",
            (norm(code),),
        )
        table = d.fetchone()
        if not table:
            return {}
        name = table["std_code"]
        d.execute(
            sql.SQL(
                "select row_to_json(t) as data from {} t where row_to_json(t)::text like %s limit 20"
            ).format(sql.Identifier(table["table_schema"], table["table_name"])),
            ("%" + keyword + "%",),
        )
        rows = [r["data"] for r in d.fetchall()]
        d.execute(
            "select distinct equipment_name,parameter_name,equipment_requirement as requirement from std.equipment_lookup where std_code=%s and (parameter_name like %s or %s='') limit 18",
            (name, "%" + keyword + "%", keyword),
        )
        devices = d.fetchall()
        d.execute(
            "select test_method,test_steps::text as steps from std.test_steps_lookup where std_code=%s and test_steps::text like %s limit 5",
            (name, "%" + keyword + "%"),
        )
        return dict(code=name, rows=rows, equipment=devices, steps=d.fetchall())


def request(url, body):
    r = httpx.post(url, json=body, timeout=20, trust_env=False)
    r.raise_for_status()
    value = r.json()
    if value.get("code", 0):
        raise ValueError("检索异常")
    return value


@lru_cache(maxsize=96)
def retrieve(code, q, collection=None):
    code = norm(code)
    if not re.fullmatch(r"[A-Z0-9./-]{3,44}", code):
        raise ValueError("编号无效")
    vec = request(
        BGE + "/v1/embeddings_both",
        {"model": env("EMBEDDING_MODEL_NAME", "bge-m3"), "input": [q]},
    )["data"][0]["embedding"]
    # 仅精确匹配版本，防止语义相近的其他标准被当成依据
    names = [code]
    if m := re.match(r"^([A-Z]+(?:/[A-Z]+)?)(.+)$", code):
        names.append(m[1] + " " + m[2])
    flt = "standard_no in " + json.dumps(
        [s.replace("-", dash) for s in names for dash in ("-", "—", "－", "–")],
        ensure_ascii=False,
    )
    items = request(
        MIL + "/v2/vectordb/entities/search",
        dict(
            collectionName=collection
            or env("MILVUS_ONLINE_COLLECTION", "inspection_material_method"),
            annsField="embedding",
            data=[vec],
            filter=flt,
            limit=12,
            outputFields=[
                "standard_no",
                "content",
                "title_path",
                "page_start",
                "page_end",
                "node_id",
            ],
        ),
    )["data"]
    if not items:
        return []
    docs = [a["content"] for a in items]
    ranked = request(
        host_url("RERANK_API_URL", BGE + "/v1") + "/rerank",
        dict(
            model=env("RERANK_MODEL_NAME", "bge-reranker-v2-m3"),
            query=q,
            documents=docs,
            top_n=3,
        ),
    )["results"]
    return [
        {
            **items[r["index"]],
            "content": docs[r["index"]],
            "score": r.get("relevance_score"),
        }
        for r in ranked
    ]
