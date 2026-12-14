"""Live tests against YouTube Studio. They need a signed-in channel profile and the
YT_UPLOAD_* environment, and run only with YT_UPLOAD_LIVE_TESTS=1. Uploads are private
(unlisted where visibility itself is under test); each prints the video id to delete.
The edit test changes an existing private test video named by YT_UPLOAD_LIVE_EDIT_VIDEO_ID."""

import os

import pytest

from mcp_youtube_extract.shared.upload.config import load_config
from mcp_youtube_extract.shared.upload.session import check_session

pytestmark = pytest.mark.skipif(os.environ.get("YT_UPLOAD_LIVE_TESTS") != "1", reason="live Studio tests")


def test_live_session_check_main():
    cfg = load_config()
    channel = cfg.resolve_channel(None)
    assert check_session(channel, cfg).kind == "ok"


def make_clip(tmp_path, width, height, seconds):
    import subprocess

    clip = tmp_path / f"clip-{width}x{height}.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={width}x{height}:rate=30",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)],
        check=True,
    )
    return clip


def upload_live(tmp_path, **fields):
    from mcp_youtube_extract.shared.upload.spec import UploadSpec
    from mcp_youtube_extract.shared.upload.studio import StudioBackend

    cfg = load_config()
    spec = UploadSpec(channel=cfg.resolve_channel(None), **fields)
    outcome = StudioBackend(cfg).upload(spec)
    print(f"\nLIVE UPLOAD {outcome.status}: video id {outcome.video_id} — delete it in Studio. {outcome.problems} {outcome.evidence}")
    return outcome


def test_live_private_short_upload(tmp_path):
    clip = make_clip(tmp_path, 1080, 1920, seconds=5)
    outcome = upload_live(tmp_path, video_path=clip, title="live test private short", visibility="private")
    assert outcome.status == "done" and outcome.is_short is True


def make_thumbnail(tmp_path):
    import subprocess

    png = tmp_path / "thumbnail.png"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc=size=1280x720:rate=1", "-frames:v", "1", str(png)], check=True)
    return png


def test_live_private_full_fields(tmp_path):
    clip = make_clip(tmp_path, 1280, 720, seconds=5)
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:04,000\nHello from the live test.\n")
    outcome = upload_live(
        tmp_path, video_path=clip, title="live test full fields", visibility="private",
        description="Line one of the description.\n\n0:00 Start\n0:02 Middle\n",
        captions_path=srt, thumbnail_path=make_thumbnail(tmp_path),
    )
    assert outcome.status == "done" and outcome.is_short is False


def test_live_unlisted(tmp_path):
    outcome = upload_live(tmp_path, video_path=make_clip(tmp_path, 1280, 720, seconds=3),
                          title="live test unlisted", visibility="unlisted")
    assert outcome.status == "done"


def test_live_scheduled_odd_minute(tmp_path):
    from datetime import datetime, timedelta, timezone

    when = (datetime.now(timezone.utc) + timedelta(days=30)).replace(minute=7, second=0, microsecond=0)
    outcome = upload_live(tmp_path, video_path=make_clip(tmp_path, 1280, 720, seconds=3),
                          title="live test scheduled", visibility=None, publish_at=when)
    assert outcome.status == "done", outcome.problems


@pytest.mark.skipif(not os.environ.get("YT_UPLOAD_LIVE_VIDEO_ID"), reason="needs YT_UPLOAD_LIVE_VIDEO_ID of the full-fields test video")
def test_live_readback_of_full_fields_video(tmp_path):
    """Reads back an existing private video uploaded by test_live_private_full_fields (no upload)."""
    from playwright.sync_api import sync_playwright

    from mcp_youtube_extract.shared.upload import session
    from mcp_youtube_extract.shared.upload.spec import UploadSpec
    from mcp_youtube_extract.shared.upload.studio import StudioBackend

    cfg = load_config()
    srt = tmp_path / "captions.srt"; srt.write_text("1\n")
    spec = UploadSpec(channel=cfg.resolve_channel(None), video_path=srt, title="live test full fields",
                      visibility="private", captions_path=srt)
    backend = StudioBackend(cfg)
    backend._video_id = os.environ["YT_UPLOAD_LIVE_VIDEO_ID"]
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(**session.persistent_context_args(spec.channel, cfg, headless=True))
        try:
            assert backend._read_back(context, spec) == []
            assert backend._read_back(context, UploadSpec(**{**spec.__dict__, "title": "wrong"})) == [
                "title is 'live test full fields', expected 'wrong'"]
        finally:
            context.close()


@pytest.mark.skipif(not os.environ.get("YT_UPLOAD_LIVE_EDIT_VIDEO_ID"),
                    reason="needs YT_UPLOAD_LIVE_EDIT_VIDEO_ID: a private test video whose details may be changed")
def test_live_edit_every_field(tmp_path):
    """Edits a private test video's title, description, thumbnail and captions, then checks
    the read-back reported every field as applied."""
    from datetime import datetime

    from mcp_youtube_extract.shared.upload.edit import build_edit_spec
    from mcp_youtube_extract.shared.upload.studio import StudioBackend

    cfg = load_config()
    stamp = datetime.now().strftime("%H%M%S")
    srt = tmp_path / "captions.srt"
    srt.write_text(f"1\n00:00:00,500 --> 00:00:02,500\nEdited captions {stamp}.\n")
    result = build_edit_spec({
        "video_id": os.environ["YT_UPLOAD_LIVE_EDIT_VIDEO_ID"],
        "title": f"live test edited {stamp}",
        "description": f"Edited description {stamp}.\n\nSecond paragraph.",
        "thumbnail_path": str(make_thumbnail(tmp_path)),
        "captions_path": str(srt),
        "captions_language": "en",
    }, cfg)
    assert result.spec is not None, result.problems
    outcome = StudioBackend(cfg).edit(result.spec)
    print(f"\nLIVE EDIT {outcome.status}: {outcome.applied} {outcome.problems} {outcome.evidence}")
    assert outcome.status == "done", outcome.problems
    assert set(outcome.applied) == {"title", "description", "thumbnail", "captions"}


# -- editing and deleting what the tests themselves created --------------------------------
#
# These tests touch only the private videos and the playlist they create, and delete them
# afterwards with the delete tools; they never name an item that already exists on the
# channel. 'public' visibility is not exercised live: it would notify the channel's
# subscribers; it is covered by unit tests.


def _delete_video_live(backend, cfg, video_id):
    from mcp_youtube_extract.shared.upload.video_delete import build_video_delete_spec

    spec, problems = build_video_delete_spec({"video_id": video_id}, cfg)
    assert spec is not None, problems
    return backend.delete_video(spec)


def test_live_refuses_ids_of_other_channels_and_unknown_playlists():
    """Read-only: nothing is changed or deleted."""
    from mcp_youtube_extract.shared.upload.playlist_manage import build_playlist_delete_spec
    from mcp_youtube_extract.shared.upload.studio import StudioBackend
    from mcp_youtube_extract.shared.upload.video_delete import build_video_delete_spec

    cfg = load_config()
    backend = StudioBackend(cfg)
    spec, _ = build_video_delete_spec({"video_id": "dQw4w9WgXcQ"}, cfg)  # someone else's public video
    details, problems = backend.preview_delete_video(spec)
    assert any("belongs to channel" in p for p in problems), problems
    spec, _ = build_playlist_delete_spec({"playlist": "live test no such playlist"}, cfg)
    info, problems = backend.preview_delete_playlist(spec)
    assert info is None and any("neither the id nor the exact name" in p for p in problems), problems


def test_live_edit_delete_lifecycle(tmp_path):
    """Uploads three private videos, then: changes one's visibility, creates a playlist, edits
    its name, description, visibility, membership and order, deletes the playlist (the videos
    must remain) and deletes the videos. Everything it made is deleted in the end, even on failure."""
    from datetime import datetime

    from mcp_youtube_extract.shared.upload.edit import build_edit_spec
    from mcp_youtube_extract.shared.upload.playlist import build_playlist_spec
    from mcp_youtube_extract.shared.upload.playlist_manage import (
        build_playlist_delete_spec,
        build_playlist_edit_spec,
    )
    from mcp_youtube_extract.shared.upload.studio import StudioBackend

    cfg = load_config()
    backend = StudioBackend(cfg)
    stamp = datetime.now().strftime("%H%M%S")
    created_videos, playlist_name = [], f"live test playlist {stamp}"
    playlist_ref = playlist_name  # what names the test's playlist now; None once it is deleted
    try:
        for label in "ABC":
            outcome = upload_live(tmp_path, video_path=make_clip(tmp_path, 1280, 720, seconds=3),
                                  title=f"live test manage {label} {stamp}", visibility="private")
            assert outcome.status == "done", outcome.problems
            created_videos.append(outcome.video_id)
        a, b, c = created_videos

        # visibility of an existing video, with another field in the same save
        for visibility, title in (("unlisted", f"live test manage A edited {stamp}"), ("private", f"live test manage A {stamp}")):
            result = build_edit_spec({"video_id": a, "visibility": visibility, "title": title}, cfg)
            assert result.spec is not None, result.problems
            outcome = backend.edit(result.spec)
            assert outcome.status == "done" and outcome.applied["visibility"] == visibility, outcome.problems

        # a playlist of the first two, private
        spec, problems = build_playlist_spec({"name": playlist_name, "visibility": "private", "video_ids": [a, b]}, cfg)
        assert spec is not None, problems
        created = backend.create_playlist(spec)
        assert created.status == "done", created.problems

        # preview changes nothing and finds no problem; the apply changes every field
        params = {
            "playlist": playlist_name, "name": f"live test playlist {stamp} renamed",
            "description": f"Edited description {stamp}.\n\nSecond paragraph.", "visibility": "unlisted",
            "add_video_ids": [c], "remove_video_ids": [b], "video_order": [c, a],
        }
        edit_spec, problems = build_playlist_edit_spec(params, cfg)
        assert edit_spec is not None, problems
        preview = backend.preview_edit_playlist(edit_spec)
        assert preview.problems == [] and preview.before.name == playlist_name, preview.problems
        assert preview.before.video_ids == [a, b]
        before, outcome = backend.edit_playlist(edit_spec)
        print(f"\nLIVE PLAYLIST EDIT {outcome.status}: {outcome.applied} {outcome.problems} {outcome.evidence}")
        assert outcome.status == "done", outcome.problems
        assert set(outcome.applied) == {"videos added", "videos removed", "name", "description", "visibility", "video order"}
        playlist_ref = params["name"]

        # delete the playlist: the videos stay
        delete_spec, problems = build_playlist_delete_spec({"playlist": playlist_ref}, cfg)
        assert delete_spec is not None, problems
        info, problems = backend.preview_delete_playlist(delete_spec)
        assert problems == [] and info.video_ids == [c, a]
        info, outcome = backend.delete_playlist(delete_spec)
        print(f"\nLIVE PLAYLIST DELETE {outcome.status}: {outcome.applied} {outcome.problems} {outcome.evidence}")
        assert outcome.status == "done", outcome.problems
        playlist_ref = None
        assert outcome.applied["videos still on YouTube"] == "2 of 2 checked"
    finally:
        if playlist_ref:  # only a playlist this test created, under either name it may carry
            for name in dict.fromkeys([playlist_ref, f"{playlist_name} renamed"]):
                delete_spec, _ = build_playlist_delete_spec({"playlist": name}, cfg)
                if backend.delete_playlist(delete_spec)[1].status == "done":
                    break
        outcomes = [_delete_video_live(backend, cfg, v) for v in created_videos]
        print(f"\nLIVE VIDEO DELETES: {[(v, o.status) for v, o in zip(created_videos, outcomes)]}")
    assert all(o.status == "done" for o in outcomes), [o.problems for o in outcomes]
