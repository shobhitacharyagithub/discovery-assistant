"""Settings from .env next to this file (no extra dependency needed)."""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "data"


def load_env() -> None:
    path = HERE / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            if value.strip():
                os.environ.setdefault(key.strip(), value.strip())


load_env()


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip() or default
