from src.knowledge import QUIZ_QUESTIONS, search_term


def test_search_term_finds_core_terms():
    assert len(search_term("epc")) >= 1
    assert len(search_term("cpl")) >= 1
    assert len(search_term("клоака")) >= 1
    assert search_term("несуществующийтермин123") == []


def test_quiz_questions_valid():
    assert len(QUIZ_QUESTIONS) >= 5
    for q in QUIZ_QUESTIONS:
        opts = q["options"]
        correct = q["correct"]
        assert isinstance(opts, list)
        assert isinstance(correct, int)
        assert 0 <= correct < len(opts)
