"""Tests for delete_yt_video's request validation, preview and report text (no Studio)."""

import pytest

from mcp_youtube_extract.shared.upload.backend import ChangeOutcome
from mcp_youtube_extract.shared.upload.video_delete import (
    VideoDetails,
    build_video_delete_spec,
    describe_video,
    format_outcome,
    format_preview,
    ownership_problems,
)

from .conftest import MAIN, SECOND

VIDEO = "-TdbFuCqIA0"


def details(**overrides):
    values = {"title": "My video", "visibility": "private", "views": 1234, "channel_id": MAIN}
    values.update(overrides)
    return VideoDetails(VIDEO, **values)


def test_valid_request_uses_the_default_channel(cfg):
    spec, problems = build_video_delete_spec({"video_id": VIDEO}, cfg)
    assert problems == [] and spec.video_id == VIDEO and spec.channel.channel_id == MAIN


def test_channel_is_resolved_by_name_or_id(cfg):
    assert build_video_delete_spec({"video_id": VIDEO, "channel": "second"}, cfg)[0].channel.channel_id == SECOND
    assert build_video_delete_spec({"video_id": VIDEO, "channel": SECOND}, cfg)[0].channel.name == "second"


def test_preview_and_none_channel_are_allowed(cfg):
    spec, problems = build_video_delete_spec({"video_id": VIDEO, "channel": None, "preview": False}, cfg)
    assert problems == [] and spec is not None


def test_video_id_is_whitespace_stripped(cfg):
    assert build_video_delete_spec({"video_id": f" {VIDEO} "}, cfg)[0].video_id == VIDEO


@pytest.mark.parametrize("video_id", [None, "", "   "])
def test_video_id_is_required(cfg, video_id):
    spec, problems = build_video_delete_spec({"video_id": video_id}, cfg)
    assert spec is None and problems == ["video_id is required"]


@pytest.mark.parametrize("video_id", ["short", "https://youtu.be/-TdbFuCqIA0", "has space!!", "x" * 12, 5])
def test_video_id_must_be_a_video_id(cfg, video_id):
    spec, problems = build_video_delete_spec({"video_id": video_id}, cfg)
    assert spec is None and problems


def test_unknown_field_and_channel_are_reported_together(cfg):
    spec, problems = build_video_delete_spec({"video_id": VIDEO, "title": "x", "channel": "nope"}, cfg)
    assert spec is None
    assert "unknown field 'title'" in problems and any("unknown channel 'nope'" in p for p in problems)


# -- ownership -------------------------------------------------------------------


def test_own_video_has_no_ownership_problem(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    assert ownership_problems(spec, details()) == []


def test_other_channels_video_is_refused_naming_both_channels(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    [problem] = ownership_problems(spec, details(channel_id=SECOND))
    assert SECOND in problem and MAIN in problem and "'main'" in problem and "nothing was deleted" in problem


def test_read_problem_is_passed_through(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    assert ownership_problems(spec, VideoDetails(VIDEO, problem="could not read")) == ["could not read"]


# -- text ---------------------------------------------------------------------------


def test_describe_video_counts_views():
    assert describe_video(details(views=1234)) == "'My video' [private], 1,234 views"
    assert describe_video(details(views=1)) == "'My video' [private], 1 view"
    assert describe_video(details(views=0)) == "'My video' [private], 0 views"
    assert describe_video(details(views=None, visibility=None)) == "'My video' [visibility unknown], views unknown"


def test_preview_shows_the_video_and_how_to_confirm(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_preview(spec, details(), [])
    assert text.startswith("=== VIDEO DELETE PREVIEW (nothing deleted) ===")
    assert "Title: My video" in text and "Visibility: private" in text and "Views: 1,234" in text
    assert f"Channel: main ({MAIN})" in text and f"Video: {VIDEO}" in text
    assert "permanent" in text and "preview=false" in text and "Cannot delete" not in text


def test_preview_with_problems_says_cannot_delete(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_preview(spec, details(channel_id=SECOND), ownership_problems(spec, details(channel_id=SECOND)))
    assert "Cannot delete:" in text and "belongs to channel" in text and "preview=false" not in text


def test_preview_of_an_unreadable_video_has_no_title_lines(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_preview(spec, VideoDetails(VIDEO, problem="no such video"), ["no such video"])
    assert "Title:" not in text and "- no such video" in text


def test_outcome_done(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_outcome(spec, ChangeOutcome("done", changed=True, applied={"deleted": describe_video(details())}))
    assert text.startswith("Video deleted (status: done)")
    assert "  deleted: 'My video' [private], 1,234 views" in text and "Problems" not in text


def test_outcome_needs_attention_after_the_delete_was_confirmed(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    outcome = ChangeOutcome("needs_attention", changed=True, problems=["still shows"], evidence=["/e/x.png"])
    text = format_outcome(spec, outcome)
    assert text.startswith("Video delete needs attention (status: needs_attention)")
    assert "- still shows" in text and "  /e/x.png" in text and f"watch?v={VIDEO}" in text


def test_outcome_needs_attention_before_any_click(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_outcome(spec, ChangeOutcome("needs_attention", changed=False, problems=["boom"]))
    assert text.startswith("Video not deleted; needs attention") and "watch?v=" not in text


def test_outcome_failed(cfg):
    spec, _ = build_video_delete_spec({"video_id": VIDEO}, cfg)
    text = format_outcome(spec, ChangeOutcome("failed", problems=["belongs to another channel"]))
    assert text.startswith("Video not deleted (status: failed)") and "- belongs to another channel" in text
