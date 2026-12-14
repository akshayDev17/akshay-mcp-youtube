# Channel manage tools: delete, visibility, playlist edit and delete

Follow-up to [channel-upload-tools-design](2026-10-23-channel-upload-tools-design.md). Same
backend (YouTube Studio in the channel's own Brave profile), same single job queue, same
`channel` parameter, the same "validate before Studio opens, read every change back,
report done / needs_attention / failed, keep failure evidence" shape. This note records the
decisions and the Studio behaviour they rest on (observed live, Dec 2026).

## Tools

| Tool | What it does |
|---|---|
| `edit_yt_video` (+ `visibility`) | `private` / `unlisted` / `public`, saved with the other Details fields, read back |
| `delete_yt_video(video_id, channel?, preview=true)` | permanent; preview reports title, visibility, views |
| `edit_yt_playlist(playlist, channel?, name?, description?, visibility?, add_video_ids?, remove_video_ids?, video_order?, preview=true)` | fields left out stay untouched |
| `delete_yt_playlist(playlist, channel?, preview=true)` | removes the playlist only; its videos stay |

`playlist` is the playlist's id or its exact name (one parameter for edit and delete, so the
two tools cannot disagree). Both delete tools are preview-first: the default call deletes
nothing; only a second call with `preview=false`, after the user confirms, deletes.

## Decisions

- **Ownership is checked against the channel, not trusted to Studio.** A video's watch page
  embeds `videoDetails.channelId` (also for private videos when the owner is signed in); it
  must equal the configured channel. A playlist must appear in the channel's own Studio
  Playlists list (which is paginated, ten rows a page); system lists and other channels'
  playlists never do.
- **Playlists do have a description** (Studio's playlist edit page: Title, Description,
  Visibility, Default video order), so `description` is a real parameter.
- **Delete is confirmed against what the preview showed.** The delete dialog must contain the
  title/name read beforehand, or nothing is clicked.
- **Read-back proves the delete.** A deleted video's watch page shows a player response with
  no `videoDetails`; a deleted playlist is absent from the Playlists list and each video it
  held still has `videoDetails`. Unconfirmed after the confirm click is `needs_attention`,
  never `failed`.
- **Delete and playlist-edit jobs are never resumed** (`resume()` refuses them): the target
  may already be gone or changed, so the owner previews again.
- **`video_order` is the full list**, validated against the playlist after the requested
  additions and removals; it switches the playlist to "Manually sorted" and is applied with
  the fewest "Move to top" / "Move to bottom" menu actions (`reorder_moves`).
- **Out of scope:** replacing a video file, the publish schedule, banner/comments tools, the
  Data API backend, any change to the read-only tools.

## Studio behaviour that shaped the code

- Video visibility: the Details page's Visibility block opens a dialog with radios
  `PRIVATE` / `UNLISTED` / `PUBLIC` and a Done button; the page's Save commits. Studio takes
  several seconds to commit, so the read-back polls a fresh page instead of reading once.
- Video delete: Options > Delete opens a dialog (title, upload date, views, an "I understand"
  checkbox). Clicking "Delete forever" straight after ticking the box closes the dialog
  *without deleting*; the code waits a moment and watches for the `video/delete` response.
- Playlist details save: the Save button disables at once and the commit lands several
  seconds later; leaving the page early can lose it. The editor waits until a fresh page
  shows the saved values before moving on.
- Adding a video reuses the create flow's Playlists picker on the video's edit page. Removing
  and reordering use the owner's per-video menu on the playlist's youtube.com page ("Remove
  from <playlist>", "Move to top", "Move to bottom"; these exist while the playlist is
  manually sorted).
- Reading a watch page leaves for `about:blank` straight away so a preview does not add a view.
- **"We're still checking your content".** A Save that would publish a video whose content
  checks have not finished (seen right after an upload, with `visibility=public`) opens a
  dialog with "Publish anyway" and "Got it", and the Save never completes (the button stays
  enabled, so a plain wait for it to disable timed out after 60s). Save waits therefore poll
  for the dialog as well (`wait_until_saved`, `StillChecking` in `studio.py`). The edit keeps
  its evidence screenshot, clicks only "Got it" (never "Publish anyway"), reads the video from
  a fresh page and reports every field that is not as asked as `needs_attention`: "Studio is
  still checking this video's content and did not publish it; retry in a few minutes", plus
  the visibility the video still shows. Observed live: a retry about four minutes later
  succeeded. The same guard is on the Save of the video edit page used to add videos to a
  playlist and on the playlist details Save.

## Live-test safety

`tests/live` creates its own private videos and playlist, deletes them with the new delete
tools (also on failure), and never names a pre-existing item. `public` visibility is not
exercised live because it would notify subscribers; it is unit-tested.
