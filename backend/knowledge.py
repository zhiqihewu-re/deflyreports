"""Shared document library and standards retrieval."""

import re, time, json, threading
from datetime import date
from typing import Literal
from functools import lru_cache
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select, func, Float, JSON, Text, or_, case
from sqlalchemy.orm import Session, Mapped, mapped_column as col
from . import library as lib, standards
from .library import Doc, Block, Build
from .store import db, Base, uid
from .config import env, BGE, host_url

router = APIRouter(prefix="/api")


class Conversation(Base):
    __tablename__ = "metra_chat_threads"
    id: Mapped[str] = col(primary_key=True, default=uid)
    tenant: Mapped[str] = col(index=True)
    owner: Mapped[str] = col(index=True)
    job: Mapped[str] = col(index=True)
    title: Mapped[str]
    stamp: Mapped[float] = col(Float, default=time.time)


class ChatEntry(Base):
    __tablename__ = "metra_chat_messages"
    id: Mapped[str] = col(primary_key=True, default=uid)
    thread: Mapped[str] = col(index=True)
    question: Mapped[str] = col(Text)
    focus: Mapped[dict] = col(JSON)
    response: Mapped[dict] = col(JSON)
    stamp: Mapped[float] = col(Float, default=time.time)
    added: Mapped[bool] = col(default=False)

    def public(self):
        return dict(
            id=self.id,
            question=self.question,
            focus=self.focus,
            stamp=self.stamp,
            response=self.response,
            added=self.added,
        )


def visible(admin=False):
    return Doc.state.in_(["已发布", "已切块", "失败"] if admin else ["已发布"])


@lru_cache(maxsize=2048)
def version(code, day):
    if not code:
        return {"state": "无可靠编号"}
    try:
        return standards.version(code, day or date.today().isoformat())
    except Exception:
        return {"state": "标准版本目录不可用"}


def detail(block, d, day=""):
    return dict(
        **block.public(d),
        versionInfo=version(d.code, day),
        state=d.state,
        metadata=d.meta,
    )


def read_chapter(doc: str, section: str = "", *, preview=False) -> list[dict]:
    """No file paths are accepted. Query strings resolve only within a visible document."""
    with Session(db) as s:
        d = s.scalar(select(Doc).where(visible(preview), Doc.id == doc))
        if not d:
            return []
        base = select(Block).where(Block.doc == doc).order_by(Block.number)
        if not section:
            return [
                dict(
                    id=b.id,
                    doc=doc,
                    heading=b.heading,
                    first=b.first,
                    last=b.last,
                    code=d.code,
                    file=d.name,
                    text="",
                    source=lib.ORIGIN,
                    state=d.state,
                )
                for b in s.scalars(base)
            ]
        if section == "*":
            return [detail(b, d) for b in s.scalars(base)]
        if section.startswith(doc + "_"):
            base = base.where(Block.id == section)
        else:
            base = base.where(Block.heading.contains(section, autoescape=True))
        return [detail(b, d) for b in s.scalars(base)]


def lexical(query):
    tokens = re.findall(
        r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9.-]+|\d+(?:\.\d+)+", query
    )
    terms = []
    for token in tokens:
        if len(token) > 6 and "\u4e00" <= token[0] <= "\u9fff":
            terms.extend(
                [token] + [token[i : i + 2] for i in range(0, len(token) - 1, 2)]
            )
        else:
            terms.append(token)
    return list(dict.fromkeys(terms))[:12] or [query]


def filter_docs(code, material, day, preview=False):
    q = select(Doc).where(visible(preview))
    codes = [lib.normal(c) for c in re.split(r"[,，;；、]", code) if c.strip()]
    if codes:
        q = q.where(
            or_(
                *(
                    Doc.code == c
                    if "-" in c
                    else or_(
                        Doc.code == c, Doc.code.startswith(c + "-", autoescape=True)
                    )
                    for c in codes
                )
            )
        )
    if material:
        q = q.where(Doc.name.contains(material, autoescape=True))
    if day:
        date.fromisoformat(day)
        dt = Doc.meta["effective"].as_string()
        q = q.where(or_(dt == "", dt <= day))
    return q


def search_library(
    query: str,
    code: str = "",
    material: str = "",
    day: str = "",
    *,
    preview=False,
    trace=None,
) -> list[dict]:
    trace = [] if trace is None else trace
    query = query.strip()
    q = filter_docs(code, material, day, preview)
    with Session(db, expire_on_commit=False) as s:
        docs = {d.id: d for d in s.scalars(q)}
        if not docs:
            return []
        keys = list(docs)
        ids = standards.codes(lib.normal(query))
        exact = {d.id for d in docs.values() if d.code in ids}
        pool = {}

        def add(block, points):
            if block.doc not in docs:
                return
            prev = pool.get(block.id, (0, None))
            pool[block.id] = (
                prev[0] + points + (5 if block.doc in exact else 0),
                block,
            )

        if exact:
            for b in s.scalars(
                select(Block)
                .where(Block.doc.in_(exact))
                .order_by(Block.number)
                .limit(24)
            ):
                add(b, 4)
            trace.append("编号匹配")
        if query:
            terms = lexical(query)
            score = sum(
                case(
                    (Block.heading.contains(t, autoescape=True), 6),
                    (Block.text.contains(t, autoescape=True), 2),
                    else_=0,
                )
                for t in terms
            )
            stmt = (
                select(Block)
                .where(
                    Block.doc.in_(keys),
                    or_(*(Block.text.contains(t, autoescape=True) for t in terms)),
                )
                .order_by(score.desc(), Block.id)
                .limit(36)
            )
            for i, b in enumerate(s.scalars(stmt)):
                add(b, 5 / (1 + i / 10))
            trace.append("正文检索")
            # The source records are immutable. Return this connection while
            # the embedding and search services work on the query.
            s.commit()
            try:
                searchargs = {}
                if len(keys) < 20:
                    searchargs["filter"] = " or ".join(
                        'id like "' + k + '%"' for k in keys
                    )
                hits = lib.mil(
                    "entities/search",
                    annsField="embedding",
                    data=lib.embed([query]),
                    limit=48,
                    outputFields=["id"],
                    **searchargs,
                )
                rank = {a["id"]: i for i, a in enumerate(hits)}
                for b in s.scalars(
                    select(Block).where(Block.id.in_(rank), Block.doc.in_(keys))
                ):
                    add(b, 5 / (1 + rank[b.id] / 10))
                trace.append("Milvus 向量匹配")
            except Exception:
                trace.append("向量服务未返回，继续全文检索")
        if not pool and (code or material):
            for b in s.scalars(
                select(Block)
                .where(Block.doc.in_(keys))
                .order_by(Block.number)
                .limit(16)
            ):
                add(b, 1)
        chosen = sorted(pool.values(), key=lambda pair: -pair[0])[:32]
        s.commit()
        if chosen:
            try:
                reranked = lib.post(
                    host_url("RERANK_API_URL", BGE + "/v1") + "/rerank",
                    dict(
                        model=env("RERANK_MODEL_NAME", "bge-reranker-v2-m3"),
                        query=query or code or material,
                        documents=[
                            docs[b.doc].name
                            + " "
                            + b.heading
                            + " "
                            + re.sub("<[^>]+>", " ", b.text)
                            for _, b in chosen
                        ],
                        top_n=len(chosen),
                    ),
                )["results"]
                order = [int(x["index"]) for x in reranked]
                if sorted(order) == list(range(len(chosen))):
                    chosen = [chosen[i] for i in order]
                    trace.append("BGE 重排")
            except Exception:
                trace.append("重排服务不可用，保留混合排序")
        result = []
        for _, block in chosen[:8]:
            d = docs[block.doc]
            row = detail(block, d, day)
            # Tables are indivisible at ingestion. Include neighboring headings when a method spans adjacent clauses.
            row["adjacent"] = [
                dict(id=b.id, heading=b.heading, first=b.first, last=b.last)
                for b in s.scalars(
                    select(Block)
                    .where(
                        Block.doc == d.id,
                        Block.number.in_([block.number - 1, block.number + 1]),
                    )
                    .order_by(Block.number)
                )
            ]
            result.append(row)
        return result


@router.get("/library")
def documents(
    req: Request, q: str = "", preview: bool = False, status: str = "", offset: int = 0
):
    if preview and not req.state.identity.get("platform"):
        raise HTTPException(403)
    with Session(db) as s:
        stmt = select(Doc).where(
            or_(visible(preview), Doc.state == "清洗隔离" if preview else False)
        )
        if q:
            stmt = stmt.where(
                or_(
                    Doc.name.contains(q, autoescape=True),
                    Doc.code.contains(lib.normal(q), autoescape=True),
                )
            )
        if status in ("已发布", "已切块", "失败", "清洗隔离"):
            stmt = stmt.where(Doc.state == status)
        for k, v in {
            "缺图": "missingImages",
            "冲突": "conflict",
            "格式异常": "malformed",
        }.items():
            if status == k:
                stmt = stmt.where(Doc.meta[v].as_boolean() == True)
        if status == "OCR异常":
            stmt = stmt.where(
                or_(
                    Doc.meta["ocr"].as_integer() > 0,
                    Doc.meta["quality"]["ocr"].as_integer() > 0,
                )
            )
        if status == "重复":
            stmt = stmt.where(Doc.meta["aliases"].as_string() != "[]")
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        items = [
            d.public()
            for d in s.scalars(stmt.order_by(Doc.name).offset(max(offset, 0)).limit(50))
        ]
        return dict(total=total, items=items)


@router.get("/library/search")
def lookup(
    req: Request,
    q: str,
    code: str = "",
    material: str = "",
    day: str = "",
    preview: bool = False,
):
    if preview and not req.state.identity.get("platform"):
        raise HTTPException(403)
    trace = []
    try:
        hits = search_library(q, code, material, day, preview=preview, trace=trace)
    except ValueError:
        raise HTTPException(422, "日期应为年-月-日")
    return dict(items=hits, trace=trace)


@router.get("/library/sources/{doc}")
def source(req: Request, doc: str, section: str = "", preview: bool = False):
    if preview and not req.state.identity.get("platform"):
        raise HTTPException(403)
    rows = read_chapter(doc, section, preview=preview)
    if not rows:
        raise HTTPException(404, "章节不在可见文档中")
    if section:
        with Session(db) as s:
            d = s.scalar(select(Doc).where(Doc.id == doc, visible(preview)))
            if not d:
                raise HTTPException(404)
            original = d.original.splitlines()
            for b in rows:
                b["original"] = "\n".join(original[b["first"] - 1 : b["last"]])
    return rows


def platform(req):
    if not req.state.identity.get("platform"):
        raise HTTPException(403, "仅平台管理员可管理平台资料库")


@router.get("/library/quality/{doc}")
def quality(req: Request, doc: str):
    from . import clean_md
    from pathlib import Path

    platform(req)
    with Session(db) as s:
        d = s.get(Doc, doc)
        if not d or Path(d.name).name != d.name:
            raise HTTPException(404, "资料不存在")
        if d.state == "清洗隔离":
            return dict(state=d.state, error=d.error or "未通过清洗校验")
        try:
            report = json.loads(
                (clean_md.DEST / "quality" / (d.name + ".json")).read_bytes()
            )
            summary = report["summary"]
            if summary["original_hash"] != d.id or summary[
                "cleaned_hash"
            ] != clean_md.digest(d.clean):
                raise ValueError()
            raw = d.original.splitlines()
            cleaned = d.clean.splitlines()
            changes = {int(n): v for n, v in report["diff"].items()}
            checks, _ = clean_md.validate(raw, cleaned, changes)
            if checks["protected_sha"] != summary["protected_sha"]:
                raise ValueError()
        except (ValueError, KeyError, OSError, TypeError):
            return dict(
                state=d.state,
                error="当前文件的审计副本不存在或与入库版本不一致",
                summary=d.meta.get("quality"),
            )
        tokens = 0
        inconsistent = []
        for i, (before, after) in enumerate(zip(raw, cleaned), 1):
            if i in changes:
                if changes[i]["reason"] != "行内推广":
                    continue
                before = clean_md.INLINE.sub("", before)
            original_terms = clean_md.TOKEN.findall(before)
            tokens += len(original_terms)
            if original_terms != clean_md.TOKEN.findall(after):
                inconsistent.append(i)
        return dict(
            state=d.state,
            **report,
            tokens=tokens,
            mismatch=inconsistent,
            suspects=[
                dict(line=n, text=raw[n - 1])
                for n in sorted(set(report["ocrLines"] + report["mathLines"]))
                if 1 <= n <= len(raw)
            ],
        )


@router.get("/library/builds")
def builds(req: Request):
    platform(req)
    with Session(db) as s:
        return dict(
            history=[
                b.public()
                for b in s.scalars(select(Build).order_by(Build.stamp.desc()).limit(20))
            ],
            docs=dict(
                s.execute(select(Doc.state, func.count()).group_by(Doc.state)).all()
            ),
            indexed=s.scalar(
                select(func.count()).select_from(Block).where(Block.embedded == True)
            ),
        )


@router.post("/library/builds/{action}")
def start_build(req: Request, action: Literal["retry", "scan", "sample"]):
    platform(req)
    with Session(db) as s:
        recent = s.scalar(select(Build).order_by(Build.stamp.desc()).limit(1))
        if (
            recent
            and recent.state in ("扫描", "切块", "向量化")
            and time.time() - recent.stamp < 180
        ):
            raise HTTPException(409, "入库任务正在运行")
    threading.Thread(
        target=lib.build,
        kwargs=dict(retry=action == "retry", sample=action == "sample"),
        daemon=True,
    ).start()
    return {"started": True}


@router.post("/library/publish/{doc}")
def publish(req: Request, doc: str):
    platform(req)
    with Session(db) as s, s.begin():
        d = s.get(Doc, doc, with_for_update=True)
        if not d:
            raise HTTPException(404)
        if d.state == "清洗隔离":
            raise HTTPException(409, "请修复清洗异常并重新验证入库")
        ids = list(s.scalars(select(Block.id).where(Block.doc == doc)))
        if len(ids) != d.count or not ids:
            raise HTTPException(409, "章节校验失败")
        try:
            for n in range(0, len(ids), 64):
                lib.verify(ids[n : n + 64])
            lib.publish_document(s, d)
        except Exception:
            raise HTTPException(409, "向量或原文尚未通过验证")
        return d.public()
