"""MCP tool: delete_yt_playlist — preview, then permanently delete, a playlist (never its videos)."""

from datetime import datetime, timezone

from ..._app import app
from ...shared.logger import get_logger
from ...shared.upload import service
from ...shared.upload.config import ConfigError
from ...shared.upload.jobs import format_status, new_job
from ...shared.upload.playlist_manage import build_playlist_delete_spec

logger = get_logger(__name__)


@app.tool(
    description=(
        "Permanently delete a playlist from one of the owner's configured YouTube channels, "
        "through YouTube Studio in the channel's signed-in browser profile. `playlist` is the "
        "playlist's id (PL…) or its exact name, and must be one of the channel's own "
        "playlists. Only the playlist is deleted: the videos it contains stay on the channel "
        "and are never touched. Deleting the playlist cannot be undone. So call first with "
        "preview=true (the default): it deletes nothing, and reports the playlist's name, "
        "visibility and its videos in order, stating that the videos stay. Show that to the "
        "user and ask for explicit confirmation; only after they confirm, call again with the "
        "same arguments and preview=false to delete it. After deleting, the result checks the "
        "playlist is gone from the channel's Playlists and that every video it held still "
        "exists on YouTube, and reports done, needs_attention (the delete was confirmed but "
        "something could not be confirmed, or a video no longer shows) or failed (nothing was "
        "deleted). Preview and delete run as jobs, one at a time with uploads; if the channel "
        "needs signing in, a browser window opens on the owner's machine. If the job has not "
        "finished within the call, the reply gives a job id: check it with get_yt_upload_status."
    ),
)
def delete_yt_playlist(
    playlist: str,
    channel: str | None = None,
    preview: bool = True,
) -> str:
    """
    Preview or delete a playlist.

    Args:
        playlist: The playlist's id (PL…) or its exact name; one of the channel's own playlists.
        channel: Configured channel name or channel id; default channel if omitted.
        preview: True (default) only shows what would be deleted; False deletes the playlist (not its videos).
    """
    params = {"playlist": playlist, "channel": channel}
    logger.info(f"MCP tool called: delete_yt_playlist with {params}, preview={preview}")
    try:
        runner = service.get_runner()
        spec, problems = build_playlist_delete_spec(params, runner.config)
        if spec is None:
            return "Not deleted:\n" + "\n".join(f"- {p}" for p in problems)
        job = new_job("playlist_delete", [{**params, "preview": preview}], None, datetime.now(timezone.utc))
        runner.submit(job)
        final = runner.wait(job.job_id, runner.config.call_wait_s)
        status = format_status(final, datetime.now(timezone.utc))
        if final.finished:
            return status
        return (
            f"Still running as playlist delete job {job.job_id}; call get_yt_upload_status with "
            f"job_id='{job.job_id}' to follow it.\n\n{status}"
        )
    except ConfigError as e:
        return f"Upload tools are not configured: {e}"
    except Exception as e:
        logger.error(f"Error in delete_yt_playlist: {e}", exc_info=True)
        return f"Error deleting playlist: {e}"
