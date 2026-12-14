"""What an upload backend promises: a session per channel, and one upload or edit at a time.

The Studio browser backend implements this now; a YouTube Data API backend can
implement the same protocol once the API project passes its audit.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Literal, Protocol

from .config import Channel
from .spec import UploadSpec

if TYPE_CHECKING:
    from .edit import EditSpec
    from .playlist import PlaylistOutcome, PlaylistSpec, VideoFacts
    from .playlist_manage import PlaylistDeleteSpec, PlaylistEditPreview, PlaylistEditSpec, PlaylistInfo
    from .video_delete import VideoDeleteSpec, VideoDetails

OutcomeStatus = Literal["done", "needs_attention", "failed"]


@dataclass
class UploadOutcome:
    """done: uploaded (or edited) as asked. needs_attention: the video exists on the
    channel but something did not apply. failed: nothing was created (or, for an edit,
    nothing on the video was changed)."""

    status: OutcomeStatus
    video_id: str | None = None
    watch_url: str | None = None
    studio_url: str | None = None
    is_short: bool | None = None
    applied: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


@dataclass
class ChangeOutcome:
    """The result of a delete, or of a playlist edit, on an existing item of the channel.

    done: every change read back from Studio as asked. needs_attention: something may
    have changed on the channel but not everything is confirmed. failed: nothing on the
    channel was changed. `changed` is True once a click that can change the channel was made."""

    status: OutcomeStatus
    changed: bool = False
    applied: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


def failure_outcome(video_id: str | None, reason: str, evidence: list[str]) -> UploadOutcome:
    """Once Studio has assigned a video id, a failure is never 'failed' — a retry
    would upload a duplicate."""
    status: OutcomeStatus = "needs_attention" if video_id else "failed"
    return UploadOutcome(status=status, video_id=video_id, problems=[reason], evidence=list(evidence))


class Backend(Protocol):
    def ensure_session(self, channel: Channel, on_state: Callable[[str, str | None], None]) -> str | None:
        """None when the channel's session is ready, else the reason it is not."""

    def upload(self, spec: UploadSpec, on_video_id: Callable[[str], None] | None = None) -> UploadOutcome:
        """on_video_id is called as soon as the platform has created the video."""

    def edit(self, spec: "EditSpec") -> UploadOutcome:
        """Change only the fields the spec names on an existing video, then read them back."""

    def preview_playlist(self, spec: "PlaylistSpec") -> "tuple[list[VideoFacts], list[str]]":
        """(facts per video in order, problems). Creates nothing."""

    def create_playlist(self, spec: "PlaylistSpec") -> "PlaylistOutcome":
        """Create the playlist with its videos in order, and read it back."""

    def preview_delete_video(self, spec: "VideoDeleteSpec") -> "tuple[VideoDetails, list[str]]":
        """(what Studio shows for the video, problems). Deletes nothing."""

    def delete_video(self, spec: "VideoDeleteSpec") -> ChangeOutcome:
        """Delete the video forever, then check it is gone."""

    def preview_edit_playlist(self, spec: "PlaylistEditSpec") -> "PlaylistEditPreview":
        """The playlist as it is now and what stops the edit, if anything. Changes nothing."""

    def edit_playlist(self, spec: "PlaylistEditSpec") -> "tuple[PlaylistInfo | None, ChangeOutcome]":
        """(the playlist as it was, the outcome). Apply the fields the spec names, then read them back."""

    def preview_delete_playlist(self, spec: "PlaylistDeleteSpec") -> "tuple[PlaylistInfo | None, list[str]]":
        """(the playlist as it is now, problems). Deletes nothing."""

    def delete_playlist(self, spec: "PlaylistDeleteSpec") -> "tuple[PlaylistInfo | None, ChangeOutcome]":
        """(the playlist as it was, the outcome). Delete the playlist (never its videos), then
        check it is gone and its videos remain."""
