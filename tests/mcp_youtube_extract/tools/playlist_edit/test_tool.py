"""Tests for the edit_yt_playlist tool over the real job runner and a fake backend."""

import asyncio
import re

from mcp_youtube_extract._app import app
from mcp_youtube_extract.shared.upload import service
from mcp_youtube_extract.tools.playlist_edit.tool import edit_yt_playlist
from mcp_youtube_extract.tools.upload_status.tool import get_yt_upload_status

A, B, C = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"


def test_invalid_request_submits_nothing(fake_service):
    out = edit_yt_playlist(playlist="Course", visibility="secret", add_video_ids=["short"])
    assert out.startswith("Not edited:") and "visibility 'secret' must be one of" in out
    assert "not an 11-character YouTube video id" in out
    assert fake_service.backend.playlist_edits == [] and fake_service.store.all() == []


def test_nothing_to_change_is_refused(fake_service):
    out = edit_yt_playlist(playlist="Course")
    assert out.startswith("Not edited:") and "nothing to change" in out
    assert fake_service.backend.playlist_edits == []


def test_add_and_remove_of_the_same_video_is_refused(fake_service):
    out = edit_yt_playlist(playlist="Course", add_video_ids=[A], remove_video_ids=[A])
    assert "both name" in out and fake_service.backend.playlist_edits == []


def test_preview_is_the_default_and_changes_nothing(fake_service):
    out = edit_yt_playlist(playlist="Course", name="Renamed", visibility="Public", remove_video_ids=[B])
    assert "(preview): finished" in out and "nothing changed" in out
    assert "Name: 'Course' -> 'Renamed'" in out and "Visibility: private -> public" in out
    assert "the videos themselves stay on the channel" in out and "preview=false" in out
    assert "Playlist edited" not in out
    [(mode, spec)] = fake_service.backend.playlist_edits
    assert mode == "preview" and spec.visibility == "public" and spec.remove_video_ids == (B,)


def test_only_given_fields_are_sent(fake_service):
    edit_yt_playlist(playlist="PLcourse00001", description="", video_order=[B, A], preview=False)
    [(mode, spec)] = fake_service.backend.playlist_edits
    assert mode == "edit" and spec.playlist == "PLcourse00001"
    assert spec.description == "" and spec.video_order == (B, A)
    assert spec.name is None and spec.visibility is None and spec.add_video_ids == () and spec.remove_video_ids == ()
    assert spec.requested == ["description", "video order"]


def test_preview_false_applies_and_reports_the_read_back(fake_service):
    out = edit_yt_playlist(playlist="Course", name="Renamed", add_video_ids=[C], preview=False)
    assert "(edit): finished" in out and "Playlist edited (status: done)" in out
    assert "name: Renamed" in out and "add videos: ok" in out


def test_a_playlist_that_is_not_the_channels_is_explained_in_the_preview(fake_service):
    fake_service.backend.playlist_missing = True
    out = edit_yt_playlist(playlist="Nope", name="X")
    assert "Cannot edit as asked:" in out and "neither the id nor the exact name" in out
    assert "preview=false" not in out


def test_preview_problems_are_shown(fake_service):
    fake_service.backend.preview_problems = ["the channel already has another playlist named 'X'"]
    out = edit_yt_playlist(playlist="Course", name="X")
    assert "Cannot edit as asked:" in out and "another playlist named 'X'" in out


def test_unfinished_edit_returns_a_job_id_whose_outcome_status_reports(fake_service):
    fake_service.backend.block_first = True
    fake_service.call_wait(0)
    out = edit_yt_playlist(playlist="Course", name="Renamed", preview=False)
    assert "get_yt_upload_status" in out and "playlist edit job" in out
    job_id = re.search(r"\b[0-9a-f]{12}\b", out).group(0)
    fake_service.backend.release.set()
    fake_service.runner.wait(job_id, 5)
    status = get_yt_upload_status(job_id)
    assert f"Playlist edit job {job_id} (edit): finished" in status and "Playlist edited (status: done)" in status


def test_sign_in_failure_is_reported(fake_service):
    fake_service.backend.session_reason = "sign-in cancelled"
    out = edit_yt_playlist(playlist="Course", name="X", preview=False)
    assert "not signed in: sign-in cancelled" in out and fake_service.backend.playlist_edits == []


def test_config_error_is_text(monkeypatch, tmp_path):
    service._reset_for_tests()
    monkeypatch.setattr(service, "HOME", tmp_path / "home")
    monkeypatch.delenv("YT_UPLOAD_CHANNELS", raising=False)
    out = edit_yt_playlist(playlist="Course", name="X")
    assert out.startswith("Upload tools are not configured") and "YT_UPLOAD_CHANNELS" in out


def test_tool_schema_and_description():
    tool = next(t for t in asyncio.run(app.list_tools()) if t.name == "edit_yt_playlist")
    props = tool.input_schema["properties"]
    assert {"playlist", "channel", "name", "description", "visibility", "add_video_ids", "remove_video_ids",
            "video_order", "preview"} <= set(props)
    assert props["preview"]["default"] is True and tool.input_schema["required"] == ["playlist"]
    text = tool.description.lower()
    assert "description" in text and "never deletes the videos" in text and "manual sort" in text
