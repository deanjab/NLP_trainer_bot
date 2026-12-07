from app.render import extractive_short, md_to_html, split_html


def test_md_to_html_basic():
    out = md_to_html("**BatchNorm** — метод <x>\n\n- пункт\n\n$$y_i = \\gamma \\hat{x}_i + \\beta$$ и `code`")
    assert "<b>BatchNorm</b>" in out
    assert "&lt;x&gt;" in out
    assert "• пункт" in out
    assert "<code>y_i = γx̂_i + β</code>" in out
    assert "<code>code</code>" in out


def test_inline_math_and_frac():
    out = md_to_html("Пусть $x_1, x_2$ и $$\\frac{a+b}{c}$$")
    assert "<i>x_1, x_2</i>" in out
    assert "(a+b)/c" in out


def test_split_html():
    text = "\n\n".join(["абв " * 300] * 5)
    parts = split_html(text, limit=4000)
    assert all(len(p) <= 4000 for p in parts)
    assert len(parts) >= 2


def test_extractive_short():
    md = "Первый абзац.\n\nВторой абзац.\n\n" + "x " * 1000
    short, truncated = extractive_short(md, max_chars=100)
    assert short == "Первый абзац.\n\nВторой абзац."
    assert truncated


def test_split_keeps_pre_blocks_whole():
    code = "```python\n" + "\n\n".join(f"x{i} = {i}" for i in range(400)) + "\n```"
    html_text = md_to_html("Текст\n\n" + code + "\n\nПосле")
    parts = split_html(html_text, limit=1000)
    assert all(len(p) <= 1000 for p in parts)
    for p in parts:
        assert p.count("<pre>") == p.count("</pre>")
    assert "x399 = 399" in "".join(parts)
