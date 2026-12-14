"""Edit or delete an existing playlist through YouTube Studio, in the channel's browser profile.

Where each thing is done:
  - which playlists the channel has, their ids, names and visibility: Studio's Playlists
    list (it holds only the channel's own, which is what refuses foreign ids and names);
  - name, description, visibility and the default video order: the playlist's Studio
    edit page, saved together;
  - adding a video: the video's own edit page, whose Playlists picker ticks the playlist
    (the same steps create_yt_playlist uses);
  - removing a video and moving it to the top or bottom: the playlist's youtube.com page,
    where the owner's menu on each video offers "Remove from <playlist>", "Move to top"
    and "Move to bottom" while the playlist is manually sorted;
  - deleting the playlist: the edit page's Options > Delete. Its videos are never touched.
Afterwards every change is read back from fresh pages.

As in studio.py, each step has a name, and a failure leaves a screenshot and the page's
visible text behind.
"""

from datetime import datetime
from typing import Callable

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..logger import get_logger
from . import session
from .backend import ChangeOutcome
from .config import Channel, UploadConfig
from .edit import collapse_spaces
from .playlist import VideoFacts
from .playlist_manage import (
    PlaylistDeleteSpec,
    PlaylistEditPreview,
    PlaylistEditSpec,
    PlaylistInfo,
    PlaylistRow,
    PlaylistVideo,
    edit_problems,
    edit_status,
    final_membership,
    judge_playlist_edit,
    reorder_moves,
    resolve_playlist,
)
from .studio import (
    StepFailed,
    StillChecking,
    dismiss_still_checking,
    read_edit_page,
    save_evidence,
    visibility_word,
    wait_until_saved,
)
from .studio_playlist import (
    close_picker,
    first_line,
    open_edit_page,
    open_picker,
    read_matching_names,
    read_playlist_entries,
    read_video_facts,
    save_edit_page,
    studio_page,
    tick,
)
from .studio_video_delete import read_watch_page, video_exists

logger = get_logger(__name__)

_TITLE_BOX = "#title-textarea #textbox"
_DESCRIPTION_BOX = "#description-textarea #textbox"
_VISIBILITY_TRIGGER = "ytcp-playlist-metadata-visibility #menu-button"
_SORT_TRIGGER = "ytcp-playlist-metadata-sorting #menu-button"
_SAVE_BUTTON = "#save"
_OVERFLOW_BUTTON = "#playlist-overflow-menu #overflow-menu-button"
_DELETE_ITEM = "tp-yt-paper-item[test-id='DELETE_FOREVER']"
_DELETE_DIALOG = "tp-yt-paper-dialog:visible:has(#confirm-button)"
_MANUAL_ORDER = "Manually sorted"
_DETAILS_CHANGES = ("name", "description", "visibility")
_VIDEO_CHANGES = ("add videos", "remove videos", "video order")
_SETTLE_MS = 3_000
_SETTLE_POLLS = 4
_SAVE_POLLS = 15
_ROW_SCROLLS = 40
_LIST_PAGES = 100
_MENU_TRIES = 15
_MENU_WAIT_MS = 2_000
_MENU_CLICK_MS = 3_000

_ROWS_JS = """() => [...document.querySelectorAll('ytcp-playlist-row')].map(row => {
    const link = row.querySelector('#playlist-title-link');
    const match = link && (link.getAttribute('href') || '').match(/\\/playlist\\/([A-Za-z0-9_-]+)\\/edit/);
    const size = row.querySelector('.ytcpPlaylistThumbnailPlaylistSize');
    const visibility = row.querySelector('.visibility-cell');
    return {
        id: match ? match[1] : null,
        name: link ? link.innerText.trim() : '',
        visibility: visibility ? visibility.innerText : '',
        count: size && /^\\d+$/.test(size.innerText.trim()) ? parseInt(size.innerText.trim()) : null,
    };
})"""


class NoPlaylists(StepFailed):
    """Studio's Playlists list shows no playlist rows."""


def edit_page_url(playlist_id: str) -> str:
    return f"https://studio.youtube.com/playlist/{playlist_id}/edit"


# -- reading --------------------------------------------------------------------------


def read_channel_playlists(page, channel: Channel) -> list[PlaylistRow]:
    """The channel's own playlists from Studio's Playlists list, page by page (it shows ten at a time)."""
    page.goto(f"https://studio.youtube.com/channel/{channel.channel_id}/content/playlists")
    session.skip_unsupported_notice(page)
    try:
        page.locator("ytcp-playlist-row").first.wait_for(state="visible")
    except Exception:
        raise NoPlaylists("Studio's Playlists list shows no playlists") from None
    rows: list[PlaylistRow] = []
    for _ in range(_LIST_PAGES):
        page.wait_for_timeout(1000)
        shown = [r for r in page.evaluate(_ROWS_JS) if r["id"]]
        rows += [PlaylistRow(r["id"], r["name"], visibility_word(r["visibility"]), r["count"]) for r in shown]
        after = page.locator("ytcp-table-footer #navigate-after")
        if not shown or not after.count() or after.first.get_attribute("disabled") is not None:
            return rows
        after.first.click()
        page.wait_for_function(
            """(first) => { const link = document.querySelector('ytcp-playlist-row #playlist-title-link');
                            return link && link.getAttribute('href') !== first; }""",
            arg=f"/playlist/{shown[0]['id']}/edit",
        )
    raise StepFailed("Studio's Playlists list has more pages than were read")


def read_playlist_settings(page, playlist_id: str) -> dict:
    """Name, description, visibility and default video order from the playlist's Studio edit page."""
    page.goto(edit_page_url(playlist_id))
    session.skip_unsupported_notice(page)
    page.locator(_TITLE_BOX).first.wait_for(state="visible")
    page.locator(_VISIBILITY_TRIGGER).first.wait_for(state="visible")
    page.wait_for_timeout(2000)
    visibility = page.locator(_VISIBILITY_TRIGGER).first.inner_text()
    sort = page.locator(_SORT_TRIGGER).first.inner_text()
    return {
        "name": page.locator(_TITLE_BOX).first.inner_text().strip(),
        "description": page.locator(_DESCRIPTION_BOX).first.inner_text(),
        "visibility": visibility_word(visibility.replace("Visibility", "")),
        "sort": collapse_spaces(sort.replace("Default video order", "")),
    }


def read_info(page, channel: Channel, ref: str) -> tuple[list[PlaylistRow], PlaylistInfo | None, str | None]:
    """(the channel's playlists, the one `ref` names as it is now, why there is none)."""
    rows = read_channel_playlists(page, channel)
    row, problem = resolve_playlist(ref, rows, channel)
    if row is None:
        return rows, None, problem
    settings = read_playlist_settings(page, row.playlist_id)
    entries = read_playlist_entries(page, row.playlist_id, row.count or 0) if row.count != 0 else []
    info = PlaylistInfo(
        playlist_id=row.playlist_id,
        name=settings["name"],
        visibility=settings["visibility"],
        description=settings["description"],
        sort=settings["sort"],
        videos=tuple(PlaylistVideo(v, t) for v, t in entries),
    )
    if row.count is not None and row.count != len(entries):
        logger.warning(f"playlist {row.playlist_id}: Studio counts {row.count} videos, its page lists {len(entries)}")
    return rows, info, None


def _fail_preview(page, config: UploadConfig, step: str, error: Exception, now) -> tuple[str, list[str]]:
    evidence = save_evidence(page, config.failures_dir, step, now())
    return f"could not read the playlist ({first_line(error)})", evidence


# -- previews -------------------------------------------------------------------------


def preview_edit(
    spec: PlaylistEditSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now
) -> PlaylistEditPreview:
    """The playlist as it is now and what would stop the edit. Changes nothing."""
    with studio_page(spec, config) as page:
        try:
            rows, before, problem = read_info(page, spec.channel, spec.playlist)
            if before is None:
                return PlaylistEditPreview(None, [], [problem])
            facts = [read_video_facts(page, v) for v in spec.add_video_ids]
        except Exception as error:
            reason, evidence = _fail_preview(page, config, "playlist edit read playlist", error, now)
            return PlaylistEditPreview(None, [], [f"{reason}; nothing was changed (evidence: {', '.join(evidence)})"])
    return PlaylistEditPreview(before, facts, edit_problems(spec, before, rows, facts))


def preview_delete(
    spec: PlaylistDeleteSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now
) -> tuple[PlaylistInfo | None, list[str]]:
    """(the playlist as it is now, problems). Deletes nothing."""
    with studio_page(spec, config) as page:
        try:
            _, info, problem = read_info(page, spec.channel, spec.playlist)
        except Exception as error:
            reason, evidence = _fail_preview(page, config, "playlist delete read playlist", error, now)
            return None, [f"{reason}; nothing was deleted (evidence: {', '.join(evidence)})"]
    return info, [problem] if problem else []


# -- editing --------------------------------------------------------------------------


def edit(
    spec: PlaylistEditSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now
) -> tuple[PlaylistInfo | None, ChangeOutcome]:
    """(the playlist as it was, the outcome). Re-checks the request against the playlist
    as it is now, makes each change, then reads every one back."""
    with studio_page(spec, config) as page:
        try:
            rows, before, problem = read_info(page, spec.channel, spec.playlist)
            if before is None:
                return None, ChangeOutcome(status="failed", problems=[problem])
            facts = [read_video_facts(page, v) for v in spec.add_video_ids]
        except Exception as error:
            reason, evidence = _fail_preview(page, config, "playlist edit read playlist", error, now)
            return None, ChangeOutcome(status="failed", problems=[f"{reason}; nothing was changed"], evidence=evidence)
        problems = edit_problems(spec, before, rows, facts)
        if problems:
            return before, ChangeOutcome(status="failed", problems=problems)
        return before, PlaylistEditor(config, spec, before, now).run(page)


class PlaylistEditor:
    """One playlist edit, run against a Playwright page of the channel's profile."""

    def __init__(self, config: UploadConfig, spec: PlaylistEditSpec, before: PlaylistInfo, now):
        self.config = config
        self.spec = spec
        self.before = before
        self.now = now
        self.touched = False  # True once a click that can change the playlist was made
        self.errors: dict[str, str] = {}
        self.evidence: list[str] = []
        self._step = "start"

    def run(self, page) -> ChangeOutcome:
        requested = self.spec.requested
        self._group(page, [n for n in requested if n == "add videos"], self._add_videos)
        self._group(page, [n for n in requested if n == "remove videos"], self._remove_videos)
        details = [n for n in requested if n in _DETAILS_CHANGES or n == "video order"]
        self._group(page, details, self._edit_details)
        if "video order" in requested and "video order" not in self.errors:
            if {"add videos", "remove videos"} & set(self.errors):
                self.errors["video order"] = "not applied (the playlist's videos could not all be added or removed first)"
            else:
                self._group(page, ["video order"], self._reorder)
        return self._read_back(page)

    def _group(self, page, fields: list[str], run: Callable) -> None:
        """Run one group of steps; a failure is recorded against each of its fields, as
        'not applied' if it came before any click of this group that can change the playlist."""
        if not fields:
            return
        touched_before, self.touched = self.touched, False
        self._step = "start"
        try:
            run(page)
        except Exception as error:
            reason = f"{self._step}: {first_line(error)}"
            logger.warning(f"edit of playlist {self.before.playlist_id}: {reason}")
            self.evidence += save_evidence(page, self.config.failures_dir, f"playlist edit {self._step}", self.now())
            verdict = "may not have applied" if self.touched else "not applied"
            for name in fields:
                self.errors.setdefault(name, f"{verdict} ({reason})")
        finally:
            self.touched = self.touched or touched_before

    def _at(self, step: str) -> None:
        self._step = step
        logger.info(f"edit playlist {self.before.playlist_id}: {step}")

    # -- membership ---------------------------------------------------------------

    def _add_videos(self, page) -> None:
        for video_id in self.spec.add_video_ids:
            self._at(f"open video {video_id}")
            open_edit_page(page, video_id)
            read_edit_page(page)
            self._at(f"open the Playlists picker of {video_id}")
            picker = open_picker(page)
            self._at(f"tick '{self.before.name}' for {video_id}")
            tick(page, picker, self.before.name)
            close_picker(picker)
            self._at(f"save video {video_id}")
            self.touched = True
            save_edit_page(page)

    def _open_playlist_page(self, page) -> None:
        page.goto(f"https://www.youtube.com/playlist?list={self.before.playlist_id}")
        page.locator("ytd-playlist-video-renderer").first.wait_for(state="visible")

    def _video_row(self, page, video_id: str):
        """The video's row on the playlist page, scrolling to load more rows when needed."""
        row = page.locator("ytd-playlist-video-renderer").filter(has=page.locator(f"a#video-title[href*='v={video_id}']"))
        for _ in range(_ROW_SCROLLS):
            if row.count():
                row.first.scroll_into_view_if_needed()
                return row.first
            page.mouse.wheel(0, 20_000)
            page.wait_for_timeout(1000)
        raise StepFailed(f"video {video_id} is not in the playlist page's list")

    def _row_menu(self, page, video_id: str, label: str) -> None:
        row = self._video_row(page, video_id)
        row.hover()
        row.locator("ytd-menu-renderer yt-icon-button button, #menu button").first.click()
        item = page.locator("ytd-menu-service-item-renderer:visible, yt-list-item-view-model:visible").filter(has_text=label).first
        try:
            item.wait_for(state="visible")
        except Exception:
            raise StepFailed(f"the video's menu has no '{label}' (is the playlist sorted manually?)") from None
        self.touched = True
        item.click()
        page.wait_for_timeout(2000)

    def _remove_videos(self, page) -> None:
        self._at("open the playlist page")
        self._open_playlist_page(page)
        for video_id in self.spec.remove_video_ids:
            self._at(f"remove {video_id}")
            self._row_menu(page, video_id, "Remove from")

    def _reorder(self, page) -> None:
        target = list(self.spec.video_order)
        self._at("read the playlist's current order")
        current = [v for v, _ in read_playlist_entries(page, self.before.playlist_id, len(target))]
        if sorted(current) != sorted(target):
            raise StepFailed(f"the playlist holds {', '.join(current)}; video_order names {', '.join(target)}")
        for video_id, where in reorder_moves(current, target):
            self._at(f"move {video_id} to the {where}")
            self._row_menu(page, video_id, f"Move to {where}")

    # -- the edit page ----------------------------------------------------------------

    def _replace_text(self, page, selector: str, text: str) -> None:
        page.locator(selector).first.click()
        page.keyboard.press("Meta+A")
        if text:
            page.keyboard.type(text)
        else:
            page.keyboard.press("Backspace")

    def _choose(self, page, trigger: str, item, expect: str) -> None:
        """Open one of the edit page's dropdowns, pick the item, check what the dropdown then shows."""
        page.locator(trigger).first.click()
        item.click()
        page.wait_for_timeout(300)
        shown = page.locator(trigger).first.inner_text()
        if expect not in shown:
            raise StepFailed(f"the dropdown shows '{collapse_spaces(shown)}', expected {expect}")

    def _edit_details(self, page) -> None:
        self._at("open the playlist's edit page")
        page.goto(edit_page_url(self.before.playlist_id))
        session.skip_unsupported_notice(page)
        page.locator(_TITLE_BOX).first.wait_for(state="visible")
        page.locator(_VISIBILITY_TRIGGER).first.wait_for(state="visible")
        page.wait_for_timeout(2000)
        spec = self.spec
        if spec.name is not None:
            self._at("set name")
            self._replace_text(page, _TITLE_BOX, spec.name)
        if spec.description is not None:
            self._at("set description")
            self._replace_text(page, _DESCRIPTION_BOX, spec.description)
        if spec.visibility is not None:
            self._at("set visibility")
            self._choose(page, _VISIBILITY_TRIGGER,
                         page.locator(f"#visibility-menu tp-yt-paper-item[test-id='{spec.visibility.upper()}']"),
                         spec.visibility.capitalize())
        if spec.video_order is not None and _MANUAL_ORDER not in page.locator(_SORT_TRIGGER).first.inner_text():
            self._at("set the default video order to manual")
            self._choose(page, _SORT_TRIGGER,
                         page.locator("#sorting-menu tp-yt-paper-item").filter(has_text=_MANUAL_ORDER), _MANUAL_ORDER)
        self._at("save the playlist's details")
        save = page.locator(_SAVE_BUTTON).first
        try:
            page.wait_for_function("(el) => !el.hasAttribute('disabled')", arg=save.element_handle(), timeout=5_000)
        except Exception:
            return  # Studio saw no change: the playlist already shows these values
        self.touched = True
        save.click()
        # The button is disabled again at once, and Studio takes several seconds to commit;
        # leaving the page before it has can lose the save, so wait until a fresh page shows it.
        try:
            wait_until_saved(page, f"() => document.querySelector('{_SAVE_BUTTON}')?.hasAttribute('disabled') ?? true", 30_000)
        except StillChecking:
            dismiss_still_checking(page)  # 'Got it': nothing was saved
            raise
        self._at("wait for the saved details to show")
        self._wait_details_saved(page)

    def _details_differences(self, settings: dict) -> list[str]:
        spec = self.spec
        found = []
        if spec.name is not None and collapse_spaces(settings["name"]) != spec.name:
            found.append("name")
        if spec.description is not None and collapse_spaces(settings["description"]) != collapse_spaces(spec.description):
            found.append("description")
        if spec.visibility is not None and settings["visibility"] != spec.visibility:
            found.append("visibility")
        if spec.video_order is not None and _MANUAL_ORDER not in settings["sort"]:
            found.append("default video order")
        return found

    def _wait_details_saved(self, page) -> None:
        check = page.context.new_page()
        check.set_default_timeout(30_000)
        try:
            for _ in range(_SAVE_POLLS):
                check.wait_for_timeout(_SETTLE_MS)
                differing = self._details_differences(read_playlist_settings(check, self.before.playlist_id))
                if not differing:
                    return
        finally:
            check.close()
        raise StepFailed(f"a fresh page still shows the old {', '.join(differing)} {_SAVE_POLLS * _SETTLE_MS // 1000}s after saving")

    # -- read back ----------------------------------------------------------------

    def _read_back(self, page) -> ChangeOutcome:
        playlist_id = self.before.playlist_id
        pending = [n for n in self.spec.requested if n not in self.errors]
        observed: dict = {}
        if pending:
            check = page.context.new_page()
            check.set_default_timeout(30_000)
            self._step = "read back"
            try:
                for _ in range(_SETTLE_POLLS):
                    observed = {}
                    if set(pending) & set(_DETAILS_CHANGES):
                        observed.update(read_playlist_settings(check, playlist_id))
                    if set(pending) & set(_VIDEO_CHANGES):
                        wanted = len(self.spec.video_order or final_membership(self.spec, self.before))
                        entries = read_playlist_entries(check, playlist_id, wanted)
                        observed["video_ids"] = [v for v, _ in entries]
                    _, problems = judge_playlist_edit(self.spec, self.before, observed, self.errors)
                    if not problems:
                        break
                    check.wait_for_timeout(_SETTLE_MS)
            except Exception as error:
                reason = f"saved, but the read-back failed: {first_line(error)}"
                self.evidence += save_evidence(check, self.config.failures_dir, "playlist edit read back", self.now())
                observed = {}
                for name in pending:
                    self.errors.setdefault(name, f"may not have applied ({reason})")
            finally:
                check.close()
        applied, problems = judge_playlist_edit(self.spec, self.before, observed, self.errors)
        return ChangeOutcome(
            status=edit_status(applied, problems, self.touched),
            changed=self.touched,
            applied=applied,
            problems=problems,
            evidence=list(self.evidence),
        )


# -- deleting ------------------------------------------------------------------------


def delete(
    spec: PlaylistDeleteSpec, config: UploadConfig, now: Callable[[], datetime] = datetime.now
) -> tuple[PlaylistInfo | None, ChangeOutcome]:
    """(the playlist as it was, the outcome). Deletes the playlist, never its videos, then
    checks it is gone from the channel's list and every video it held still exists."""
    with studio_page(spec, config) as page:
        return _delete_steps(page, spec, config, now)


def _delete_steps(page, spec: PlaylistDeleteSpec, config: UploadConfig, now) -> tuple[PlaylistInfo | None, ChangeOutcome]:
    changed = False
    info: PlaylistInfo | None = None
    step = "read the playlist"
    try:
        _, info, problem = read_info(page, spec.channel, spec.playlist)
        if info is None:
            return None, ChangeOutcome(status="failed", problems=[problem])

        step = "open the playlist's edit page"
        page.goto(edit_page_url(info.playlist_id))
        session.skip_unsupported_notice(page)
        page.locator(_TITLE_BOX).first.wait_for(state="visible")
        step = "choose Delete"
        _choose_delete(page)
        dialog = page.locator(_DELETE_DIALOG).first
        dialog.wait_for(state="visible")
        step = "check the delete dialog names the playlist"
        if collapse_spaces(info.name) not in collapse_spaces(dialog.inner_text()):
            raise StepFailed(f"the delete dialog does not show the name '{info.name}'; nothing was deleted")
        step = "confirm the delete"
        changed = True  # from the click on, the playlist may be gone
        dialog.locator("#confirm-button").click()
        dialog.wait_for(state="hidden")

        step = "check the playlist is gone"
        gone = False
        for _ in range(_SETTLE_POLLS):
            page.wait_for_timeout(_SETTLE_MS)
            if not _still_listed(page, spec.channel, info):
                gone = True
                break
        step = "check the videos remain"
        missing = [] if not gone else _missing_videos(page, info)
    except Exception as error:
        evidence = save_evidence(page, config.failures_dir, f"playlist delete {step}", now())
        reason = f"{step}: {first_line(error)}"
        logger.warning(f"delete of playlist {spec.playlist}: {reason}")
        return info, ChangeOutcome(status="needs_attention" if changed else "failed", changed=changed,
                                   problems=[reason], evidence=evidence)
    if not gone:
        return info, ChangeOutcome(
            status="needs_attention", changed=True,
            problems=[f"delete confirmed in Studio, but the playlist '{info.name}' still shows in the channel's Playlists"],
        )
    applied = {"deleted": f"'{info.name}' ({info.playlist_id})"}
    checked = [v for v in info.videos if not _unavailable(v)]
    applied["videos still on YouTube"] = f"{len(checked) - len(missing)} of {len(checked)} checked"
    if missing:
        return info, ChangeOutcome(
            status="needs_attention", changed=True, applied=applied,
            problems=[f"the playlist is gone, but these of its videos no longer show on YouTube: {', '.join(missing)}"],
        )
    return info, ChangeOutcome(status="done", changed=True, applied=applied)


def _still_listed(page, channel: Channel, info: PlaylistInfo) -> bool:
    """Whether the playlist still shows in the channel's Playlists. When that list shows no
    rows at all, only the video Playlists picker saying "No playlists available" counts as
    the playlist being gone: an empty list can also be a slow or failed load."""
    try:
        return any(r.playlist_id == info.playlist_id for r in read_channel_playlists(page, channel))
    except NoPlaylists:
        video = next((v.video_id for v in info.videos if not _unavailable(v)), None)
        return video is None or bool(read_matching_names(page, video, info.name))


def _choose_delete(page) -> None:
    """Open the Options menu and click Delete. Studio can show the item greyed out for a while
    after the playlist was edited (a click on it then waits in vain), so use a short click
    timeout and reopen the menu until the click lands."""
    for _ in range(_MENU_TRIES):
        page.locator(_OVERFLOW_BUTTON).first.click()
        try:
            page.locator(_DELETE_ITEM).click(timeout=_MENU_CLICK_MS)
            return
        except PlaywrightTimeout:
            page.keyboard.press("Escape")
            page.wait_for_timeout(_MENU_WAIT_MS)
    raise StepFailed("the Options menu's Delete stayed disabled")


def _unavailable(video: PlaylistVideo) -> bool:
    """YouTube lists a video it cannot show as '[Private video]' or '[Deleted video]'."""
    return video.title.startswith("[")


def _missing_videos(page, info: PlaylistInfo) -> list[str]:
    """Ids of the playlist's videos whose watch page no longer shows a video. A video the
    playlist already listed as unavailable cannot be told apart, so it is not checked."""
    return [v.video_id for v in info.videos if not _unavailable(v) and not video_exists(read_watch_page(page, v.video_id))]
