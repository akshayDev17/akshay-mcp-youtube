"""Tests for the Studio playlist edit and delete steps' sequencing and outcomes, with the pages faked."""

from contextlib import contextmanager
from datetime import datetime

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from mcp_youtube_extract.shared.upload import studio_playlist_manage as spm
from mcp_youtube_extract.shared.upload.playlist import VideoFacts
from mcp_youtube_extract.shared.upload.playlist_manage import (
    PlaylistInfo,
    PlaylistRow,
    PlaylistVideo,
    build_playlist_delete_spec,
    build_playlist_edit_spec,
    reorder_moves,
)

A, B, C, D = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd"
PL = "PLabc12345678"
MANUAL = "Manually sorted in YouTube"
NOW = datetime(2026, 12, 14, 12, 0)

GONE = {"details": None, "status": "ERROR"}
EXISTS = {"details": {"channelId": "x", "title": "t", "views": "1"}, "status": "OK"}


def make_info(videos=((A, "Ta"), (B, "Tb"), (C, "Tc")), name="Course", visibility="private",
              description="desc", sort=MANUAL):
    return PlaylistInfo(PL, name, visibility, description, sort, tuple(PlaylistVideo(v, t) for v, t in videos))


def edit_spec(cfg, **params):
    spec, problems = build_playlist_edit_spec({"playlist": PL, **params}, cfg)
    assert spec is not None, problems
    return spec


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(spm.session, "skip_unsupported_notice", lambda page: False)
    monkeypatch.setattr(spm, "save_evidence", lambda page, d, step, now: [f"/evidence/{step}"])


# -- reading the channel's playlists ---------------------------------------------------


def listed(playlist_id, name, visibility=" Private", count=2):
    return {"id": playlist_id, "name": name, "visibility": visibility, "count": count}


class Handle:
    def __init__(self, action=None, text="", attrs=None, count=1):
        self.action, self.text, self.attrs, self._count = action, text, attrs or {}, count

    @property
    def first(self):
        return self

    def wait_for(self, state=None, **kwargs):
        if self.action == "missing":
            raise TimeoutError("not there")

    def count(self):
        return self._count

    def get_attribute(self, name):
        return self.attrs.get(name)

    def click(self):
        if callable(self.action):
            self.action()


class ListPage:
    """Studio's Playlists list: the rows of each page, a Next button that is disabled on the last."""

    def __init__(self, pages, with_footer=True):
        self.pages, self.index, self.visited, self.with_footer = pages, 0, [], with_footer

    def goto(self, url):
        self.visited.append(url)

    def wait_for_timeout(self, ms):
        pass

    def wait_for_function(self, js, arg=None):
        self.waited_for = arg

    def evaluate(self, js):
        return self.pages[self.index]

    def locator(self, selector):
        if selector == "ytcp-playlist-row":
            return Handle("missing" if not self.pages or not self.pages[0] else None)
        if not self.with_footer:
            return Handle(count=0)
        last = self.index == len(self.pages) - 1
        return Handle(lambda: setattr(self, "index", self.index + 1), attrs={"disabled": ""} if last else {})


def test_reads_every_page_of_the_playlists_list(cfg):
    page = ListPage([
        [listed("PL1", "One", " Public"), listed("PL2", "Two")],
        [listed("PL3", "Three", " Unlisted", count=0)],
    ])
    rows = spm.read_channel_playlists(page, cfg.resolve_channel(None))
    assert rows == [
        PlaylistRow("PL1", "One", "public", 2),
        PlaylistRow("PL2", "Two", "private", 2),
        PlaylistRow("PL3", "Three", "unlisted", 0),
    ]
    assert page.visited == [f"https://studio.youtube.com/channel/{cfg.resolve_channel(None).channel_id}/content/playlists"]
    assert page.waited_for == "/playlist/PL1/edit"


def test_a_single_page_without_a_footer_is_read(cfg):
    page = ListPage([[listed("PL1", "One")]], with_footer=False)
    assert [r.playlist_id for r in spm.read_channel_playlists(page, cfg.resolve_channel(None))] == ["PL1"]


def test_rows_without_an_id_are_skipped(cfg):
    page = ListPage([[listed("PL1", "One"), {"id": None, "name": "?", "visibility": "", "count": None}]])
    assert [r.playlist_id for r in spm.read_channel_playlists(page, cfg.resolve_channel(None))] == ["PL1"]


def test_no_rows_is_an_error(cfg):
    with pytest.raises(spm.StepFailed, match="shows no playlists"):
        spm.read_channel_playlists(ListPage([[]]), cfg.resolve_channel(None))


def test_a_list_that_never_ends_is_an_error(cfg, monkeypatch):
    monkeypatch.setattr(spm, "_LIST_PAGES", 3)

    class Endless(ListPage):
        def locator(self, selector):
            return Handle() if selector == "ytcp-playlist-row" else Handle(lambda: None)

    with pytest.raises(spm.StepFailed, match="more pages than were read"):
        spm.read_channel_playlists(Endless([[listed("PL1", "One")]]), cfg.resolve_channel(None))


# -- reading one playlist ---------------------------------------------------------------


class InfoReads:
    def __init__(self, monkeypatch, rows, entries):
        self.entry_reads = []
        self.setting_reads = []
        settings = {"name": "Course", "description": "desc", "visibility": "private", "sort": MANUAL}
        monkeypatch.setattr(spm, "read_channel_playlists", lambda page, channel: rows)
        monkeypatch.setattr(spm, "read_playlist_settings",
                            lambda page, pid: self.setting_reads.append(pid) or settings)

        def read_entries(page, pid, expected):
            self.entry_reads.append((pid, expected))
            return entries

        monkeypatch.setattr(spm, "read_playlist_entries", read_entries)


def test_read_info_resolves_by_id_and_by_name(monkeypatch, cfg):
    rows = [PlaylistRow("PLother", "Other", "public", 1), PlaylistRow(PL, "Course", "private", 2)]
    reads = InfoReads(monkeypatch, rows, [(A, "Ta"), (B, "Tb")])
    channel = cfg.resolve_channel(None)
    for ref in (PL, "Course"):
        got_rows, info, problem = spm.read_info(object(), channel, ref)
        assert problem is None and got_rows == rows
        assert info == PlaylistInfo(PL, "Course", "private", "desc", MANUAL,
                                    (PlaylistVideo(A, "Ta"), PlaylistVideo(B, "Tb")))
    assert reads.entry_reads == [(PL, 2), (PL, 2)]


def test_read_info_refuses_an_unknown_playlist_without_opening_one(monkeypatch, cfg):
    reads = InfoReads(monkeypatch, [PlaylistRow(PL, "Course", "private", 2)], [])
    rows, info, problem = spm.read_info(object(), cfg.resolve_channel(None), "PLnotmine0001")
    assert info is None and "neither the id nor the exact name" in problem
    assert reads.setting_reads == [] and reads.entry_reads == []


def test_read_info_does_not_open_the_page_of_an_empty_playlist(monkeypatch, cfg):
    reads = InfoReads(monkeypatch, [PlaylistRow(PL, "Course", "private", 0)], [(A, "never read")])
    _, info, _ = spm.read_info(object(), cfg.resolve_channel(None), PL)
    assert info.videos == () and reads.entry_reads == []


# -- previews --------------------------------------------------------------------------


@pytest.fixture
def studio_page(monkeypatch):
    @contextmanager
    def fake(spec, config):
        yield object()

    monkeypatch.setattr(spm, "studio_page", fake)


def test_preview_edit_of_an_unknown_playlist_is_a_problem(monkeypatch, cfg, studio_page):
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([], None, "no such playlist"))
    preview = spm.preview_edit(edit_spec(cfg, name="New"), cfg, lambda: NOW)
    assert preview.before is None and preview.problems == ["no such playlist"]


def test_preview_edit_reads_the_videos_to_add_and_reports_problems(monkeypatch, cfg, studio_page):
    before = make_info()
    rows = [PlaylistRow(PL, "Course", "private", 3), PlaylistRow("PLother", "Taken", "public", 1)]
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: (rows, before, None))
    monkeypatch.setattr(spm, "read_video_facts", lambda page, v: VideoFacts(v, title=f"T{v[0]}", visibility="private"))
    preview = spm.preview_edit(edit_spec(cfg, name="Taken", add_video_ids=[D], remove_video_ids=[B]), cfg, lambda: NOW)
    assert preview.before is before and [f.video_id for f in preview.add_facts] == [D]
    assert len(preview.problems) == 1 and "another playlist named 'Taken'" in preview.problems[0]


def test_preview_edit_unreadable_playlist_has_evidence(monkeypatch, cfg, studio_page):
    def broken(page, channel, ref):
        raise RuntimeError("boom\nmore")

    monkeypatch.setattr(spm, "read_info", broken)
    preview = spm.preview_edit(edit_spec(cfg, name="New"), cfg, lambda: NOW)
    assert preview.before is None
    assert preview.problems == [
        "could not read the playlist (boom); nothing was changed "
        "(evidence: /evidence/playlist edit read playlist)"
    ]


def test_preview_delete_returns_the_playlist_or_the_problem(monkeypatch, cfg, studio_page):
    spec, _ = build_playlist_delete_spec({"playlist": PL}, cfg)
    info = make_info()
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([], info, None))
    assert spm.preview_delete(spec, cfg, lambda: NOW) == (info, [])
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([], None, "no such playlist"))
    assert spm.preview_delete(spec, cfg, lambda: NOW) == (None, ["no such playlist"])


def test_preview_delete_unreadable_playlist_deletes_nothing(monkeypatch, cfg, studio_page):
    spec, _ = build_playlist_delete_spec({"playlist": PL}, cfg)

    def broken(page, channel, ref):
        raise RuntimeError("boom")

    monkeypatch.setattr(spm, "read_info", broken)
    info, problems = spm.preview_delete(spec, cfg, lambda: NOW)
    assert info is None and "nothing was deleted" in problems[0] and "/evidence/" in problems[0]


# -- edit(): re-checking before clicking -------------------------------------------------


def test_edit_refuses_a_request_that_no_longer_fits_and_changes_nothing(monkeypatch, cfg, studio_page):
    before = make_info()
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([PlaylistRow(PL, "Course", "private", 3)], before, None))
    monkeypatch.setattr(spm, "read_video_facts", lambda page, v: VideoFacts(v, title="T", visibility="private"))

    class Never:
        def __init__(self, *args):
            raise AssertionError("must not start editing")

    monkeypatch.setattr(spm, "PlaylistEditor", Never)
    got, outcome = spm.edit(edit_spec(cfg, remove_video_ids=[D]), cfg, lambda: NOW)
    assert got is before and outcome.status == "failed" and outcome.changed is False
    assert outcome.problems == [f"video {D} is not in the playlist, so it cannot be removed"]


def test_edit_of_an_unknown_playlist_fails(monkeypatch, cfg, studio_page):
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([], None, "no such playlist"))
    got, outcome = spm.edit(edit_spec(cfg, name="New"), cfg, lambda: NOW)
    assert got is None and outcome.status == "failed" and outcome.problems == ["no such playlist"]


def test_edit_unreadable_playlist_fails_with_evidence(monkeypatch, cfg, studio_page):
    def broken(page, channel, ref):
        raise RuntimeError("boom")

    monkeypatch.setattr(spm, "read_info", broken)
    got, outcome = spm.edit(edit_spec(cfg, name="New"), cfg, lambda: NOW)
    assert got is None and outcome.status == "failed" and outcome.evidence == ["/evidence/playlist edit read playlist"]


def test_edit_runs_the_editor_when_the_request_fits(monkeypatch, cfg, studio_page):
    before = make_info()
    monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([PlaylistRow(PL, "Course", "private", 3)], before, None))
    seen = []

    class Editor:
        def __init__(self, config, spec, info, now):
            seen.append((spec.name, info))

        def run(self, page):
            return spm.ChangeOutcome(status="done", changed=True)

    monkeypatch.setattr(spm, "PlaylistEditor", Editor)
    got, outcome = spm.edit(edit_spec(cfg, name="New"), cfg, lambda: NOW)
    assert got is before and outcome.status == "done" and seen == [("New", before)]


# -- PlaylistEditor.run ---------------------------------------------------------------


class Check:
    def set_default_timeout(self, ms):
        pass

    def wait_for_timeout(self, ms):
        pass

    def close(self):
        self.closed = True


class EditPage:
    """The page the editor works on; its context hands out the fresh pages read-back uses."""

    def __init__(self):
        self.checks = []
        self.context = self

    def new_page(self):
        self.checks.append(Check())
        return self.checks[-1]


class Editor:
    """A PlaylistEditor whose step methods are replaced by recorders."""

    def __init__(self, monkeypatch, cfg, before=None, fail=None, touch=(), **params):
        self.calls = []
        self.spec = edit_spec(cfg, **params)
        self.before = before or make_info()
        self.editor = spm.PlaylistEditor(cfg, self.spec, self.before, lambda: NOW)
        for name in ("_add_videos", "_remove_videos", "_edit_details", "_reorder"):
            setattr(self.editor, name, self.step(name, fail or {}, touch))

    def step(self, name, fail, touch):
        def run(page):
            self.calls.append(name)
            if name in touch:
                self.editor.touched = True
            if name in fail:
                self.editor._step = f"{name} step"
                raise RuntimeError(fail[name])

        return run

    def run(self):
        return self.editor.run(EditPage())


def fake_read_back(monkeypatch, settings, entries):
    """Both read-back reads answer from lists: each poll takes the next (or the last) answer."""
    state = {"settings": 0, "entries": 0}

    def read_settings(page, pid):
        i = min(state["settings"], len(settings) - 1)
        state["settings"] += 1
        if isinstance(settings[i], Exception):
            raise settings[i]
        return settings[i]

    def read_entries(page, pid, expected):
        i = min(state["entries"], len(entries) - 1)
        state["entries"] += 1
        return [(v, "t") for v in entries[i]]

    monkeypatch.setattr(spm, "read_playlist_settings", read_settings)
    monkeypatch.setattr(spm, "read_playlist_entries", read_entries)
    return state


def settings(**over):
    return {"name": "Course", "description": "desc", "visibility": "private", "sort": MANUAL, **over}


def test_groups_run_in_order_and_a_matching_read_back_is_done(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", add_video_ids=[D], remove_video_ids=[A], video_order=[C, B, D],
                touch=("_add_videos", "_remove_videos", "_edit_details", "_reorder"))
    fake_read_back(monkeypatch, [settings(name="New")], [[C, B, D]])
    outcome = ed.run()
    assert ed.calls == ["_add_videos", "_remove_videos", "_edit_details", "_reorder"]
    assert outcome.status == "done" and outcome.changed is True and outcome.problems == []
    assert outcome.applied == {
        "videos added": D, "videos removed": A, "name": "New", "video order": "3 videos, manually sorted",
    }


def test_only_the_requested_groups_run(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, visibility="public")
    fake_read_back(monkeypatch, [settings(visibility="public")], [[A, B, C]])
    outcome = ed.run()
    assert ed.calls == ["_edit_details"] and outcome.status == "done"
    assert outcome.changed is False  # Studio saw no change to save


def test_a_failed_add_skips_the_reorder_and_says_why(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, add_video_ids=[D], video_order=[A, B, C, D], fail={"_add_videos": "no picker\nmore"})
    fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    outcome = ed.run()
    assert "_reorder" not in ed.calls and ed.calls == ["_add_videos", "_edit_details"]
    assert outcome.problems == [
        "add videos not applied (_add_videos step: no picker)",
        "video order not applied (the playlist's videos could not all be added or removed first)",
    ]
    assert outcome.status == "failed" and outcome.changed is False
    assert outcome.evidence == ["/evidence/playlist edit _add_videos step"]


def test_a_failed_remove_also_skips_the_reorder(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, remove_video_ids=[A], video_order=[B, C], fail={"_remove_videos": "x"})
    fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    outcome = ed.run()
    assert "_reorder" not in ed.calls
    assert any(p.startswith("video order not applied (the playlist's videos could not") for p in outcome.problems)


def test_failure_before_a_click_is_not_applied_and_after_a_click_may_not_have(monkeypatch, cfg):
    before_click = Editor(monkeypatch, cfg, remove_video_ids=[A], fail={"_remove_videos": "x"})
    fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    assert before_click.run().problems == ["remove videos not applied (_remove_videos step: x)"]

    after_click = Editor(monkeypatch, cfg, remove_video_ids=[A], fail={"_remove_videos": "x"}, touch=("_remove_videos",))
    outcome = after_click.run()
    assert outcome.problems == ["remove videos may not have applied (_remove_videos step: x)"]
    assert outcome.status == "needs_attention" and outcome.changed is True


def test_a_group_that_fails_after_its_own_click_may_have_applied_whatever_ran_before(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, add_video_ids=[D], remove_video_ids=[A, C], fail={"_remove_videos": "x"},
                touch=("_add_videos", "_remove_videos"))
    fake_read_back(monkeypatch, [settings()], [[B, C, D]])
    outcome = ed.run()
    assert outcome.applied == {"videos added": D}
    assert outcome.problems == ["remove videos may not have applied (_remove_videos step: x)"]
    assert outcome.status == "needs_attention" and outcome.changed is True


def test_a_group_that_fails_before_its_own_click_is_not_applied_after_an_earlier_change(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, add_video_ids=[D], remove_video_ids=[A], fail={"_remove_videos": "x"},
                touch=("_add_videos",))
    fake_read_back(monkeypatch, [settings()], [[A, B, C, D]])
    outcome = ed.run()
    assert outcome.problems == ["remove videos not applied (_remove_videos step: x)"]
    assert outcome.status == "needs_attention" and outcome.changed is True


def test_one_failed_group_does_not_stop_the_others(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", remove_video_ids=[A], fail={"_remove_videos": "x"},
                touch=("_edit_details",))
    fake_read_back(monkeypatch, [settings(name="New")], [[B, C]])
    outcome = ed.run()
    assert ed.calls == ["_remove_videos", "_edit_details"]
    assert outcome.applied == {"name": "New"} and len(outcome.problems) == 1
    assert outcome.status == "needs_attention"


def test_read_back_that_never_matches_is_reported_after_its_polls(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", touch=("_edit_details",))
    state = fake_read_back(monkeypatch, [settings(name="Old")], [[A, B, C]])
    outcome = ed.run()
    assert state["settings"] == spm._SETTLE_POLLS
    assert outcome.status == "needs_attention"
    assert outcome.problems == ["name not applied: Studio shows 'Old', expected 'New'"]


def test_read_back_that_settles_on_a_later_poll_is_done(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", touch=("_edit_details",))
    state = fake_read_back(monkeypatch, [settings(name="Old"), settings(name="New")], [[A, B, C]])
    assert ed.run().status == "done" and state["settings"] == 2


def test_unreadable_read_back_is_needs_attention_with_evidence(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", touch=("_edit_details",))
    fake_read_back(monkeypatch, [RuntimeError("page died\nmore")], [[A, B, C]])
    page = EditPage()
    outcome = ed.editor.run(page)
    assert outcome.status == "needs_attention"
    assert outcome.problems == ["name may not have applied (saved, but the read-back failed: page died)"]
    assert outcome.evidence == ["/evidence/playlist edit read back"] and page.checks[0].closed


def test_nothing_to_read_back_when_every_group_failed(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, add_video_ids=[D], fail={"_add_videos": "x"})
    state = fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    page = EditPage()
    outcome = ed.editor.run(page)
    assert state == {"settings": 0, "entries": 0} and page.checks == []
    assert outcome.status == "failed"


def test_removing_every_video_is_done_once_the_playlist_page_shows_none(monkeypatch, cfg):
    before = make_info(videos=((A, "Ta"),))
    ed = Editor(monkeypatch, cfg, before=before, remove_video_ids=[A], touch=("_remove_videos",))
    state = fake_read_back(monkeypatch, [settings()], [[]])
    outcome = ed.run()
    assert state["entries"] == 1 and outcome.status == "done" and outcome.applied == {"videos removed": A}


def test_a_removal_that_should_empty_the_playlist_but_did_not_is_a_problem(monkeypatch, cfg):
    before = make_info(videos=((A, "Ta"),))
    ed = Editor(monkeypatch, cfg, before=before, remove_video_ids=[A], touch=("_remove_videos",))
    state = fake_read_back(monkeypatch, [settings()], [[A]])
    outcome = ed.run()
    assert state["entries"] == spm._SETTLE_POLLS
    assert outcome.status == "needs_attention" and outcome.applied == {}
    assert outcome.problems == [f"remove videos not applied: still in the playlist: {A}"]


def unreadable(page, *args):
    raise RuntimeError("Timeout 30000ms exceeded.")


def test_a_details_only_edit_is_read_back_without_the_playlist_page(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, before=make_info(videos=()), name="New", touch=("_edit_details",))
    state = fake_read_back(monkeypatch, [settings(name="New")], [[]])
    monkeypatch.setattr(spm, "read_playlist_entries", unreadable)
    outcome = ed.run()
    assert state["settings"] == 1
    assert outcome.status == "done" and outcome.applied == {"name": "New"} and outcome.problems == []


def test_a_videos_only_edit_is_read_back_without_the_edit_page(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, remove_video_ids=[A], touch=("_remove_videos",))
    state = fake_read_back(monkeypatch, [settings()], [[B, C]])
    monkeypatch.setattr(spm, "read_playlist_settings", unreadable)
    outcome = ed.run()
    assert state["entries"] == 1
    assert outcome.status == "done" and outcome.applied == {"videos removed": A} and outcome.problems == []


def test_a_pending_video_change_is_still_read_back_when_the_details_failed(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, name="New", remove_video_ids=[A], fail={"_edit_details": "x"},
                touch=("_remove_videos",))
    state = fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    outcome = ed.run()
    assert state == {"settings": 0, "entries": spm._SETTLE_POLLS}
    assert outcome.problems == [
        f"remove videos not applied: still in the playlist: {A}", "name not applied (_edit_details step: x)",
    ]


def test_added_video_missing_from_the_read_back_is_a_problem(monkeypatch, cfg):
    ed = Editor(monkeypatch, cfg, add_video_ids=[D], touch=("_add_videos",))
    fake_read_back(monkeypatch, [settings()], [[A, B, C]])
    outcome = ed.run()
    assert outcome.status == "needs_attention"
    assert outcome.problems[0] == f"add videos not applied: not in the playlist: {D}"


# -- the editor's own steps -----------------------------------------------------------------


def make_editor(cfg, before=None, **params):
    return spm.PlaylistEditor(cfg, edit_spec(cfg, **params), before or make_info(), lambda: NOW)


def test_details_differences_lists_what_still_shows_old(cfg):
    editor = make_editor(cfg, name="New", description="a  b", visibility="public", video_order=[A, B, C])
    assert editor._details_differences(settings(name="Course")) == ["name", "description", "visibility"]
    assert editor._details_differences(settings(name="New", description="a b", visibility="public")) == []
    assert editor._details_differences(
        settings(name="New", description="a b", visibility="public", sort="Date added (newest)")
    ) == ["default video order"]
    # fields the edit does not name are never compared
    assert make_editor(cfg, name="New")._details_differences(settings(name="New", visibility="whatever")) == []


def test_add_videos_ticks_the_playlist_by_its_current_name_in_each_videos_picker(monkeypatch, cfg):
    calls = []
    monkeypatch.setattr(spm, "open_edit_page", lambda page, v: calls.append(f"open {v}"))
    monkeypatch.setattr(spm, "read_edit_page", lambda page: calls.append("read"))
    monkeypatch.setattr(spm, "open_picker", lambda page: calls.append("picker") or "picker")
    monkeypatch.setattr(spm, "tick", lambda page, picker, name: calls.append(f"tick {name}"))
    monkeypatch.setattr(spm, "close_picker", lambda picker: calls.append("done"))
    monkeypatch.setattr(spm, "save_edit_page", lambda page: calls.append("save"))
    editor = make_editor(cfg, name="Renamed", add_video_ids=[D])
    editor._add_videos(object())
    assert calls == [f"open {D}", "read", "picker", "tick Course", "done", "save"]
    assert editor.touched is True


def test_remove_videos_uses_the_remove_from_menu_item(monkeypatch, cfg):
    editor = make_editor(cfg, remove_video_ids=[A, C])
    menu = []
    editor._open_playlist_page = lambda page: menu.append("open playlist page")
    editor._row_menu = lambda page, video_id, label: menu.append((video_id, label))
    editor._remove_videos(object())
    assert menu == ["open playlist page", (A, "Remove from"), (C, "Remove from")]


def test_reorder_applies_the_moves_that_turn_the_current_order_into_the_wanted_one(monkeypatch, cfg):
    editor = make_editor(cfg, video_order=[C, A, B])
    monkeypatch.setattr(spm, "read_playlist_entries", lambda page, pid, n: [(A, "a"), (B, "b"), (C, "c")])
    menu = []
    editor._row_menu = lambda page, video_id, label: menu.append((video_id, label))
    editor._reorder(object())
    expected = [(v, f"Move to {where}") for v, where in reorder_moves([A, B, C], [C, A, B])]
    assert menu == expected and menu


def test_reorder_does_nothing_when_the_order_already_matches(monkeypatch, cfg):
    editor = make_editor(cfg, video_order=[A, B, C])
    monkeypatch.setattr(spm, "read_playlist_entries", lambda page, pid, n: [(A, "a"), (B, "b"), (C, "c")])
    editor._row_menu = lambda *args: pytest.fail("no move needed")
    editor._reorder(object())


def test_reorder_refuses_when_the_playlist_holds_other_videos_than_video_order(monkeypatch, cfg):
    editor = make_editor(cfg, video_order=[A, B, D])
    monkeypatch.setattr(spm, "read_playlist_entries", lambda page, pid, n: [(A, "a"), (B, "b"), (C, "c")])
    editor._row_menu = lambda *args: pytest.fail("must not move anything")
    with pytest.raises(spm.StepFailed, match="the playlist holds .*; video_order names"):
        editor._reorder(object())


# -- deleting -----------------------------------------------------------------------------


class DialogLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def locator(self, selector):
        return DialogLocator(self.page, selector)

    def click(self, timeout=None):
        if self.selector == spm._DELETE_ITEM and self.page.greyed_looks:
            self.page.greyed_looks -= 1
            raise PlaywrightTimeout("Timeout 3000ms exceeded.")
        self.page.clicks.append(self.selector)

    def wait_for(self, state=None):
        pass

    def inner_text(self):
        return self.page.dialog_text


class DeletePage:
    def __init__(self, dialog_text='Delete "Course"?\nAre you sure you want to delete "Course"?'):
        self.clicks, self.visited, self.dialog_text = [], [], dialog_text
        self.greyed_looks = 0  # how many times a click on the Delete item times out first
        self.keyboard = self

    def goto(self, url):
        self.visited.append(url)

    def locator(self, selector):
        return DialogLocator(self, selector)

    def wait_for_timeout(self, ms):
        pass

    def press(self, key):
        self.clicks.append(f"press {key}")


class DeleteSteps:
    def __init__(self, monkeypatch, info, gone_after=0, watch=None, row_listing=None):
        self.polls = 0
        self.watched = []
        row = [PlaylistRow(PL, "Course", "private", 3)]

        def read_channel_playlists(page, channel):
            self.polls += 1
            return [] if self.polls > gone_after and row_listing is None else row

        def read_watch_page(page, video_id):
            self.watched.append(video_id)
            return (watch or {}).get(video_id, EXISTS)

        monkeypatch.setattr(spm, "read_info", lambda page, channel, ref: ([], info, None if info else "no such playlist"))
        monkeypatch.setattr(spm, "read_channel_playlists", read_channel_playlists)
        monkeypatch.setattr(spm, "read_watch_page", read_watch_page)


def delete_spec(cfg):
    spec, problems = build_playlist_delete_spec({"playlist": PL}, cfg)
    assert spec is not None, problems
    return spec


def run_delete(page, cfg):
    return spm._delete_steps(page, delete_spec(cfg), cfg, lambda: NOW)


def test_a_greyed_out_delete_item_is_waited_for(monkeypatch, cfg):
    DeleteSteps(monkeypatch, make_info())
    page = DeletePage()
    page.greyed_looks = 2
    _, outcome = run_delete(page, cfg)
    assert outcome.status == "done"
    assert page.clicks.count(spm._DELETE_ITEM) == 1 and page.clicks.count("press Escape") == 2


def test_a_delete_item_that_stays_greyed_out_fails_before_confirming(monkeypatch, cfg):
    DeleteSteps(monkeypatch, make_info())
    page = DeletePage()
    page.greyed_looks = spm._MENU_TRIES
    _, outcome = run_delete(page, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert "#confirm-button" not in page.clicks and "stayed disabled" in outcome.problems[0]


def test_deletes_the_playlist_then_checks_it_is_gone_and_its_videos_remain(monkeypatch, cfg):
    info = make_info()
    steps = DeleteSteps(monkeypatch, info)
    page = DeletePage()
    got, outcome = run_delete(page, cfg)
    assert got is info and outcome.status == "done" and outcome.changed is True and outcome.problems == []
    assert outcome.applied == {"deleted": f"'Course' ({PL})", "videos still on YouTube": "3 of 3 checked"}
    assert page.clicks == [spm._OVERFLOW_BUTTON, spm._DELETE_ITEM, "#confirm-button"]
    assert page.visited == [f"https://studio.youtube.com/playlist/{PL}/edit"]
    assert steps.watched == [A, B, C]


def test_unknown_playlist_clicks_nothing(monkeypatch, cfg):
    DeleteSteps(monkeypatch, None)
    page = DeletePage()
    got, outcome = run_delete(page, cfg)
    assert got is None and outcome.status == "failed" and outcome.problems == ["no such playlist"]
    assert page.clicks == [] and page.visited == []


def test_dialog_that_does_not_name_the_playlist_is_refused(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info())
    page = DeletePage(dialog_text='Delete "Another one"?')
    got, outcome = run_delete(page, cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert outcome.problems == [
        "check the delete dialog names the playlist: the delete dialog does not show the name 'Course'; "
        "nothing was deleted"
    ]
    assert "#confirm-button" not in page.clicks and steps.watched == []


def test_a_playlist_that_still_shows_is_needs_attention_after_its_polls(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info(), row_listing="always")
    got, outcome = run_delete(DeletePage(), cfg)
    assert steps.polls == spm._SETTLE_POLLS
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert "the playlist 'Course' still shows in the channel's Playlists" in outcome.problems[0]
    assert steps.watched == []


def empty_playlists_list(monkeypatch, picker_names):
    def empty_list(page, channel):
        raise spm.NoPlaylists("Studio's Playlists list shows no playlists")

    asked = []

    def matching_names(page, video_id, name):
        asked.append((video_id, name))
        return picker_names

    monkeypatch.setattr(spm, "read_channel_playlists", empty_list)
    monkeypatch.setattr(spm, "read_matching_names", matching_names)
    return asked


def test_deleting_the_channels_only_playlist_is_done_when_the_picker_lists_none(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info())
    asked = empty_playlists_list(monkeypatch, [])
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "done" and outcome.changed is True and outcome.problems == []
    assert asked == [(A, "Course")] and steps.watched == [A, B, C]


def test_an_empty_list_the_picker_contradicts_is_needs_attention(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info())
    empty_playlists_list(monkeypatch, ["Course"])
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert "still shows in the channel's Playlists" in outcome.problems[0]
    assert steps.watched == []


def test_polls_until_the_playlist_is_gone(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info(), gone_after=2)
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "done" and steps.polls == 3


def test_a_video_that_no_longer_shows_is_needs_attention(monkeypatch, cfg):
    DeleteSteps(monkeypatch, make_info(), watch={B: GONE})
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert outcome.applied["videos still on YouTube"] == "2 of 3 checked"
    assert outcome.problems == [f"the playlist is gone, but these of its videos no longer show on YouTube: {B}"]


def test_entries_youtube_lists_as_unavailable_are_not_checked(monkeypatch, cfg):
    info = make_info(videos=((A, "Ta"), (B, "[Private video]"), (C, "[Deleted video]")))
    steps = DeleteSteps(monkeypatch, info, watch={B: GONE, C: GONE})
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "done" and steps.watched == [A]
    assert outcome.applied["videos still on YouTube"] == "1 of 1 checked"


def test_an_empty_playlist_is_deleted_with_nothing_to_check(monkeypatch, cfg):
    steps = DeleteSteps(monkeypatch, make_info(videos=()))
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "done" and steps.watched == []
    assert outcome.applied["videos still on YouTube"] == "0 of 0 checked"


def test_failure_after_the_confirm_click_is_needs_attention_with_evidence(monkeypatch, cfg):
    DeleteSteps(monkeypatch, make_info())

    def broken(page, channel):
        raise RuntimeError("list exploded\nmore")

    monkeypatch.setattr(spm, "read_channel_playlists", broken)
    _, outcome = run_delete(DeletePage(), cfg)
    assert outcome.status == "needs_attention" and outcome.changed is True
    assert outcome.problems == ["check the playlist is gone: list exploded"]
    assert outcome.evidence == ["/evidence/playlist delete check the playlist is gone"]


def test_failure_before_the_confirm_click_is_failed(monkeypatch, cfg):
    DeleteSteps(monkeypatch, make_info())

    class Broken(DeletePage):
        def goto(self, url):
            raise RuntimeError("no page\nmore")

    got, outcome = run_delete(Broken(), cfg)
    assert outcome.status == "failed" and outcome.changed is False
    assert outcome.problems == ["open the playlist's edit page: no page"] and got is not None
