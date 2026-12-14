"""Tests for editing and deleting playlists: request validation, planning, judging the
read-back and the report text (no Studio)."""

import itertools
import random

import pytest

from mcp_youtube_extract.shared.upload.backend import ChangeOutcome
from mcp_youtube_extract.shared.upload.playlist import VideoFacts
from mcp_youtube_extract.shared.upload.playlist_manage import (
    PlaylistEditPreview,
    PlaylistInfo,
    PlaylistRow,
    PlaylistVideo,
    build_playlist_delete_spec,
    build_playlist_edit_spec,
    edit_problems,
    edit_status,
    final_membership,
    format_delete_outcome,
    format_delete_preview,
    format_edit_outcome,
    format_edit_preview,
    judge_playlist_edit,
    reorder_moves,
    resolve_playlist,
)

from .conftest import MAIN, SECOND

A, B, C, D, E = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd", "eeeeeeeeeee"
PL = "PLJMQ13QdSb1s"


def edit(cfg, **overrides):
    params = {"playlist": PL}
    params.update(overrides)
    return build_playlist_edit_spec(params, cfg)


def edit_problems_of(cfg, **overrides):
    spec, problems = edit(cfg, **overrides)
    assert spec is None
    return problems


def info(videos=(A, B, C), name="Course", visibility="private", description="", sort="Manually sorted in YouTube"):
    return PlaylistInfo(PL, name, visibility, description, sort, tuple(PlaylistVideo(v, f"T{v[0]}") for v in videos))


# -- build_playlist_edit_spec ------------------------------------------------------------


def test_every_field_request(cfg):
    spec, problems = edit(
        cfg, channel="second", name="  New   name ", description="Line 1\r\nLine 2", visibility=" Unlisted ",
        add_video_ids=[D], remove_video_ids=[A], video_order=[B, C, D], preview=False,
    )
    assert problems == []
    assert spec.requested == ["add videos", "remove videos", "name", "description", "visibility", "video order"]
    assert spec.channel.channel_id == SECOND and spec.playlist == PL
    assert spec.name == "New name" and spec.description == "Line 1\nLine 2" and spec.visibility == "unlisted"
    assert spec.add_video_ids == (D,) and spec.remove_video_ids == (A,) and spec.video_order == (B, C, D)


def test_only_the_given_fields_are_requested(cfg):
    spec, _ = edit(cfg, name="X", channel=None, description=None)
    assert spec.requested == ["name"] and spec.description is None and spec.visibility is None
    assert spec.add_video_ids == () and spec.remove_video_ids == () and spec.video_order is None
    assert spec.channel.name == "main"


def test_playlist_name_whitespace_is_collapsed(cfg):
    spec, _ = build_playlist_edit_spec({"playlist": "  My   list ", "visibility": "public"}, cfg)
    assert spec.playlist == "My list"


def test_empty_description_clears(cfg):
    spec, problems = edit(cfg, description="")
    assert problems == [] and spec.description == "" and spec.requested == ["description"]


def test_playlist_is_required(cfg):
    spec, problems = build_playlist_edit_spec({"name": "X"}, cfg)
    assert spec is None and any(p.startswith("playlist is required") for p in problems)
    assert any(p.startswith("playlist is required") for p in build_playlist_edit_spec({"playlist": "  ", "name": "X"}, cfg)[1])


def test_unknown_field_and_channel(cfg):
    found = edit_problems_of(cfg, name="X", title="Y", channel="nope")
    assert "unknown field 'title'" in found and any("unknown channel 'nope'" in p for p in found)


def test_nothing_to_change(cfg):
    assert any(p.startswith("nothing to change") for p in edit_problems_of(cfg))
    assert any(p.startswith("nothing to change") for p in edit_problems_of(cfg, channel="main", preview=True))
    assert any(p.startswith("nothing to change") for p in edit_problems_of(cfg, add_video_ids=[], remove_video_ids=[]))


def test_name_rules(cfg):
    assert "name is empty" in edit_problems_of(cfg, name="   ")
    assert any("151 characters" in p for p in edit_problems_of(cfg, name="x" * 151))
    assert any("'<' or '>'" in p for p in edit_problems_of(cfg, name="a <b>"))
    assert edit(cfg, name="x" * 150)[1] == []


def test_description_rules(cfg):
    assert any("5001 characters" in p for p in edit_problems_of(cfg, description="x" * 5001))
    assert edit(cfg, description="x" * 5000)[1] == []
    assert "description must not contain < or >" in edit_problems_of(cfg, description="1 > 0")
    assert "description must be text" in edit_problems_of(cfg, description=5)


@pytest.mark.parametrize("visibility,expected", [("public", "public"), ("PRIVATE", "private"), (" Unlisted ", "unlisted")])
def test_visibility_is_case_insensitive(cfg, visibility, expected):
    assert edit(cfg, visibility=visibility)[0].visibility == expected


@pytest.mark.parametrize("visibility", ["scheduled", "", "  ", 3])
def test_invalid_visibility(cfg, visibility):
    assert any("must be one of: public, unlisted, private" in p for p in edit_problems_of(cfg, visibility=visibility))


def test_video_id_lists_are_validated(cfg):
    found = edit_problems_of(cfg, add_video_ids=["short", A, A], remove_video_ids=[f"https://youtu.be/{B}"])
    assert any("add_video_ids 1: 'short' is not an 11-character" in p for p in found)
    assert any("add_video_ids 3: " + A + " is already at position 1" in p for p in found)
    assert any(p.startswith("remove_video_ids 1:") for p in found)


@pytest.mark.parametrize("field", ["add_video_ids", "remove_video_ids", "video_order"])
def test_video_id_lists_must_be_lists(cfg, field):
    assert any("must be a list of 11-character" in p for p in edit_problems_of(cfg, **{field: A}))


def test_add_and_remove_must_not_name_the_same_video(cfg):
    found = edit_problems_of(cfg, add_video_ids=[A, B], remove_video_ids=[B])
    assert f"add_video_ids and remove_video_ids both name {B}" in found


def test_video_order_must_be_a_full_nonempty_list_without_duplicates(cfg):
    assert any("video_order is empty" in p for p in edit_problems_of(cfg, video_order=[]))
    assert any("video_order 2: " + A + " is already at position 1" in p for p in edit_problems_of(cfg, video_order=[A, A]))
    spec, _ = edit(cfg, video_order=[C, A, B])
    assert spec.video_order == (C, A, B) and spec.requested == ["video order"]


def test_all_problems_are_reported_together(cfg):
    assert len(edit_problems_of(cfg, name="", visibility="x", add_video_ids=["bad"])) >= 3


# -- build_playlist_delete_spec -----------------------------------------------------------


def test_delete_spec(cfg):
    spec, problems = build_playlist_delete_spec({"playlist": " Course ", "channel": "second", "preview": False}, cfg)
    assert problems == [] and spec.playlist == "Course" and spec.channel.channel_id == SECOND
    assert build_playlist_delete_spec({"playlist": PL}, cfg)[0].channel.channel_id == MAIN


def test_delete_spec_problems(cfg):
    spec, problems = build_playlist_delete_spec({"name": "x", "channel": "nope"}, cfg)
    assert spec is None
    assert "unknown field 'name'" in problems and any(p.startswith("playlist is required") for p in problems)
    assert any("unknown channel 'nope'" in p for p in problems)


# -- resolve_playlist -----------------------------------------------------------------


ROWS = [
    PlaylistRow("PLone", "Course", "private", 3),
    PlaylistRow("PLtwo", "Other", "public", 1),
    PlaylistRow("PLthree", "Dup", "public", 0),
    PlaylistRow("PLfour", "Dup", "private", 2),
]


def test_resolve_by_id(cfg):
    row, problem = resolve_playlist("PLtwo", ROWS, cfg.resolve_channel(None))
    assert row.name == "Other" and problem is None


def test_resolve_by_exact_name(cfg):
    row, problem = resolve_playlist("Course", ROWS, cfg.resolve_channel(None))
    assert row.playlist_id == "PLone" and problem is None


def test_resolve_ignores_whitespace_differences_in_the_listed_name(cfg):
    row, _ = resolve_playlist("Course", [PlaylistRow("PLx", "  Course  ", None, None)], cfg.resolve_channel(None))
    assert row.playlist_id == "PLx"


def test_resolve_ambiguous_name_lists_the_ids(cfg):
    row, problem = resolve_playlist("Dup", ROWS, cfg.resolve_channel(None))
    assert row is None and "2 playlists named 'Dup'" in problem and "PLthree, PLfour" in problem and "pass the id" in problem


def test_resolve_is_case_sensitive_and_exact(cfg):
    assert resolve_playlist("course", ROWS, cfg.resolve_channel(None))[0] is None
    assert resolve_playlist("Cour", ROWS, cfg.resolve_channel(None))[0] is None


def test_resolve_refuses_ids_not_on_the_channel(cfg):
    row, problem = resolve_playlist("PLforeign000", ROWS, cfg.resolve_channel(None))
    assert row is None
    assert "neither the id nor the exact name" in problem and "'main'" in problem and MAIN in problem
    assert "nothing was changed" in problem


def test_resolve_by_id_wins_over_a_name(cfg):
    rows = [PlaylistRow("PLone", "PLtwo", None, None), PlaylistRow("PLtwo", "Real", None, None)]
    assert resolve_playlist("PLtwo", rows, cfg.resolve_channel(None))[0].name == "Real"


# -- final_membership and edit_problems ------------------------------------------------


def test_final_membership_removes_then_appends(cfg):
    spec, _ = edit(cfg, add_video_ids=[D, E], remove_video_ids=[B])
    assert final_membership(spec, info()) == [A, C, D, E]
    spec, _ = edit(cfg, name="x")
    assert final_membership(spec, info()) == [A, B, C]


def facts(*ids, problem=None):
    return [VideoFacts(v, title=f"T{v[0]}", visibility="private", problem=problem) for v in ids]


def plan_problems(cfg, rows=(), add_facts=(), **overrides):
    spec, problems = edit(cfg, **overrides)
    assert spec is not None, problems
    return edit_problems(spec, info(), list(rows), list(add_facts))


def test_a_clean_plan_has_no_problems(cfg):
    spec, _ = edit(cfg, name="New", add_video_ids=[D], remove_video_ids=[A], video_order=[D, B, C])
    rows = [PlaylistRow(PL, "Course", "private", 3), *ROWS[1:]]
    assert edit_problems(spec, info(), rows, facts(D)) == []


def test_add_of_a_video_already_in_the_playlist(cfg):
    assert plan_problems(cfg, add_facts=facts(B), add_video_ids=[B]) == [f"video {B} is already in the playlist"]


def test_remove_of_a_video_not_in_the_playlist(cfg):
    assert plan_problems(cfg, remove_video_ids=[D]) == [f"video {D} is not in the playlist, so it cannot be removed"]


def test_unreadable_video_to_add(cfg):
    found = plan_problems(cfg, add_facts=facts(D, problem="could not be read from Studio"), add_video_ids=[D])
    assert found == [f"video {D} cannot be added: could not be read from Studio"]


def test_name_collision_with_another_playlist(cfg):
    rows = [PlaylistRow(PL, "Course", None, 3), PlaylistRow("PLother", "Taken", None, 1)]
    [problem] = plan_problems(cfg, rows=rows, name="Taken")
    assert "another playlist named 'Taken'" in problem


def test_name_equal_to_its_own_current_name_is_not_a_collision(cfg):
    rows = [PlaylistRow(PL, "Course", None, 3), PlaylistRow("PLother", "Taken", None, 1)]
    assert plan_problems(cfg, rows=rows, name="Course") == []


def test_name_collision_ignores_whitespace_in_listed_names(cfg):
    rows = [PlaylistRow("PLother", "  Taken ", None, 1)]
    assert len(plan_problems(cfg, rows=rows, name="Taken")) == 1


def test_adding_videos_is_refused_while_another_playlist_shares_the_name(cfg):
    rows = [PlaylistRow("PLfirst", " Course  ", None, 1), PlaylistRow(PL, "Course", None, 3)]
    [problem] = plan_problems(cfg, rows=rows, add_facts=facts(D), add_video_ids=[D])
    assert "another playlist named 'Course' (PLfirst)" in problem and "rename one of them" in problem
    [problem] = plan_problems(cfg, rows=rows, add_facts=facts(D), add_video_ids=[D], name="Course 2")
    assert "another playlist named 'Course' (PLfirst)" in problem


def test_a_shared_name_stops_only_adding_videos(cfg):
    rows = [PlaylistRow("PLfirst", "Course", None, 1), PlaylistRow(PL, "Course", None, 3)]
    assert plan_problems(cfg, rows=rows, remove_video_ids=[A], video_order=[C, B]) == []
    assert plan_problems(cfg, rows=rows, name="Course 2", description="d", visibility="public") == []


def test_video_order_must_match_the_final_membership(cfg):
    found = plan_problems(cfg, video_order=[A, B, D])
    assert f"video_order leaves out playlist videos: {C}" in found
    assert f"video_order names videos that will not be in the playlist: {D}" in found
    found = plan_problems(cfg, remove_video_ids=[B], video_order=[A, B, C])
    assert found == [f"video_order names videos that will not be in the playlist: {B}"]


def test_video_order_counts_added_videos(cfg):
    assert plan_problems(cfg, add_facts=facts(D), add_video_ids=[D], video_order=[D, C, B, A]) == []


# -- reorder_moves ---------------------------------------------------------------------------


def apply_moves(current, moves):
    items = list(current)
    for video_id, where in moves:
        items.remove(video_id)
        items.insert(0, video_id) if where == "top" else items.append(video_id)
    return items


def test_sorted_playlist_needs_no_moves():
    assert reorder_moves([A, B, C], [A, B, C]) == []
    assert reorder_moves([], []) == []


def test_moving_the_last_video_to_the_top_costs_one_move():
    assert reorder_moves([A, B, C, D], [D, A, B, C]) == [(D, "top")]


def test_moving_the_first_video_to_the_bottom_costs_one_move():
    assert reorder_moves([A, B, C, D], [B, C, D, A]) == [(A, "bottom")]


def test_videos_already_in_relative_order_are_left_alone():
    assert reorder_moves([A, B, C, D], [A, B, D, C]) == [(C, "bottom")]
    assert reorder_moves([A, B, C, D], [B, A, C, D]) == [(B, "top")]


def test_swapping_the_ends_reaches_the_target():
    moves = reorder_moves([A, B, C, D], [D, B, C, A])
    assert apply_moves([A, B, C, D], moves) == [D, B, C, A]


def test_reorder_reaches_the_target_for_random_permutations():
    rng = random.Random(7)
    for size in range(1, 8):
        base = [chr(ord("a") + i) * 11 for i in range(size)]
        for _ in range(60):
            current, target = rng.sample(base, size), rng.sample(base, size)
            moves = reorder_moves(current, target)
            assert apply_moves(current, moves) == target
            assert len(moves) <= size
            assert (moves == []) == (current == target)


def test_reorder_uses_the_fewest_moves():
    """Breadth-first search over every order of up to five videos finds the true minimum."""
    for size in range(1, 6):
        orders = list(itertools.permutations(range(size)))
        for current in orders:
            distance, frontier = {current: 0}, [current]
            while frontier:
                following = []
                for order in frontier:
                    for video in order:
                        rest = [v for v in order if v != video]
                        for moved in ([video] + rest, rest + [video]):
                            if tuple(moved) not in distance:
                                distance[tuple(moved)] = distance[order] + 1
                                following.append(tuple(moved))
                frontier = following
            for target in orders:
                moves = reorder_moves(list(current), list(target))
                assert apply_moves(current, moves) == list(target)
                assert len(moves) == distance[target], (current, target, moves)


# -- judge_playlist_edit and edit_status ----------------------------------------------------


def judged(cfg, observed, errors=None, **overrides):
    spec, problems = edit(cfg, **overrides)
    assert spec is not None, problems
    return judge_playlist_edit(spec, info(), observed, errors or {})


SEEN = {"name": "New", "description": "Some  text\n", "visibility": "public", "sort": "Manually sorted in YouTube",
        "video_ids": [D, B, C]}


def test_every_change_applied(cfg):
    spec, _ = edit(cfg, name="New", description="Some text", visibility="public", add_video_ids=[D],
                   remove_video_ids=[A], video_order=[D, B, C])
    applied, problems = judge_playlist_edit(spec, info(), SEEN, {})
    assert problems == []
    assert applied == {
        "videos added": D, "videos removed": A, "name": "New", "description": "9 characters",
        "visibility": "public", "video order": "3 videos, manually sorted",
    }
    assert edit_status(applied, problems, touched=True) == "done"


def test_name_not_applied(cfg):
    applied, problems = judged(cfg, {**SEEN, "name": "Old"}, name="New")
    assert applied == {} and problems == ["name not applied: Studio shows 'Old', expected 'New'"]
    assert edit_status(applied, problems, touched=True) == "needs_attention"
    assert edit_status(applied, problems, touched=False) == "failed"


def test_name_compare_collapses_whitespace(cfg):
    assert judged(cfg, {"name": "My   list"}, name="My list")[0] == {"name": "My list"}


def test_description_not_applied_and_unread(cfg):
    _, problems = judged(cfg, {**SEEN, "description": "other"}, description="Some text")
    assert problems == ["description not applied: Studio shows 'other', expected 'Some text'"]
    _, problems = judged(cfg, {}, description="Some text")
    assert "Studio shows nothing" in problems[0]


def test_cleared_description(cfg):
    applied, problems = judged(cfg, {"description": "\n"}, description="")
    assert applied == {"description": "cleared"} and problems == []
    assert judged(cfg, {"description": "left"}, description="")[1][0].startswith("description not applied")


def test_visibility_not_applied(cfg):
    applied, problems = judged(cfg, {**SEEN, "visibility": "private"}, visibility="public")
    assert applied == {} and problems == ["visibility not applied: Studio shows private, expected public"]


def test_add_videos_applied_and_not(cfg):
    assert judged(cfg, {"video_ids": [A, B, C, D, E]}, add_video_ids=[D, E])[0] == {"videos added": f"{D}, {E}"}
    applied, problems = judged(cfg, {"video_ids": [A, B, C, D]}, add_video_ids=[D, E])
    assert applied == {} and problems == [f"add videos not applied: not in the playlist: {E}"]


def test_remove_videos_applied_and_not(cfg):
    assert judged(cfg, {"video_ids": [B, C]}, remove_video_ids=[A])[0] == {"videos removed": A}
    applied, problems = judged(cfg, {"video_ids": [A, B, C]}, remove_video_ids=[A])
    assert applied == {} and problems == [f"remove videos not applied: still in the playlist: {A}"]


def test_unread_playlist_contents_fail_add_and_remove(cfg):
    assert judged(cfg, {}, add_video_ids=[D])[1] == [f"add videos not applied: not in the playlist: {D}"]
    assert judged(cfg, {}, remove_video_ids=[A])[1] == [f"remove videos not applied: still in the playlist: {A}"]


def test_video_order_applied_and_not(cfg):
    assert judged(cfg, {"video_ids": [C, A, B]}, video_order=[C, A, B])[0] == {"video order": "3 videos, manually sorted"}
    applied, problems = judged(cfg, {"video_ids": [A, B, C]}, video_order=[C, A, B])
    assert applied == {} and problems == [f"video order not applied: the playlist shows {A}, {B}, {C}, expected {C}, {A}, {B}"]
    assert "shows no videos" in judged(cfg, {}, video_order=[C, A, B])[1][0]


def test_errors_override_observations(cfg):
    applied, problems = judged(cfg, SEEN, {"name": "not applied (set name: timeout)"}, name="New", visibility="public")
    assert applied == {"visibility": "public"}
    assert problems == ["name not applied (set name: timeout)"]
    assert edit_status(applied, problems, touched=False) == "needs_attention"


def test_nothing_applied_and_untouched_is_failed(cfg):
    applied, problems = judged(cfg, {}, {"name": "not applied (open the playlist's edit page: gone)"}, name="New")
    assert edit_status(applied, problems, touched=False) == "failed"


def test_unplanned_membership_is_a_problem(cfg):
    applied, problems = judged(cfg, {"video_ids": [A, B, C, D, E]}, add_video_ids=[D])
    assert applied == {"videos added": D}
    assert problems == [f"the playlist holds videos that were not planned: {E}"]
    _, problems = judged(cfg, {"video_ids": [A, C, E]}, remove_video_ids=[B])
    assert problems == [f"the playlist holds videos that were not planned: {E}"]
    # a failed add is reported once, not again as a missing video
    _, problems = judged(cfg, {"video_ids": [A, C]}, add_video_ids=[D], remove_video_ids=[B])
    assert problems == [f"add videos not applied: not in the playlist: {D}"]


def test_membership_is_not_judged_for_edits_that_leave_it_alone(cfg):
    assert judged(cfg, {"name": "New", "video_ids": [E]}, name="New")[1] == []


# -- text -----------------------------------------------------------------------------------


def make_spec(cfg, **overrides):
    spec, problems = edit(cfg, **overrides)
    assert spec is not None, problems
    return spec


def test_edit_preview_shows_before_after_and_the_resulting_order(cfg):
    spec = make_spec(cfg, name="New", description="Fresh", visibility="public", add_video_ids=[D],
                     remove_video_ids=[A], video_order=[D, C, B])
    text = format_edit_preview(spec, PlaylistEditPreview(info(description="Old"), facts(D), []))
    assert text.startswith("=== PLAYLIST EDIT PREVIEW (nothing changed) ===")
    assert "Name: 'Course' -> 'New'" in text and "Description: 'Old' -> 'Fresh'" in text
    assert "Visibility: private -> public" in text
    assert "the videos themselves stay on the channel" in text and f"- {A} Ta" in text
    assert f"- {D} Td" in text
    assert text.index(f"1. {D}") < text.index(f"2. {C}") < text.index(f"3. {B}")
    assert "manual sort" in text and "preview=false" in text and "Cannot edit" not in text


def test_edit_preview_of_a_partial_edit_marks_what_stays(cfg):
    text = format_edit_preview(make_spec(cfg, visibility="public"), PlaylistEditPreview(info(), [], []))
    assert "Name: 'Course' (unchanged)" in text and "Visibility: private -> public" in text
    assert f"1. {A}" in text and f"3. {C}" in text and "Description" not in text


def test_edit_preview_says_where_added_videos_go(cfg):
    text = format_edit_preview(make_spec(cfg, add_video_ids=[D]), PlaylistEditPreview(info(), facts(D), []))
    assert "added videos go to the end" in text and text.index(f"3. {C}") < text.index(f"4. {D}")


def test_edit_preview_of_a_cleared_description(cfg):
    text = format_edit_preview(make_spec(cfg, description=""), PlaylistEditPreview(info(description="Old"), [], []))
    assert "Description: 'Old' -> cleared" in text


def test_edit_preview_with_problems(cfg):
    spec = make_spec(cfg, remove_video_ids=[D])
    text = format_edit_preview(spec, PlaylistEditPreview(info(), [], ["video x is not in the playlist"]))
    assert "Cannot edit as asked:" in text and "- video x is not in the playlist" in text
    assert "preview=false" not in text and "Playlist videos after the edit" not in text


def test_edit_preview_when_the_playlist_was_not_found(cfg):
    spec = make_spec(cfg, name="New")
    text = format_edit_preview(spec, PlaylistEditPreview(None, [], ["not on the channel"]))
    assert f"Playlist: {PL} (not found)" in text and "- not on the channel" in text


def test_delete_preview_names_the_videos_and_says_they_stay(cfg):
    spec, _ = build_playlist_delete_spec({"playlist": PL}, cfg)
    text = format_delete_preview(spec, info(), [])
    assert text.startswith("=== PLAYLIST DELETE PREVIEW (nothing deleted) ===")
    assert "Name: Course" in text and "Visibility: private" in text and "(3)" in text
    assert text.index(f"1. {A} Ta") < text.index(f"2. {B} Tb") < text.index(f"3. {C} Tc")
    assert "does NOT delete these videos" in text and "every one of them stays on the channel" in text
    assert "preview=false" in text and "Cannot delete" not in text


def test_delete_preview_not_found(cfg):
    spec, _ = build_playlist_delete_spec({"playlist": "Nope"}, cfg)
    text = format_delete_preview(spec, None, ["'Nope' is neither the id nor the exact name"])
    assert "Playlist: Nope (not found)" in text and "Cannot delete:" in text and "preview=false" not in text
    assert "does NOT delete" not in text


@pytest.mark.parametrize("status,changed,headline", [
    ("done", True, "Playlist edited (status: done)"),
    ("needs_attention", True, "Playlist edit needs attention (status: needs_attention)"),
    ("needs_attention", False, "Playlist not edited; needs attention (status: needs_attention)"),
    ("failed", False, "Playlist not edited (status: failed)"),
])
def test_edit_outcome_headlines(cfg, status, changed, headline):
    outcome = ChangeOutcome(status, changed=changed, applied={"name": "New"}, problems=["p1"], evidence=["/e/1.png"])
    text = format_edit_outcome(make_spec(cfg, name="New"), info(), outcome)
    assert text.startswith(headline)
    assert f"list={PL}" in text and "  name: New" in text and "- p1" in text and "  /e/1.png" in text
    assert ("fix what is listed in YouTube Studio" in text) == (status == "needs_attention" and changed)


def test_edit_outcome_without_a_playlist(cfg):
    text = format_edit_outcome(make_spec(cfg, name="New"), None, ChangeOutcome("failed", problems=["not found"]))
    assert "list=" not in text and "- not found" in text


@pytest.mark.parametrize("status,changed,headline", [
    ("done", True, "Playlist deleted (status: done)"),
    ("needs_attention", True, "Playlist delete needs attention (status: needs_attention)"),
    ("needs_attention", False, "Playlist not deleted; needs attention (status: needs_attention)"),
    ("failed", False, "Playlist not deleted (status: failed)"),
])
def test_delete_outcome_headlines(cfg, status, changed, headline):
    spec, _ = build_playlist_delete_spec({"playlist": PL}, cfg)
    outcome = ChangeOutcome(status, changed=changed, applied={"deleted": "'Course'"}, problems=["p1"], evidence=["/e/1.png"])
    text = format_delete_outcome(spec, info(), outcome)
    assert text.startswith(headline)
    assert f"Playlist: Course ({PL})" in text and "  deleted: 'Course'" in text and "- p1" in text
    assert ("check the channel's Playlists" in text) == (status == "needs_attention" and changed)
