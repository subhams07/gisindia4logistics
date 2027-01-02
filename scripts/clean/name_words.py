"""Match a name somebody types against official ones by whole words: "Dadri ICD" is "ICD Dadri".

Part of a word never counts, because it can belong to another place.
"""
from __future__ import annotations

import re
from typing import Iterable

_KINDS = ((re.compile(r"\b(?:multi ?modal )?logistics? parks?\b"), "mmlp"),
          (re.compile(r"\b(?:inland )?container depots?\b"), "icd"))
_FILLERS = {"the", "of", "at", "in"}
STATION_KIND_WORDS = {"railway", "station", "junction", "jn"}
_KIND_WORDS = {"mmlp", "icd", "port", "district"} | STATION_KIND_WORDS


def words(name: object) -> frozenset[str]:
    """The words of a name, with the kind of place in the short form the official names use."""
    text = " ".join(re.findall(r"[a-z0-9]+", str(name or "").casefold()))
    for pattern, short in _KINDS:
        text = pattern.sub(short, text)
    return frozenset(text.split()) - _FILLERS


def named_by(asked: object, names: Iterable[object]) -> list[int]:
    """Where the names with the same words are, in any order; if there are none, those with further words."""
    wanted, official = words(asked), [words(name) for name in names]
    if not wanted:
        return []
    exact = [i for i, name in enumerate(official) if name == wanted]
    return exact or [i for i, name in enumerate(official) if wanted <= name]


def station_named(asked: object, names: Iterable[object]) -> tuple[list[int], list[int]]:
    """Railway names with the same words, whether or not they say "Junction" or "Railway Station"; and those of them that are
    written as asked. Any other further word can be another town: "Tonk" is not Bhanwar Tonk."""
    spelt = words(asked)
    town, official = spelt - STATION_KIND_WORDS, [words(name) for name in names]
    same = [i for i, name in enumerate(official) if town and name - STATION_KIND_WORDS == town]
    full = {"junction" if w == "jn" else w for w in spelt}
    return same, [i for i in same if {"junction" if w == "jn" else w for w in official[i]} == full]


def similar(asked: object, names: Iterable[str], limit: int = 8, *, labels: list[str] | None = None) -> list[str]:
    """Names that share a word with the one asked for, not counting the kind of place: what to suggest. Those with the
    most words in common come first. ``labels``: what to call each of them, such as a district with its state."""
    wanted, names = words(asked) - _KIND_WORDS, list(names)
    shared = [len(wanted & words(name)) for name in names]
    return [(labels or names)[i] for i in sorted((i for i, n in enumerate(shared) if n), key=lambda i: -shared[i])[:limit]]
