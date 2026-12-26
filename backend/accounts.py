"""Local accounts, revocable browser sessions, organization membership and audit."""

import hashlib, secrets, time, sys, getpass, re, json
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select, delete, func, Float, DateTime, or_, text, case, false
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, Mapped, mapped_column as col
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from .store import Base, db, uid, Job
from .config import env
from ipaddress import IPv4Address, IPv4Network

institution_roles = ("admin", "reviewer", "member")
roles = {
    "platform": "平台管理员",
    "admin": "机构管理员",
    "reviewer": "审核员",
    "member": "成员",
}
ph = PasswordHasher()
router = APIRouter(prefix="/api")
COOKIE = (
    env("DEFLY_SESSION_COOKIE", "defly_stack_session")
    if env("DEFLY_STANDALONE") == "1"
    else "metra_session"
)


def session_secure(req: Request) -> bool:
    host = req.url.hostname
    if req.url.scheme != "http":
        return True
    if host in ("localhost", "127.0.0.1", "testserver"):
        return False
    if env("DEFLY_STANDALONE") != "1" or not host or host != env("DEFLY_LAN_IP"):
        return True
    try:
        ip = IPv4Address(host)
        return not any(ip in IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    except ValueError:
        return True


class Org(Base):
    __tablename__ = "metra_organizations"
    id: Mapped[str] = col(primary_key=True, default=uid)
    name: Mapped[str]
    policy: Mapped[str] = col(default="邀请")
    enabled: Mapped[bool] = col(default=True)


class User(Base):
    __tablename__ = "metra_accounts"
    id: Mapped[str] = col(primary_key=True, default=uid)
    name: Mapped[str] = col(unique=True)
    password: Mapped[str]
    enabled: Mapped[bool] = col(default=True)
    created: Mapped[float] = col(Float, default=time.time)
    account_kind: Mapped[str] = col(default="human")


class Member(Base):
    __tablename__ = "metra_members"
    user: Mapped[str] = col(primary_key=True)
    tenant: Mapped[str] = col(index=True)
    role: Mapped[str] = col(default="member")
    account_kind: Mapped[str] = col(default="human")


class PlatformAdmin(Base):
    __tablename__ = "defly_platform_admins"
    user: Mapped[str] = col(primary_key=True)
    account_kind: Mapped[str] = col(default="platform")
    # Service settings still use the local workspace as their compatibility context.
    tenant = "local"
    role = "platform"


class Login(Base):
    __tablename__ = "metra_sessions"
    token: Mapped[str] = col(primary_key=True)
    user: Mapped[str] = col(index=True)
    expires: Mapped[float] = col(Float)


class Invitation(Base):
    __tablename__ = "defly_org_invitations"
    token: Mapped[str] = col(primary_key=True)
    tenant: Mapped[str]
    role: Mapped[str]
    issued_by: Mapped[str]
    expires: Mapped[datetime] = col(DateTime(timezone=True))


class PasswordReset(Base):
    __tablename__ = "defly_password_resets"
    token: Mapped[str] = col(primary_key=True)
    user: Mapped[str]
    tenant: Mapped[str]
    role: Mapped[str]
    issued_by: Mapped[str]
    expires: Mapped[datetime] = col(DateTime(timezone=True))


class Audit(Base):
    __tablename__ = "metra_audit"
    id: Mapped[str] = col(primary_key=True, default=uid)
    tenant: Mapped[str] = col(index=True)
    actor: Mapped[str]
    action: Mapped[str]
    target: Mapped[str]
    stamp: Mapped[float] = col(Float, default=time.time, index=True)


class Attempt(Base):
    __tablename__ = "metra_login_attempts"
    id: Mapped[str] = col(primary_key=True, default=uid)
    key: Mapped[str] = col(index=True)
    stamp: Mapped[float] = col(Float, default=time.time)


class Grant(Base):
    __tablename__ = "metra_report_grants"
    job: Mapped[str] = col(primary_key=True)
    user: Mapped[str] = col(primary_key=True)
    tenant: Mapped[str]


def hash_token(value):
    return hashlib.sha256(value.encode()).hexdigest()


def check(value, msg="没有权限", status=403):
    if not value:
        raise HTTPException(status, msg)


def note(s, who, action, target):
    s.add(Audit(tenant=who["tenant"], actor=who["user"], action=action, target=target))


def password(p):
    check(isinstance(p, str) and 8 <= len(p) <= 512, "密码需为 8 至 512 个字符", 422)
    return ph.hash(p)


def revoke(s, user):
    s.execute(delete(Login).where(Login.user == user))
    s.execute(delete(PasswordReset).where(PasswordReset.user == user))


def account_membership(s, user):
    if user.account_kind == "platform":
        return s.get(PlatformAdmin, user.id)
    if user.account_kind == "human":
        return s.get(Member, user.id)


def active_membership(s, m):
    if isinstance(m, PlatformAdmin):
        return True
    org = s.get(Org, m.tenant) if m else None
    return bool(org and org.enabled)


def ticket_expired(ticket):
    expiry = ticket.expires
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry <= datetime.now(timezone.utc)


def whoami(u, m):
    return dict(
        id=u.id,
        tenant=m.tenant,
        user=u.name,
        role="admin" if m.role == "platform" else m.role,
        platform=m.role == "platform",
        label=roles[m.role],
    )


def authenticate(req):
    auth = req.headers.get("Authorization", "").strip()
    raw = req.cookies.get(COOKIE, "")
    if auth and auth.lower() != "bearer":
        if not auth.lower().startswith("bearer "):
            return None
        provided = auth[7:].strip()
        for entry in json.loads(env("METRA_USERS") or "[]"):
            secret = entry.get("token", "")
            if secret and secrets.compare_digest(
                hash_token(secret), hash_token(provided)
            ):
                role = entry.get("role", "member")
                if role not in institution_roles:
                    return None
                key = hash_token(json.dumps([entry["tenant"], entry["user"]]))
                with Session(db) as s:
                    org = s.get(Org, entry["tenant"])
                    if org and not org.enabled:
                        return None
                return dict(
                    id="api-" + key,
                    user=entry["user"],
                    tenant=entry["tenant"],
                    label=roles[role],
                    role=role,
                    external=True,
                )
        return None
    if raw:
        return session_user(raw)
    if (
        env("METRA_DEV_LOCAL") == "1"
        and not env("METRA_USERS")
        and req.client
        and req.client.host in ("127.0.0.1", "::1")
        and req.url.hostname in ("127.0.0.1", "localhost", "::1")
    ):
        with Session(db) as s:
            if not s.scalar(select(PlatformAdmin.user).limit(1)):
                return dict(
                    id="local-dev",
                    user="本机开发管理员",
                    role="admin",
                    tenant="local",
                    dev=True,
                    platform=True,
                    label=roles["platform"],
                )


def ordinary_task():
    return Job.plan["architecture"].as_string() == "single-review"


def report_scope(who):
    if who.get("platform"):
        return false()
    restriction = (
        (Job.tenant == who["tenant"])
        & ordinary_task()
        & (Job.source != "legacy")
    )
    if who["role"] == "admin":
        return restriction
    user = who["id"]
    owner = Job.owner_user_id == user
    if who["role"] == "reviewer":
        return restriction & owner
    return restriction & or_(
        owner,
        Job.id.in_(select(Grant.job).where(Grant.user == user)),
    )


def visible(who):
    return (
        report_scope(who)
        & Job.plan["supersededBy"].as_string().is_(None)
        & ~func.coalesce(Job.plan["inactiveRevision"].as_boolean(), False)
    )


def session_user(raw):
    with Session(db) as s:
        t = s.get(Login, hash_token(raw))
        if not t or t.expires <= time.time():
            return
        u = s.get(User, t.user)
        if not u or not u.enabled:
            return
        m = account_membership(s, u)
        if active_membership(s, m):
            return whoami(u, m)


def public_user(u, m):
    return dict(id=u.id, name=u.name, enabled=u.enabled, tenant=m.tenant, role=m.role)


def register(s, name, pw, tenant, role):
    name = name.strip().casefold()
    check(bool(re.fullmatch(r"[\w@.+-]{3,80}", name)), "用户名格式错误", 422)
    check(not s.scalar(select(User.id).where(User.name == name)), "用户名已使用", 409)
    u = User(name=name, password=password(pw), account_kind="platform" if role == "platform" else "human")
    s.add(u)
    try:
        s.flush()
    except IntegrityError:
        raise HTTPException(409, "用户名已使用")
    m = PlatformAdmin(user=u.id) if role == "platform" else Member(user=u.id, tenant=tenant, role=role)
    s.add(m)
    s.flush()
    return u, m


def setup(s):
    if s.bind.dialect.name == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(1874301)"))
    if not s.get(Org, "local"):
        s.add(Org(id="local", name="本地机构", policy="邀请"))
        s.flush()


def attempt(req, name):
    with Session(db) as s, s.begin():
        cut = time.time() - 300
        s.execute(delete(Attempt).where(Attempt.stamp < cut))
        host = req.client.host if req.client else "unknown"
        for key in [hash_token(host), hash_token(host + " " + name)]:
            if s.bind.dialect.name == "postgresql":
                s.execute(
                    text("SELECT pg_advisory_xact_lock(:k)"), dict(k=int(key[:15], 16))
                )
            n = s.scalar(
                select(func.count()).select_from(Attempt).where(Attempt.key == key)
            )
            check(
                n < (80 if key == hash_token(host) else 10),
                "尝试过于频繁，请稍后再试",
                429,
            )
            s.add(Attempt(key=key))


@router.get("/auth/info")
def auth_info():
    with Session(db) as s:
        org = s.get(Org, "local")
        return dict(
            policy=org.policy if org else "邀请",
            mail=False,
            initialized=bool(
                s.scalar(select(PlatformAdmin.user).limit(1))
            ),
            external=bool(env("METRA_USERS")),
        )


def invitation(s, token, *, consume=False):
    check(isinstance(token, str) and 1 <= len(token) <= 128, "请输入机构邀请码", 422)
    key = hash_token(token.strip())
    ticket = s.get(Invitation, key)
    check(ticket, "邀请码无效或已过期", 400)
    org = s.get(Org, ticket.tenant, with_for_update=consume)
    if consume:
        # Lock in the same order as policy changes and invitation issuance.
        ticket = s.get(Invitation, key, with_for_update=True, populate_existing=True)
    check(ticket and not ticket_expired(ticket), "邀请码无效或已过期", 400)
    check(org and org.enabled and org.policy == "邀请", "该机构当前暂停邀请注册，请联系机构管理员", 403)
    check(ticket.role in ("reviewer", "member"), "邀请码无效", 400)
    return ticket, org


@router.post("/auth/invitation")
def invitation_info(data: dict, req: Request):
    attempt(req, "invite-preview")
    with Session(db) as s:
        ticket, org = invitation(s, data.get("token"))
        return dict(organization=org.name, role=roles[ticket.role])


@router.post("/auth/{action}")
def auth(action: str, data: dict, req: Request, res: Response):
    raw = req.cookies.get(COOKIE, "")
    name = str(data.get("name", "")).strip().casefold()
    pw = data.get("password", "")
    if action in ("login", "register", "reset", "forgot", "password"):
        attempt(req, name)
    with Session(db) as s, s.begin():
        if action == "logout":
            ident = session_user(raw)
            if ident:
                note(s, ident, "logout", ident["id"])
            s.execute(delete(Login).where(Login.token == hash_token(raw)))
            res.delete_cookie(COOKIE, path="/")
            return {"ok": True}
        if action == "forgot":
            return dict(message="未配置邮件服务，请联系机构管理员取得一次性重置码。")
        if action == "login":
            u = s.scalar(select(User).where(User.name == name).with_for_update())
            try:
                good = (
                    u
                    and u.enabled
                    and isinstance(pw, str)
                    and ph.verify(u.password, pw)
                )
            except VerificationError:
                good = False
            check(good, "账号、密码或账户状态无效", 401)
            m = account_membership(s, u)
        elif action == "register":
            ticket, _ = invitation(s, data.get("token"), consume=True)
            u, m = register(s, name, pw, ticket.tenant, ticket.role)
            s.delete(ticket)
        elif action == "reset":
            token = data.get("token", "")
            t = (
                s.get(PasswordReset, hash_token(token))
                if isinstance(token, str) and token
                else None
            )
            check(t and not ticket_expired(t), "凭据无效或已过期", 400)
            u = s.get(User, t.user, with_for_update=True)
            t = s.get(PasswordReset, hash_token(token), with_for_update=True, populate_existing=True)
            check(t and not ticket_expired(t), "凭据无效或已过期", 400)
            m = account_membership(s, u) if u else None
            check(isinstance(m, Member) and m.tenant == t.tenant and u.enabled and t.role == m.role)
            u.password = password(pw)
            revoke(s, u.id)
        elif action == "password":
            ident = session_user(raw)
            check(ident, "请先通过账号登录", 401)
            u = s.get(User, ident["id"], with_for_update=True)
            m = account_membership(s, u)
            try:
                ph.verify(u.password, str(data.get("old", "")))
            except VerificationError:
                raise HTTPException(403, "原密码错误")
            u.password = password(pw)
            revoke(s, u.id)
        else:
            raise HTTPException(404)
        check(active_membership(s, m))
        if raw:
            s.execute(delete(Login).where(Login.token == hash_token(raw)))
        token = secrets.token_urlsafe(40)
        s.add(Login(token=hash_token(token), user=u.id, expires=time.time() + 43200))
        res.set_cookie(
            COOKIE,
            token,
            httponly=True,
            secure=session_secure(req),
            samesite="strict",
            max_age=43200,
            path="/",
        )
        ident = whoami(u, m)
        note(s, ident, action, u.id)
        return ident


def admin(req):
    who = req.state.identity
    check(who["role"] == "admin")
    return who


@router.get("/admin")
def dashboard(req: Request):
    from .knowledge import Conversation, ChatEntry

    who = admin(req)
    with Session(db) as s:
        orgs = list(
            s.scalars(
                select(Org)
                if who.get("platform")
                else select(Org).where(Org.id == who["tenant"])
            )
        )
        ids = [a.id for a in orgs]
        users = [
            public_user(u, m)
            for u, m in s.execute(
                select(User, Member)
                .join(Member, Member.user == User.id)
                .where(Member.tenant.in_(ids), Member.role.in_(institution_roles))
                .order_by(User.created)
            )
        ]
        audit_query = select(Audit, Audit.actor).where(Audit.tenant.in_(ids))
        if not who.get("platform"):
            protected = select(User.id).where(User.account_kind != "human")
            protected_names = select(User.name).where(User.id.in_(protected))
            actor = case(
                (Audit.actor.in_(protected_names), "平台或系统"),
                else_=Audit.actor,
            )
            audit_query = select(Audit, actor).where(
                Audit.tenant.in_(ids), ~Audit.target.in_(protected)
            )
        audit = [
            dict(
                user=actor,
                action=a.action,
                target=a.target,
                stamp=a.stamp,
                tenant=a.tenant,
            )
            for a, actor in s.execute(
                audit_query.order_by(Audit.stamp.desc()).limit(300)
            )
        ]
        usage = [
            dict(tenant=k, n=n, tokens=t, cost=c)
            for k, n, t, c in s.execute(
                select(
                    Job.tenant, func.count(), func.sum(Job.tokens), func.sum(Job.money)
                )
                .where(Job.tenant.in_(ids), ordinary_task(), Job.source != "legacy", ~Job.simulated)
                .group_by(Job.tenant)
            )
        ]
        recorded = ChatEntry.response["usage"]
        chat_usage = [
            dict(tenant=k, n=n, tokens=total, cost=cost, unknown=missing)
            for k, n, total, cost, missing in s.execute(
                select(
                    Conversation.tenant,
                    func.count(),
                    func.sum(
                        func.coalesce(recorded["input"].as_integer(), 0)
                        + func.coalesce(recorded["output"].as_integer(), 0)
                    ),
                    func.sum(func.coalesce(recorded["cost"].as_float(), 0.0)),
                    func.sum(
                        case((recorded["unknown"].as_boolean().is_(False), 0), else_=1)
                    ),
                )
                .join(ChatEntry, ChatEntry.thread == Conversation.id)
                .where(Conversation.tenant.in_(ids))
                .group_by(Conversation.tenant)
            )
        ]
        grants = [
            dict(job=g.job, id=g.user)
            for g in s.scalars(
                select(Grant)
                .join(Job, Job.id == Grant.job)
                .where(Job.tenant == who["tenant"], ordinary_task())
            )
        ]
        return dict(
            orgs=[
                dict(id=o.id, name=o.name, policy=o.policy, enabled=o.enabled)
                for o in orgs
            ],
            users=users,
            audit=audit,
            roles=roles,
            usage=usage,
            chat_usage=chat_usage,
            grants=grants,
        )


@router.post("/admin/{action}")
def manage(action: str, data: dict, req: Request):
    return manage_account_action(action, data, admin(req))


def manage_account_action(action, data, who):
    root = who.get("platform")
    tenant = data.get("tenant", who["tenant"])
    check(isinstance(tenant, str) and (root or tenant == who["tenant"]))
    role = data.get("role", "member")
    check(role in ("member", "reviewer") or root and role == "admin")
    target = tenant
    reply = {"ok": True}
    with Session(db) as s, s.begin():
        org = s.get(Org, tenant, with_for_update=True)
        check(org)
        if action == "org":
            check(root)
            name = str(data.get("name", "")).strip()
            check(name, "请填写机构名称", 422)
            o = Org(name=name)
            s.add(o)
            s.flush()
            target = o.id
            reply.update(tenant=o.id)
        elif action == "policy":
            check(data.get("policy") in ("邀请", "管理员创建"), "请选择机构开户方式", 422)
            org.policy = data["policy"]
            if org.policy == "管理员创建":
                s.execute(
                    delete(Invitation).where(Invitation.tenant == tenant)
                )
        elif action == "org-name":
            check(root)
            name = str(data.get("name", "")).strip()
            check(0 < len(name) <= 100, "机构名称须为 1 至 100 个字符", 422)
            org.name = name
        elif action in ("toggle-org", "org-state"):
            check(root and tenant != who["tenant"])
            enabled = not org.enabled if action == "toggle-org" else data.get("enabled")
            check(isinstance(enabled, bool), "请选择账号状态", 422)
            if enabled != org.enabled:
                org.enabled = enabled
                for user in s.scalars(select(Member.user).where(Member.tenant == tenant)):
                    revoke(s, user)
        elif action == "create":
            check(org.enabled, "机构已停用", 403)
            user, m = register(
                s, str(data.get("name", "")), data.get("password", ""), tenant, role
            )
            target = user.id
        elif action == "invite":
            check(role in ("member", "reviewer"))
            check(org.enabled and org.policy == "邀请", "该机构当前暂停邀请注册", 403)
            token = secrets.token_urlsafe(32)
            s.add(
                Invitation(
                    token=hash_token(token),
                    tenant=tenant,
                    role=role,
                    issued_by=who["id"],
                    expires=datetime.now(timezone.utc) + timedelta(days=1),
                )
            )
            reply.update(token=token)
        else:
            target = data.get("id")
            check(isinstance(target, str))
            m = s.get(Member, target, with_for_update=True)
            check(
                m
                and m.tenant == tenant
                and target != who.get("id")
                and m.role in institution_roles
                and (root or m.role != "admin")
            )
            user = s.get(User, target)
            if action == "grant":
                check(isinstance(data.get("job"), str))
                job = s.get(Job, data["job"])
                check(
                    job
                    and job.tenant == tenant
                    and job.plan.get("architecture") == "single-review"
                )
                g = s.get(Grant, (job.id, target))
                if g:
                    s.delete(g)
                else:
                    check(m.role != "reviewer", "审核员仅可查看本人提交的报告", 422)
                    s.add(Grant(job=job.id, user=target, tenant=tenant))
                reply.update(granted=not bool(g))
                target += " / " + job.id
            else:
                if action in ("role", "toggle", "user-state"):
                    next_role = role if action == "role" else m.role
                    enabled = not user.enabled if action == "toggle" else data.get("enabled") if action == "user-state" else user.enabled
                    check(isinstance(enabled, bool), "请选择账号状态", 422)
                    if m.role == "admin" and user.enabled and (next_role != "admin" or not enabled):
                        replacement = s.scalar(
                            select(Member.user).join(User, User.id == Member.user)
                            .where(Member.tenant == tenant, Member.role == "admin", Member.user != target, User.enabled)
                            .limit(1)
                        )
                        check(replacement, "请先指定另一名启用的机构管理员再交接", 409)
                    if action != "role" and user.enabled == enabled:
                        return reply
                    m.role, user.enabled = next_role, enabled
                elif action not in ("revoke", "reset"):
                    raise HTTPException(404)
                revoke(s, user.id)
                if action == "reset":
                    token = secrets.token_urlsafe(32)
                    s.add(
                        PasswordReset(
                            token=hash_token(token),
                            user=user.id,
                            tenant=tenant,
                            role=m.role,
                            issued_by=who["id"],
                            expires=datetime.now(timezone.utc) + timedelta(minutes=15),
                        )
                    )
                    reply.update(token=token)
        note(s, {**who, "tenant": tenant}, action, target)
    return reply


def can_view(s, who, job):
    if (who.get("platform") or job.source == "legacy" or job.tenant != who["tenant"]
            or job.plan.get("architecture") != "single-review"):
        return False
    return (
        who["role"] == "admin"
        or job.owner_user_id == who.get("id", "-")
        or (who["role"] != "reviewer" and bool(s.get(Grant, (job.id, who.get("id", "-")))))
    )


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "bootstrap":
        sys.exit("python -m backend.accounts bootstrap 用户名")
    from .migrate import upgrade

    upgrade(db)
    with Session(db) as s, s.begin():
        setup(s)
        check(
            not s.scalar(select(PlatformAdmin.user).limit(1)),
            "已初始化",
        )
        pw = getpass.getpass("初始密码（至少8个字符） ")
        if pw != getpass.getpass("再次输入 "):
            sys.exit("不一致")
        u, m = register(s, sys.argv[2], pw, "local", "platform")
        note(s, whoami(u, m), "初始化", u.id)
