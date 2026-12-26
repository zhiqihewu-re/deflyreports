"""Immutable Markdown originals, line-anchored chunks, and a dedicated Milvus collection."""

import hashlib, json, re, time, unicodedata, sys
import httpx
from sqlalchemy import select, Text, JSON, Float
from sqlalchemy.orm import mapped_column as col, Mapped, Session
from .config import env, ROOT, BGE, MIL
from .store import Base, db

ROOT_MD = ROOT / "std_md"
COLLECTION = "metra_markdown_v2"
ORIGIN = "用户提供Markdown"


class Doc(Base):
    __tablename__ = "metra_library_documents_v2"
    id: Mapped[str] = col(primary_key=True)
    name: Mapped[str]
    code: Mapped[str] = col(index=True)
    meta: Mapped[dict] = col(JSON)
    original: Mapped[str] = col(Text, deferred=True)
    clean: Mapped[str] = col(Text, deferred=True)
    state: Mapped[str] = col(index=True)
    error: Mapped[str] = col(default="")
    created: Mapped[float] = col(Float, default=time.time)
    count: Mapped[int] = col(default=0)

    def public(self):
        return dict(
            id=self.id,
            file=self.name,
            code=self.code,
            meta=self.meta,
            state=self.state,
            error=self.error,
            count=self.count,
            source=ORIGIN,
        )


class Block(Base):
    __tablename__ = "metra_library_blocks_v2"
    id: Mapped[str] = col(primary_key=True)
    doc: Mapped[str] = col(index=True)
    number: Mapped[int]
    heading: Mapped[str]
    first: Mapped[int]
    last: Mapped[int]
    text: Mapped[str] = col(Text)
    embedded: Mapped[bool] = col(default=False, index=True)

    def public(self, d):
        return dict(
            id=self.id,
            doc=d.id,
            code=d.code,
            file=d.name,
            heading=self.heading,
            first=self.first,
            last=self.last,
            text=self.text,
            source=ORIGIN,
        )


class Build(Base):
    __tablename__ = "metra_library_builds_v2"
    id: Mapped[str] = col(primary_key=True)
    state: Mapped[str]
    stats: Mapped[dict] = col(JSON)
    stamp: Mapped[float] = col(Float, default=time.time)
    error: Mapped[str] = col(default="")

    def public(self):
        return dict(
            id=self.id,
            state=self.state,
            stamp=self.stamp,
            stats=self.stats,
            error=self.error,
        )


def normal(x):
    return re.sub(
        r"\s+",
        "",
        unicodedata.normalize("NFKC", x)
        .upper()
        .translate(str.maketrans("—－–−﹣_", "-----/")),
    ).replace("GB-T", "GB/T")


def code(x):
    s = normal(x)
    m = re.match(r"^([A-Z]{2,7}(?:/[A-Z]{1,4})?\d{1,8}(?:\.\d{1,4})?(?:-\d{4})?)", s)
    return m[1] if m else ""


TITLE = re.compile(
    r"^\s*#{1,6}\s*(.+)|^\s*((?:\d+\.)+\d+\s+[^。；，]{1,40}|附录\s*[A-Z]\b.*)$"
)


def parse(path):
    data = path.read_bytes()
    raw = data.decode("utf-8-sig").replace("\x00", "�")
    key = hashlib.sha256(data).hexdigest()
    rows = raw.splitlines()
    front = "\n".join(rows[:60])
    namecode = code(path.stem)
    header = next(
        (c for line in rows[:24] if (c := code(line.lstrip("# "))) and "-" in c), ""
    )
    std = header or namecode

    def date(word):
        m = re.search(
            r"(\d{4})[-年.](\d{1,2})[-月.](\d{1,2})日?\s*" + word, normal(front)
        )
        return "-".join(p.zfill(2) for p in m.groups()) if m else ""

    rep = re.search(r"代替\s*([^\n]{1,65})", front)
    from .clean_md import checked, process

    try:
        verified, quality = checked(path)
    except ValueError:
        check = process(path)
        if not check.get("validated"):
            raise ValueError(check.get("error", "正文完整性验证未通过"))
        verified, quality = checked(path)
    if key != quality["original_hash"]:
        raise ValueError("原件在入库期间变化，请重新扫描")
    cleaned = verified.splitlines()
    meta = dict(
        filenameCode=namecode,
        headerCode=header,
        conflict=bool(header and namecode and namecode != header),
        released=date("发布"),
        effective=date("实施"),
        replaces=rep[1] if rep else "",
        images=len(re.findall(r"!\[.*?\]\(", raw)),
        missingImages=not (ROOT_MD / "images").is_dir() and "images/" in raw,
        ocr=raw.count("�") + raw.count("口口"),
        tables=raw.lower().count("<table"),
        removed=sum(a != b for a, b in zip(rows, cleaned)),
        aliases=[],
    )
    meta["quality"] = quality
    meta["ocr"] = quality.get("ocr", 0)
    result = []
    start = 0
    title = "封面与版本"

    def flush(stop):
        body = "\n".join(cleaned[start:stop]).strip()
        if not body:
            return
        first = (
            start + next(i for i, v in enumerate(cleaned[start:stop]) if v.strip()) + 1
        )
        end = stop - next(
            i for i, v in enumerate(cleaned[start:stop][::-1]) if v.strip()
        )
        n = len(result)
        result.append(
            dict(
                id=key + "_" + str(n),
                doc=key,
                number=n,
                heading=title,
                first=first,
                last=end,
                text=body,
            )
        )

    protected = False
    math = False
    for i, t in enumerate(cleaned):
        if not protected and not math and (m := TITLE.match(t)):
            flush(i)
            start = i
            title = m[1] or m[2]
        if "<table" in t.lower():
            protected = True
        if "</table>" in t.lower():
            protected = False
        # Only display math delimiters outside HTML tables can start a multiline span.
        if (
            not protected
            and "<table" not in t.lower()
            and (math or t.strip().startswith(chr(36) * 2))
            and t.count(chr(36) * 2) % 2
        ):
            math = not math
    flush(len(cleaned))
    meta["malformed"] = bool(
        protected
        or math
        or quality.get("sourceHtmlErrors")
        or quality.get("sourceMathErrors")
    )
    return Doc(
        id=key,
        name=path.name,
        code=std,
        meta=meta,
        original=raw,
        clean=verified,
        state="已切块",
        count=len(result),
    ), result


def post(url, body):
    with httpx.Client(trust_env=False, timeout=160) as c:
        r = c.post(url, json=body)
        r.raise_for_status()
        value = r.json()
        if value.get("code", 0):
            raise RuntimeError(str(value.get("message", "Milvus"))[:300])
        return value


def mil(action, **kw):
    return post(MIL + "/v2/vectordb/" + action, dict(collectionName=COLLECTION, **kw))[
        "data"
    ]


def ensure_collection():
    if COLLECTION not in post(MIL + "/v2/vectordb/collections/list", {})["data"]:
        mil(
            "collections/create",
            dimension=1024,
            metricType="COSINE",
            primaryFieldName="id",
            vectorFieldName="embedding",
            idType="VarChar",
            autoId=False,
            params={"max_length": "128"},
        )
    desc = mil("collections/describe")
    if not any(x["name"] == "embedding" for x in desc["fields"]):
        raise RuntimeError("collection schema")
    mil("collections/load")


def embed(texts):
    res = post(
        BGE + "/v1/embeddings_both",
        dict(model=env("EMBEDDING_MODEL_NAME", "bge-m3"), input=texts),
    )
    vectors = [
        r["embedding"] for r in sorted(res["data"], key=lambda a: a.get("index", 0))
    ]
    assert len(texts) == len(vectors) and all(len(x) == 1024 for x in vectors)
    return vectors


def descriptor(b):
    # An index descriptor only. Exact search and model retrieval always have the full source block.
    v = re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", b.text))
    return (b.heading + " " + v.removeprefix("# " + b.heading))[:148]


def verify(ids):
    found = mil(
        "entities/query",
        filter="id in " + json.dumps(ids),
        outputFields=["id"],
        consistencyLevel="Strong",
        limit=len(ids),
    )
    if set(x["id"] for x in found) != set(ids):
        raise RuntimeError("写入后读取校验失败")


def progress(s, job, phase, stats, error=""):
    job.state = phase
    job.stats = dict(stats)
    job.stamp = time.time()
    job.error = error
    s.commit()
    print(phase, stats, error, flush=True)


def publish_document(s, d):
    if (
        s.scalar(
            select(Block.id).where(Block.doc == d.id, Block.embedded == False).limit(1)
        )
        is not None
    ):
        raise RuntimeError("存在未校验向量")
    if (
        d.meta.get("quality", {}).get("cleaned_hash")
        != hashlib.sha256(d.clean.encode()).hexdigest()
    ):
        raise RuntimeError("清洗完整性尚未验证")
    if not d.count:
        raise RuntimeError("无正文")
    if s.scalar(select(Block.id).where(Block.doc == d.id).limit(1)) is None:
        raise RuntimeError("缺少正文块")
    if d.code and s.scalar(
        select(Doc.id)
        .where(Doc.code == d.code, Doc.id != d.id, Doc.state == "已发布")
        .limit(1)
    ):
        d.meta = {**d.meta, "conflict": True}
    d.state = "已发布"
    d.error = ""


def build(sample=False, retry=False):
    from .store import uid

    with Session(db, expire_on_commit=False) as s:
        if db.dialect.name == "postgresql":
            lock = db.connect()
            if not lock.exec_driver_sql("select pg_try_advisory_lock(916265)").scalar():
                lock.close()
                return
        stats = dict(files=0, blocks=0, duplicates=0, errors=0, verified=0, published=0)
        job = Build(id=uid(), state="扫描", stats={})
        s.add(job)
        try:
            files = sorted(
                ROOT_MD.glob("*.md"), key=lambda p: (p.stat().st_size, p.name)
            )
            if sample:
                files = [
                    p
                    for p in files
                    if code(p.stem) in {"GB175-2023", "GB/T17671-2021", "GB/T5224-2023"}
                ]
            if not files:
                raise RuntimeError("没有可扫描资料")
            stats["total"] = len(files)
            progress(s, job, "扫描", stats)
            work = []
            for i, path in enumerate(files):
                key = hashlib.sha256(path.read_bytes()).hexdigest()
                from .clean_md import VERSION

                doc = s.get(Doc, key)
                if doc and doc.state == "清洗隔离":
                    s.delete(doc)
                    s.flush()
                    doc = None
                if doc and doc.meta.get("quality", {}).get("ruleVersion") != VERSION:
                    # New cleaning revisions use their own immutable document and block IDs.
                    key = hashlib.sha256((key + ":" + VERSION).encode()).hexdigest()
                    doc = s.get(Doc, key)

                if retry and doc and doc.state == "已发布":
                    continue
                if doc:
                    if doc.name != path.name:
                        stats["duplicates"] += 1
                        doc.meta = {
                            **doc.meta,
                            "aliases": sorted(set([*doc.meta["aliases"], path.name])),
                        }
                    if doc.state != "已发布" and key not in work:
                        work.append(key)
                else:
                    try:
                        doc, parts = parse(path)
                        if doc.id != key:
                            doc.id = key
                            for part in parts:
                                part.update(id=key + "_" + str(part["number"]), doc=key)
                        s.add(doc)
                        s.flush()
                        if parts:
                            s.execute(Block.__table__.insert(), parts)
                        work.append(key)
                    except Exception as e:
                        s.rollback()
                        stats["errors"] += 1
                        s.add(
                            Doc(
                                id=key,
                                name=path.name,
                                code=code(path.stem),
                                meta={"aliases": []},
                                original=path.read_text(
                                    encoding="utf-8-sig", errors="replace"
                                ).replace("\0", "�"),
                                clean="",
                                state="清洗隔离",
                                error=str(e)[:280],
                            )
                        )
                        s.commit()
                        print("PARSE", path.name, str(e)[:150], flush=True)
                        continue
                stats["files"] += 1
                stats["blocks"] += doc.count if doc and doc.name == path.name else 0
                s.commit()
                if i % 80 == 0:
                    progress(s, job, "切块", stats)
            progress(s, job, "向量化", stats)
            ensure_collection()
            for i, key in enumerate(work):
                try:
                    d = s.get(Doc, key)
                    blocks = list(
                        s.scalars(
                            select(Block)
                            .where(Block.doc == key, Block.embedded == False)
                            .order_by(Block.number)
                        )
                    )
                    for n in range(0, len(blocks), 64):
                        batch = blocks[n : n + 64]
                        vec = embed([descriptor(b) for b in batch])
                        mil(
                            "entities/upsert",
                            data=[
                                dict(id=b.id, embedding=v) for b, v in zip(batch, vec)
                            ],
                        )
                        verify([b.id for b in batch])
                        for b in batch:
                            b.embedded = True
                        stats["verified"] += len(batch)
                        s.commit()
                    publish_document(s, d)
                    s.commit()
                    stats["published"] += 1
                except Exception as e:
                    s.rollback()
                    d = s.get(Doc, key)
                    d.state = "失败"
                    d.error = str(e)[:280]
                    stats["errors"] += 1
                    progress(s, job, "向量化", stats, d.error)
                    if i < 3 and stats["errors"] >= 3:
                        raise
                if i % 5 == 0:
                    progress(s, job, "向量化", stats)
            progress(s, job, "部分失败" if stats["errors"] else "完成", stats)
        except Exception as e:
            s.rollback()
            s.add(job)
            progress(s, job, "失败", stats, str(e)[:280])
            raise
        finally:
            if db.dialect.name == "postgresql":
                lock.exec_driver_sql("select pg_advisory_unlock(916265)")
                lock.close()


if __name__ == "__main__":
    from .migrate import upgrade

    upgrade(db)
    build("--sample" in sys.argv, "--retry" in sys.argv)
