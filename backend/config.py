import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".runtime"
DATA.mkdir(exist_ok=True)
load_dotenv(ROOT / ".env", override=False)
load_dotenv(DATA / "local.env", override=False)
env = os.getenv


def host_url(name, default):
    value=env(name, default).rstrip("/")
    return value if env("DEFLY_STANDALONE")=="1" else value.replace("host.docker.internal","127.0.0.1")


MINER = host_url("MINERU_API_URL", "http://127.0.0.1:8000")
BGE = host_url("EMBEDDING_BASE_URL", "http://127.0.0.1:9999")
MIL = host_url("MILVUS_URI", "http://127.0.0.1:19530")
