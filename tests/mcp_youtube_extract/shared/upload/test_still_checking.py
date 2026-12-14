"""Studio's "We're still checking your content" dialog: it opens when a Save would publish a
video whose checks are not done. The tools report needs_attention (retry in a few minutes),
close it with 'Got it' and never click 'Publish anyway' (fake pages; no live Studio)."""

import pytest

from mcp_youtube_extract.shared.upload import studio, studio_edit, studio_playlist, studio_playlist_manage
from mcp_youtube_extract.shared.upload.edit import build_edit_spec
from mcp_youtube_extract.shared.upload.studio import (
    STILL_CHECKING_ADVICE,
    StepFailed,
    StillChecking,
    dismiss_still_checking,
    raise_if_still_checking,
    still_checking_visible,
    wait_until_saved,
)
from mcp_youtube_extract.shared.upload.studio_edit import StudioEditor

VIDEO = "-TdbFuCqIA0"


class Handle:
    def __init__(self, page, label):
        self.page, self.label = page, label

    @property
    def first(self):
        return self

    def is_visible(self):
        return self.page.dialog_open

    def filter(self, has_text=None):
        self.page.filtered_by = has_text
        return self

    def get_by_text(self, text, exact=False):
        return Handle(self.page, text)

    def click(self):
        self.page.clicks.append(self.label)
        if self.label == "Got it":
            self.page.dialog_open = False

    def wait_for(self, state=None):
        if state == "hidden":
            assert not self.page.dialog_open


class Page:
    """A page whose 'still checking' dialog opens after `opens_after` polls of the save button."""

    def __init__(self, dialog=False, saved_after=None, opens_after=0):
        self.dialog_open, self.clicks, self.waits = False, [], 0
        self.will_open, self.saved_after, self.opens_after = dialog, saved_after, opens_after
        self.polls, self.filtered_by, self.screens = 0, None, []

    def get_by_text(self, text, exact=False):
        self.text = text
        return Handle(self, text)

    def locator(self, selector):
        return Handle(self, selector)

    def evaluate(self, js):
        self.polls += 1
        if self.will_open and self.polls > self.opens_after:
            self.dialog_open = True
        return self.saved_after is not None and self.polls > self.saved_after

    def wait_for_timeout(self, ms):
        self.waits += 1


def test_the_dialog_is_found_by_its_text():
    page = Page()
    assert still_checking_visible(page) is False and page.text == "still checking your content"
    page.dialog_open = True
    assert still_checking_visible(page) is True
    with pytest.raises(StillChecking, match="retry in a few minutes"):
        raise_if_still_checking(page)


def test_still_checking_is_a_failed_step_with_the_retry_advice():
    error = StillChecking()
    assert isinstance(error, StepFailed) and str(error) == STILL_CHECKING_ADVICE
    assert "retry in a few minutes" in STILL_CHECKING_ADVICE and "did not publish" in STILL_CHECKING_ADVICE


def test_dismissing_clicks_got_it_and_never_publish_anyway():
    page = Page()
    page.dialog_open = True
    dismiss_still_checking(page)
    assert page.clicks == ["Got it"] and page.filtered_by == "still checking your content"
    assert page.dialog_open is False


def test_wait_until_saved_returns_when_the_button_is_disabled_again():
    page = Page(saved_after=2)
    wait_until_saved(page, "() => saved", 10_000)
    assert page.polls == 3 and page.clicks == []


def test_wait_until_saved_raises_when_the_dialog_opens_first():
    page = Page(dialog=True, opens_after=1)
    with pytest.raises(StillChecking):
        wait_until_saved(page, "() => saved", 10_000)
    assert page.clicks == []  # the caller decides; nothing was clicked


def test_wait_until_saved_times_out_when_nothing_happens():
    page = Page()
    with pytest.raises(StepFailed, match="did not finish saving within 2s"):
        wait_until_saved(page, "() => saved", 2_000)
    assert page.polls == 4


# -- the editor ------------------------------------------------------------------------


@pytest.fixture
def editor(cfg, monkeypatch):
    spec = build_edit_spec({"video_id": VIDEO, "visibility": "public", "title": "New title"}, cfg).spec
    monkeypatch.setattr(studio_edit, "save_evidence", lambda page, folder, step, now: [f"{step}.png"])
    return StudioEditor(cfg, spec)


class EditPage(Page):
    def __init__(self, shows="private"):
        super().__init__()
        self.shows, self.context = shows, self
        self.closed = []

    def new_page(self):
        page = Page()
        page.close = lambda: self.closed.append(True)
        return page


def read_back(shows):
    def read(self, page, fields):
        self.observed.update(title="Old title" if shows != "public" else "New title", visibility=shows,
                             description="", thumbnail_after=None)
    return read


def test_a_save_declined_while_checking_is_needs_attention_with_the_old_visibility(editor, monkeypatch):
    page = EditPage()
    page.dialog_open = True
    monkeypatch.setattr(StudioEditor, "_read_back_details", read_back("private"))
    editor._declined_while_checking(page, ["title", "visibility"])
    assert page.clicks == ["Got it"]
    assert page.closed == [True]  # the fresh read-back page is closed again
    outcome = editor.outcome()
    assert outcome.status == "needs_attention" and outcome.applied == {}
    assert outcome.evidence == ["edit still checking.png"]
    assert outcome.problems == [
        f"title not applied ({STILL_CHECKING_ADVICE})",
        f"visibility not applied ({STILL_CHECKING_ADVICE}; the video still shows private)",
    ]


def test_a_field_that_did_apply_is_not_reported_as_failed(editor, monkeypatch):
    page = EditPage()
    page.dialog_open = True

    def read(self, page, fields):
        self.observed.update(title="New title", visibility="private", description="", thumbnail_after=None)

    monkeypatch.setattr(StudioEditor, "_read_back_details", read)
    editor._declined_while_checking(page, ["title", "visibility"])
    outcome = editor.outcome()
    assert outcome.applied == {"title": "New title"} and len(outcome.problems) == 1
    assert outcome.problems[0].startswith("visibility not applied (Studio is still checking")


def test_the_save_click_that_opens_the_dialog_is_declined_not_failed(editor, monkeypatch):
    seen = []
    monkeypatch.setattr(studio_edit, "wait_until_saved", lambda page, js, ms: (_ for _ in ()).throw(StillChecking()))
    monkeypatch.setattr(StudioEditor, "_declined_while_checking", lambda self, page, fields: seen.append(fields))

    class Save:
        first = property(lambda self: self)

        def element_handle(self):
            return object()

        def click(self):
            pass

    class DetailsPage(Page):
        def locator(self, selector):
            return Save()

        def wait_for_function(self, *args, **kwargs):
            pass

    monkeypatch.setattr(StudioEditor, "_open_details", lambda self, page: None)
    monkeypatch.setattr(StudioEditor, "_choose_visibility", lambda self, page: None)
    monkeypatch.setattr(StudioEditor, "_replace_text", lambda self, page, selector, text: None)
    page = DetailsPage()
    page.evaluate = lambda js: None
    editor._edit_details(page, ["title", "visibility"])
    assert seen == [["title", "visibility"]] and editor.errors == {}


def test_the_dialog_after_choosing_visibility_is_declined_too(editor, monkeypatch):
    seen = []

    def choose(self, page):
        raise StillChecking()

    monkeypatch.setattr(StudioEditor, "_open_details", lambda self, page: None)
    monkeypatch.setattr(StudioEditor, "_choose_visibility", choose)
    monkeypatch.setattr(StudioEditor, "_replace_text", lambda self, page, selector, text: None)
    monkeypatch.setattr(StudioEditor, "_declined_while_checking", lambda self, page, fields: seen.append(fields))
    page = Page()
    page.evaluate = lambda js: None
    editor._edit_details(page, ["visibility"])
    assert seen == [["visibility"]]


# -- the playlist paths ------------------------------------------------------------------


def test_saving_a_video_edit_page_for_a_playlist_closes_the_dialog_and_reports_it(monkeypatch):
    page = Page(dialog=True, opens_after=0)
    page.dialog_open = False
    page.locator = lambda selector: Handle(page, selector)
    with pytest.raises(StillChecking):
        studio_playlist.save_edit_page(page)
    assert page.clicks == ["#save", "Got it"]
    assert "Publish anyway" not in page.clicks


def test_the_playlist_details_save_closes_the_dialog_and_reports_it(cfg, monkeypatch):
    from mcp_youtube_extract.shared.upload.playlist_manage import build_playlist_edit_spec

    spec, problems = build_playlist_edit_spec({"playlist": "PLabcdefghijk", "name": "New"}, cfg)
    assert spec is not None, problems
    editor = studio_playlist_manage.PlaylistEditor.__new__(studio_playlist_manage.PlaylistEditor)
    editor.spec, editor.touched = spec, False
    editor.before = type("Before", (), {"playlist_id": "PLabcdefghijk"})()
    editor._at = lambda step: None
    editor._replace_text = lambda page, selector, text: None
    monkeypatch.setattr(studio_playlist_manage.session, "skip_unsupported_notice", lambda page: None)
    monkeypatch.setattr(studio_playlist_manage, "wait_until_saved", lambda page, js, ms: (_ for _ in ()).throw(StillChecking()))

    class Save:
        first = property(lambda self: self)

        def element_handle(self):
            return object()

        def click(self):
            page.clicks.append("#save")

        def wait_for(self, state=None):
            pass

        def inner_text(self):
            return "Manually sorted"

    class DetailsPage(Page):
        def goto(self, url):
            pass

        def locator(self, selector):
            return Save() if selector == studio_playlist_manage._SAVE_BUTTON else Handle(self, selector)

        def wait_for_function(self, *args, **kwargs):
            pass

    page = DetailsPage()
    page.dialog_open = True
    with pytest.raises(StillChecking):
        editor._edit_details(page)
    assert editor.touched is True and page.clicks[-2:] == ["#save", "Got it"] and "Publish anyway" not in page.clicks
