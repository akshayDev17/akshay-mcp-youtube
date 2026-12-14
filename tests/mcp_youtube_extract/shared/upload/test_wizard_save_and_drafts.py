"""The upload wizard's Save under 'We're still checking your content', and unfinished drafts:
upload retries then saves as private, the read-back tells the truth, edit_yt_video finishes a
draft, delete_yt_video opens one (fake pages; no live Studio). 'Publish anyway' is never clicked."""

import pytest

from mcp_youtube_extract.shared.upload import studio, studio_edit
from mcp_youtube_extract.shared.upload.edit import EditSpec, build_edit_spec, judge_edit
from mcp_youtube_extract.shared.upload.spec import UploadSpec
from mcp_youtube_extract.shared.upload.studio import (
    DRAFT,
    SAVED,
    SAVED_PRIVATE,
    STUCK_DRAFT,
    StudioBackend,
    compare_readback,
    is_draft_page,
    read_edit_page,
    save_wizard,
)
from mcp_youtube_extract.shared.upload.studio_edit import StudioEditor
from mcp_youtube_extract.shared.upload.video_delete import VideoDeleteSpec, VideoDetails, describe_video, format_preview

VIDEO = "nKiQO3j5-is"


# -- a fake upload wizard on its Visibility step ------------------------------------------


class Handle:
    def __init__(self, wizard, label):
        self.wizard, self.label = wizard, label

    @property
    def first(self):
        return self

    def filter(self, has_text=None):
        return self

    def get_by_text(self, text, exact=False):
        return Handle(self.wizard, text)

    def is_visible(self):
        if self.label == "#done-button":
            return self.wizard.open
        return self.wizard.dialog  # the page's text: only the dialog says 'still checking'

    def click(self):
        self.wizard.click(self.label)

    def wait_for(self, state=None):
        if state == "hidden":
            assert not self.wizard.dialog


class Wizard:
    """Visibility step whose Save opens the dialog until `checks_done_ms` of fake time have passed.
    Saving as Private is accepted unless `private_blocked`."""

    def __init__(self, checks_done_ms=0, private_blocked=False, private_raises=False):
        self.clock, self.clicks = 0, []
        self.open, self.dialog, self.private = True, False, False
        self.checks_done_ms, self.private_blocked, self.private_raises = checks_done_ms, private_blocked, private_raises

    def locator(self, selector):
        return Handle(self, selector)

    def get_by_text(self, text, exact=False):
        return Handle(self, text)

    def wait_for_timeout(self, ms):
        self.clock += ms

    def click(self, label):
        self.clicks.append(label)
        if "PRIVATE" in label:
            if self.private_raises:
                raise RuntimeError("radio not found")
            self.private = True
        elif label == "Got it":
            self.dialog = False
        elif label == "#done-button":
            if self.private and not self.private_blocked:
                self.open = False
            elif not self.private and self.clock >= self.checks_done_ms:
                self.open = False
            else:
                self.dialog = True

    @property
    def saves(self):
        return self.clicks.count("#done-button")


def test_a_save_without_the_dialog_is_one_click():
    wizard = Wizard()
    assert save_wizard(wizard) == SAVED
    assert wizard.clicks == ["#done-button"]


def test_the_dialog_is_dismissed_and_the_save_retried_until_the_checks_finish(monkeypatch):
    wizard = Wizard(checks_done_ms=70_000)
    assert save_wizard(wizard) == SAVED
    assert wizard.saves > 1 and wizard.clock >= 70_000
    assert wizard.clicks.count("Got it") == wizard.saves - 1
    assert "Publish anyway" not in wizard.clicks and not any("PRIVATE" in c for c in wizard.clicks)


def test_retries_are_bounded_then_the_video_is_saved_as_private():
    wizard = Wizard(checks_done_ms=10**9)
    assert save_wizard(wizard) == SAVED_PRIVATE
    assert wizard.clock <= studio._CHECKING_WINDOW_MS + studio._SAVE_SETTLE_MS
    assert 3 <= wizard.saves <= 1 + studio._CHECKING_WINDOW_MS // studio._CHECKING_RETRY_MS + 1
    assert wizard.clicks[-2:] == ["tp-yt-paper-radio-button[name='PRIVATE']", "#done-button"]
    assert wizard.private and not wizard.open and not wizard.dialog
    assert "Publish anyway" not in wizard.clicks


def test_the_dialog_on_the_private_save_leaves_a_draft_and_says_so():
    wizard = Wizard(checks_done_ms=10**9, private_blocked=True)
    assert save_wizard(wizard) == STUCK_DRAFT
    assert wizard.open and not wizard.dialog  # dismissed with Got it, wizard left as it was


def test_a_private_save_that_cannot_be_clicked_leaves_a_draft_and_says_so():
    assert save_wizard(Wizard(checks_done_ms=10**9, private_raises=True)) == STUCK_DRAFT


def test_a_save_that_neither_closes_nor_asks_is_left_to_the_read_back():
    wizard = Wizard(checks_done_ms=0)
    wizard.click = lambda label: wizard.clicks.append(label)  # the click does nothing at all
    assert save_wizard(wizard) == SAVED
    assert wizard.clock >= studio._SAVE_SETTLE_MS and wizard.saves == 1


# -- the upload outcome --------------------------------------------------------------------


@pytest.fixture
def spec(tmp_path, cfg):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    return UploadSpec(channel=cfg.resolve_channel(None), video_path=video, title="The Title", visibility="unlisted")


def seen(visibility, **more):
    return {"title": "The Title", "visibility": visibility, "publish_at": None, "caption_languages": [], **more}


@pytest.fixture
def run_upload(cfg, spec, monkeypatch):
    """Run the upload's step sequence with only the save and the read-back faked."""
    monkeypatch.setattr(studio, "save_evidence", lambda page, folder, step, now: [f"{step}.png"])
    monkeypatch.setattr(studio, "probe_video", lambda path: None)

    def run(save_result, observed, read_error=None, the_spec=None):
        the_spec = the_spec or spec
        backend = StudioBackend(cfg)

        def read_back(self, context, spec_):
            if read_error:
                raise read_error
            self._observed = observed
            return compare_readback(spec_, observed, self._save_result)

        monkeypatch.setattr(studio, "save_wizard", lambda page: save_result)
        monkeypatch.setattr(StudioBackend, "_steps", lambda self, s: [
            ("capture video id", lambda page: setattr(self, "_video_id", VIDEO)), ("save", self._save)])
        monkeypatch.setattr(StudioBackend, "_read_back", read_back)
        return backend._run_steps(object(), object(), the_spec)

    return run


def test_a_normal_upload_is_done_with_the_visibility_applied(run_upload):
    outcome = run_upload(SAVED, seen("unlisted"))
    assert outcome.status == "done" and outcome.problems == [] and outcome.applied["visibility"] == "unlisted"


def test_still_checking_for_the_whole_window_is_a_private_video_and_says_how_to_finish(run_upload):
    outcome = run_upload(SAVED_PRIVATE, seen("private"))
    assert outcome.status == "needs_attention" and outcome.video_id == VIDEO
    assert "visibility" not in outcome.applied  # not applied: do not claim it
    [problem] = outcome.problems
    assert "still checking" in problem and "it is now a private video" in problem
    assert "as unlisted" in problem and "edit_yt_video with visibility='unlisted'" in problem


def test_a_draft_left_behind_is_reported_as_a_draft(run_upload):
    outcome = run_upload(STUCK_DRAFT, seen(DRAFT))
    [problem] = outcome.problems
    assert "it is now an unfinished draft" in problem and "edit_yt_video" in problem
    assert "visibility" not in outcome.applied


def test_a_failed_read_back_still_carries_what_the_save_ended_in(run_upload):
    outcome = run_upload(SAVED_PRIVATE, {}, read_error=RuntimeError("Locator.element_handle: Timeout 30000ms exceeded."))
    assert outcome.status == "needs_attention" and outcome.video_id == VIDEO
    assert "it is now a private video" in outcome.problems[0]
    assert outcome.problems[1].startswith("read back: Locator.element_handle")


def test_a_draft_found_by_the_read_back_after_an_accepted_save_is_not_called_unlisted(run_upload):
    outcome = run_upload(SAVED, seen(DRAFT))
    assert outcome.status == "needs_attention" and "visibility" not in outcome.applied
    [problem] = outcome.problems
    assert "the video is an unfinished draft, expected unlisted" in problem and "Edit draft" in problem


def test_a_scheduled_upload_cannot_be_finished_with_edit_yt_video(run_upload, spec):
    from datetime import datetime, timezone

    when = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    scheduled = UploadSpec(**{**spec.__dict__, "visibility": None, "publish_at": when})
    outcome = run_upload(SAVED_PRIVATE, seen("private"), the_spec=scheduled)
    [problem] = outcome.problems
    assert "scheduled public at 2027-01-02T12:00:00+00:00" in problem and "edit_yt_video cannot schedule" in problem
    assert "schedule" not in outcome.applied


# -- reading a draft's Video details page --------------------------------------------------


class Loc:
    def __init__(self, page, key):
        self.page, self.key = page, key

    @property
    def first(self):
        return self

    def or_(self, other):
        return Either(self, other)

    def is_visible(self):
        return self.key in self.page.visible

    def wait_for(self, state=None, timeout=None):
        if self.key not in self.page.visible:
            raise TimeoutError(f"Timeout {timeout}ms exceeded waiting for {self.key}")

    def inner_text(self):
        return {"title": "My title", "visibility": "Visibility\nUnlisted"}[self.key]

    def element_handle(self):
        return object()


class Either(Loc):
    def __init__(self, a, b):
        self.a, self.b = a, b

    @property
    def first(self):
        return self

    def wait_for(self, state=None, timeout=None):
        if not (self.a.is_visible() or self.b.is_visible()):
            raise TimeoutError(f"Timeout {timeout}ms exceeded")


class DetailsPage:
    def __init__(self, *visible):
        self.visible = set(visible)

    def locator(self, selector):
        return Loc(self, {"#title-textarea #textbox": "title", studio.VISIBILITY_BLOCK: "visibility"}[selector])

    def get_by_text(self, text, exact=False):
        assert text == studio.DRAFT_BANNER_TEXT == "This video is in a draft state"
        return Loc(self, "draft")

    def wait_for_function(self, *args, **kwargs):
        pass


def test_a_draft_details_page_is_recognised_by_its_banner():
    assert is_draft_page(DetailsPage("title", "draft")) is True
    assert is_draft_page(DetailsPage("title", "visibility")) is False


def test_reading_a_draft_page_reports_the_visibility_draft_instead_of_timing_out():
    assert read_edit_page(DetailsPage("title", "draft")) == ("My title", "draft", "")
    assert read_edit_page(DetailsPage("title", "visibility")) == ("My title", "unlisted", "Visibility\nUnlisted")


def test_a_page_with_neither_banner_nor_visibility_block_still_times_out():
    with pytest.raises(TimeoutError):
        read_edit_page(DetailsPage("title"))


# -- edit_yt_video on a draft --------------------------------------------------------------


@pytest.fixture
def editor(cfg, monkeypatch):
    monkeypatch.setattr(studio_edit, "save_evidence", lambda page, folder, step, now: [f"{step}.png"])

    def build(**given):
        spec = build_edit_spec({"video_id": VIDEO, **given}, cfg).spec
        return StudioEditor(cfg, spec)

    return build


class WizardPage:
    """A draft's Video details page; 'Edit draft' opens the wizard, whose Next walks to Visibility."""

    def __init__(self, steps_to_visibility=3):
        self.clicks, self.waits, self.next_clicks = [], 0, 0
        self.need = steps_to_visibility
        self.closed, self.context = [], self

    def get_by_text(self, text, exact=False):
        return Handle(self, text)

    def locator(self, selector):
        return Handle(self, selector)

    def wait_for_timeout(self, ms):
        self.waits += 1

    def click(self, label):
        self.clicks.append(label)
        if label == "#next-button":
            self.next_clicks += 1

    # the Visibility radio is visible once Next was clicked enough times
    @property
    def dialog(self):
        return self.next_clicks >= self.need

    def new_page(self):
        page = WizardPage()
        page.close = lambda: self.closed.append(True)
        return page


class RadioHandle(Handle):
    def is_visible(self):
        return self.wizard.next_clicks >= self.wizard.need

    def wait_for(self, state=None):
        assert self.is_visible()


def wizard_page(steps=3):
    page = WizardPage(steps)
    real = page.locator
    page.locator = lambda sel: RadioHandle(page, sel) if "radio-button" in sel else real(sel)
    return page


def test_finishing_a_draft_goes_through_edit_draft_to_the_visibility_step(editor, monkeypatch):
    seen_saves = []
    monkeypatch.setattr(studio_edit, "save_wizard", lambda page: seen_saves.append(list(page.clicks)) or SAVED)
    ed = editor(visibility="unlisted")
    page = wizard_page(steps=3)
    assert ed._finish_draft(page, ["visibility"]) is True
    assert page.clicks == ["Edit draft", "#next-button", "#next-button", "#next-button",
                           "tp-yt-paper-radio-button[name='UNLISTED']"]
    assert seen_saves == [page.clicks] and ed.touched is True


def test_edit_visibility_on_a_draft_finishes_it_then_reads_it_back(editor, monkeypatch):
    ed = editor(visibility="public")
    calls = []
    monkeypatch.setattr(StudioEditor, "_open_details", lambda self, page: (calls.append("open"), setattr(self, "draft", True)))
    monkeypatch.setattr(StudioEditor, "_finish_draft", lambda self, page, fields: calls.append("finish") or True)
    page = wizard_page()
    page.evaluate = lambda js: None
    ed._edit_details(page, ["visibility"])
    assert calls == ["open", "finish"] and page.clicks == []  # no Visibility-block dialog, no Save click
    assert ed.errors == {} and ed.warnings == []


def test_other_fields_are_edited_after_the_draft_is_finished(editor, monkeypatch):
    ed = editor(visibility="public", title="New")
    calls = []

    def open_details(self, page):
        calls.append("open")
        self.draft = len(calls) == 1  # the second open is an ordinary video page

    monkeypatch.setattr(StudioEditor, "_open_details", open_details)
    monkeypatch.setattr(StudioEditor, "_finish_draft", lambda self, page, fields: calls.append("finish") or True)
    monkeypatch.setattr(StudioEditor, "_choose_visibility", lambda self, page: calls.append("choose visibility"))
    monkeypatch.setattr(StudioEditor, "_replace_text", lambda self, page, sel, text: calls.append("title"))
    monkeypatch.setattr(studio_edit, "wait_until_saved", lambda page, js, ms: None)

    class Save(Handle):
        def element_handle(self):
            return object()

    page = wizard_page()
    page.evaluate = lambda js: None
    page.wait_for_function = lambda *a, **k: None
    page.locator = lambda sel: Save(page, sel)
    ed._edit_details(page, ["title", "visibility"])
    assert calls == ["open", "finish", "open", "title"]  # visibility came from the wizard, not the block


def test_a_draft_edited_without_visibility_is_warned_about(editor, monkeypatch):
    ed = editor(title="New")
    monkeypatch.setattr(StudioEditor, "_open_details", lambda self, page: setattr(self, "draft", True))
    monkeypatch.setattr(StudioEditor, "_replace_text", lambda self, page, sel, text: None)
    monkeypatch.setattr(studio_edit, "wait_until_saved", lambda page, js, ms: None)

    class Save(Handle):
        def element_handle(self):
            return object()

    page = wizard_page()
    page.evaluate = lambda js: None
    page.wait_for_function = lambda *a, **k: None
    page.locator = lambda sel: Save(page, sel)
    ed._edit_details(page, ["title"])
    assert any("unfinished draft" in w and "pass visibility to finish it" in w for w in ed.warnings)
    assert "unfinished draft" in ed.outcome().warnings[0]


@pytest.mark.parametrize("save_result, shows, said", [
    (SAVED_PRIVATE, "private", "the video still shows private"),
    (STUCK_DRAFT, DRAFT, "the video is still an unfinished draft"),
])
def test_a_draft_that_stays_unfinished_is_reported_with_what_it_is_now(editor, monkeypatch, save_result, shows, said):
    ed = editor(visibility="public")
    monkeypatch.setattr(studio_edit, "save_wizard", lambda page: save_result)

    def read_back(self, page, fields):
        self.observed.update(title="t", description="", thumbnail_after=None, visibility=shows)

    monkeypatch.setattr(StudioEditor, "_read_back_details", read_back)
    page = wizard_page(steps=0)
    assert ed._finish_draft(page, ["visibility"]) is False
    outcome = ed.outcome()
    assert outcome.status == "needs_attention" and outcome.applied == {}
    assert outcome.evidence == ["edit draft still checking.png"] and page.closed == [True]
    [problem] = outcome.problems
    assert said in problem and "retry in a few minutes" in problem and "Publish anyway" not in page.clicks


def test_judging_a_draft_says_it_is_unfinished_not_just_draft():
    spec = EditSpec(channel=None, video_id=VIDEO, visibility="public")
    applied, problems = judge_edit(spec, {"visibility": DRAFT}, {})
    assert applied == {}
    assert problems == ["visibility not applied: the video is an unfinished draft (its upload was never completed), expected public"]


def test_opening_the_details_page_notes_whether_it_is_a_draft(editor, monkeypatch):
    ed = editor(title="New")
    monkeypatch.setattr(studio_edit.session, "skip_unsupported_notice", lambda page: None)
    monkeypatch.setattr(studio_edit, "is_draft_page", lambda page: True)

    class Ready:
        first = property(lambda self: self)

        def wait_for(self, state=None):
            pass

    class Page:
        def goto(self, url):
            pass

        def locator(self, selector):
            return Ready()

    ed._open_details(Page())
    assert ed.draft is True


# -- delete_yt_video on a draft -------------------------------------------------------------


def test_a_draft_previews_with_its_title_draft_and_views(cfg):
    spec = VideoDeleteSpec(channel=cfg.resolve_channel(None), video_id=VIDEO)
    details = VideoDetails(VIDEO, title="How written instructions steer", visibility="draft", views=3, channel_id="UC")
    assert describe_video(details) == "'How written instructions steer' [draft], 3 views"
    text = format_preview(spec, details, [])
    assert "Visibility: draft" in text and "Views: 3" in text and "unfinished draft" in text
