from src.mentor import format_mentor_html


def test_format_mentor_html_strips_markdown_artifacts():
    raw = (
        "### Разбор воронки\n\n"
        "| Метрика | Значение |\n"
        "|---|---|\n"
        "| CTR | **1.5%** |\n\n"
        "- Проверь `sub1` в трекере\n"
        "* Тестируй **3 хука**"
    )
    out = format_mentor_html(raw)
    assert "###" not in out
    assert "|---|" not in out
    assert "**" not in out
    assert "<b>Разбор воронки</b>" in out
    assert "• CTR · <b>1.5%</b>" in out
    assert "• Проверь <code>sub1</code> в трекере" in out
    assert "• Тестируй <b>3 хука</b>" in out
