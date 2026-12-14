"""Upload through YouTube Studio's own upload dialog, in the channel's browser profile.

Each step is a small method with a name, so a failure says which step broke and
leaves a screenshot and the page's visible text behind. Studio's markup changes
without notice; that evidence is how breakage gets diagnosed.
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..logger import get_logger
from . import session
from .backend import UploadOutcome, failure_outcome
from .config import Channel, UploadConfig
from .media import describe, probe_video
from .spec import UploadSpec

logger = get_logger(__name__)

_STEP_TIMEOUT_MS = 30_000
_UPLOAD_BASE_MS = 120_000
_UPLOAD_PER_100MB_MS = 60_000
_LINK_ID = re.compile(r"(?:youtu\.be/|/shorts/|[?&]v=)([A-Za-z0-9_-]{11})")


def parse_video_link(href: str) -> tuple[str, bool]:
    """(video id, is_short) from the link Studio shows for a new upload."""
    match = _LINK_ID.search(href or "")
    if not match:
        raise ValueError(f"not a video link: {href}")
    return match.group(1), "/shorts/" in href


# Studio's "Video language" dropdown lists languages by name; these are the names it shows.
STUDIO_LANGUAGE_LABELS = {
    "en": "English",
    "en-US": "English (United States)",
    "en-GB": "English (United Kingdom)",
    "en-IN": "English (India)",
    "en-AU": "English (Australia)",
    "en-CA": "English (Canada)",
    "en-IE": "English (Ireland)",
    "hi": "Hindi",
    "bn": "Bengali",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "gu": "Gujarati",
    "pa": "Punjabi",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "ar": "Arabic",
    "ru": "Russian",
}


def studio_language_label(code: str) -> str:
    try:
        return STUDIO_LANGUAGE_LABELS[code]
    except KeyError:
        raise ValueError(f"language '{code}' has no known YouTube Studio name") from None


def normalise_spaces(text: str) -> str:
    """Studio writes times with a narrow no-break space ("7:37 PM"); compare as plain spaces."""
    return text.replace(" ", " ").replace("\xa0", " ")


def schedule_texts(publish_at: datetime) -> tuple[str, str]:
    """Picker values in the machine's local zone, with that zone's offset on the publish
    date itself (daylight saving included), not today's offset."""
    return picker_values(publish_at, None)


def picker_values(publish_at: datetime, tz) -> tuple[str, str]:
    """Date and time text as Studio's scheduler shows them, e.g. ("Nov 2, 2026", "6:00 PM")."""
    local = publish_at.astimezone(tz)
    hour = local.hour % 12 or 12
    return (
        f"{local.strftime('%b')} {local.day}, {local.year}",
        f"{hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}",
    )


def precheck(spec: UploadSpec) -> list[str]:
    """What Studio's upload dialog cannot do for this spec, found before anything uploads.

    The dialog sets only the video's spoken language ("Video language"), and adds
    captions in that same language; there is no separate title/description language.
    """
    problems = []
    for name in ("language", "audio_language", "captions_language"):
        try:
            studio_language_label(getattr(spec, name))
        except ValueError as error:
            problems.append(f"{name}: {error}")
    if spec.language != spec.audio_language:
        problems.append(
            f"title/description language '{spec.language}' differs from audio_language "
            f"'{spec.audio_language}'; Studio's upload dialog sets only the spoken language"
        )
    if spec.captions_path is not None and spec.captions_language != spec.audio_language:
        problems.append(
            f"captions_language '{spec.captions_language}' differs from audio_language "
            f"'{spec.audio_language}'; Studio adds captions in the video's spoken language"
        )
    return problems


def wanted_visibility(spec: UploadSpec) -> str:
    """The visibility the spec asks for, as a phrase: 'unlisted', or 'scheduled public at <time>'."""
    if spec.publish_at is not None:
        return f"scheduled public at {spec.publish_at.isoformat()}"
    return spec.visibility or "public"


def retry_advice(spec: UploadSpec) -> str:
    """How to finish the visibility later: edit_yt_video sets private, unlisted or public (and
    finishes a draft), but not a schedule."""
    if spec.publish_at is not None:
        return "set the schedule in Studio's Visibility dialog in a few minutes (edit_yt_video cannot schedule)"
    return f"call edit_yt_video with visibility='{spec.visibility or 'public'}' in a few minutes"


def visibility_problem(spec: UploadSpec, observed: dict, save_result: str | None = None) -> str | None:
    """Why the video does not have the requested visibility, in words that say what it has now
    and how to finish; None when it does. `save_result` is what the wizard's Save ended in."""
    seen = observed.get("visibility")
    wanted = wanted_visibility(spec)
    if save_result in (SAVED_PRIVATE, STUCK_DRAFT):
        now = "an unfinished draft" if seen == DRAFT or save_result == STUCK_DRAFT else "a private video"
        return (
            f"visibility not applied: Studio is still checking this video's content and would not "
            f"publish it as {wanted}; it is now {now} (never published, never click 'Publish anyway'); "
            f"{retry_advice(spec)}"
        )
    if seen == DRAFT:
        return (
            f"visibility not applied: the video is an unfinished draft, expected {wanted}; "
            f"Studio's upload was not completed; {retry_advice(spec)}, or open it in Studio and choose Edit draft"
        )
    if spec.publish_at is not None:
        seen_at = observed.get("publish_at")
        same_minute = seen_at is not None and seen_at.replace(second=0, microsecond=0) == spec.publish_at.replace(
            second=0, microsecond=0
        )
        if seen != "scheduled" or not same_minute:
            now = f"{seen}" + (f" at {seen_at.isoformat()}" if seen_at else "")
            return f"schedule is {now}, expected public at {spec.publish_at.isoformat()}"
    elif seen != spec.visibility:
        return f"visibility is {seen}, expected {spec.visibility}"
    return None


def compare_readback(spec: UploadSpec, observed: dict, save_result: str | None = None) -> list[str]:
    """One line per difference between the spec and what Studio shows after saving."""
    lines = []
    if observed.get("title") != spec.title:
        lines.append(f"title is '{observed.get('title')}', expected '{spec.title}'")
    problem = visibility_problem(spec, observed, save_result)
    if problem:
        lines.append(problem)
    if spec.captions_path is not None and spec.captions_language not in observed.get("caption_languages", []):
        lines.append(f"caption track '{spec.captions_language}' is missing")
    return lines


_SCHEDULE_TEXT = re.compile(r"([A-Z][a-z]{2} \d{1,2}, \d{4}),? (\d{1,2}:\d{2} [AP]M)")


def _parse_schedule(text: str) -> datetime | None:
    """Studio's local schedule text as an aware time, using the local zone's rules for
    that date."""
    match = _SCHEDULE_TEXT.search(normalise_spaces(text))
    if not match:
        return None
    try:
        local = datetime.strptime(f"{match.group(1)} {match.group(2)}", "%b %d, %Y %I:%M %p")
    except ValueError:
        return None
    return local.astimezone()


def upload_blocker(page_text: str) -> str | None:
    """A reason Studio will not accept this upload at all, read from the dialog's text."""
    if "daily upload limit reached" in page_text.lower():
        return (
            "YouTube's daily upload limit for this channel was reached; Studio offers a one-time "
            "verification to raise it, otherwise wait 24 hours"
        )
    return None


def _slug(step: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", step.lower()).strip("-")


def save_evidence(page, failures_dir: Path, step: str, now: datetime) -> list[str]:
    """Screenshot and visible text of the page at the failed step; returns the paths written."""
    failures_dir = Path(failures_dir)
    failures_dir.mkdir(parents=True, exist_ok=True)
    stem = failures_dir / f"{now.strftime('%Y%m%d-%H%M%S')}-{_slug(step)}"
    paths = []
    try:
        page.screenshot(path=str(stem.with_suffix(".png")))
        paths.append(str(stem.with_suffix(".png")))
    except Exception as error:
        logger.warning(f"could not screenshot step '{step}': {error}")
    try:
        text = page.evaluate("document.body ? document.body.innerText : ''")
    except Exception as error:
        text = f"<could not read the page: {error}>"
    stem.with_suffix(".txt").write_text(f"step: {step}\n\n{text}", encoding="utf-8")
    paths.append(str(stem.with_suffix(".txt")))
    return paths


class StepFailed(Exception):
    pass


# Studio's "We're still checking your content" dialog: it opens when a Save would publish a
# video whose content checks have not finished, and offers 'Publish anyway' and 'Got it'.
# Publishing early may get the video limited or removed, so only 'Got it' is ever clicked.
STILL_CHECKING_TEXT = "still checking your content"
STILL_CHECKING_ADVICE = (
    "Studio is still checking this video's content and did not publish it; "
    "retry in a few minutes (Studio says this usually takes a few minutes)"
)
_STILL_CHECKING_DIALOG = "tp-yt-paper-dialog, ytcp-dialog, [role=dialog]"
_SAVE_POLL_MS = 500


class StillChecking(StepFailed):
    """Studio showed the 'still checking your content' dialog instead of saving."""

    def __init__(self):
        super().__init__(STILL_CHECKING_ADVICE)


def still_checking_visible(page) -> bool:
    return page.get_by_text(STILL_CHECKING_TEXT).first.is_visible()


def raise_if_still_checking(page) -> None:
    if still_checking_visible(page):
        raise StillChecking()


def dismiss_still_checking(page) -> None:
    """Close the dialog with 'Got it'. Never 'Publish anyway': the video is left as it was."""
    dialog = page.locator(_STILL_CHECKING_DIALOG).filter(has_text=STILL_CHECKING_TEXT).first
    dialog.get_by_text("Got it", exact=True).click()
    dialog.wait_for(state="hidden")


# The upload wizard's Save (Publish, Schedule) button. Studio answers it with the dialog above
# while the video's checks run. Dismiss it ('Got it') and Save again every _CHECKING_RETRY_MS for
# up to _CHECKING_WINDOW_MS: checks usually finish in minutes, so a normal upload ends with the
# visibility asked for. When the window runs out, Save as private instead, so the video is a
# complete private video rather than an unfinished draft. 'Publish anyway' is never clicked.
SAVED = "saved"  # the wizard accepted the Save (the read-back is what proves it)
SAVED_PRIVATE = "private"  # checks outlasted the window: the video was saved as private instead
STUCK_DRAFT = "draft"  # not even the private Save closed the wizard: the video is an unfinished draft
_DONE_BUTTON = "#done-button"
_PRIVATE_RADIO = "tp-yt-paper-radio-button[name='PRIVATE']"
_SAVE_SETTLE_MS = 15_000
_CHECKING_RETRY_MS = 25_000
_CHECKING_WINDOW_MS = 8 * 60_000


def _settle_after_save(page) -> tuple[bool, int]:
    """(dialog came up, ms spent) after clicking Save. Ends at the dialog, or when the Save
    button is gone (the wizard closed); if neither shows in time the read-back judges."""
    spent = 0
    while spent < _SAVE_SETTLE_MS:
        if still_checking_visible(page):
            return True, spent
        if not page.locator(_DONE_BUTTON).first.is_visible():
            return False, spent
        page.wait_for_timeout(_SAVE_POLL_MS)
        spent += _SAVE_POLL_MS
    return False, spent


def save_wizard(page) -> str:
    """Click the Visibility step's Save and ride out 'still checking your content'.
    Returns SAVED, SAVED_PRIVATE or STUCK_DRAFT."""
    waited = 0
    while True:
        page.locator(_DONE_BUTTON).first.click()
        checking, spent = _settle_after_save(page)
        waited += spent
        if not checking:
            return SAVED
        dismiss_still_checking(page)
        logger.info(f"studio is still checking the video; saving again in {_CHECKING_RETRY_MS // 1000}s")
        if waited + _CHECKING_RETRY_MS > _CHECKING_WINDOW_MS:
            return _save_as_private(page)
        page.wait_for_timeout(_CHECKING_RETRY_MS)
        waited += _CHECKING_RETRY_MS


def _save_as_private(page) -> str:
    """Complete the wizard with Private, which publishes nothing and so is never questioned."""
    try:
        page.locator(_PRIVATE_RADIO).first.click()
        page.locator(_DONE_BUTTON).first.click()
        checking, _ = _settle_after_save(page)
        if checking:
            dismiss_still_checking(page)
            return STUCK_DRAFT
        return SAVED_PRIVATE
    except Exception as error:
        logger.warning(f"could not save the video as private: {error}")
        return STUCK_DRAFT


def wait_until_saved(page, saved_js: str, timeout_ms: int) -> None:
    """Wait until the page expression `saved_js` is true (Save is disabled again). Raises
    StillChecking if Studio's dialog appears first, as it does when the save would publish."""
    for _ in range(max(1, timeout_ms // _SAVE_POLL_MS)):
        raise_if_still_checking(page)
        if page.evaluate(saved_js):
            return
        page.wait_for_timeout(_SAVE_POLL_MS)
    raise StepFailed(f"Studio did not finish saving within {timeout_ms // 1000}s")


def visibility_word(text: str) -> str | None:
    """The visibility Studio's visibility block shows, as one lowercase word."""
    lowered = text.lower()
    return next((v for v in ("scheduled", "unlisted", "private", "public") if v in lowered), None)


VISIBILITY_BLOCK = "ytcp-video-metadata-visibility"
# A draft is an upload whose wizard was never finished. Its Video details page has no Visibility
# block, only this banner and an 'Edit draft' button that reopens the wizard.
DRAFT = "draft"
DRAFT_BANNER_TEXT = "This video is in a draft state"
EDIT_DRAFT_TEXT = "Edit draft"


def is_draft_page(page, timeout_ms: int = _STEP_TIMEOUT_MS) -> bool:
    """True when the open Video details page is a draft's. Waits for whichever of the draft
    banner and the Visibility block renders first."""
    banner = page.get_by_text(DRAFT_BANNER_TEXT).first
    page.locator(VISIBILITY_BLOCK).first.or_(banner).first.wait_for(state="visible", timeout=timeout_ms)
    return banner.is_visible()


def read_edit_page(page, timeout_ms: int = _STEP_TIMEOUT_MS) -> tuple[str, str | None, str]:
    """(title, visibility word, visibility block text) from an open video edit page. A draft has
    no visibility block: its visibility word is 'draft'."""
    title_box = page.locator("#title-textarea #textbox").first
    title_box.wait_for(state="visible", timeout=timeout_ms)
    if is_draft_page(page, timeout_ms):
        return title_box.inner_text().strip(), DRAFT, ""
    block = page.locator(VISIBILITY_BLOCK).first
    # The block renders its value after the title; wait for a visibility word.
    page.wait_for_function(
        """(el) => /public|private|unlisted|scheduled/i.test(el.innerText.replace(/^\\s*Visibility/i, ''))""",
        arg=block.element_handle(),
        timeout=timeout_ms,
    )
    visibility_text = block.inner_text()
    return title_box.inner_text().strip(), visibility_word(visibility_text), visibility_text


class StudioBackend:
    _save_result: str | None = None  # what the wizard's Save ended in (SAVED, SAVED_PRIVATE, STUCK_DRAFT)
    _observed: dict = {}  # what the read-back saw

    def __init__(self, config: UploadConfig, *, now: Callable[[], datetime] = datetime.now):
        self.config = config
        self.now = now

    def ensure_session(self, channel: Channel, on_state) -> str | None:
        return session.ensure_session(channel, self.config, on_state)

    def edit(self, spec) -> UploadOutcome:
        """Edit an existing video's title, description, thumbnail, visibility or captions (see studio_edit)."""
        from playwright.sync_api import sync_playwright

        from .studio_edit import StudioEditor

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                **session.persistent_context_args(spec.channel, self.config, headless=self.config.headless)
            )
            try:
                return StudioEditor(self.config, spec, self.now).run(context)
            finally:
                context.close()

    def preview_playlist(self, spec):
        from . import studio_playlist

        return studio_playlist.preview(spec, self.config)

    def create_playlist(self, spec):
        from . import studio_playlist

        return studio_playlist.create(spec, self.config, self.now)

    def preview_delete_video(self, spec):
        from . import studio_video_delete

        return studio_video_delete.preview(spec, self.config, self.now)

    def delete_video(self, spec):
        from . import studio_video_delete

        return studio_video_delete.delete(spec, self.config, self.now)

    def preview_edit_playlist(self, spec):
        from . import studio_playlist_manage

        return studio_playlist_manage.preview_edit(spec, self.config, self.now)

    def edit_playlist(self, spec):
        from . import studio_playlist_manage

        return studio_playlist_manage.edit(spec, self.config, self.now)

    def preview_delete_playlist(self, spec):
        from . import studio_playlist_manage

        return studio_playlist_manage.preview_delete(spec, self.config, self.now)

    def delete_playlist(self, spec):
        from . import studio_playlist_manage

        return studio_playlist_manage.delete(spec, self.config, self.now)

    # -- the upload -------------------------------------------------------------

    def upload(self, spec: UploadSpec, on_video_id: Callable[[str], None] | None = None) -> UploadOutcome:
        from playwright.sync_api import sync_playwright

        self._on_video_id = on_video_id
        problems = precheck(spec)
        if problems:
            return UploadOutcome(status="failed", problems=problems)

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                **session.persistent_context_args(spec.channel, self.config, headless=self.config.headless)
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(_STEP_TIMEOUT_MS)
            try:
                return self._run_steps(page, context, spec)
            finally:
                context.close()

    def _run_steps(self, page, context, spec: UploadSpec) -> UploadOutcome:
        """Run every step; once Studio has a video id, a failure is 'needs attention'."""
        self._video_id: str | None = None
        self._is_short: bool | None = None
        self._watch_url: str | None = None
        self._save_result: str | None = None
        self._observed: dict = {}
        step = "open Studio"
        try:
            for step, run in self._steps(spec):
                logger.info(f"upload '{spec.title}': {step}")
                run(page)
            step = "read back"
            mismatches = self._read_back(context, spec)
        except Exception as error:
            evidence = save_evidence(page, self.config.failures_dir, step, self.now())
            text = str(error).strip()
            first_line = text.splitlines()[0] if text else type(error).__name__
            outcome = failure_outcome(self._video_id, f"{step}: {first_line}", evidence)
            if self._save_result in (SAVED_PRIVATE, STUCK_DRAFT):
                # The read-back failed, but what the save ended in is known: say it first.
                outcome.problems.insert(0, visibility_problem(spec, {}, self._save_result))
            self._fill_links(outcome)
            return outcome
        outcome = UploadOutcome(status="needs_attention" if mismatches else "done", problems=mismatches)
        self._fill_links(outcome)
        outcome.applied = self._applied(spec)
        if visibility_problem(spec, self._observed, self._save_result):
            outcome.applied.pop("schedule" if spec.publish_at is not None else "visibility", None)
        info = probe_video(spec.video_path)
        if info:
            outcome.warnings.append(describe(info))
        return outcome

    def _fill_links(self, outcome: UploadOutcome) -> None:
        if self._video_id:
            outcome.video_id = self._video_id
            outcome.is_short = self._is_short
            outcome.watch_url = self._watch_url
            outcome.studio_url = f"https://studio.youtube.com/video/{self._video_id}/edit"

    def _applied(self, spec: UploadSpec) -> dict[str, str]:
        applied = {"channel": f"{spec.channel.name} ({spec.channel.channel_id})", "title": spec.title}
        if spec.publish_at is not None:
            applied["schedule"] = f"public at {spec.publish_at.astimezone().isoformat(timespec='minutes')}"
        else:
            applied["visibility"] = spec.visibility or "public"
        applied["languages"] = (
            f"title/description {spec.language}, audio {spec.audio_language}"
            + (f", captions {spec.captions_language}" if spec.captions_path else "")
        )
        files = [spec.video_path.name]
        files += [p.name for p in (spec.captions_path, spec.thumbnail_path) if p is not None]
        applied["files"] = ", ".join(files)
        applied["made for kids"] = "yes" if spec.made_for_kids else "no"
        return applied

    def _steps(self, spec: UploadSpec):
        return [
            ("open upload dialog", lambda page: page.goto(session.STUDIO_UPLOAD_URL)),
            ("skip unsupported-browser notice", session.skip_unsupported_notice),
            ("choose video file", lambda page: page.locator("input[type='file']").first.set_input_files(str(spec.video_path))),
            ("capture video id", self._capture_video_id),
            ("set title", lambda page: self._set_title(page, spec)),
            ("set description", lambda page: self._set_description(page, spec)),
            ("set thumbnail", lambda page: self._set_thumbnail(page, spec)),
            ("set made for kids", lambda page: self._set_made_for_kids(page, spec)),
            ("set languages", lambda page: self._set_languages(page, spec)),
            ("go to video elements", lambda page: page.locator("#next-button").click()),
            ("upload captions", lambda page: self._set_captions(page, spec)),
            ("go to checks", lambda page: page.locator("#next-button").click()),
            ("go to visibility", lambda page: page.locator("#next-button").click()),
            ("set visibility", lambda page: self._set_visibility(page, spec)),
            ("wait for upload to finish", lambda page: self._wait_uploaded(page, spec)),
            ("read video link", self._read_link),
            ("save", self._save),
        ]

    # -- steps --------------------------------------------------------------------

    def _capture_video_id(self, page) -> None:
        """Studio creates the video as soon as the file is chosen; learn its id at once so a
        later failure is reported against it rather than as 'nothing created'."""
        link = page.locator("a[href*='youtu.be'], a[href*='/shorts/'], a[href*='watch?v=']").first
        limit = page.get_by_text("Daily upload limit reached", exact=False).first
        link.or_(limit).wait_for(state="visible")
        blocker = upload_blocker(page.evaluate("document.body ? document.body.innerText : ''"))
        if blocker and not link.is_visible():
            raise StepFailed(blocker)
        self._video_id, _ = parse_video_link(link.get_attribute("href"))
        if getattr(self, "_on_video_id", None):
            self._on_video_id(self._video_id)

    def _set_title(self, page, spec: UploadSpec) -> None:
        box = page.locator("#title-textarea #textbox")
        box.click()
        page.keyboard.press("Meta+A")
        page.keyboard.type(spec.title)

    def _set_description(self, page, spec: UploadSpec) -> None:
        if not spec.description:
            return
        box = page.locator("#textbox[aria-label^='Tell viewers']")
        box.click()
        page.keyboard.press("Meta+A")
        page.keyboard.type(spec.description)

    def _set_thumbnail(self, page, spec: UploadSpec) -> None:
        if spec.thumbnail_path is not None:
            page.locator("input#file-loader").set_input_files(str(spec.thumbnail_path))

    def _set_made_for_kids(self, page, spec: UploadSpec) -> None:
        name = "VIDEO_MADE_FOR_KIDS_MFK" if spec.made_for_kids else "VIDEO_MADE_FOR_KIDS_NOT_MFK"
        page.locator(f"tp-yt-paper-radio-button[name='{name}']").click()

    def _set_languages(self, page, spec: UploadSpec) -> None:
        label = studio_language_label(spec.audio_language)
        page.locator("#toggle-button").click()  # "Show more"
        trigger = page.get_by_text("Video language", exact=False).first
        option = page.locator("tp-yt-paper-item:visible").filter(
            has_text=re.compile(rf"^\s*{re.escape(label)}\s*$")
        ).first
        # The list sometimes opens before it is filled; reopen it once if so.
        for attempt in range(2):
            trigger.scroll_into_view_if_needed()
            trigger.click()
            try:
                option.wait_for(state="visible", timeout=10_000)
                break
            except Exception:
                page.keyboard.press("Escape")
                if attempt:
                    raise
        option.click()

    def _set_captions(self, page, spec: UploadSpec) -> None:
        if spec.captions_path is None:
            return
        page.locator("#subtitles-button").click()
        page.locator("#choose-upload-file").click()
        with page.expect_file_chooser() as chooser:
            page.get_by_text("Continue", exact=True).first.click()  # "With timing" is preselected
        chooser.value.set_files(str(spec.captions_path))
        page.locator("#publish-button").click()
        page.locator("#publish-button").wait_for(state="hidden")

    def _set_visibility(self, page, spec: UploadSpec) -> None:
        if spec.publish_at is None:
            page.locator(f"tp-yt-paper-radio-button[name='{spec.visibility.upper()}']").click()
            return
        date_text, time_text = schedule_texts(spec.publish_at)
        page.locator("#second-container-expand-button").click()  # "Schedule"
        page.locator("#datepicker-trigger").click()
        self._click_calendar_day(page, spec.publish_at.astimezone())
        time_input = page.locator("#child-input tp-yt-paper-input input:visible").first
        time_input.fill(time_text)
        time_input.press("Enter")
        shown_date = normalise_spaces(page.locator("#datepicker-trigger").inner_text()).strip()
        shown_time = normalise_spaces(time_input.input_value()).strip()
        if (shown_date, shown_time) != (date_text, time_text):
            raise StepFailed(f"Studio shows {shown_date} {shown_time}, expected {date_text} {time_text}")

    def _click_calendar_day(self, page, local: datetime) -> None:
        """Studio's date picker commits a date only when a day is clicked. Its calendar is a
        scrolling list that renders nearby months only, so scroll until the month appears."""
        calendar = page.locator("ytcp-scrollable-calendar").first
        calendar.wait_for(state="visible")
        month = calendar.locator("div.calendar-month").filter(
            has=page.locator(".calendar-month-label", has_text=re.compile(rf"^\s*{local.strftime('%b %Y')}\s*$", re.I))
        )
        day = month.locator("span.calendar-day", has_text=re.compile(rf"^\s*{local.day}\s*$")).first
        for _ in range(40):
            if day.count() and day.is_visible():
                break
            calendar.hover()
            page.mouse.wheel(0, 250)
            page.wait_for_timeout(250)
        day.click()
        page.wait_for_timeout(500)

    def _wait_uploaded(self, page, spec: UploadSpec) -> None:
        size_mb = spec.video_path.stat().st_size / 1_000_000
        timeout = _UPLOAD_BASE_MS + int(size_mb / 100 * _UPLOAD_PER_100MB_MS)
        page.wait_for_function(
            """() => {
                const el = document.querySelector('ytcp-video-upload-progress');
                return el && !/uploading/i.test(el.innerText);
            }""",
            timeout=timeout,
        )

    def _read_link(self, page) -> None:
        link = page.locator("a[href*='youtu.be'], a[href*='/shorts/'], a[href*='watch?v=']").first
        href = link.get_attribute("href")
        self._video_id, self._is_short = parse_video_link(href)
        self._watch_url = href

    def _save(self, page) -> None:
        """Save the wizard; if Studio is still checking the content, retry for a few minutes
        and then fall back to a private save (see save_wizard)."""
        self._save_result = save_wizard(page)

    def _read_back(self, context, spec: UploadSpec) -> list[str]:
        """Reopen the saved video in Studio and compare title, visibility or schedule, and captions."""
        page = context.new_page()
        page.set_default_timeout(_STEP_TIMEOUT_MS)
        try:
            page.goto(f"https://studio.youtube.com/video/{self._video_id}/edit")
            session.skip_unsupported_notice(page)
            title, visibility, visibility_text = read_edit_page(page)
            block = page.locator("ytcp-video-metadata-visibility").first
            observed = {
                "title": title,
                "visibility": visibility,
                "publish_at": _parse_schedule(visibility_text),
                "caption_languages": [],
            }
            self._observed = observed
            if visibility == "scheduled" and observed["publish_at"] is None:
                # The edit page says only "Scheduled"; the date and time are in its
                # visibility dialog. Read them and close it without saving.
                block.click()
                trigger = page.locator("#datepicker-trigger:visible").first
                trigger.wait_for(state="visible")
                time_text = page.locator("#child-input tp-yt-paper-input input:visible").first.input_value()
                observed["publish_at"] = _parse_schedule(f"{trigger.inner_text().strip()}, {time_text}")
                page.keyboard.press("Escape")
            if spec.captions_path is not None:
                page.goto(f"https://studio.youtube.com/video/{self._video_id}/translations")
                session.skip_unsupported_notice(page)
                page.get_by_text("(video language)", exact=False).first.wait_for(state="visible", timeout=60_000)
                labels = {label: code for code, label in STUDIO_LANGUAGE_LABELS.items()}
                body = page.evaluate("document.body ? document.body.innerText : ''")
                for line in body.splitlines():
                    found = re.match(r"^\s*(.+?) \(video language\)\s*$", line)
                    if found and found.group(1) in labels:
                        observed["caption_languages"].append(labels[found.group(1)])
            return compare_readback(spec, observed, self._save_result)
        finally:
            page.close()
