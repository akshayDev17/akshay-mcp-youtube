"""Unit tests for delete and playlist-edit jobs in the job runner, using a fake backend."""

import threading
from datetime import datetime, timezone

import pytest

from mcp_youtube_extract.shared.upload.backend import ChangeOutcome, UploadOutcome
from mcp_youtube_extract.shared.upload.jobs import JobStore, format_status, new_job
from mcp_youtube_extract.shared.upload.playlist_manage import (
    PlaylistEditPreview,
    PlaylistInfo,
    PlaylistVideo,
)
from mcp_youtube_extract.shared.upload.runner import JobRunner
from mcp_youtube_extract.shared.upload.video_delete import VideoDetails

from .conftest import MAIN

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
VIDEO = "aaaaaaaaaaa"
OTHER = "bbbbbbbbbbb"
PL = "PLabc12345678"

PARAMS = {
    "video_delete": {"video_id": VIDEO},
    "playlist_edit": {"playlist": PL, "name": "New name"},
    "playlist_delete": {"playlist": PL},
}
CALLS = {  # kind -> (preview method, apply method)
    "video_delete": ("preview_delete_video", "delete_video"),
    "playlist_edit": ("preview_edit_playlist", "edit_playlist"),
    "playlist_delete": ("preview_delete_playlist", "delete_playlist"),
}


def info():
    return PlaylistInfo(PL, "Course", "private", "", "Manually sorted in YouTube",
                        (PlaylistVideo(VIDEO, "Title A"), PlaylistVideo(OTHER, "Title B")))


class FakeBackend:
    def __init__(self, session_reason=None, preview_problems=None, outcome=None):
        self.session_reason = session_reason
        self.preview_problems = preview_problems or []
        self.outcome = outcome or ChangeOutcome(status="done", changed=True, applied={"did": "it"})
        self.sessions, self.calls, self.uploads = [], [], []

    def ensure_session(self, channel, on_state):
        self.sessions.append(channel.name)
        return self.session_reason

    def upload(self, spec, on_video_id=None):
        self.uploads.append(spec)
        return UploadOutcome(status="done", video_id="vid00000001")

    def preview_delete_video(self, spec):
        self.calls.append(("preview_delete_video", spec))
        details = VideoDetails(spec.video_id, title="My video", visibility="private", views=3, channel_id=MAIN)
        return details, list(self.preview_problems)

    def delete_video(self, spec):
        self.calls.append(("delete_video", spec))
        return self.outcome

    def preview_edit_playlist(self, spec):
        self.calls.append(("preview_edit_playlist", spec))
        return PlaylistEditPreview(info(), [], list(self.preview_problems))

    def edit_playlist(self, spec):
        self.calls.append(("edit_playlist", spec))
        return info(), self.outcome

    def preview_delete_playlist(self, spec):
        self.calls.append(("preview_delete_playlist", spec))
        return info(), list(self.preview_problems)

    def delete_playlist(self, spec):
        self.calls.append(("delete_playlist", spec))
        return info(), self.outcome

    @property
    def called(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def run_job(tmp_path, cfg):
    def run(kind, params, backend, preview=False):
        runner = JobRunner(JobStore(tmp_path / "jobs"), backend, cfg, pause=lambda s: None, now=lambda: NOW)
        job = new_job(kind, [{**params, "preview": preview}], None, NOW)
        runner.submit(job)
        final = runner.wait(job.job_id, 5)
        assert final.finished
        return final

    return run


@pytest.mark.parametrize("kind", PARAMS)
def test_preview_calls_only_the_preview_and_reports_it(run_job, kind):
    backend = FakeBackend()
    final = run_job(kind, PARAMS[kind], backend, preview=True)
    entry = final.entries[0]
    assert backend.called == [CALLS[kind][0]]
    assert entry.state == "done" and "(nothing" in entry.report and "PREVIEW" in entry.report
    assert backend.sessions == ["main"]


@pytest.mark.parametrize("kind", PARAMS)
def test_preview_with_problems_is_failed_and_still_reports(run_job, kind):
    backend = FakeBackend(preview_problems=["it is not yours"])
    final = run_job(kind, PARAMS[kind], backend, preview=True)
    entry = final.entries[0]
    assert entry.state == "failed" and entry.problems == ["it is not yours"]
    assert "it is not yours" in entry.report and backend.called == [CALLS[kind][0]]


@pytest.mark.parametrize("kind", PARAMS)
def test_apply_calls_the_backend_once_and_never_the_preview(run_job, kind):
    backend = FakeBackend()
    final = run_job(kind, PARAMS[kind], backend, preview=False)
    entry = final.entries[0]
    assert backend.called == [CALLS[kind][1]]
    assert entry.state == "done" and "did: it" in entry.report
    assert backend.calls[0][1].channel.name == "main"


@pytest.mark.parametrize("kind", PARAMS)
def test_outcome_status_problems_and_evidence_reach_the_entry(run_job, kind):
    outcome = ChangeOutcome(status="needs_attention", changed=True, problems=["half done"], evidence=["/e/1.png"])
    final = run_job(kind, PARAMS[kind], FakeBackend(outcome=outcome))
    entry = final.entries[0]
    assert entry.state == "needs_attention" and entry.problems == ["half done"] and entry.evidence == ["/e/1.png"]
    assert "half done" in entry.report and "/e/1.png" in entry.report


@pytest.mark.parametrize("kind, may_have", [
    ("video_delete", "the video may have been deleted"),
    ("playlist_edit", "part of the edit may have applied"),
    ("playlist_delete", "the playlist may have been deleted"),
])
def test_a_backend_call_that_raises_is_needs_attention_never_failed(run_job, kind, may_have):
    class Raising(FakeBackend):
        def raises(self, spec):
            raise RuntimeError("browser has been closed")

        delete_video = edit_playlist = delete_playlist = raises

    final = run_job(kind, PARAMS[kind], Raising())
    entry = final.entries[0]
    assert entry.state == "needs_attention"
    assert entry.problems == [f"internal error: browser has been closed; {may_have}, check Studio"]
    text = format_status(final, NOW)
    assert "needs attention (status: needs_attention)" in text and entry.problems[0] in text
    assert "Not deleted" not in text and "Not edited" not in text and "not deleted" not in text


@pytest.mark.parametrize("kind", PARAMS)
def test_invalid_params_are_revalidated_before_studio(run_job, kind):
    params = {"video_id": "short"} if kind == "video_delete" else {"playlist": ""}
    backend = FakeBackend()
    final = run_job(kind, params, backend)
    entry = final.entries[0]
    assert entry.state == "failed" and entry.problems
    assert backend.sessions == [] and backend.calls == []


@pytest.mark.parametrize("kind", PARAMS)
def test_session_failure_is_failed_without_touching_studio(run_job, kind):
    backend = FakeBackend(session_reason="sign-in cancelled: the sign-in window was closed")
    final = run_job(kind, PARAMS[kind], backend)
    entry = final.entries[0]
    assert entry.state == "failed"
    assert entry.problems == ["the channel 'main' is not signed in: sign-in cancelled: the sign-in window was closed"]
    assert backend.calls == []


def test_an_unknown_channel_is_refused_before_studio(run_job):
    backend = FakeBackend()
    final = run_job("video_delete", {"video_id": VIDEO, "channel": "nope"}, backend)
    assert final.entries[0].state == "failed" and "unknown channel 'nope'" in final.entries[0].problems[0]
    assert backend.sessions == []


def test_a_delete_waits_for_a_running_upload(tmp_path, cfg):
    """One browser at a time: a delete queued behind an upload starts only after it."""
    release, started = threading.Event(), threading.Event()
    order = []

    class Blocking(FakeBackend):
        def upload(self, spec, on_video_id=None):
            order.append("upload")
            started.set()
            release.wait(5)
            return UploadOutcome(status="done", video_id="vid00000001")

        def delete_video(self, spec):
            order.append("delete")
            return super().delete_video(spec)

    folder = tmp_path / "v"; folder.mkdir()
    (folder / "v.mp4").write_bytes(b"x"); (folder / "title.txt").write_text("T")
    runner = JobRunner(JobStore(tmp_path / "jobs"), Blocking(), cfg, pause=lambda s: None, now=lambda: NOW)
    upload = new_job("video", [{"folder": str(folder)}], None, NOW)
    delete = new_job("video_delete", [{"video_id": VIDEO, "preview": False}], None, NOW)
    runner.submit(upload)
    runner.submit(delete)
    assert started.wait(5)
    assert runner.get(delete.job_id).state == "queued"
    release.set()
    assert runner.wait(delete.job_id, 5).entries[0].state == "done"
    assert order == ["upload", "delete"]


@pytest.mark.parametrize("kind", PARAMS)
def test_interrupted_job_is_marked_on_startup_and_never_resumed(tmp_path, cfg, kind):
    store = JobStore(tmp_path / "jobs")
    job = new_job(kind, [{**PARAMS[kind], "preview": False}], None, NOW)
    job.state, job.owner_pid = "running", 999_999_999
    job.entries[0].state = "editing"
    store.save(job)
    assert store.mark_interrupted_on_startup() == [job.job_id]
    assert store.load(job.job_id).entries[0].state == "interrupted"

    backend = FakeBackend()
    runner = JobRunner(store, backend, cfg, pause=lambda s: None, now=lambda: NOW)
    with pytest.raises(ValueError, match="are not resumed"):
        runner.resume(job.job_id)
    assert backend.calls == [] and backend.sessions == []
    assert store.load(job.job_id).entries[0].state == "interrupted"


def test_a_failed_delete_job_is_not_resumed_either(tmp_path, cfg, run_job):
    backend = FakeBackend(session_reason="no sign-in")
    final = run_job("video_delete", PARAMS["video_delete"], backend)
    assert final.entries[0].state == "failed"
    runner = JobRunner(JobStore(tmp_path / "jobs"), backend, cfg, pause=lambda s: None, now=lambda: NOW)
    with pytest.raises(ValueError):
        runner.resume(final.job_id)
    assert backend.sessions == ["main"]


# -- status text --------------------------------------------------------------------------


@pytest.mark.parametrize("kind, label, verb", [
    ("video_delete", "Video delete", "delete"),
    ("playlist_edit", "Playlist edit", "edit"),
    ("playlist_delete", "Playlist delete", "delete"),
])
def test_status_headings_name_the_job_and_whether_it_was_a_preview(run_job, kind, label, verb):
    preview = format_status(run_job(kind, PARAMS[kind], FakeBackend(), preview=True), NOW)
    apply = format_status(run_job(kind, PARAMS[kind], FakeBackend(), preview=False), NOW)
    assert preview.startswith(f"{label} job ") and "(preview): finished" in preview
    assert apply.startswith(f"{label} job ") and f"({verb}): finished" in apply


def interrupted(kind, preview, tmp_path):
    job = new_job(kind, [{**PARAMS[kind], "preview": preview}], None, NOW)
    job.state, job.entries[0].state = "interrupted", "interrupted"
    return job


@pytest.mark.parametrize("kind, check_text, again", [
    ("video_delete", "The video may already be deleted; check Studio before deleting it again.",
     "Call delete_yt_video again to preview it."),
    ("playlist_edit", "Part of the edit may have applied; check the playlist in Studio before editing it again.",
     "Call edit_yt_playlist again to preview it."),
    ("playlist_delete", "The playlist may already be deleted; check Studio before deleting it again.",
     "Call delete_yt_playlist again to preview it."),
])
def test_interrupted_status_gives_the_right_advice(tmp_path, kind, check_text, again):
    apply = format_status(interrupted(kind, False, tmp_path), NOW)
    assert "The server stopped before this job finished." in apply and check_text in apply and "resume" not in apply
    preview = format_status(interrupted(kind, True, tmp_path), NOW)
    assert again in preview and check_text not in preview


@pytest.mark.parametrize("kind, heading", [
    ("video_delete", "Not deleted:"), ("playlist_edit", "Not edited:"), ("playlist_delete", "Not deleted:"),
])
def test_a_job_that_failed_before_studio_lists_its_problems(run_job, kind, heading):
    params = {"video_id": "short"} if kind == "video_delete" else {"playlist": ""}
    text = format_status(run_job(kind, params, FakeBackend()), NOW)
    assert heading in text and "\n- " in text


def test_a_message_is_shown_while_the_job_is_unfinished(tmp_path):
    job = new_job("video_delete", [{**PARAMS["video_delete"], "preview": False}], None, NOW)
    job.state, job.message = "waiting_for_sign_in", "A Brave window has opened"
    text = format_status(job, NOW)
    assert text.startswith(f"Video delete job {job.job_id} (delete): waiting for sign in")
    assert "A Brave window has opened" in text
