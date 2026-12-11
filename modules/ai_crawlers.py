"""Known AI crawler / agent user agents, grouped by what the visit means.

purpose:
  search   - builds an AI search index (page can later be cited in answers)
  user     - fetched live because a person asked an AI assistant about it
  training - collects model training data
  search_engine - classic search engine crawler (Google/Bing index feeds AI answers too)

A crawler visit only shows that a bot fetched the page; it never proves an AI
answer cited or recommended it.
"""
import re

BOTS = [
    # (name, operator, purpose, pattern)
    ("OAI-SearchBot", "OpenAI", "search", r"OAI-SearchBot"),
    ("ChatGPT-User", "OpenAI", "user", r"ChatGPT-User"),
    ("GPTBot", "OpenAI", "training", r"GPTBot"),
    ("Claude-SearchBot", "Anthropic", "search", r"Claude-SearchBot"),
    ("Claude-User", "Anthropic", "user", r"Claude-User"),
    ("ClaudeBot", "Anthropic", "training", r"ClaudeBot|anthropic-ai"),
    ("PerplexityBot", "Perplexity", "search", r"PerplexityBot"),
    ("Perplexity-User", "Perplexity", "user", r"Perplexity-User"),
    ("GoogleOther", "Google", "training", r"GoogleOther"),
    ("Google-Extended", "Google", "training", r"Google-Extended"),
    ("Googlebot", "Google", "search_engine", r"Googlebot"),
    ("Bingbot", "Microsoft", "search_engine", r"bingbot"),
    ("Applebot", "Apple", "search", r"Applebot"),
    ("Meta-ExternalAgent", "Meta", "training", r"meta-externalagent"),
    ("Meta-ExternalFetcher", "Meta", "user", r"meta-externalfetcher"),
    ("ExaBot", "Exa", "search", r"ExaBot"),
    ("DeepSeekBot", "DeepSeek", "search", r"DeepSeekBot"),
    ("Bytespider", "ByteDance", "training", r"Bytespider"),
    ("Amazonbot", "Amazon", "search", r"Amazonbot"),
    ("GrokBot", "xAI", "search", r"GrokBot|xAI-Bot"),
    ("MistralAI-User", "Mistral", "user", r"MistralAI-User"),
    ("CCBot", "Common Crawl", "training", r"CCBot"),
    ("YouBot", "You.com", "search", r"YouBot"),
    ("DuckAssistBot", "DuckDuckGo", "user", r"DuckAssistBot"),
]
_COMPILED = [(n, o, p, re.compile(rx, re.I)) for n, o, p, rx in BOTS]


def classify(user_agent: str | None):
    """Return {"bot", "operator", "purpose"} for a known AI/search crawler, else None."""
    if not user_agent:
        return None
    for name, operator, purpose, rx in _COMPILED:
        if rx.search(user_agent):
            return {"bot": name, "operator": operator, "purpose": purpose}
    return None
