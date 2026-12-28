import time, uuid
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, String, Float, JSON, Text, DateTime, Numeric, BigInteger
from sqlalchemy.orm import DeclarativeBase, Session, Mapped, mapped_column as col
from .config import DATA, env
from .agents import Settings

secret = env("METRA_DB_PASSWORD")
db = create_engine(
    env("METRA_DATABASE_URL")
    or (
        f"postgresql+psycopg2://metra:{secret}@127.0.0.1:15438/metra"
        if secret
        else "sqlite:///" + (DATA / "app.db").as_posix()
    ),
    pool_pre_ping=True,
)
keyfile = DATA / "private.key"
if not keyfile.exists():
    try:
        with keyfile.open("xb") as f:
            f.write(Fernet.generate_key())
        keyfile.chmod(0o600)
    except FileExistsError:
        pass
vault = Fernet(env("METRA_MASTER_KEY") or keyfile.read_bytes())


def seal(c):
    return vault.encrypt(c.model_dump_json().encode()).decode()


def unseal(s):
    return Settings.model_validate_json(vault.decrypt(s))


def uid():
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Profile(Base):
    __tablename__ = "metra_profiles"
    tenant: Mapped[str] = col(String(90), primary_key=True)
    config: Mapped[str] = col(Text)
    rules: Mapped[list] = col(JSON, default=list)


class PersonalProfile(Base):
    __tablename__ = "metra_personal_profiles"
    tenant: Mapped[str] = col(String(90), primary_key=True)
    user: Mapped[str] = col(String(100), primary_key=True)
    config: Mapped[str] = col(Text)
    rules: Mapped[list] = col(JSON, default=list)


class OrganizationModel(Base):
    __tablename__ = "defly_organization_models"
    tenant: Mapped[str] = col(String(90), primary_key=True)
    version: Mapped[str] = col(String(32), default=uid)
    config: Mapped[str] = col(Text)


class PlatformModel(Base):
    __tablename__ = "defly_platform_model"
    id: Mapped[str] = col(String(16), primary_key=True)
    version: Mapped[str] = col(String(32), default=uid)
    config: Mapped[str] = col(Text)


def effective_model(s, tenant):
    row = s.get(OrganizationModel, tenant)
    if row:
        return unseal(row.config), row.version, "organization"
    row = s.get(PlatformModel, "default")
    if row:
        return unseal(row.config), row.version, "platform"
    return Settings(), "", "unconfigured"


class Job(Base):
    __tablename__ = "metra_jobs"
    id: Mapped[str] = col(String(40), primary_key=True, default=uid)
    tenant: Mapped[str] = col(String(90), index=True)
    source: Mapped[str]
    owner_user_id: Mapped[str | None]
    integration_binding_id: Mapped[str | None]
    simulated: Mapped[bool] = col(default=False)
    usage_source: Mapped[str] = col(default="ledger")
    name: Mapped[str]
    names: Mapped[list] = col(JSON)
    folder: Mapped[str]
    state: Mapped[str] = col(default="排队中", index=True)
    created: Mapped[float] = col(Float, default=time.time)
    started: Mapped[float] = col(Float, default=0)
    ended: Mapped[float] = col(Float, default=0)
    heartbeat: Mapped[float] = col(Float, default=0)
    config: Mapped[str] = col(Text)
    plan: Mapped[dict] = col(JSON)
    result: Mapped[dict] = col(JSON, default=dict, deferred=True)
    summary: Mapped[dict] = col(JSON, default=dict)
    decisions: Mapped[dict] = col(JSON, default=dict)
    money: Mapped[float] = col(Float, default=0)
    pending: Mapped[dict] = col(JSON, default=dict)
    tokens: Mapped[int] = col(default=0)
    generation: Mapped[int] = col(default=0)

    def public(self):
        entries = (self.pending or {}).values()
        typed = [need for need in entries if isinstance(need, dict)]
        pending = {k:sum(x.get(k,0) for x in typed) for k in ("requests","tokens","cost")}
        if len(typed) != len(entries):
            pending["untyped"] = len(entries)-len(typed)
        return dict(
            id=self.id,
            name=self.name,
            names=self.names,
            state=self.state,
            created=self.created,
            started=self.started,
            ended=self.ended,
            summary=self.summary,
            decisions=self.decisions,
            cost=self.money,
            tokens=self.tokens,
            simulated=self.simulated,
            usageSource=self.usage_source,
            pending=pending,
            plan={k: v for k, v in self.plan.items() if k not in ("budget","change","submission")},
        )


class ModelUsage(Base):
    __tablename__ = "defly_model_usage"
    job_id: Mapped[str] = col(primary_key=True)
    request_id: Mapped[str] = col(primary_key=True)
    tenant: Mapped[str]
    model_version: Mapped[str]
    status: Mapped[str]
    simulated: Mapped[bool]
    input_tokens: Mapped[int | None] = col(BigInteger)
    output_tokens: Mapped[int | None] = col(BigInteger)
    cost: Mapped[Decimal | None] = col(Numeric(24, 9))
    currency: Mapped[str]
    occurred_at: Mapped[datetime] = col(DateTime(timezone=True))


class Event(Base):
    __tablename__ = "metra_events"
    seq: Mapped[int] = col(primary_key=True, autoincrement=True)
    job: Mapped[str] = col(index=True)
    stamp: Mapped[float] = col(Float, default=time.time)
    stage: Mapped[str]
    message: Mapped[str]
    more: Mapped[dict] = col(JSON, default=dict)

    def public(self):
        return dict(
            seq=self.seq,
            stamp=self.stamp,
            stage=self.stage,
            message=self.message,
            **self.more,
        )


def profile(s, who):
    """Only use the server-authenticated principal. Never inherit an organization key."""
    key = (who["tenant"], who["id"])
    if not all(key):
        raise ValueError("缺少组织或个人身份")
    p = s.get(PersonalProfile, key)
    if p is None:
        if s.get_bind().dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        s.execute(
            insert(PersonalProfile)
            .values(tenant=key[0], user=key[1], config=seal(Settings()), rules=[])
            .on_conflict_do_nothing(
                index_elements=[PersonalProfile.tenant, PersonalProfile.user]
            )
        )
        p = s.get(PersonalProfile, key)
    return p


@contextmanager
def locked(id):
    with Session(db, expire_on_commit=False) as s, s.begin():
        job = s.scalar(select(Job).where(Job.id == id).with_for_update())
        yield s, job


def storage(folder):
    return DATA / "reports" / folder


def resolve(folder, index, name):
    return storage(folder) / (str(index) + "." + name.rsplit(".", 1)[-1].lower())
