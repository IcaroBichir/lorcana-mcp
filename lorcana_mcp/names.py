"""One shared way to compare card names.

TCGPlayer, LorcanaJSON, duels.ink and people typing deck lists all spell the
same card slightly differently: "Héctor" vs "Hector", "Chien-Po" vs "Chien Po",
an en dash instead of a hyphen, doubled spaces, "Let it Go" vs "Let It Go".
Compare `name_key(a) == name_key(b)` instead of comparing raw strings.
"""
from __future__ import annotations

import re
import unicodedata

_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
_APOSTROPHES = dict.fromkeys(map(ord, "'\u2018\u2019\u02bc`"), None)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def strip_promo_suffix(name: str) -> str:
    """Drop TCGPlayer's trailing note: "Woody - Jungle Guide (Store
    Championship Participant)" -> "Woody - Jungle Guide"."""
    return _SUFFIX_RE.sub("", name or "").strip()


def split_compound_name(name: str) -> list[str]:
    """The names joined in a two-name character: "Lilo & Stitch" -> ["Lilo",
    "Stitch"], "Chip 'n' Dale" -> ["Chip", "Dale"]. Any other name comes back
    alone."""
    for sep in (" & ", " 'n' "):
        if sep in name:
            return [p.strip() for p in name.split(sep) if p.strip()]
    return [name]


def name_key(name: str) -> str:
    """Spelling-insensitive key for a card name.

    Ignores case, accents, punctuation, soft hyphens and repeated spaces.
    Word order and every word still count, so different cards keep different
    keys. It does not drop a trailing "(...)": call strip_promo_suffix first
    for TCGPlayer product names.
    """
    text = unicodedata.normalize("NFKD", (name or "").replace("\u00ad", ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(_APOSTROPHES).casefold()
    return _NON_ALNUM_RE.sub(" ", text).strip()
