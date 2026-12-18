from src.curriculum import LESSONS, MODULES, SIMULATOR_CASES, get_lesson, get_next_lesson_id, render_progress_bar


def test_curriculum_has_14_valid_lessons():
    assert len(LESSONS) == 14
    assert len(MODULES) == 4
    for lesson in LESSONS:
        opts = lesson["check_options"]
        correct = lesson["check_correct"]
        assert isinstance(opts, list) and len(opts) >= 2
        assert isinstance(correct, int) and 0 <= correct < len(opts)
    assert get_lesson(1) is not None
    assert get_lesson(14) is not None


def test_simulator_cases_valid():
    assert len(SIMULATOR_CASES) == 6
    for case in SIMULATOR_CASES:
        opts = case["options"]
        correct = case["correct"]
        assert isinstance(opts, list) and len(opts) >= 2
        assert isinstance(correct, int) and 0 <= correct < len(opts)


def test_progress_bar_and_next_lesson():
    assert render_progress_bar(0, 14, width=14) == "░" * 14
    assert render_progress_bar(14, 14, width=14) == "━" * 14
    assert get_next_lesson_id(set()) == 1
    assert get_next_lesson_id({1, 2}) == 3
    assert get_next_lesson_id(set(range(1, 15))) == 1
