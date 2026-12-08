from app.render import extractive_short, md_to_html, split_html


def test_md_to_html_basic():
    out = md_to_html("**BatchNorm** — метод <x>\n\n- пункт\n\n$$y_i = \\gamma \\hat{x}_i + \\beta$$ и `code`")
    assert "<b>BatchNorm</b>" in out
    assert "&lt;x&gt;" in out
    assert "• пункт" in out
    assert "yᵢ = γx̂ᵢ + β" in out
    assert "<code>yᵢ" not in out  # display formulas are not monospace any more
    assert "<code>code</code>" in out


def test_inline_math_and_frac():
    out = md_to_html("Пусть $x_1, x_2$ и $$\\frac{a+b}{c}$$")
    assert "<i>x₁, x₂</i>" in out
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


def test_formula_from_screenshot():
    from app.latex import latex_to_text
    f = (r"\frac{\partial \mathcal{L}}{\partial h_t} = \frac{\partial \mathcal{L}}{\partial h_T}"
         r" \cdot \prod_{k=t+1}^T \frac{\partial h_k}{\partial h_{k-1}}")
    assert latex_to_text(f) == "∂ℒ/∂hₜ = ∂ℒ/∂h_T · ∏ₖ₌ₜ₊₁ᵀ ∂hₖ/∂hₖ₋₁"


def test_latex_scripts_and_fractions():
    from app.latex import latex_to_text
    assert latex_to_text(r"\hat{x}_i = \frac{x_i - \mu_B}{\sqrt{\sigma_B^2 + \epsilon}}") == "x̂ᵢ = (xᵢ - μ_B)/√(σ_B² + ϵ)"
    assert latex_to_text(r"W_{xh} x_t") == "Wₓₕ xₜ"
    assert latex_to_text(r"e^{z_i}") == "e^(zᵢ)"  # no superscript for ᵢ: keep it explicit
    assert latex_to_text(r"L = -\frac{1}{N}\sum_t \log p") == "L = -1/N ∑ₜ log p"


def test_wide_table_becomes_list():
    md = ("| Модель | Кол-во данных | Риск переобучения |\n|---|---|---|\n"
          "| BERT-base (~110M) | < 10k | Высокий |\n| LLaMA-7B | < 100k | **Очень** высокий |\n")
    out = md_to_html(md)
    assert "|" not in out
    assert "• <b>BERT-base (~110M)</b> — Кол-во данных: &lt; 10k; Риск переобучения: Высокий" in out
    assert "<b>Очень</b> высокий" in out


def test_narrow_table_becomes_pre():
    out = md_to_html("Текст\n\n| a | b |\n|-|-|\n| 1 | x |\n| 22 | $x_i$ |\n\nПосле")
    assert "<pre>a  │ b\n───┼───\n1  │ x\n22 │ xᵢ</pre>" in out
    assert out.startswith("Текст") and out.endswith("После")


def test_pipe_text_is_not_a_table():
    out = md_to_html("| просто строка с палкой |")
    assert "| просто строка с палкой |" in out
