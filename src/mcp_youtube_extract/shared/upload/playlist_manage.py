"""Editing or deleting an existing playlist on a configured channel: the requests, their
previews, and the reports.

Everything here is plain data in, plain data or text out; it runs before Studio opens
and judges what Studio shows afterwards. The Studio steps that act on the channel live
in studio_playlist_manage.py.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .backend import ChangeOutcome, OutcomeStatus
from .config import Channel, ConfigError, UploadConfig
from .edit import collapse_spaces
from .playlist import PLAYLIST_TITLE_LIMIT, PLAYLIST_VISIBILITIES, VideoFacts, playlist_url

PLAYLIST_DESCRIPTION_LIMIT = 5000

EDIT_PLAYLIST_FIELDS = (
    "playlist", "channel", "name", "description", "visibility",
    "add_video_ids", "remove_video_ids", "video_order", "preview",
)
# The changes an edit can make, in the order Studio applies them.
CHANGE_NAMES = ("add videos", "remove videos", "name", "description", "visibility", "video order")

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


@dataclass(frozen=True)
class PlaylistVideo:
    video_id: str
    title: str


@dataclass(frozen=True)
class PlaylistRow:
    """One line of the channel's Playlists list in Studio."""

    playlist_id: str
    name: str
    visibility: str | None
    count: int | None


@dataclass(frozen=True)
class PlaylistInfo:
    """A playlist as Studio and YouTube show it: its settings and its videos in order."""

    playlist_id: str
    name: str
    visibility: str | None
    description: str
    sort: str | None
    videos: tuple[PlaylistVideo, ...]

    @property
    def video_ids(self) -> list[str]:
        return [v.video_id for v in self.videos]


@dataclass(frozen=True)
class PlaylistEditSpec:
    channel: Channel
    playlist: str
    name: str | None = None
    description: str | None = None
    visibility: str | None = None
    add_video_ids: tuple[str, ...] = ()
    remove_video_ids: tuple[str, ...] = ()
    video_order: tuple[str, ...] | None = None

    @property
    def requested(self) -> list[str]:
        """The changes this edit makes, in CHANGE_NAMES order."""
        given = {
            "add videos": bool(self.add_video_ids),
            "remove videos": bool(self.remove_video_ids),
            "name": self.name is not None,
            "description": self.description is not None,
            "visibility": self.visibility is not None,
            "video order": self.video_order is not None,
        }
        return [name for name in CHANGE_NAMES if given[name]]


@dataclass(frozen=True)
class PlaylistDeleteSpec:
    channel: Channel
    playlist: str


@dataclass
class PlaylistEditPreview:
    """The playlist as it is now, the videos to add as Studio shows them, and what stops the edit."""

    before: PlaylistInfo | None
    add_facts: list[VideoFacts] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


# -- validating requests -----------------------------------------------------------


def _id_list(name: str, value: Any, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        problems.append(f"{name} must be a list of 11-character YouTube video ids")
        return ()
    ids: list[str] = []
    for position, video_id in enumerate(value, start=1):
        if not (isinstance(video_id, str) and _VIDEO_ID.fullmatch(video_id)):
            problems.append(f"{name} {position}: '{video_id}' is not an 11-character YouTube video id")
        elif video_id in ids:
            problems.append(f"{name} {position}: {video_id} is already at position {ids.index(video_id) + 1}")
        else:
            ids.append(video_id)
    return tuple(ids)


def _playlist_ref(params: Mapping[str, Any], problems: list[str]) -> str:
    ref = params.get("playlist")
    ref = " ".join(ref.split()) if isinstance(ref, str) else ""
    if not ref:
        problems.append("playlist is required: the playlist's id (PL…) or its exact name")
    return ref


def build_playlist_edit_spec(
    params: Mapping[str, Any], config: UploadConfig
) -> tuple[PlaylistEditSpec | None, list[str]]:
    """Validate an edit-playlist request before anything touches Studio."""
    problems: list[str] = []
    for key in params:
        if key not in EDIT_PLAYLIST_FIELDS:
            problems.append(f"unknown field '{key}'")
    given = {k: v for k, v in params.items() if k in EDIT_PLAYLIST_FIELDS and v is not None}
    playlist = _playlist_ref(given, problems)

    name = given.get("name")
    if "name" in given:
        name = " ".join(name.split()) if isinstance(name, str) else ""
        if not name:
            problems.append("name is empty")
        elif len(name) > PLAYLIST_TITLE_LIMIT:
            problems.append(f"name is {len(name)} characters; YouTube allows at most {PLAYLIST_TITLE_LIMIT}")
        elif "<" in name or ">" in name:
            problems.append("name must not contain '<' or '>'; YouTube rejects them in playlist titles")

    description = given.get("description")
    if "description" in given:
        if not isinstance(description, str):
            problems.append("description must be text")
            description = None
        else:
            description = description.replace("\r\n", "\n").replace("\r", "\n")
            if len(description) > PLAYLIST_DESCRIPTION_LIMIT:
                problems.append(
                    f"description is {len(description)} characters; the limit is {PLAYLIST_DESCRIPTION_LIMIT}"
                )
            if "<" in description or ">" in description:
                problems.append("description must not contain < or >")

    visibility = given.get("visibility")
    if "visibility" in given:
        visibility = visibility.strip().lower() if isinstance(visibility, str) else ""
        if visibility not in PLAYLIST_VISIBILITIES:
            problems.append(f"visibility '{given['visibility']}' must be one of: {', '.join(PLAYLIST_VISIBILITIES)}")

    add = _id_list("add_video_ids", given["add_video_ids"], problems) if "add_video_ids" in given else ()
    remove = _id_list("remove_video_ids", given["remove_video_ids"], problems) if "remove_video_ids" in given else ()
    both = [v for v in add if v in remove]
    if both:
        problems.append(f"add_video_ids and remove_video_ids both name {', '.join(both)}")

    order = None
    if "video_order" in given:
        order = _id_list("video_order", given["video_order"], problems)
        if not order:
            problems.append(
                "video_order is empty; pass the playlist's full list of video ids in the wanted order"
            )

    if not any(k in given for k in ("name", "description", "visibility")) and not add and not remove and order is None:
        problems.append(
            "nothing to change: pass at least one of name, description, visibility, add_video_ids, "
            "remove_video_ids, video_order"
        )

    channel = None
    try:
        channel = config.resolve_channel(given.get("channel"))
    except ConfigError as error:
        problems.append(str(error))

    if problems:
        return None, problems
    return PlaylistEditSpec(
        channel=channel,
        playlist=playlist,
        name=name if "name" in given else None,
        description=description if "description" in given else None,
        visibility=visibility if "visibility" in given else None,
        add_video_ids=add,
        remove_video_ids=remove,
        video_order=order,
    ), []


def build_playlist_delete_spec(
    params: Mapping[str, Any], config: UploadConfig
) -> tuple[PlaylistDeleteSpec | None, list[str]]:
    """Validate a delete-playlist request before anything touches Studio."""
    problems: list[str] = []
    for key in params:
        if key not in ("playlist", "channel", "preview"):
            problems.append(f"unknown field '{key}'")
    playlist = _playlist_ref(params, problems)
    channel = None
    try:
        channel = config.resolve_channel(params.get("channel"))
    except ConfigError as error:
        problems.append(str(error))
    if problems:
        return None, problems
    return PlaylistDeleteSpec(channel=channel, playlist=playlist), []


# -- what the request means for the playlist as it is -----------------------------------


def resolve_playlist(ref: str, rows: list[PlaylistRow], channel: Channel) -> tuple[PlaylistRow | None, str | None]:
    """The channel's playlist a request names, by id then by exact name, or why none.

    Only the channel's own Playlists list is searched, so an id or name that is not in
    it (another channel's playlist, a system list such as Watch later) is refused."""
    for row in rows:
        if row.playlist_id == ref:
            return row, None
    named = [row for row in rows if collapse_spaces(row.name) == ref]
    if len(named) == 1:
        return named[0], None
    if named:
        ids = ", ".join(row.playlist_id for row in named)
        return None, f"the channel '{channel.name}' has {len(named)} playlists named '{ref}' ({ids}); pass the id"
    return None, (
        f"'{ref}' is neither the id nor the exact name of a playlist on the channel '{channel.name}' "
        f"({channel.channel_id}); nothing was changed"
    )


def final_membership(spec: PlaylistEditSpec, before: PlaylistInfo) -> list[str]:
    """The playlist's video ids once the removals and additions are made (additions at the end)."""
    kept = [v for v in before.video_ids if v not in spec.remove_video_ids]
    return kept + [v for v in spec.add_video_ids if v not in kept]


def edit_problems(
    spec: PlaylistEditSpec, before: PlaylistInfo, rows: list[PlaylistRow], add_facts: list[VideoFacts]
) -> list[str]:
    """What would stop this edit being made as asked, found from the preview reads."""
    problems = [f"video {f.video_id} cannot be added: {f.problem}" for f in add_facts if f.problem]
    current = before.video_ids
    problems += [f"video {v} is already in the playlist" for v in spec.add_video_ids if v in current]
    problems += [f"video {v} is not in the playlist, so it cannot be removed" for v in spec.remove_video_ids if v not in current]
    same_name = [
        r.playlist_id for r in rows
        if r.playlist_id != before.playlist_id and collapse_spaces(r.name) == collapse_spaces(before.name)
    ]
    if spec.add_video_ids and same_name:
        problems.append(
            f"the channel has another playlist named '{before.name}' ({', '.join(same_name)}); videos are added "
            f"to a playlist by picking it by name, so rename one of them in a call of its own first"
        )
    if spec.name is not None and any(
        r.playlist_id != before.playlist_id and collapse_spaces(r.name) == spec.name for r in rows
    ):
        problems.append(
            f"the channel already has another playlist named '{spec.name}'; choose another name "
            f"(videos are added to a playlist by picking it by name)"
        )
    if spec.video_order is not None:
        final = final_membership(spec, before)
        missing = [v for v in final if v not in spec.video_order]
        extra = [v for v in spec.video_order if v not in final]
        if missing:
            problems.append(f"video_order leaves out playlist videos: {', '.join(missing)}")
        if extra:
            problems.append(f"video_order names videos that will not be in the playlist: {', '.join(extra)}")
    return problems


def reorder_moves(current: list[str], target: list[str]) -> list[tuple[str, str]]:
    """The 'Move to top' / 'Move to bottom' menu actions that turn `current` into `target`,
    as (video id, 'top' | 'bottom'); the same videos, so only the order differs.

    A video that is never moved keeps its place relative to the other unmoved ones, and every
    moved video ends above or below them. So the unmoved videos are a stretch of `target`
    already in the same relative order in `current`; the longest such stretch is kept, the
    videos before it go to the top (last first) and the videos after it to the bottom."""
    position = {video_id: i for i, video_id in enumerate(current)}
    best_start, best_end, start = 0, 0, 0
    for i in range(1, len(target) + 1):
        if i == len(target) or position[target[i]] < position[target[i - 1]]:
            if i - start > best_end - best_start:
                best_start, best_end = start, i
            start = i
    to_top = [(v, "top") for v in reversed(target[:best_start])]
    to_bottom = [(v, "bottom") for v in target[best_end:]]
    return to_top + to_bottom


# -- reports --------------------------------------------------------------------------


def _video_line(position: int, video: PlaylistVideo) -> str:
    return f"{position}. {video.video_id} {video.title}"


def _title_of(video_id: str, before: PlaylistInfo, add_facts: list[VideoFacts]) -> str:
    for video in before.videos:
        if video.video_id == video_id:
            return video.title
    return next((f.title or "" for f in add_facts if f.video_id == video_id), "")


def _shorten(text: str, limit: int = 60) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _header(title: str, spec, info: PlaylistInfo | None) -> list[str]:
    lines = [title, f"Channel: {spec.channel.name} ({spec.channel.channel_id})"]
    if info is not None:
        lines += [f"Playlist: {playlist_url(info.playlist_id)} ({info.playlist_id})"]
    return lines


def format_edit_preview(spec: PlaylistEditSpec, preview: PlaylistEditPreview) -> str:
    before = preview.before
    lines = _header("=== PLAYLIST EDIT PREVIEW (nothing changed) ===", spec, before)
    if before is None:
        lines.append(f"Playlist: {spec.playlist} (not found)")
    else:
        if spec.name is not None:
            lines.append(f"Name: '{before.name}' -> '{spec.name}'")
        else:
            lines.append(f"Name: '{before.name}' (unchanged)")
        if spec.description is not None:
            lines.append(f"Description: '{_shorten(before.description)}' -> '{_shorten(spec.description)}'"
                         if spec.description else f"Description: '{_shorten(before.description)}' -> cleared")
        if spec.visibility is not None:
            lines.append(f"Visibility: {before.visibility} -> {spec.visibility}")
        else:
            lines.append(f"Visibility: {before.visibility} (unchanged)")
        if spec.remove_video_ids:
            lines.append("Videos to remove from the playlist (the videos themselves stay on the channel):")
            lines += [f"  - {v} {_title_of(v, before, [])}" for v in spec.remove_video_ids]
        if spec.add_video_ids:
            lines.append("Videos to add:")
            lines += [f"  - {v} {_title_of(v, before, preview.add_facts)}" for v in spec.add_video_ids]
        if not preview.problems:
            if spec.video_order is not None:
                final = list(spec.video_order)
                note = f"Playlist order after the edit, set as Studio's manual sort ({len(final)} videos):"
            else:
                final = final_membership(spec, before)
                note = f"Playlist videos after the edit ({len(final)}):"
                if spec.add_video_ids:
                    note += " added videos go to the end if the playlist is manually sorted"
            lines.append(note)
            titles = {v.video_id: v.title for v in before.videos}
            titles.update({f.video_id: f.title or "" for f in preview.add_facts})
            lines += [f"  {_video_line(i, PlaylistVideo(v, titles.get(v, '')))}" for i, v in enumerate(final, start=1)]
    if preview.problems:
        lines += ["", "Cannot edit as asked:"] + [f"- {p}" for p in preview.problems]
    else:
        lines += [
            "",
            "Show this to the user and confirm the changes. Once they confirm, call again with the "
            "same arguments and preview=false to apply them.",
        ]
    return "\n".join(lines)


def format_delete_preview(spec: PlaylistDeleteSpec, info: PlaylistInfo | None, problems: list[str]) -> str:
    lines = _header("=== PLAYLIST DELETE PREVIEW (nothing deleted) ===", spec, info)
    if info is None:
        lines.append(f"Playlist: {spec.playlist} (not found)")
    else:
        lines += [f"Name: {info.name}", f"Visibility: {info.visibility}", f"Videos, in playlist order ({len(info.videos)}):"]
        lines += [f"  {_video_line(i, v)}" for i, v in enumerate(info.videos, start=1)]
        lines.append(
            "Deleting the playlist does NOT delete these videos: every one of them stays on the channel "
            "(and on whichever other playlists hold it). Only the playlist itself is removed, permanently."
        )
    if problems:
        lines += ["", "Cannot delete:"] + [f"- {p}" for p in problems]
    else:
        lines += [
            "",
            "Show this to the user and ask for explicit confirmation. Once they confirm, call again "
            "with the same arguments and preview=false to delete the playlist.",
        ]
    return "\n".join(lines)


def judge_playlist_edit(
    spec: PlaylistEditSpec, before: PlaylistInfo, observed: Mapping[str, Any], errors: Mapping[str, str]
) -> tuple[dict[str, str], list[str]]:
    """(applied, problems) per requested change.

    observed holds what Studio and YouTube show after saving: "name", "description",
    "visibility", "sort" and "video_ids" (in playlist order). errors maps a change to a
    verdict and reason, e.g. "not applied (save details: timeout)"; such a change is
    reported as a problem whatever observed says."""
    applied: dict[str, str] = {}
    problems: list[str] = []
    seen_ids = observed.get("video_ids")
    for name in spec.requested:
        if name in errors:
            problems.append(f"{name} {errors[name]}")
        elif name == "name":
            seen = observed.get("name")
            if seen is not None and collapse_spaces(seen) == spec.name:
                applied["name"] = spec.name
            else:
                problems.append(f"name not applied: Studio shows '{seen}', expected '{spec.name}'")
        elif name == "description":
            seen = observed.get("description")
            if seen is not None and collapse_spaces(seen) == collapse_spaces(spec.description):
                applied["description"] = f"{len(spec.description)} characters" if spec.description else "cleared"
            else:
                shown = "nothing" if seen is None else f"'{_shorten(seen)}'"
                problems.append(f"description not applied: Studio shows {shown}, expected '{_shorten(spec.description)}'")
        elif name == "visibility":
            seen = observed.get("visibility")
            if seen == spec.visibility:
                applied["visibility"] = spec.visibility
            else:
                problems.append(f"visibility not applied: Studio shows {seen}, expected {spec.visibility}")
        elif name == "add videos":
            missing = [v for v in spec.add_video_ids if seen_ids is None or v not in seen_ids]
            if missing:
                problems.append(f"add videos not applied: not in the playlist: {', '.join(missing)}")
            else:
                applied["videos added"] = ", ".join(spec.add_video_ids)
        elif name == "remove videos":
            still = [v for v in spec.remove_video_ids if seen_ids is None or v in seen_ids]
            if still:
                problems.append(f"remove videos not applied: still in the playlist: {', '.join(still)}")
            else:
                applied["videos removed"] = ", ".join(spec.remove_video_ids)
        elif name == "video order":
            if seen_ids is not None and list(seen_ids) == list(spec.video_order):
                applied["video order"] = f"{len(spec.video_order)} videos, manually sorted"
            else:
                shown = "no videos" if seen_ids is None else ", ".join(seen_ids)
                problems.append(f"video order not applied: the playlist shows {shown}, expected {', '.join(spec.video_order)}")
    membership_reported = any(p.startswith(("add videos", "remove videos")) for p in problems)
    if seen_ids is not None and spec.video_order is None and not membership_reported:
        expected = set(final_membership(spec, before))
        if set(seen_ids) != expected and ({"add videos", "remove videos"} & set(spec.requested)):
            unexpected = sorted(set(seen_ids) - expected)
            lost = sorted(expected - set(seen_ids))
            if unexpected:
                problems.append(f"the playlist holds videos that were not planned: {', '.join(unexpected)}")
            if lost:
                problems.append(f"the playlist lacks videos that were planned: {', '.join(lost)}")
    return applied, problems


def edit_status(applied: Mapping[str, str], problems: list[str], touched: bool) -> OutcomeStatus:
    """done: every requested change reads back as asked (each yields an applied entry or a
    problem). needs_attention: the playlist may have changed, but not every change did.
    failed: nothing on the playlist was changed."""
    if not problems:
        return "done"
    return "needs_attention" if touched or applied else "failed"


def format_edit_outcome(spec: PlaylistEditSpec, before: PlaylistInfo | None, outcome: ChangeOutcome) -> str:
    headline = {
        "done": "Playlist edited",
        "needs_attention": "Playlist edit needs attention" if outcome.changed else "Playlist not edited; needs attention",
        "failed": "Playlist not edited",
    }[outcome.status]
    lines = [f"{headline} (status: {outcome.status})"]
    if before is not None:
        lines.append(f"Playlist: {playlist_url(before.playlist_id)} ({before.name})")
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
        lines.append("The playlist exists and part of the edit may have applied; fix what is listed in YouTube Studio.")
    return "\n".join(lines)


def format_delete_outcome(spec: PlaylistDeleteSpec, info: PlaylistInfo | None, outcome: ChangeOutcome) -> str:
    headline = {
        "done": "Playlist deleted",
        "needs_attention": "Playlist delete needs attention" if outcome.changed else "Playlist not deleted; needs attention",
        "failed": "Playlist not deleted",
    }[outcome.status]
    lines = [f"{headline} (status: {outcome.status})"]
    if info is not None:
        lines.append(f"Playlist: {info.name} ({info.playlist_id})")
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
        lines.append("The delete was confirmed in Studio; check the channel's Playlists in Studio before trying again.")
    return "\n".join(lines)
