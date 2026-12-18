from src.scraper import RawPost
from src.summarizer import (
    heuristic_summarize,
    is_obvious_ad,
    parse_llm_json,
    parse_llm_json_list,
)


def test_parse_llm_json_handles_fences():
    raw = '```json\n{"is_useful": true, "category": "кейс", "vertical": "Dating", "title": "Тест", "summary": "Суть", "takeaway": "Вывод"}\n```'
    parsed = parse_llm_json(raw)
    assert parsed["is_useful"] is True
    assert parsed["vertical"] == "Dating"


def test_parse_llm_json_list_handles_array_and_wrapper():
    raw_arr = '```json\n[{"id": "cparip:1", "is_useful": true}]\n```'
    assert parse_llm_json_list(raw_arr) == [{"id": "cparip:1", "is_useful": True}]

    raw_obj = '{"items": [{"id": "cparip:2", "is_useful": false}]}'
    assert parse_llm_json_list(raw_obj) == [{"id": "cparip:2", "is_useful": False}]


def test_is_obvious_ad_and_heuristic_summarize():
    assert is_obvious_ad("Регистрируйся по ссылке! erid: 2Vtzqabc #реклама") is True
    assert is_obvious_ad("Кейс по УБТ дейтингу: залили $20, получили $100.") is False

    useful_post = RawPost(
        channel="cparip",
        post_id="2",
        url="https://t.me/cparip/2",
        text="Кейс по УБТ дейтингу через TikTok: залили на Германию по CPL $3, ROI +120%.",
        published_at="",
    )
    useful_res = heuristic_summarize(useful_post)
    assert useful_res.is_useful is True
    assert useful_res.vertical == "Dating"
    assert useful_res.category == "кейс"
