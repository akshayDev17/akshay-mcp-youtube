"""Shared MCPServer instance; imported by every tools/*/tool.py for @app.tool() registration."""

from mcp.server import MCPServer

app = MCPServer(
    name="YouTube Analyzer & Uploader",
    instructions=(
        "Extract YouTube video metadata, transcripts, and comments. "
        "Comment tools return explicit paging state; loop on next_cursor "
        "until has_more is false. Super Thanks amounts are reported when present. "
        "Upload videos to the owner's configured channels with upload_yt_video or "
        "upload_yt_series: uploads are public by default (use visibility or "
        "publish_at to change that), run one at a time as server-side jobs, and "
        "report a job id to follow with get_yt_upload_status. Edit an existing "
        "video's title, description, thumbnail, captions or visibility with "
        "edit_yt_video (the video file itself cannot be replaced). If a channel needs "
        "signing in, a browser window opens on the owner's machine; tell the person "
        "to sign in there, then keep checking the job's status. Create a playlist "
        "with create_yt_playlist: ask the user for its visibility (there is no "
        "default) and which videos, propose a name if they gave none, preview it, "
        "and confirm the video order with the user before creating it. Change an "
        "existing playlist (name, description, visibility, which videos it holds, "
        "their order) with edit_yt_playlist. Deleting is permanent: delete_yt_video, "
        "and delete_yt_playlist (which never deletes the playlist's videos), each "
        "preview first (the default), show the user what would be deleted, and call "
        "again with preview=false only after the user explicitly confirms."
    ),
)
