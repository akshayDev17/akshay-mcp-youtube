"""Deleting a video from a configured channel: the request, its preview, and the report.

Everything here is plain data in, plain data or text out. The Studio steps that act on
the channel live in studio_video_delete.py.
"""

import re
from dataclasses import dataclass
from typing import Any, Mapping

from .backend import ChangeOutcome
from .config import Channel, ConfigError, UploadConfig

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


@dataclass(frozen=True)
class VideoDeleteSpec:
    channel: Channel
    video_id: str


@dataclass(frozen=True)
class VideoDetails:
    """What YouTube shows for one video: its title, visibility, view count and owning
    channel, or why it could not be read."""

    video_id: str
    title: str | None = None
    visibility: str | None = None
    views: int | None = None
    channel_id: str | None = None
    problem: str | None = None


def build_video_delete_spec(params: Mapping[str, Any], config: UploadConfig) -> tuple[VideoDeleteSpec | None, list[str]]:
    """Validate a delete-video request before anything touches Studio."""
    problems: list[str] = []
    for key in params:
        if key not in ("video_id", "channel", "preview"):
            problems.append(f"unknown field '{key}'")

    video_id = params.get("video_id")
    video_id = video_id.strip() if isinstance(video_id, str) else ""
    if not video_id:
        problems.append("video_id is required")
    elif not _VIDEO_ID.fullmatch(video_id):
        problems.append(f"video_id '{video_id}' is not an 11-character YouTube video id (letters, digits, - or _)")

    channel = None
    try:
        channel = config.resolve_channel(params.get("channel"))
    except ConfigError as error:
        problems.append(str(error))

    if problems:
        return None, problems
    return VideoDeleteSpec(channel=channel, video_id=video_id), []


def ownership_problems(spec: VideoDeleteSpec, details: VideoDetails) -> list[str]:
    """Why this video must not be deleted through this channel, from what YouTube shows."""
    if details.problem:
        return [details.problem]
    if details.channel_id != spec.channel.channel_id:
        return [
            f"video {spec.video_id} belongs to channel {details.channel_id}, not to the configured channel "
            f"'{spec.channel.name}' ({spec.channel.channel_id}); nothing was deleted"
        ]
    return []


def describe_video(details: VideoDetails) -> str:
    views = "views unknown" if details.views is None else f"{details.views:,} view{'' if details.views == 1 else 's'}"
    return f"'{details.title}' [{details.visibility or 'visibility unknown'}], {views}"


def format_preview(spec: VideoDeleteSpec, details: VideoDetails, problems: list[str]) -> str:
    lines = [
        "=== VIDEO DELETE PREVIEW (nothing deleted) ===",
        f"Channel: {spec.channel.name} ({spec.channel.channel_id})",
        f"Video: {spec.video_id}",
    ]
    if details.title is not None:
        lines += [
            f"Title: {details.title}",
            f"Visibility: {details.visibility or 'unknown'}",
            f"Views: {'unknown' if details.views is None else f'{details.views:,}'}",
        ]
        if details.visibility == "draft":
            lines.append("This is an unfinished draft: its upload was never completed, so it was never published.")
    if problems:
        lines += ["", "Cannot delete:"] + [f"- {p}" for p in problems]
    else:
        lines += [
            "",
            "Deleting a video is permanent: YouTube cannot restore it, and its analytics and comments "
            "are lost. Show this to the user and ask for explicit confirmation. Once they confirm, "
            "call again with the same arguments and preview=false to delete it.",
        ]
    return "\n".join(lines)


def format_outcome(spec: VideoDeleteSpec, outcome: ChangeOutcome) -> str:
    headline = {
        "done": "Video deleted",
        "needs_attention": "Video delete needs attention" if outcome.changed else "Video not deleted; needs attention",
        "failed": "Video not deleted",
    }[outcome.status]
    lines = [f"{headline} (status: {outcome.status})", f"Video: {spec.video_id}"]
    if outcome.applied:
        lines.append("Applied:")
        lines += [f"  {key}: {value}" for key, value in outcome.applied.items()]
    if outcome.problems:
        lines.append("Problems:")
        lines += [f"- {p}" for p in outcome.problems]
    if outcome.evidence:
        lines.append("Evidence:")
        lines += [f"  {path}" for path in outcome.evidence]
    if outcome.status == "needs_attention" and outcome.changed:
        lines.append(
            "The delete was confirmed in Studio but the video could not be confirmed gone; "
            f"check https://www.youtube.com/watch?v={spec.video_id} and the channel's content in Studio."
        )
    return "\n".join(lines)
