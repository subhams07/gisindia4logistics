"""The official name of a port for the names people use: "JNPT", "Vizag", "Madras"."""
from __future__ import annotations

import functools
from pathlib import Path

import yaml

from scripts.clean.name_words import words
from scripts.clean.standardize import canonical_port_label


@functools.lru_cache(maxsize=4)
def _aliases(path: str, mtime_ns: int) -> dict[frozenset[str], str]:
    """Official names by the words of an alias without "port": "Madras" and "Madras Port" ask for the same one."""
    entries = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {words(alias) - {"port"}: entry["canonical_name"] for alias, entry in entries.items()
            if isinstance(entry, dict) and entry.get("type") == "port"}


def port_label(asked: str, data_dir: Path) -> str:
    """The official name for a common one or an alias of ``data/aliases/location_aliases.yaml``; other names unchanged."""
    label = canonical_port_label(asked)
    path = Path(data_dir) / "aliases" / "location_aliases.yaml"
    if label != asked or not path.is_file():
        return label
    return _aliases(str(path), path.stat().st_mtime_ns).get(words(asked) - {"port"}, asked)
