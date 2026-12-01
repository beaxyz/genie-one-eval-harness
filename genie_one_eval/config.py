"""Loads config.yml: the one file a team fills in. Fails early, naming the field, if a value is still a <placeholder>."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
PLACEHOLDER = re.compile(r"<[^>]+>")


class ConfigError(Exception):
    pass


def load(path: str | os.PathLike | None = None) -> dict:
    p = Path(path) if path else REPO / "config.yml"
    if not p.exists():
        raise ConfigError(f"Config file not found: {p}")
    cfg = yaml.safe_load(p.read_text()) or {}
    cfg["_path"] = str(p)
    return cfg


def read_text(cfg: dict, path: str) -> str:
    """A text file from a UC volume (/Volumes/...) or the local disk."""
    if path.startswith("/Volumes/"):
        from databricks.sdk import WorkspaceClient
        w = WorkspaceClient(profile=get(cfg, "auth.databricks_profile"))
        return w.files.download(path).contents.read().decode()
    return Path(path).expanduser().read_text()


def get(cfg: dict, dotted: str, *, required: bool = True, default=None):
    """cfg value by 'section.key'. Expands ~ in strings. Raises if required and missing or still a <placeholder>."""
    cur = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            if required:
                raise ConfigError(f"{dotted} is missing in {cfg.get('_path')}")
            return default
        cur = cur[part]
    if isinstance(cur, str):
        if PLACEHOLDER.search(cur):
            if required:
                raise ConfigError(f"{dotted} still has a placeholder ({cur!r}) in {cfg.get('_path')}: fill it in")
            return default
        cur = os.path.expanduser(cur)
    if cur is None and required:
        raise ConfigError(f"{dotted} is empty in {cfg.get('_path')}")
    return cur
