import pytest

from insta_bot.guardrails import CaptionError, build_caption, has_disclosure
from insta_bot.history import History, similarity


def test_caption_gets_disclosure_and_hashtags():
    caption = build_caption("Quarterly results are in. Crumbs are up 300%.", ["absurd", "#pigeon", "#CEO", "#pigeon"])
    assert has_disclosure(caption)
    assert caption.endswith("#absurd #pigeon #CEO #aigenerated")


@pytest.mark.parametrize("text,tags,message", [
    ("", ["#a", "#b", "#c"], "empty"),
    ("ok", ["#a", "#b"], "3-8 hashtags"),
    ("ok", [f"#t{i}" for i in range(9)], "3-8 hashtags"),
    ("ok", ["#a b", "#c", "#d"], "invalid hashtags"),
    ("look #here", ["#a", "#b", "#c"], "only in the hashtags list"),
    ("x" * 2200, ["#a", "#b", "#c"], "too long"),
])
def test_caption_guardrails(text, tags, message):
    with pytest.raises(CaptionError, match=message):
        build_caption(text, tags)


def test_disclosure_tag_from_model_is_not_counted():
    with pytest.raises(CaptionError, match="3-8"):
        build_caption("ok", ["#a", "#b", "#aigenerated"])


def test_history_detects_similar_topics(tmp_path):
    history = History(tmp_path / "history.json")
    history.add("pigeon as CEO in a board meeting", "published")
    assert history.find_similar("A pigeon CEO leading the board meeting") is not None
    assert history.find_similar("goose running a bank branch") is None
    assert history.recent_topics() == ["pigeon as CEO in a board meeting"]
    assert similarity("", "x") == 0.0
