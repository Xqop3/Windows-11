"""Carga config.yaml + .env. Punto único de acceso a parámetros configurables."""

from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "config.yaml"


@lru_cache
def load_config() -> dict:
    load_dotenv(ROOT / ".env")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)
