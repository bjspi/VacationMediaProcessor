"""Tooltips with a title and formatted text."""

from __future__ import annotations

from collections.abc import Iterable
from html import escape
from string import Template

from .colors import color_values

_STYLE = Template("""
    h4 { font-size: 10pt; margin: 0 0 5px 0; }
    p { margin: 0 0 5px 0; }
    ul { margin: 0 0 5px 14px; -qt-list-indent: 0; }
    li { margin: 0 0 3px 0; }
    code { color: $tooltip_code; font-family: Consolas, monospace; }
""")


def rich_tooltip(title: str, text: str) -> str:
    """Put a title above a text, which may contain ``<p>``, ``<ul>``, ``<b>`` and ``<code>``."""
    return f"<style>{_STYLE.substitute(color_values())}</style><h4>{escape(title)}</h4>{text}"


def paragraphs(lines: Iterable[str]) -> str:
    """Return plain lines, which may contain any characters, as formatted text."""
    return "".join(f"<p>{escape(line)}</p>" for line in lines)
