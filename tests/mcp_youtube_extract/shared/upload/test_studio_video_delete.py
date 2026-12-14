"""Tests for the Studio video-delete steps' sequencing and outcomes, with the pages faked."""

from contextlib import contextmanager
from datetime import datetime

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from mcp_youtube_extract.shared.upload import studio_video_delete as svd
from mcp_youtube_extract.shared.upload.video_delete import VideoDeleteSpec, VideoDetails

from .conftest import MAIN, SECOND

VIDEO = "aaaaaaaaaaa"
OWN = {"details": {"channelId": MAIN, "title": "My video", "views": "1234"}, "status": "OK"}
FOREIGN = {"details": {"channelId": SECOND, "title": "Theirs", "views": "7"}, "status": "OK"}
GONE = {"details": None, "status": "ERROR"}
NOW = datetime(2026, 12, 14, 12, 0)


@pytest.fixture
def spec(cfg):
    return VideoDeleteSpec(channel=cfg.resolve_channel(None), video_id=VIDEO)


# -- reading what the watch page says ------------------------------------------------


def test_gone_and_exists_read_the_watch_page_shapes():
    assert svd.video_exists(OWN) and not svd.video_is_gone(OWN)
    assert svd.video_is_gone(GONE) and not svd.video_exists(GONE)
    # no player response at all, or no details with an OK status: not proof of anything
    assert not svd.video_is_gone(None) and not svd.video_exists(None)
    assert not svd.video_is_gone({"details": None, "status": "OK"})
    assert not svd.video_is_gone({"details": None, "status": None})


class Reads:
    """Stands in for the watch page and the Studio edit page."""

    def __init__(self, monkeypatch, watch, edit=("My video", "private", "Visibility Private")):
        self.calls = []
        self.watch, self.edit = watch, edit

        def read_watch_page(page, video_id):
            self.calls.append(f"watch {video_id}")
            return self.watch() if callable(self.watch) else self.watch

        def read_edit_page(page):
            self.calls.append("read edit page")
            if isinstance(self.edit, Exception):
                raise self.edit
            return self.edit

        monkeypatch.setattr(svd, "read_watch_page", read_watch_page)
        monkeypatch.setattr(svd, "open_edit_page", lambda page, video_id: self.calls.append(f"open {video_id}"))
        monkeypatch.setattr(svd, "read_edit_page", read_edit_page)


def test_read_details_of_an_own_video_adds_the_visibility(monkeypatch, spec):
    reads = Reads(monkeypatch, OWN)
    details = svd.read_video_details(object(), spec)
    assert details == VideoDetails(VIDEO, title="My video", visibility="private", views=1234, channel_id=MAIN)
    assert reads.calls == [f"watch {VIDEO}", f"open {VIDEO}", "read edit page"]


def test_read_details_of_a_draft_shows_visibility_draft_with_title_and_views(monkeypatch, spec):
    # a draft's Details page has no Visibility block: read_edit_page reports 'draft', not a timeout
    Reads(monkeypatch, OWN, edit=("My video", "draft", ""))
    details = svd.read_video_details(object(), spec)
    assert details == VideoDetails(VIDEO, title="My video", visibility="draft", views=1234, channel_id=MAIN)
    assert details.problem is None


def test_preview_of_a_draft_has_no_problems(monkeypatch, spec, cfg, studio_page):
    Reads(monkeypatch, OWN, edit=("My video", "draft", ""))
    details, problems = svd.preview(spec, cfg, lambda: NOW)
    assert problems == [] and details.visibility == "draft"


def test_read_details_of_another_channels_video_never_opens_studio(monkeypatch, spec):
    reads = Reads(monkeypatch, FOREIGN)
    details = svd.read_video_details(object(), spec)
    assert details.channel_id == SECOND and details.visibility is None and details.problem is None
    assert reads.calls == [f"watch {VIDEO}"]


@pytest.mark.parametrize("watch", [None, GONE])
def test_read_details_of_a_video_youtube_does_not_show_is_a_problem(monkeypatch, spec, watch):
    Reads(monkeypatch, watch)
    details = svd.read_video_details(object(), spec)
    assert details.title is None and f"no video with id {VIDEO}" in details.problem


def test_read_details_keeps_unknown_views_unknown(monkeypatch, spec):
    Reads(monkeypatch, {"details": {"channelId": MAIN, "title": "T", "views": None}, "status": "OK"})
    assert svd.read_video_details(object(), spec).views is None


def test_read_details_when_studio_cannot_open_the_video_is_a_problem(monkeypatch, spec):
    Reads(monkeypatch, OWN, edit=TimeoutError("Timeout 30000ms exceeded.\nCall log"))
    details = svd.read_video_details(object(), spec)
    assert details.title == "My video" and details.visibility is None
    assert details.problem == f"Studio could not open video {VIDEO} for channel 'main' (Timeout 30000ms exceeded.)"


# -- preview ------------------------------------------------------------------------


@pytest.fixture
def studio_page(monkeypatch):
    page = object()

    @contextmanager
    def fake(spec, config):
        yield page

    monkeypatch.setattr(svd, "studio_page", fake)
    monkeypatch.setattr(svd, "save_evidence", lambda p, d, step, now: [f"/evidence/{step}.png"])
    return page


def test_preview_of_an_own_video_has_no_problems(monkeypatch, spec, cfg, studio_page):
    Reads(monkeypatch, OWN)
    details, problems = svd.preview(spec, cfg, lambda: NOW)
    assert problems == [] and details.title == "My video" and details.visibility == "private"


def test_preview_refuses_another_channels_video(monkeypatch, spec, cfg, studio_page):
    Reads(monkeypatch, FOREIGN)
    details, problems = svd.preview(spec, cfg, lambda: NOW)
    assert details.title == "Theirs"
    assert len(problems) == 1 and f"belongs to channel {SECOND}" in problems[0]


def test_preview_reports_a_failed_read_with_evidence(monkeypatch, spec, cfg, studio_page):
    Reads(monkeypatch, lambda: (_ for _ in ()).throw(RuntimeError("boom\nsecond line")))
    details, problems = svd.preview(spec, cfg, lambda: NOW)
    assert details.title is None
    assert problems == ["could not read the video: boom (evidence: /evidence/video delete read video.png)"]


# -- deleting -----------------------------------------------------------------------


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def locator(self, selector):
        return Locator(self.page, selector)

    def click(self):
        self.page.clicks.append(self.selector)

    def wait_for(self, state):
        self.page.waits.append((self.selector, state))

    def inner_text(self):
        return self.page.dialog_text

    def element_handle(self):
        return None


class Response:
    def __init__(self, ok):
        self.ok = ok


class Sent:
    def __init__(self, page):
        self.page = page
        self.value = Response(page.response_ok)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if exc[0] is None and self.page.response_timeout:
            raise PlaywrightTimeout("Timeout 20000ms exceeded.")
        return False


class FakePage:
    """The edit page and its delete dialog: records clicks; the delete request can be made to time out."""

    def __init__(self, dialog_text="Permanently delete this video?\nMy video\n0 views",
                 response_ok=True, response_timeout=False):
        self.clicks, self.waits = [], []
        self.dialog_text = dialog_text
        self.response_ok, self.response_timeout = response_ok, response_timeout

    def locator(self, selector):
        return Locator(self, selector)

    def wait_for_function(self, *args, **kwargs):
        pass

    def wait_for_timeout(self, ms):
        pass

    def expect_response(self, predicate, timeout):
        return Sent(self)


class DeleteSteps:
    def __init__(self, monkeypatch, watch_after, details=None, fail_open=None, polls_until_gone=0):
        self.calls = []
        self.watch_after = watch_after
        self.polls = 0
        self.polls_until_gone = polls_until_gone
        self.details = details or VideoDetails(VIDEO, title="My video", visibility="private", views=0, channel_id=MAIN)

        def read_video_details(page, spec):
            self.calls.append("read details")
            return self.details

        def open_edit_page(page, video_id):
            self.calls.append(f"open {video_id}")
            if fail_open:
                raise RuntimeError(fail_open)

        def read_watch_page(page, video_id):
            self.calls.append("watch")
            self.polls += 1
            return self.watch_after if self.polls > self.polls_until_gone else OWN

        monkeypatch.setattr(svd, "read_video_details", read_video_details)
        monkeypatch.setattr(svd, "open_edit_page", open_edit_page)
        monkeypatch.setattr(svd, "read_edit_page", lambda page: self.calls.append("read edit page"))
        monkeypatch.setattr(svd, "read_watch_page", read_watch_page)
        monkeypatch.setattr(svd, "save_evidence", lambda p, d, step, now: [f"/evidence/{step}"])


def run(page, spec, cfg):
    return svd._delete_steps(page, spec, cfg, lambda: NOW)


def test_deletes_through_the_dialog_and_confirms_the_video_is_gone(monkeypatch, spec, cfg):
    steps = DeleteSteps(monkeypatch, GONE)
    page = FakePage()
    outcome = run(page, spec, cfg)
    assert outcome.status == "done" and outcome.changed is True and outcome.problems == []
    assert outcome.applied == {"deleted": "'My video' [private], 0 views"}
    assert page.clicks == ["#overflow-menu-button", svd._DELETE_ITEM, "#confirm-checkbox", "#confirm-button"]
    assert steps.calls[:3] == ["read details", f"open {VIDEO}", "read edit page"]


def test_a_draft_is_deleted_like_any_video_and_reported_as_a_draft(monkeypatch, spec, cfg):
    draft = VideoDetails(VIDEO, title="My video", visibility="draft", views=0, channel_id=MAIN)
    DeleteSteps(monkeypatch, GONE, details=draft)
    page = FakePage()
    outcome = run(page, spec, cfg)
    assert outcome.status == "done" and outcome.applied == {"deleted": "'My video' [draft], 0 views"}
    assert page.clicks == ["#overflow-menu-button", svd._DELETE_ITEM, "#confirm-checkbox", "#confirm-button"]


def test_polls_until_the_watch_page_shows_the_video_gone(monkeypatch, spec, cfg):
    steps = DeleteSteps(monkeypatch, GONE, polls_until_gone=2)
    outcome = run(FakePage(), spec, cfg)
    assert outcome.status == "done" and steps.calls.count("watch") == 3


def test_ownership_problem_is_failed_and_clicks_nothing(monkeypatch, spec, cfg):
    foreign = VideoDetails(VIDEO, title="Theirs", views=7, channel_id=SECOND)
    steps = DeleteSteps(monkeypatch, OWN, details=foreign)
    page = FakePage()
    outcome = run(page, spec, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert f"belongs to channel {SECOND}" in outcome.problems[0]
    assert page.clicks == [] and steps.calls == ["read details"]


def test_dialog_that_does_not_show_the_title_is_refused_before_anything_is_confirmed(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, OWN)
    page = FakePage(dialog_text="Permanently delete this video?\nSomething else entirely")
    outcome = run(page, spec, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert outcome.problems == [
        "check the delete dialog names the video: the delete dialog does not show the title "
        "'My video'; nothing was deleted"
    ]
    assert outcome.evidence == ["/evidence/video delete check the delete dialog names the video"]
    assert "#confirm-checkbox" not in page.clicks and "#confirm-button" not in page.clicks


def test_failure_before_the_confirm_click_is_failed(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, OWN, fail_open="boom\nsecond line")
    page = FakePage()
    outcome = run(page, spec, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert outcome.problems == ["open the video's Details page: boom"]
    assert outcome.evidence == ["/evidence/video delete open the video's Details page"]
    assert page.clicks == []


def test_a_video_that_still_shows_after_a_sent_request_may_just_be_slow(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, OWN)
    outcome = run(FakePage(), spec, cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert "delete confirmed in Studio, but YouTube still shows 'My video'" in outcome.problems[0]


@pytest.mark.parametrize("page", [FakePage(response_timeout=True), FakePage(response_ok=False)])
def test_no_successful_delete_request_and_video_still_shows_needs_attention(monkeypatch, spec, cfg, page):
    DeleteSteps(monkeypatch, OWN)
    outcome = run(page, spec, cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert "Studio sent no successful delete request and YouTube still shows 'My video'" in outcome.problems[0]
    assert "try again" in outcome.problems[0]


def test_no_request_seen_but_video_gone_is_still_done(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, GONE)
    assert run(FakePage(response_timeout=True), spec, cfg).status == "done"


def test_failure_after_the_confirm_click_is_needs_attention_with_evidence(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, GONE)

    def broken(page, video_id):
        raise RuntimeError("watch page exploded\nmore")

    monkeypatch.setattr(svd, "read_watch_page", broken)
    outcome = run(FakePage(), spec, cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert outcome.problems == ["check the video is gone: watch page exploded"]
    assert outcome.evidence == ["/evidence/video delete check the video is gone"]


def test_a_checkbox_that_never_ticks_stops_before_the_confirm_click(monkeypatch, spec, cfg):
    DeleteSteps(monkeypatch, GONE)

    class NeverTicks(FakePage):
        def wait_for_function(self, *args, **kwargs):
            raise PlaywrightTimeout("never checked")

    page = NeverTicks()
    outcome = run(page, spec, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert "confirmation checkbox did not tick" in outcome.problems[0]
    assert page.clicks.count("#confirm-checkbox") == svd._TICK_TRIES and "#confirm-button" not in page.clicks
