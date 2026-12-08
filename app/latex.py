"""Turn LaTeX formulas into readable Unicode text for Telegram.

Telegram cannot render LaTeX, so formulas are converted to plain text:
``\\frac{x_i - \\mu_B}{\\sqrt{\\sigma_B^2}}`` -> ``(x_i - μ_B)/√(σ_B^2)``.
"""

from __future__ import annotations

import re

from pylatexenc.latex2text import LatexNodes2Text

_converter = LatexNodes2Text(math_mode="verbatim", strict_latex_spaces=False)

_SIMPLE = re.compile(r"^[\w\\]+$")
_FUNCS = re.compile(r"\\(log|ln|exp|max|min|sin|cos|tan|tanh|det|lim|arg|sup|inf|Pr)(?![A-Za-z])\s*(?=[A-Za-z\\])")

# Unicode sub/superscripts: "h_{k-1}" -> "hₖ₋₁", "x^{T}" -> "xᵀ" (only when every char has one)
_SUB = dict(zip("0123456789+-−=()aehijklmnoprstuvxβγρφχ",
                "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓᵦᵧᵨᵩᵪ"))
_SUP = dict(zip("0123456789+-−=()abcdefghijklmnoprstuvwxyzABDEGHIJKLMNOPRTUVWαβγδεθιφχ",
                "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂᵅᵝᵞᵟᵋᶿᶥᶲᵡ"))
_SUP["⊤"] = "ᵀ"
_SCRIPT = {k: re.compile(rf"(\{k})(?:\(([^()\s]{{1,8}})\)|([^\s(){{}}\[\],;:.!?_^]))") for k in "_^"}
# inside a fraction part: anything but these keeps the part unambiguous without parentheses
_NEEDS_PARENS = re.compile(r"[\s+\-−=±·×/<>≤≥,]")
_PH = "\ue000"  # placeholder for an already converted fragment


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


def _strip_groups(text: str) -> str:
    """Drop balanced (...) groups: "√(a + b)" -> "√", "f(q, D)" -> "f"."""
    prev = None
    while prev != text:
        prev, text = text, re.sub(r"\([^()]*\)", "", text)
    return text


def _wrap_text(text: str) -> str:
    text = text.strip()
    return f"({text})" if _NEEDS_PARENS.search(_strip_groups(text)) else text


def _scripts(text: str) -> str:
    def repl(m: re.Match) -> str:
        body = m.group(2) if m.group(2) is not None else m.group(3)
        table = _SUB if m.group(1) == "_" else _SUP
        if all(ch in table for ch in body):
            return "".join(table[ch] for ch in body)
        return m.group(0)

    for kind in "_^":  # subscripts first: "e^(z_i)" -> "e^(zᵢ)", "x_(i)^2" -> "xᵢ²"
        text = _SCRIPT[kind].sub(repl, text)
    return text


def _preprocess(s: str, frags: list[str]) -> str:
    """Make fractions and multi-char sub/superscripts unambiguous.

    Fractions are converted right away (so we know whether a part needs parentheses)
    and left as placeholders that the LaTeX parser will not touch.
    """
    out: list[str] = []
    i = 0
    while i < len(s):
        if s.startswith(r"\frac", i) or s.startswith(r"\dfrac", i) or s.startswith(r"\tfrac", i):
            i += 5 if s.startswith(r"\frac", i) else 6
            num, i = _read_group(s, i)
            den, i = _read_group(s, i)
            frags.append(f"{_wrap_text(_convert(num, frags))}/{_wrap_text(_convert(den, frags))}")
            out.append(f" {_PH}{len(frags) - 1}{_PH} ")
            continue
        if s[i] in "_^" and i + 1 < len(s) and s[i + 1] == "{":
            grp, j = _read_group(s, i + 1)
            inner = _preprocess(grp, frags)
            single = len(inner) == 1 or re.fullmatch(r"\\[A-Za-z]+", inner)
            out.append(s[i] + (inner if single else f"({inner})"))
            i = j
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


_KEEP_SCRIPT = re.compile(r"([_^]\([^()]*\))")
_RELATION = re.compile(r"\s*([=≈≠≤≥∈→·×±])\s*")


def _convert(expr: str, frags: list[str]) -> str:
    expr = _FUNCS.sub(lambda m: r"\ " + m.group(1) + r"\ ", expr)  # "\log p" must stay "log p"
    expr = expr.replace(r"\|", "‖")
    text = _converter.latex_to_text(_preprocess(expr, frags))
    text = re.sub(rf"{_PH}(\d+){_PH}", lambda m: frags[int(m.group(1))], text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", text)).strip()
    return _scripts(text)


def _space_relations(text: str) -> str:
    """"a=b·c" -> "a = b · c", but not inside sub/superscripts like "_(k=1)"."""
    parts = _KEEP_SCRIPT.split(text)
    return "".join(p if i % 2 else _RELATION.sub(r" \1 ", p) for i, p in enumerate(parts))


def latex_to_text(expr: str) -> str:
    try:
        text = _space_relations(_convert(expr, []))
    except Exception:  # never fail rendering because of a weird formula
        return expr.strip()
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"(^|[=(]\s?)-\s+", r"\1-", text)  # unary minus: "= - 1/N" -> "= -1/N"
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", text)).strip()
