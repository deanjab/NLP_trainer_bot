"""Turn LaTeX formulas into readable Unicode text for Telegram.

Telegram cannot render LaTeX, so formulas are converted to plain text:
``\\frac{x_i - \\mu_B}{\\sqrt{\\sigma_B^2}}`` -> ``(x_i - μ_B)/√(σ_B^2)``.
"""

from __future__ import annotations

import re

from pylatexenc.latex2text import LatexNodes2Text

_converter = LatexNodes2Text(math_mode="verbatim", strict_latex_spaces=False)

_SIMPLE = re.compile(r"^[\w\\]+$")


def _read_group(s: str, i: int) -> tuple[str, int]:
    """Read a ``{...}`` group (or a single token) starting at ``s[i]``."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] != "{":
        if s[i] == "\\":
            m = re.match(r"\\[A-Za-z]+", s[i:])
            if m:
                return m.group(0), i + len(m.group(0))
        return s[i], i + 1
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    return s[i + 1 :], len(s)


def _wrap(expr: str) -> str:
    expr = expr.strip()
    return expr if _SIMPLE.match(expr) else f"({expr})"


def _preprocess(s: str) -> str:
    """Make fractions and multi-char sub/superscripts unambiguous."""
    out: list[str] = []
    i = 0
    while i < len(s):
        if s.startswith(r"\frac", i) or s.startswith(r"\dfrac", i) or s.startswith(r"\tfrac", i):
            i += 5 if s.startswith(r"\frac", i) else 6
            num, i = _read_group(s, i)
            den, i = _read_group(s, i)
            out.append(f"{_wrap(_preprocess(num))}/{_wrap(_preprocess(den))}")
            continue
        if s[i] in "_^" and i + 1 < len(s) and s[i + 1] == "{":
            grp, j = _read_group(s, i + 1)
            inner = _preprocess(grp)
            out.append(s[i] + (inner if _SIMPLE.match(inner) else f"({inner})"))
            i = j
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def latex_to_text(expr: str) -> str:
    try:
        text = _converter.latex_to_text(_preprocess(expr))
    except Exception:  # never fail rendering because of a weird formula
        return expr.strip()
    return re.sub(r"[ \t]+", " ", text).strip()
