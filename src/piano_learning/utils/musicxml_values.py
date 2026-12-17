"""Parse MusicXML values the same way in validation and repair."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from fractions import Fraction


def scalar_text(element: ET.Element | None, default: str = "") -> str:
    """Read a MusicXML value without treating comments or processing instructions as data."""
    if element is None:
        return default
    # The repair parser keeps markup for serialization. ElementTree stores text
    # following each comment or instruction in its tail, outside element.text.
    text = element.text or ""
    if not len(element):
        return text
    return text + "".join(child.tail or "" for child in element if not isinstance(child.tag, str))


def positive_decimal(value: str | None) -> Fraction:
    """Return a positive decimal of at most 32 characters, or raise ``ValueError``."""
    text = (value or "").strip()
    if len(text) > 32 or not re.fullmatch(r"[+]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)", text):
        raise ValueError("Expected a positive decimal of at most 32 characters")
    number = Fraction(text)
    if number <= 0:
        raise ValueError("Expected a positive value")
    return number
