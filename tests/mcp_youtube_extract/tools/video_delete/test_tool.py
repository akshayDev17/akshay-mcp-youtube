"""Tests for the delete_yt_video tool over the real job runner and a fake backend."""

import asyncio
import re

from mcp_youtube_extract._app import app
from mcp_youtube_extract.shared.upload import service
from mcp_youtube_extract.tools.upload_status.tool import get_yt_upload_status
from mcp_youtube_extract.tools.video_delete.tool import delete_yt_video

VIDEO = "aaaaaaaaaaa"


def test_invalid_request_submits_nothing(fake_service):
    out = delete_yt_video(video_id="short")
    assert out.startswith("Not deleted:") and "not an 11-character YouTube video id" in out
    assert fake_service.backend.video_deletes == [] and fake_service.store.all() == []


def test_a_link_is_refused(fake_service):
    out = delete_yt_video(video_id=f"https://youtu.be/{VIDEO}", preview=False)
    assert out.startswith("Not deleted:") and fake_service.backend.video_deletes == []


def test_unknown_channel_is_refused_before_a_job_exists(fake_service):
    out = delete_yt_video(video_id=VIDEO, channel="nope")
    assert out.startswith("Not deleted:") and "unknown channel 'nope'" in out
    assert fake_service.backend.video_deletes == [] and fake_service.store.all() == []


def test_preview_is_the_default_and_deletes_nothing(fake_service):
    out = delete_yt_video(video_id=VIDEO)
    assert "(preview): finished" in out and "nothing deleted" in out
    assert "Title: My video" in out and "Visibility: private" in out and "Views: 3" in out
    assert "permanent" in out and "preview=false" in out
    [(mode, spec)] = fake_service.backend.video_deletes
    assert mode == "preview" and spec.video_id == VIDEO and spec.channel.name == "main"
    assert "Video deleted" not in out


def test_preview_false_deletes(fake_service):
    out = delete_yt_video(video_id=VIDEO, preview=False)
    assert "(delete): finished" in out and "Video deleted (status: done)" in out
    assert "deleted: 'My video' [private], 3 views" in out
    assert [mode for mode, _ in fake_service.backend.video_deletes] == ["delete"]


def test_a_video_that_is_not_the_channels_is_explained_in_the_preview(fake_service):
    fake_service.backend.preview_problems = [f"video {VIDEO} belongs to channel UCother, not to the configured channel 'main'"]
    out = delete_yt_video(video_id=VIDEO)
    assert "Cannot delete:" in out and "belongs to channel UCother" in out and "preview=false" not in out


def test_unfinished_delete_returns_a_job_id_whose_outcome_status_reports(fake_service):
    fake_service.backend.block_first = True
    fake_service.call_wait(0)
    out = delete_yt_video(video_id=VIDEO, preview=False)
    assert "get_yt_upload_status" in out and "video delete job" in out
    job_id = re.search(r"\b[0-9a-f]{12}\b", out).group(0)
    fake_service.backend.release.set()
    fake_service.runner.wait(job_id, 5)
    status = get_yt_upload_status(job_id)
    assert f"Video delete job {job_id} (delete): finished" in status and "Video deleted (status: done)" in status


def test_sign_in_failure_is_reported(fake_service):
    fake_service.backend.session_reason = "sign-in cancelled"
    out = delete_yt_video(video_id=VIDEO, preview=False)
    assert "not signed in: sign-in cancelled" in out and fake_service.backend.video_deletes == []


def test_config_error_is_text(monkeypatch, tmp_path):
    service._reset_for_tests()
    monkeypatch.setattr(service, "HOME", tmp_path / "home")
    monkeypatch.delenv("YT_UPLOAD_CHANNELS", raising=False)
    out = delete_yt_video(video_id=VIDEO)
    assert out.startswith("Upload tools are not configured") and "YT_UPLOAD_CHANNELS" in out


def test_tool_defaults_to_preview_and_says_deleting_is_permanent():
    tool = next(t for t in asyncio.run(app.list_tools()) if t.name == "delete_yt_video")
    assert tool.input_schema["properties"]["preview"]["default"] is True
    assert tool.input_schema["required"] == ["video_id"]
    text = tool.description.lower()
    assert "permanently" in text and "preview=true" in text and "explicit confirmation" in text
