"""MCP tool: delete_yt_video — preview, then permanently delete, a video on a configured channel."""

from datetime import datetime, timezone

from ..._app import app
from ...shared.logger import get_logger
from ...shared.upload import service
from ...shared.upload.config import ConfigError
from ...shared.upload.jobs import format_status, new_job
from ...shared.upload.video_delete import build_video_delete_spec

logger = get_logger(__name__)


@app.tool(
    description=(
        "Permanently delete one of the owner's videos from a configured YouTube channel, by "
        "video id, through YouTube Studio in the channel's signed-in browser profile. Deleting "
        "cannot be undone: YouTube cannot restore the video, and its analytics and comments are "
        "lost. So call first with preview=true (the default): it deletes nothing, and reports "
        "the video's title, visibility and view count. Show that to the user and ask for "
        "explicit confirmation; only after they confirm, call again with the same arguments "
        "and preview=false to delete it. The video must belong to `channel` (a configured name "
        "or channel id; default: the configured default channel): an id that belongs to another "
        "channel, or to none, is refused and nothing is deleted. After deleting, the result "
        "checks YouTube shows the video unavailable and reports done (gone), needs_attention "
        "(the delete was confirmed but the video still shows, or a step failed after the "
        "confirmation) or failed (nothing was deleted). A playlist holding the video simply "
        "loses it. Preview and delete run as jobs, one at a time with uploads; if the channel "
        "needs signing in, a browser window opens on the owner's machine. If the job has not "
        "finished within the call, the reply gives a job id: check it with get_yt_upload_status."
    ),
)
def delete_yt_video(
    video_id: str,
    channel: str | None = None,
    preview: bool = True,
) -> str:
    """
    Preview or delete one video.

    Args:
        video_id: The 11-character YouTube video id.
        channel: Configured channel name or channel id that owns the video; default channel if omitted.
        preview: True (default) only shows what would be deleted; False deletes it permanently.
    """
    params = {"video_id": video_id, "channel": channel}
    logger.info(f"MCP tool called: delete_yt_video with {params}, preview={preview}")
    try:
        runner = service.get_runner()
        spec, problems = build_video_delete_spec(params, runner.config)
        if spec is None:
            return "Not deleted:\n" + "\n".join(f"- {p}" for p in problems)
        job = new_job("video_delete", [{**params, "preview": preview}], None, datetime.now(timezone.utc))
        runner.submit(job)
        final = runner.wait(job.job_id, runner.config.call_wait_s)
        status = format_status(final, datetime.now(timezone.utc))
        if final.finished:
            return status
        return (
            f"Still running as video delete job {job.job_id}; call get_yt_upload_status with "
            f"job_id='{job.job_id}' to follow it.\n\n{status}"
        )
    except ConfigError as e:
        return f"Upload tools are not configured: {e}"
    except Exception as e:
        logger.error(f"Error in delete_yt_video: {e}", exc_info=True)
        return f"Error deleting video: {e}"
