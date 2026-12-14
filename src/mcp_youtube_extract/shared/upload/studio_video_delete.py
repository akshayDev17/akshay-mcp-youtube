"""Delete a video through YouTube Studio, in the channel's browser profile.

A video's own watch page tells whose it is and how many views it has (YouTube embeds
the owner's channel id in it, for private videos too, when the owner is signed in);
its Studio edit page tells its visibility. The delete itself is the edit page's
Options > Delete, whose dialog shows the video's title and needs its "I understand"
checkbox. Afterwards the watch page must show the video unavailable.

As in studio.py, each step has a name, and a failure leaves a screenshot and the page's
visible text behind.
"""

from datetime import datetime
from typing import Callable

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..logger import get_logger
from .backend import ChangeOutcome
from .config import UploadConfig
from .edit import collapse_spaces
from .studio import StepFailed, read_edit_page, save_evidence
from .studio_playlist import first_line, open_edit_page, studio_page
from .video_delete import VideoDeleteSpec, VideoDetails, describe_video, ownership_problems

logger = get_logger(__name__)

_OVERFLOW_BUTTON = "#overflow-menu-button"
_DELETE_ITEM = "tp-yt-paper-item[test-id='VIDEO_DELETE']"
_DELETE_DIALOG = "tp-yt-paper-dialog:has(#confirm-checkbox)"
_ENABLE_TIMEOUT_MS = 5_000
_TICK_TRIES = 3
_DIALOG_SETTLE_MS = 1_000
_REQUEST_TIMEOUT_MS = 20_000
_GONE_POLL_MS = 5_000
_GONE_POLLS = 6

_WATCH_JS = """() => {
    const r = window.ytInitialPlayerResponse;
    if (!r) return null;
    const d = r.videoDetails;
    return {
        details: d ? {channelId: d.channelId, title: d.title, views: d.viewCount} : null,
        status: r.playabilityStatus ? r.playabilityStatus.status : null,
    };
}"""


def _tick(page, checkbox) -> None:
    """Tick the dialog's checkbox and wait until it shows ticked; the dialog ignores a click
    made while it is still opening, so retry once a click has had time to land."""
    for _ in range(_TICK_TRIES):
        checkbox.click()
        try:
            page.wait_for_function(
                "(el) => el.hasAttribute('checked')", arg=checkbox.element_handle(), timeout=_ENABLE_TIMEOUT_MS
            )
            return
        except Exception:
            continue
    raise StepFailed("the delete dialog's confirmation checkbox did not tick")


def read_watch_page(page, video_id: str) -> dict | None:
    """What the video's watch page embeds: {"details": {channelId, title, views} | None,
    "status": playability status}, or None when the page carries no player response."""
    page.goto(f"https://www.youtube.com/watch?v={video_id}")
    try:
        page.wait_for_function("() => !!window.ytInitialPlayerResponse", timeout=15_000)
    except Exception:
        return None
    watch = page.evaluate(_WATCH_JS)
    page.goto("about:blank")  # leave before the player plays: reading must not add a view
    return watch


def video_is_gone(watch: dict | None) -> bool:
    """True only when YouTube shows the video unavailable: a player response without video details."""
    return watch is not None and watch["details"] is None and watch["status"] not in (None, "OK")


def video_exists(watch: dict | None) -> bool:
    return watch is not None and watch["details"] is not None


def read_video_details(page, spec: VideoDeleteSpec) -> VideoDetails:
    """Title, owner and views from the watch page, visibility from the Studio edit page."""
    watch = read_watch_page(page, spec.video_id)
    if watch is None or watch["details"] is None:
        return VideoDetails(spec.video_id, problem=(
            f"YouTube shows no video with id {spec.video_id} to this channel's session; check the id"
        ))
    shown = watch["details"]
    views = int(shown["views"]) if str(shown.get("views") or "").isdigit() else None
    details = VideoDetails(spec.video_id, title=shown["title"], views=views, channel_id=shown["channelId"])
    if shown["channelId"] != spec.channel.channel_id:
        return details  # not this channel's: the caller refuses, no need to open Studio
    open_edit_page(page, spec.video_id)
    try:
        _, visibility, _ = read_edit_page(page)
    except Exception as error:
        return VideoDetails(**{**details.__dict__, "problem": (
            f"Studio could not open video {spec.video_id} for channel '{spec.channel.name}' ({first_line(error)})"
        )})
    return VideoDetails(**{**details.__dict__, "visibility": visibility})


def preview(
    spec: VideoDeleteSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now
) -> tuple[VideoDetails, list[str]]:
    """(what Studio shows for the video, problems). Deletes nothing."""
    with studio_page(spec, config) as page:
        try:
            details = read_video_details(page, spec)
        except Exception as error:
            evidence = save_evidence(page, config.failures_dir, "video delete read video", now())
            details = VideoDetails(spec.video_id, problem=f"could not read the video: {first_line(error)} (evidence: {', '.join(evidence)})")
    return details, ownership_problems(spec, details)


def delete(spec: VideoDeleteSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now) -> ChangeOutcome:
    """Re-check the video belongs to the channel, delete it from its edit page, and check it is gone."""
    with studio_page(spec, config) as page:
        return _delete_steps(page, spec, config, now)


def _delete_steps(page, spec: VideoDeleteSpec, config: UploadConfig, now) -> ChangeOutcome:
    changed = False
    step = "read the video"
    try:
        details = read_video_details(page, spec)
        problems = ownership_problems(spec, details)
        if problems:
            return ChangeOutcome(status="failed", problems=problems)

        step = "open the video's Details page"
        open_edit_page(page, spec.video_id)
        read_edit_page(page)
        step = "open the Options menu"
        page.locator(_OVERFLOW_BUTTON).first.click()
        step = "choose Delete"
        page.locator(_DELETE_ITEM).click()
        dialog = page.locator(_DELETE_DIALOG).first
        dialog.wait_for(state="visible")
        step = "check the delete dialog names the video"
        shown = dialog.inner_text()
        if collapse_spaces(details.title) not in collapse_spaces(shown):
            raise StepFailed(f"the delete dialog does not show the title '{details.title}'; nothing was deleted")
        step = "confirm the delete"
        checkbox = dialog.locator("#confirm-checkbox")
        _tick(page, checkbox)
        confirm = dialog.locator("#confirm-button")
        # The button looks enabled before it responds: a click straight after the tick closes the
        # dialog without deleting, so give it a moment, and watch for the request the click sends.
        page.wait_for_timeout(_DIALOG_SETTLE_MS)
        changed = True  # from the click on, the video may be gone
        try:
            with page.expect_response(lambda r: "/youtubei/v1/video/delete" in r.url, timeout=_REQUEST_TIMEOUT_MS) as sent:
                confirm.click()
            request_sent = sent.value.ok
        except PlaywrightTimeout:
            request_sent = False
        dialog.wait_for(state="hidden")

        step = "check the video is gone"
        gone = False
        for _ in range(_GONE_POLLS):
            if video_is_gone(read_watch_page(page, spec.video_id)):
                gone = True
                break
            page.wait_for_timeout(_GONE_POLL_MS)
    except Exception as error:
        evidence = save_evidence(page, config.failures_dir, f"video delete {step}", now())
        reason = f"{step}: {first_line(error)}"
        logger.warning(f"delete of {spec.video_id}: {reason}")
        return ChangeOutcome(status="needs_attention" if changed else "failed", changed=changed,
                             problems=[reason], evidence=evidence)
    if gone:
        return ChangeOutcome(status="done", changed=True, applied={"deleted": describe_video(details)})
    if not request_sent:
        return ChangeOutcome(
            status="needs_attention", changed=True,
            problems=[f"Studio sent no successful delete request and YouTube still shows {describe_video(details)}; "
                      "it was probably not deleted, so try again"],
        )
    return ChangeOutcome(
        status="needs_attention", changed=True,
        problems=[f"delete confirmed in Studio, but YouTube still shows {describe_video(details)}; it can take a few minutes to disappear"],
    )
