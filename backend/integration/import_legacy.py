"""Stage a verified legacy company credential as a disabled integration client."""

import argparse
import json
import re
from pathlib import Path

from dotenv import dotenv_values


def snapshot(env_path, verified_path):
    settings = dotenv_values(env_path, interpolate=False)
    verified = json.loads(verified_path.read_text(encoding="utf-8-sig"))
    name = settings.get("INTEGRATION_USERNAME") or ""
    key_hash = verified.get("api_key_sha256") or ""
    if (
        verified.get("username") != name
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)
        or not re.fullmatch(r"[a-f0-9]{64}", key_hash)
    ):
        raise ValueError("核验清单与旧环境中的集成账号不一致")
    password = settings.get("INTEGRATION_PASSWORD") if verified.get("password_matches_env") is True else None
    return name, key_hash, password


def stage_client(s, name, key_hash, password):
    from sqlalchemy import select
    from ..accounts import Org, ph
    from .registry import Client

    s.get(Org, "local", with_for_update=True)
    existing = s.scalar(select(Client).where(Client.name == name))
    if existing:
        if existing.enabled or existing.key_hash != key_hash:
            raise ValueError("已有应用配置，保留当前凭据")
        return existing.id
    row = Client(name=name, key_hash=key_hash, password_hash=ph.hash(password) if password else "", enabled=False)
    s.add(row)
    s.flush()
    return row.id


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--verified", type=Path, required=True)
    parser.add_argument("--stage-disabled", action="store_true")
    args = parser.parse_args()
    name, key_hash, password = snapshot(args.env_file, args.verified)
    if not args.stage_disabled:
        print("Legacy integration snapshot validated; no database connection was made.")
        return

    from sqlalchemy.orm import Session
    from ..store import db

    with Session(db) as s, s.begin():
        client = stage_client(s, name, key_hash, password)
    print(f"Disabled integration client {client}; tenant bindings must be approved before activation.")


if __name__ == "__main__":
    run()
