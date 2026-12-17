"""Parse MusicXML values the same way in validation and repair."""
from __future__ import annotations

import re
from fractions import Fraction


def positive_decimal(value: str | None) -> Fraction:
    """Return a positive decimal of at most 32 characters, or raise ``ValueError``."""
    text = (value or "").strip()
    if len(text) > 32 or not re.fullmatch(r"[+]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)", text):
        raise ValueError("Expected a positive decimal of at most 32 characters")
    number = Fraction(text)
    if number <= 0:
        raise ValueError("Expected a positive value")
    return number
