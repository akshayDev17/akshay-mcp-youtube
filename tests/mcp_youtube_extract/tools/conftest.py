"""Shared fixtures for the upload tools: a real JobRunner over a fake backend."""

import dataclasses

import pytest

from mcp_youtube_extract.shared.upload import service
from mcp_youtube_extract.shared.upload.backend import ChangeOutcome, UploadOutcome
from mcp_youtube_extract.shared.upload.config import load_config
from mcp_youtube_extract.shared.upload.jobs import JobStore
from mcp_youtube_extract.shared.upload.playlist import PlaylistOutcome, VideoFacts
from mcp_youtube_extract.shared.upload.playlist_manage import PlaylistEditPreview, PlaylistInfo, PlaylistVideo
from mcp_youtube_extract.shared.upload.runner import JobRunner
from mcp_youtube_extract.shared.upload.video_delete import VideoDetails

MAIN = "UCDzx6hNPpuha4fCwYA5WAyg"


class FakeBackend:
    def __init__(self):
        self.uploaded = []
        self.edited = []
        self.playlists = []
        self.video_deletes = []  # ("preview" | "delete", VideoDeleteSpec)
        self.playlist_edits = []  # ("preview" | "edit", PlaylistEditSpec)
        self.playlist_deletes = []  # ("preview" | "delete", PlaylistDeleteSpec)
        self.preview_problems = []  # what the preview_* methods report as stopping the request
        self.playlist_missing = False  # the playlist reads come back as "no such playlist"
        self.block_first = False
        self.session_reason = None
        import threading
        self.release = threading.Event()

    def ensure_session(self, channel, on_state):
        return self.session_reason

    def preview_playlist(self, spec):
        self.playlists.append(("preview", spec))
        if self.block_first:
            self.release.wait(5)
        return [VideoFacts(v, title=f"T{v[0]}", visibility="unlisted") for v in spec.video_ids], []

    def create_playlist(self, spec):
        self.playlists.append(("create", spec))
        if self.block_first:
            self.release.wait(5)
        return PlaylistOutcome("done", playlist_id="PLnew0000001", applied={"name": spec.name})

    def _wait(self, calls):
        if self.block_first and len(calls) == 1:
            self.release.wait(5)

    def playlist_info(self):
        videos = (PlaylistVideo("aaaaaaaaaaa", "Title A"), PlaylistVideo("bbbbbbbbbbb", "Title B"))
        return PlaylistInfo("PLcourse00001", "Course", "private", "About the course", "Manually sorted in YouTube", videos)

    def preview_delete_video(self, spec):
        self.video_deletes.append(("preview", spec))
        self._wait(self.video_deletes)
        details = VideoDetails(spec.video_id, title="My video", visibility="private", views=3, channel_id=MAIN)
        return details, list(self.preview_problems)

    def delete_video(self, spec):
        self.video_deletes.append(("delete", spec))
        self._wait(self.video_deletes)
        return ChangeOutcome(status="done", changed=True, applied={"deleted": "'My video' [private], 3 views"})

    def preview_edit_playlist(self, spec):
        self.playlist_edits.append(("preview", spec))
        self._wait(self.playlist_edits)
        if self.playlist_missing:
            return PlaylistEditPreview(None, [], ["'Nope' is neither the id nor the exact name of a playlist"])
        return PlaylistEditPreview(self.playlist_info(), [], list(self.preview_problems))

    def edit_playlist(self, spec):
        self.playlist_edits.append(("edit", spec))
        self._wait(self.playlist_edits)
        applied = {name: "ok" for name in spec.requested}
        if spec.name is not None:
            applied["name"] = spec.name
        return self.playlist_info(), ChangeOutcome(status="done", changed=True, applied=applied)

    def preview_delete_playlist(self, spec):
        self.playlist_deletes.append(("preview", spec))
        self._wait(self.playlist_deletes)
        if self.playlist_missing:
            return None, ["'Nope' is neither the id nor the exact name of a playlist"]
        return self.playlist_info(), list(self.preview_problems)

    def delete_playlist(self, spec):
        self.playlist_deletes.append(("delete", spec))
        self._wait(self.playlist_deletes)
        return self.playlist_info(), ChangeOutcome(status="done", changed=True, applied={"deleted": "'Course'"})

    def upload(self, spec, on_video_id=None):
        self.uploaded.append(spec.title)
        if self.block_first and len(self.uploaded) == 1:
            self.release.wait(5)
        n = len(self.uploaded)
        return UploadOutcome(status="done", video_id=f"vid{n:08d}", watch_url=f"https://youtu.be/vid{n:08d}",
                             is_short=False, applied={"visibility": spec.visibility or "scheduled"})

    def edit(self, spec):
        self.edited.append(spec)
        if self.block_first and len(self.edited) == 1:
            self.release.wait(5)
        applied = {name: "ok" for name in spec.requested}
        if spec.title is not None:
            applied["title"] = spec.title
        return UploadOutcome(status="done", video_id=spec.video_id, watch_url=f"https://youtu.be/{spec.video_id}",
                             applied=applied)


class FakeService:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YT_UPLOAD_CHANNELS", f"main={MAIN}")
        monkeypatch.setattr(service, "HOME", tmp_path / "home")
        self.cfg = load_config(home=tmp_path / "home")
        self.backend = FakeBackend()
        self.store = JobStore(self.cfg.jobs_dir)
        self.runner = JobRunner(self.store, self.backend, self.cfg, pause=lambda s: None)
        service._reset_for_tests(runner=self.runner, store=self.store)

    def call_wait(self, seconds):
        self.runner.config = dataclasses.replace(self.cfg, call_wait_s=seconds)


@pytest.fixture
def fake_service(tmp_path, monkeypatch):
    fake = FakeService(tmp_path, monkeypatch)
    yield fake
    fake.backend.release.set()
    service._reset_for_tests()


def make_video_folder(base, name):
    folder = base / name
    folder.mkdir(parents=True)
    (folder / "v.mp4").write_bytes(name.encode())
    (folder / "title.txt").write_text(f"Title {name}")
    return folder


@pytest.fixture
def folder(tmp_path):
    return make_video_folder(tmp_path, "01-intro")


@pytest.fixture
def folders(tmp_path):
    return [make_video_folder(tmp_path, f"0{i}-part") for i in (1, 2)]
