"""Explicitly provision one company route. Never binds a demo or arbitrary first client."""
import os
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .registry import COMPANY_ROUTE, Client, Tenant, accounts


def provision(engine, organization):
    name = os.environ["INTEGRATION_CLIENT_NAME"].strip()
    if not name or not os.getenv("INTEGRATION_API_KEY", "").strip():
        raise ValueError("Company client or static key is missing")
    with Session(engine) as s, s.begin():
        org = s.get(accounts.Org, organization, with_for_update=True)
        if org is None or not org.enabled:
            raise ValueError("Organization unavailable")
        client = s.scalar(select(Client).where(Client.name == name).with_for_update())
        if not client:
            # No second API key or password. The supplied credential remains in the API environment only.
            client = Client(name=name, enabled=True, key_hash=secrets.token_hex(32), password_hash="")
            s.add(client)
            s.flush()
        if not client.enabled or client.password_hash:
            raise ValueError("Existing account requires operator review")
        routes = list(s.scalars(select(Tenant).where(Tenant.client == client.id)))
        if routes:
            if (len(routes) != 1 or routes[0].external_id != COMPANY_ROUTE
                    or routes[0].organization != organization or not routes[0].enabled
                    or not routes[0].review):
                raise ValueError("Existing binding conflicts with the requested company scope")
            return routes[0].id
        if s.scalar(select(Tenant.id).where(Tenant.organization == organization)):
            raise ValueError("Organization already registered")
        route = Tenant(client=client.id, external_id=COMPANY_ROUTE, organization=organization,
                       enabled=True, review=True)
        s.add(route)
        s.flush()
        return route.id


def configure(engine):
    """Called after migrations and organization setup, before accepting requests."""
    organization = os.getenv("INTEGRATION_ORG_ID", "").strip()
    if not organization:
        return None
    from .delivery import check, policy

    name = os.getenv("INTEGRATION_CLIENT_NAME", "").strip()
    if not name or len(os.getenv("JWT_SECRET", "").strip().encode()) < 16:
        raise ValueError("Company name or signing secret missing")
    profile = policy(None, name, COMPANY_ROUTE, company=name)
    for kind in ("files", "callbacks"):
        hosts = profile.get(kind)
        if not isinstance(hosts, list) or not hosts:
            raise ValueError("Missing company endpoint list: " + kind)
        for host in hosts:
            if not isinstance(host, str) or check("https://" + host + "/", profile, kind).hostname != host:
                raise ValueError("Invalid company endpoint: " + kind)
    return provision(engine, organization)
