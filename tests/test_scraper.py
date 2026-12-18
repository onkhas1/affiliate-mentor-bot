from src.scraper import parse_telegram_html


SAMPLE_HTML = """
<html><body>
  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message" data-post="cparip/101">
      <div class="tgme_widget_message_text">Кейс по УБТ дейтингу.<br>Залили $50, получили 25 лидов по CPL $3.</div>
      <div class="tgme_widget_message_footer"><time datetime="2026-12-18T10:00:00+00:00"></time></div>
    </div>
  </div>
  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message service_message">Channel photo updated</div>
  </div>
  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message" data-post="cparip/102">
      <div class="tgme_widget_message_text">Новый гайд по PWA в iGaming.</div>
      <div class="tgme_widget_message_footer"><time datetime="2026-12-18T12:00:00+00:00"></time></div>
    </div>
  </div>
</body></html>
"""


def test_parse_telegram_html_extracts_posts_and_skips_service():
    posts = parse_telegram_html(SAMPLE_HTML, channel="cparip", limit=5)
    assert len(posts) == 2
    assert posts[0].post_id == "101"
    assert posts[0].url == "https://t.me/cparip/101"
    assert "Кейс по УБТ дейтингу." in posts[0].text
    assert "Залили $50" in posts[0].text
    assert posts[1].post_id == "102"
