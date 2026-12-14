"""MCP tool: edit_yt_playlist — preview, then apply, changes to an existing playlist."""

from datetime import datetime, timezone

from ..._app import app
from ...shared.logger import get_logger
from ...shared.upload import service
from ...shared.upload.config import ConfigError
from ...shared.upload.jobs import format_status, new_job
from ...shared.upload.playlist_manage import build_playlist_edit_spec

logger = get_logger(__name__)


@app.tool(
    description=(
        "Edit an existing playlist on one of the owner's configured YouTube channels, through "
        "YouTube Studio in the channel's signed-in browser profile. `playlist` is the "
        "playlist's id (PL…) or its exact name, and must be one of the channel's own playlists. "
        "One call changes any combination of: name; description (playlists do have one in "
        "Studio; description='' clears it); visibility ('public', 'unlisted' or 'private'); "
        "which videos are in the playlist (add_video_ids: the channel's own 11-character video "
        "ids, added to the end; remove_video_ids: videos taken out of the playlist, which "
        "never deletes the videos themselves); and the order of its videos (video_order: the "
        "playlist's FULL list of video ids in the wanted order, counting any added and "
        "removed in the same call; it switches the playlist to Studio's manual sort). Fields "
        "you leave out are not touched. A name another playlist of the channel already uses is "
        "refused, and so is adding videos while another playlist shares this playlist's name "
        "(rename one of them first). Call first with preview=true (the default): it changes nothing, and shows the "
        "playlist as it is, each planned change and the resulting video order, or why the "
        "request cannot be applied. Show that to the user and confirm; only after they "
        "confirm, call again with the same arguments and preview=false to apply it. The result "
        "reads every change back from Studio and reports it as applied or not: done (all "
        "applied), needs_attention (something did not apply or could not be confirmed; fix "
        "what is listed in Studio, do not repeat blindly) or failed (nothing changed). "
        "Preview and edit run as jobs, one at a time with uploads; each video takes a few "
        "seconds, and if the channel needs signing in, a browser window opens on the owner's "
        "machine. If the job has not finished within the call, the reply gives a job id: "
        "check it with get_yt_upload_status."
    ),
)
def edit_yt_playlist(
    playlist: str,
    channel: str | None = None,
    name: str | None = None,
    description: str | None = None,
    visibility: str | None = None,
    add_video_ids: list[str] | None = None,
    remove_video_ids: list[str] | None = None,
    video_order: list[str] | None = None,
    preview: bool = True,
) -> str:
    """
    Preview or edit a playlist.

    Args:
        playlist: The playlist's id (PL…) or its exact name; one of the channel's own playlists.
        channel: Configured channel name or channel id; default channel if omitted.
        name: New playlist title (at most 150 characters, no < or >).
        description: New description (at most 5000 characters, no < or >); '' clears it.
        visibility: 'public', 'unlisted' or 'private'.
        add_video_ids: The channel's 11-character video ids to add, to the end of the playlist.
        remove_video_ids: 11-character video ids to take out of the playlist (the videos stay on the channel).
        video_order: The playlist's full list of 11-character video ids in the wanted order, after any additions and removals.
        preview: True (default) only shows what would change; False applies it.
    """
    params = {
        k: v for k, v in {
            "playlist": playlist, "channel": channel, "name": name, "description": description,
            "visibility": visibility, "add_video_ids": add_video_ids,
            "remove_video_ids": remove_video_ids, "video_order": video_order,
        }.items() if v is not None
    }
    logger.info(f"MCP tool called: edit_yt_playlist with {params}, preview={preview}")
    try:
        runner = service.get_runner()
        spec, problems = build_playlist_edit_spec(params, runner.config)
        if spec is None:
            return "Not edited:\n" + "\n".join(f"- {p}" for p in problems)
        job = new_job("playlist_edit", [{**params, "preview": preview}], None, datetime.now(timezone.utc))
        runner.submit(job)
        final = runner.wait(job.job_id, runner.config.call_wait_s)
        status = format_status(final, datetime.now(timezone.utc))
        if final.finished:
            return status
        return (
            f"Still running as playlist edit job {job.job_id}; call get_yt_upload_status with "
            f"job_id='{job.job_id}' to follow it.\n\n{status}"
        )
    except ConfigError as e:
        return f"Upload tools are not configured: {e}"
    except Exception as e:
        logger.error(f"Error in edit_yt_playlist: {e}", exc_info=True)
        return f"Error editing playlist: {e}"
