from modules.ai_crawlers import classify


def test_known_bots_are_classified_by_purpose():
    ua = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot"
    assert classify(ua) == {"bot": "OAI-SearchBot", "operator": "OpenAI", "purpose": "search"}
    assert classify("Mozilla/5.0 (compatible; ChatGPT-User/1.0)")["purpose"] == "user"
    assert classify("Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)")["bot"] == "ClaudeBot"
    assert classify("Mozilla/5.0 (compatible; Claude-User/1.0)")["bot"] == "Claude-User"
    assert classify("Mozilla/5.0 (compatible; GoogleOther)")["bot"] == "GoogleOther"
    assert classify("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)")["purpose"] == "search_engine"


def test_regular_browsers_are_not_bots():
    assert classify("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36") is None
    assert classify(None) is None
    assert classify("") is None
