"""The job runner: one worker thread, one upload or edit at a time across all channels and jobs.

Within a job, entries run in order. An entry that fails is recorded and skipped; the
rest carry on. Between two consecutive upload attempts in a job the worker pauses a
random 1-10 minutes. Every change is saved, so status survives the server stopping.
"""

import fcntl
import os
import queue
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..logger import get_logger
from .backend import Backend, ChangeOutcome, UploadOutcome, failure_outcome
from .config import UploadConfig
from .edit import build_edit_spec
from .jobs import Job, JobStore
from . import playlist_manage, video_delete
from .playlist import build_playlist_spec, format_outcome, format_preview
from .spec import UploadSpec, build_spec, check_publish_at

logger = get_logger(__name__)

_MANAGE_KINDS = ("video_delete", "playlist_edit", "playlist_delete")

GAP_MIN_S = 60
GAP_MAX_S = 600
DUPLICATE_WINDOW = timedelta(hours=24)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _unconfirmed(job: Job, may_have: str, error: Exception) -> ChangeOutcome:
    """The outcome of a delete or a playlist edit whose backend call raised: the channel may
    have changed by then, so it is never 'failed'."""
    logger.error(f"{job.kind.replace('_', ' ')} in job {job.job_id} raised", exc_info=True)
    return ChangeOutcome(
        status="needs_attention", changed=True, problems=[f"internal error: {error}; {may_have}, check Studio"]
    )


class JobRunner:
    def __init__(
        self,
        store: JobStore,
        backend: Backend,
        config: UploadConfig,
        *,
        rng: random.Random | None = None,
        pause: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = _utc_now,
    ):
        self.store = store
        self.backend = backend
        self.config = config
        self.rng = rng or random.Random()
        self.pause = pause
        self.now = now
        self._jobs: dict[str, Job] = {}
        self._queue: queue.Queue[str] = queue.Queue()
        self._changed = threading.Condition()
        self._worker = threading.Thread(target=self._work, name="yt-upload-worker", daemon=True)
        self._worker.start()

    # -- public ---------------------------------------------------------------

    def submit(self, job: Job) -> None:
        job.state = "queued"
        job.owner_pid = os.getpid()
        self._save(job)
        self._queue.put(job.job_id)

    def get(self, job_id: str) -> Job:
        with self._changed:
            if job_id in self._jobs:
                return self._jobs[job_id]
        return self.store.load(job_id)

    def wait(self, job_id: str, timeout_s: float) -> Job:
        deadline = time.monotonic() + timeout_s
        with self._changed:
            while True:
                job = self._jobs.get(job_id) or self.store.load(job_id)
                remaining = deadline - time.monotonic()
                if job.finished or remaining <= 0:
                    return job
                self._changed.wait(remaining)

    def resume(self, job_id: str) -> Job:
        """Re-run a finished upload or edit job's failed or interrupted entries. A delete or
        a playlist edit is never re-run on its own: its target may already be gone or changed."""
        job = self.get(job_id)
        if job.kind in _MANAGE_KINDS:
            raise ValueError(
                f"job {job_id} is a {job.kind.replace('_', ' ')} job; those are not resumed. "
                "Call the tool again (with preview=true first) to redo it."
            )
        if not job.finished:
            return job
        for entry in job.entries:
            if entry.state == "failed" or (
                entry.state == "interrupted"
                and (job.kind == "edit" or (job.kind != "playlist" and not entry.video_id))
            ):
                entry.state = "waiting"
                entry.problems, entry.evidence, entry.report = [], [], None
        job.message = None
        self.submit(job)
        return job

    @staticmethod
    def file_key(spec: UploadSpec) -> list:
        stat = os.stat(spec.video_path)
        return [spec.channel.channel_id, os.path.realpath(spec.video_path), stat.st_size, stat.st_mtime_ns]

    def find_duplicate(self, spec: UploadSpec) -> str | None:
        key = self.file_key(spec)
        for job in self.store.recent(self.now() - DUPLICATE_WINDOW):
            for entry in job.entries:
                if entry.file_key == key and entry.state != "failed":
                    return job.job_id
        return None

    # -- worker ---------------------------------------------------------------

    def _save(self, job: Job) -> None:
        with self._changed:
            self._jobs[job.job_id] = job
            self.store.save(job)
            self._changed.notify_all()

    def _work(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._run(self._jobs.get(job_id) or self.store.load(job_id))
            except Exception:  # never let one job kill the worker
                logger.error(f"upload job {job_id} crashed", exc_info=True)

    def _run(self, job: Job) -> None:
        job.state = "running"
        self._save(job)
        attempted = False
        for entry in job.entries:
            if entry.state != "waiting":
                continue
            try:
                if job.kind == "playlist":
                    self._run_playlist(job, entry)
                elif job.kind == "video_delete":
                    self._run_video_delete(job, entry)
                elif job.kind == "playlist_edit":
                    self._run_playlist_edit(job, entry)
                elif job.kind == "playlist_delete":
                    self._run_playlist_delete(job, entry)
                else:
                    attempted = self._run_entry(job, entry, attempted) or attempted
            except Exception as error:
                logger.error(f"upload job {job.job_id} entry {entry.index} crashed", exc_info=True)
                entry.apply(failure_outcome(entry.video_id, f"internal error: {error}", []))
            job.state, job.message, job.pause_until = "running", None, None
            self._save(job)
        job.state = "finished"
        self._save(job)

    def _run_entry(self, job: Job, entry, attempted: bool) -> bool:
        """Returns True if the backend upload was attempted."""
        if job.kind == "edit":
            return self._run_edit(job, entry)
        result = build_spec(entry.params, job.defaults, self.config, self.now())
        if result.spec is None:
            entry.state, entry.problems, entry.warnings = "failed", result.problems, result.warnings
            return False
        spec = result.spec
        entry.warnings = list(result.warnings)
        entry.file_key = self.file_key(spec)

        if attempted:
            gap = self.rng.uniform(GAP_MIN_S, GAP_MAX_S)
            job.state, job.pause_until = "pausing", self.now() + timedelta(seconds=gap)
            self._save(job)
            self.pause(gap)

        job.state, job.pause_until = "running", None
        self._save(job)
        with self._upload_lock(job):
            return self._session_and_upload(job, entry, spec, self._on_state(job))

    def _on_state(self, job: Job) -> Callable[[str, str | None], None]:
        def on_state(state: str, message: str | None) -> None:
            job.state, job.message, job.pause_until = state, message, None
            self._save(job)

        return on_state

    def _run_edit(self, job: Job, entry) -> bool:
        """Edit an existing video. Validated again here, since its files may have changed
        since the call; returns True if the backend edit was attempted."""
        result = build_edit_spec(entry.params, self.config)
        if result.spec is None:
            entry.state, entry.problems = "failed", result.problems
            return False
        spec = result.spec
        with self._upload_lock(job):
            reason = self.backend.ensure_session(spec.channel, self._on_state(job))
            if reason:
                entry.state, entry.problems = "failed", [reason]
                return False
            job.state, job.message = "running", None
            entry.state = "editing"
            self._save(job)
            try:
                outcome = self.backend.edit(spec)
            except Exception as error:
                logger.error(f"edit of {spec.video_id} in job {job.job_id} raised", exc_info=True)
                outcome = UploadOutcome(
                    status="needs_attention",
                    video_id=spec.video_id,
                    problems=[f"internal error: {error}; some fields may have changed, check the video in Studio"],
                )
        entry.apply(outcome)
        return True

    def _run_playlist(self, job: Job, entry) -> None:
        spec, problems = build_playlist_spec(entry.params, self.config)
        if spec is None:
            entry.state, entry.problems = "failed", problems
            return
        with self._upload_lock(job):
            reason = self.backend.ensure_session(spec.channel, self._on_state(job))
            if reason:
                entry.state = "failed"
                entry.problems = [f"the channel '{spec.channel.name}' is not signed in: {reason}"]
                return
            job.state, job.message = "running", None
            entry.state = "uploading"
            self._save(job)
            if entry.params.get("preview"):
                facts, problems = self.backend.preview_playlist(spec)
                entry.state, entry.problems = ("failed" if problems else "done"), problems
                entry.report = format_preview(spec, facts, problems)
            else:
                outcome = self.backend.create_playlist(spec)
                entry.state, entry.problems, entry.evidence = outcome.status, outcome.problems, outcome.evidence
                entry.report = format_outcome(spec, outcome)

    def _signed_in(self, job: Job, entry, channel) -> bool:
        """Make sure the channel's session is ready (call with the upload lock held); on
        failure the entry is failed with the reason."""
        reason = self.backend.ensure_session(channel, self._on_state(job))
        if reason:
            entry.state = "failed"
            entry.problems = [f"the channel '{channel.name}' is not signed in: {reason}"]
            return False
        job.state, job.message = "running", None
        entry.state = "editing"
        self._save(job)
        return True

    def _run_video_delete(self, job: Job, entry) -> None:
        spec, problems = video_delete.build_video_delete_spec(entry.params, self.config)
        if spec is None:
            entry.state, entry.problems = "failed", problems
            return
        with self._upload_lock(job):
            if not self._signed_in(job, entry, spec.channel):
                return
            if entry.params.get("preview"):
                details, problems = self.backend.preview_delete_video(spec)
                entry.state, entry.problems = ("failed" if problems else "done"), problems
                entry.report = video_delete.format_preview(spec, details, problems)
            else:
                try:
                    outcome = self.backend.delete_video(spec)
                except Exception as error:
                    outcome = _unconfirmed(job, "the video may have been deleted", error)
                entry.state, entry.problems, entry.evidence = outcome.status, outcome.problems, outcome.evidence
                entry.report = video_delete.format_outcome(spec, outcome)

    def _run_playlist_edit(self, job: Job, entry) -> None:
        spec, problems = playlist_manage.build_playlist_edit_spec(entry.params, self.config)
        if spec is None:
            entry.state, entry.problems = "failed", problems
            return
        with self._upload_lock(job):
            if not self._signed_in(job, entry, spec.channel):
                return
            if entry.params.get("preview"):
                preview = self.backend.preview_edit_playlist(spec)
                entry.state, entry.problems = ("failed" if preview.problems else "done"), preview.problems
                entry.report = playlist_manage.format_edit_preview(spec, preview)
            else:
                try:
                    before, outcome = self.backend.edit_playlist(spec)
                except Exception as error:
                    before, outcome = None, _unconfirmed(job, "part of the edit may have applied", error)
                entry.state, entry.problems, entry.evidence = outcome.status, outcome.problems, outcome.evidence
                entry.report = playlist_manage.format_edit_outcome(spec, before, outcome)

    def _run_playlist_delete(self, job: Job, entry) -> None:
        spec, problems = playlist_manage.build_playlist_delete_spec(entry.params, self.config)
        if spec is None:
            entry.state, entry.problems = "failed", problems
            return
        with self._upload_lock(job):
            if not self._signed_in(job, entry, spec.channel):
                return
            if entry.params.get("preview"):
                info, problems = self.backend.preview_delete_playlist(spec)
                entry.state, entry.problems = ("failed" if problems else "done"), problems
                entry.report = playlist_manage.format_delete_preview(spec, info, problems)
            else:
                try:
                    info, outcome = self.backend.delete_playlist(spec)
                except Exception as error:
                    info, outcome = None, _unconfirmed(job, "the playlist may have been deleted", error)
                entry.state, entry.problems, entry.evidence = outcome.status, outcome.problems, outcome.evidence
                entry.report = playlist_manage.format_delete_outcome(spec, info, outcome)

    def _upload_lock(self, job: Job):
        """An exclusive lock shared by every server process using this home, so uploads
        stay one at a time even when several MCP clients each start their own server."""
        runner = self

        class _Lock:
            def __enter__(self):
                runner.store.jobs_dir.mkdir(parents=True, exist_ok=True)
                self.handle = open(runner.store.jobs_dir / ".upload.lock", "a+")
                try:
                    fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    job.message = "waiting for another server process to finish its upload"
                    runner._save(job)
                    fcntl.flock(self.handle, fcntl.LOCK_EX)
                    job.message = None
                return self

            def __exit__(self, *exc):
                fcntl.flock(self.handle, fcntl.LOCK_UN)
                self.handle.close()

        return _Lock()

    def _session_and_upload(self, job: Job, entry, spec: UploadSpec, on_state) -> bool:
        reason = self.backend.ensure_session(spec.channel, on_state)
        if reason:
            entry.state, entry.problems = "failed", [reason]
            return False

        late = check_publish_at(spec, self.now())
        if late:
            entry.state, entry.problems = "failed", [late]
            return False

        job.state, job.message = "running", None
        entry.state = "uploading"
        self._save(job)
        def on_video_id(video_id: str) -> None:
            entry.video_id = video_id
            self._save(job)

        try:
            outcome = self.backend.upload(spec, on_video_id=on_video_id)
        except Exception as error:
            logger.error(f"upload of entry {entry.index} in job {job.job_id} raised", exc_info=True)
            outcome = failure_outcome(entry.video_id, f"internal error: {error}", [])
        if outcome.status == "failed" and entry.video_id:
            outcome = failure_outcome(entry.video_id, "; ".join(outcome.problems), outcome.evidence)
        entry.apply(outcome)
        return True
