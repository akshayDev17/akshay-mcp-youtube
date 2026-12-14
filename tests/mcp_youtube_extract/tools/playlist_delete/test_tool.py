"""Tests for the delete_yt_playlist tool over the real job runner and a fake backend."""

import asyncio
import re

from mcp_youtube_extract._app import app
from mcp_youtube_extract.shared.upload import service
from mcp_youtube_extract.tools.playlist_delete.tool import delete_yt_playlist
from mcp_youtube_extract.tools.upload_status.tool import get_yt_upload_status


def test_invalid_request_submits_nothing(fake_service):
    out = delete_yt_playlist(playlist="   ")
    assert out.startswith("Not deleted:") and "playlist is required" in out
    assert fake_service.backend.playlist_deletes == [] and fake_service.store.all() == []


def test_unknown_channel_is_refused_before_a_job_exists(fake_service):
    out = delete_yt_playlist(playlist="Course", channel="nope")
    assert out.startswith("Not deleted:") and "unknown channel 'nope'" in out
    assert fake_service.backend.playlist_deletes == []


def test_preview_is_the_default_deletes_nothing_and_says_the_videos_stay(fake_service):
    out = delete_yt_playlist(playlist="Course")
    assert "(preview): finished" in out and "nothing deleted" in out
    assert "Name: Course" in out and "Visibility: private" in out
    assert out.index("1. aaaaaaaaaaa Title A") < out.index("2. bbbbbbbbbbb Title B")
    assert "does NOT delete these videos" in out and "stays on the channel" in out
    assert "preview=false" in out and "Playlist deleted" not in out
    [(mode, spec)] = fake_service.backend.playlist_deletes
    assert mode == "preview" and spec.playlist == "Course" and spec.channel.name == "main"


def test_preview_false_deletes(fake_service):
    out = delete_yt_playlist(playlist="PLcourse00001", preview=False)
    assert "(delete): finished" in out and "Playlist deleted (status: done)" in out
    [(mode, spec)] = fake_service.backend.playlist_deletes
    assert mode == "delete" and spec.playlist == "PLcourse00001"


def test_a_playlist_that_is_not_the_channels_is_explained_in_the_preview(fake_service):
    fake_service.backend.playlist_missing = True
    out = delete_yt_playlist(playlist="Nope")
    assert "Cannot delete:" in out and "neither the id nor the exact name" in out and "preview=false" not in out


def test_unfinished_delete_returns_a_job_id_whose_outcome_status_reports(fake_service):
    fake_service.backend.block_first = True
    fake_service.call_wait(0)
    out = delete_yt_playlist(playlist="Course", preview=False)
    assert "get_yt_upload_status" in out and "playlist delete job" in out
    job_id = re.search(r"\b[0-9a-f]{12}\b", out).group(0)
    fake_service.backend.release.set()
    fake_service.runner.wait(job_id, 5)
    status = get_yt_upload_status(job_id)
    assert f"Playlist delete job {job_id} (delete): finished" in status and "Playlist deleted (status: done)" in status


def test_sign_in_failure_is_reported(fake_service):
    fake_service.backend.session_reason = "sign-in cancelled"
    out = delete_yt_playlist(playlist="Course", preview=False)
    assert "not signed in: sign-in cancelled" in out and fake_service.backend.playlist_deletes == []


def test_config_error_is_text(monkeypatch, tmp_path):
    service._reset_for_tests()
    monkeypatch.setattr(service, "HOME", tmp_path / "home")
    monkeypatch.delenv("YT_UPLOAD_CHANNELS", raising=False)
    out = delete_yt_playlist(playlist="Course")
    assert out.startswith("Upload tools are not configured") and "YT_UPLOAD_CHANNELS" in out


def test_tool_defaults_to_preview_and_says_the_videos_are_never_deleted():
    tool = next(t for t in asyncio.run(app.list_tools()) if t.name == "delete_yt_playlist")
    assert tool.input_schema["properties"]["preview"]["default"] is True
    assert tool.input_schema["required"] == ["playlist"]
    text = tool.description.lower()
    assert "videos it contains stay on the channel" in text and "preview=true" in text
