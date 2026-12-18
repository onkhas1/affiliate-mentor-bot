from src.db import Database


def test_db_multiuser_lessons_mentor_and_favorites(tmp_path):
    db = Database(tmp_path / "test.db")
    db.init_db()
    db.seed_default_channels(["@cparip", "https://t.me/thepartnerkin"])
    assert db.list_channels() == ["cparip", "thepartnerkin"]

    assert db.add_channel("@protraffic_com") is True
    assert db.add_channel("protraffic_com") is False
    assert db.remove_channel("thepartnerkin") is True
    assert db.list_channels() == ["cparip", "protraffic_com"]

    db.upsert_user(111, username="user1", first_name="Sasha")
    db.upsert_user(222, username="user2", first_name="Alex")
    assert db.list_active_users() == [111, 222]

    db.set_user_digest_enabled(222, False)
    assert db.get_user_digest_enabled(222) is False
    assert db.list_active_users() == [111]

    # Lessons
    assert db.complete_lesson(111, 1) is True
    assert db.complete_lesson(111, 1) is False
    assert db.get_completed_lessons(111) == {1}
    assert db.get_completed_lessons(222) == set()

    # Mentor history
    db.add_mentor_message(111, "user", "Что такое EPC?")
    db.add_mentor_message(111, "assistant", "Доход с клика.")
    hist = db.get_mentor_history(111, limit=6)
    assert len(hist) == 2
    assert hist[0]["role"] == "user"
    db.clear_mentor_history(111)
    assert db.get_mentor_history(111) == []

    # Posts & Favorites
    id1 = db.save_post(
        channel="cparip",
        post_id="500",
        url="https://t.me/cparip/500",
        raw_text="Тестовый кейс",
        published_at="2026-12-18T10:00:00Z",
        is_useful=True,
        category="кейс",
        vertical="Dating",
        title="УБТ Дейтинг",
        summary="Краткая выжимка",
        takeaway="Тестируй хуки",
    )
    assert id1 > 0
    assert len(db.get_unsent_useful_posts_for_user(111)) == 1
    db.mark_posts_sent_for_user(111, [id1])
    assert db.get_unsent_useful_posts_for_user(111) == []
    assert len(db.get_unsent_useful_posts_for_user(222)) == 1

    assert db.add_user_favorite(111, id1) is True
    assert len(db.get_user_favorites(111)) == 1
