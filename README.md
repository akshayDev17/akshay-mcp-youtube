# MCP YouTube Extract

[![PyPI version](https://badge.fury.io/py/mcp-youtube-extract.svg)](https://badge.fury.io/py/mcp-youtube-extract)
[![Python 3.13+](https://img.shields.io/badge/python-3.13+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)

A Model Context Protocol (MCP) server for YouTube operations, demonstrating core MCP concepts including tools and logging.

**✨ No API Key Required!** Works out of the box using yt-info-extract for video metadata and yt-ts-extract for transcripts.

## Features

- **MCP Server**: A fully functional MCP server with:
  - **Tools**: Extract information from YouTube videos including metadata and transcripts
  - **Comprehensive Logging**: Detailed logging throughout the application
  - **Error Handling**: Robust error handling with fallback logic for transcripts
- **YouTube Integration**: Built-in YouTube capabilities using yt-info-extract and yt-ts-extract:
  - Extract video information (title, description, channel, publish date, view count)
  - Get video transcripts with intelligent fallback logic
  - Support for both manually created and auto-generated transcripts
  - No API key required for basic functionality

## 📦 Available on PyPI

This package is now available on PyPI! You can install it directly with:

```bash
pip install mcp-youtube-extract
```

Visit the package page: [mcp-youtube-extract on PyPI](https://pypi.org/project/mcp-youtube-extract/)

## Installation

### Quick Start (Recommended)

The easiest way to get started is to install from PyPI:

```bash
pip install mcp-youtube-extract
```

Or using pipx (recommended for command-line tools):

```bash
pipx install mcp-youtube-extract
```

This will install the latest version with all dependencies. You can then run the MCP server directly:

```bash
mcp_youtube_extract
```

### Using uv (Development)

For development or if you prefer uv:

```bash
# Install uv if you haven't already
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone and install the project
git clone https://github.com/sinjab/mcp_youtube_extract.git
cd mcp_youtube_extract

# Install dependencies (including dev dependencies)
uv sync --dev

# Set up your API key for development
cp .env.example .env
# Edit .env and add your YouTube API key
```

### From source

1. Clone the repository:
   ```bash
   git clone https://github.com/sinjab/mcp_youtube_extract.git
   cd mcp_youtube_extract
   ```

2. Install in development mode:
   ```bash
   uv sync --dev
   ```

## Configuration

### Environment Variables

**No configuration required!** The server works out of the box using yt-info-extract for metadata extraction.

**Optional:** For enhanced functionality, you can optionally set a YouTube API key:

```bash
# Optional YouTube API Configuration
YOUTUBE_API_KEY=your_youtube_api_key_here
```

**Optional:**
- `YOUTUBE_API_KEY`: Your YouTube Data API key (optional, provides additional fallback for metadata extraction)

### Getting Your YouTube API Key (Optional)

While not required, you can optionally set up a YouTube Data API key for enhanced functionality. Here's how to get one:

#### Step 1: Create a Google Cloud Project

1. Go to the [Google Cloud Console](https://console.cloud.google.com/)
2. Click "Select a project" at the top of the page
3. Click "New Project" and give it a name (e.g., "MCP YouTube Extract")
4. Click "Create"

#### Step 2: Enable the YouTube Data API

1. In your new project, go to the [API Library](https://console.cloud.google.com/apis/library)
2. Search for "YouTube Data API v3"
3. Click on it and then click "Enable"

#### Step 3: Create API Credentials

1. Go to the [Credentials page](https://console.cloud.google.com/apis/credentials)
2. Click "Create Credentials" and select "API Key"
3. Your new API key will be displayed - copy it immediately
4. Click "Restrict Key" to secure it (recommended)

#### Step 4: Restrict Your API Key (Recommended)

1. In the API key settings, click "Restrict Key"
2. Under "API restrictions", select "Restrict key"
3. Choose "YouTube Data API v3" from the dropdown
4. Click "Save"

#### Step 5: Set Up Billing (Required)

1. Go to the [Billing page](https://console.cloud.google.com/billing)
2. Link a billing account to your project
3. **Note**: YouTube Data API has a free tier of 10,000 units per day, which is typically sufficient for most use cases

#### API Key Usage Limits

- **Free Tier**: 10,000 units per day
- **Cost**: $5 per 1,000 units after free tier
- **Note**: API key is only used as a fallback when yt-info-extract fails
- Most users won't need an API key as yt-info-extract handles most requests

#### Security Best Practices

- **Never commit your API key** to version control
- **Use environment variables** as shown in the configuration section
- **Restrict your API key** to only the YouTube Data API
- **Monitor usage** in the Google Cloud Console

## Usage

### Running the MCP Server

#### Using PyPI Installation (Recommended)

```bash
# Install from PyPI
pip install mcp-youtube-extract

# Run the server
mcp_youtube_extract
```

#### Using Development Setup

```bash
# Using uv
uv run mcp_youtube_extract

# Or directly
python -m mcp_youtube_extract.server
```

### Running Tests

```bash
# Run all pytest tests
uv run pytest

# Run specific pytest test
uv run pytest tests/test_with_api_key.py

# Run tests with coverage
uv run pytest --cov=src/mcp_youtube_extract --cov-report=term-missing
```

**Note**: The `tests/` directory contains 4 files:
- `test_context_fix.py` - Pytest test for context API fallback functionality
- `test_with_api_key.py` - Pytest test for full functionality with API key  
- `test_youtube_unit.py` - **Unit tests** for core YouTube functionality
- `test_inspector.py` - **Standalone inspection script** (not a pytest test)

**Test Coverage**: The project currently has 62% overall coverage with excellent coverage of core functionality:
- `youtube.py`: 81% coverage (core business logic)
- `logger.py`: 73% coverage (logging utilities)
- `server.py`: 22% coverage (MCP protocol handling)
- `__init__.py`: 100% coverage (package initialization)

### Running the Inspection Script

The `test_inspector.py` file is a standalone script that connects to the MCP server and validates its functionality:

```bash
# Run the inspection script to test server connectivity and functionality
uv run python tests/test_inspector.py
```

This script will:
- Connect to the MCP server
- List available tools, resources, and prompts
- Test the `get_yt_video_info` tool with a sample video
- Validate that the server is working correctly

### Using the YouTube Tool

The server provides one main tool: `get_yt_video_info`

This tool takes a YouTube video ID and returns:
- Video metadata (title, description, channel, publish date, view count) via yt-info-extract
- Video transcript (with fallback logic for different transcript types) via yt-ts-extract

**Example Usage:**
```python
# Extract video ID from YouTube URL: https://www.youtube.com/watch?v=dQw4w9WgXcQ
video_id = "dQw4w9WgXcQ"
result = get_yt_video_info(video_id)
```

### Client Configuration

To use this MCP server with a client, add the following configuration to your client's settings:

#### Using PyPI Installation (Recommended)

```json
{
  "mcpServers": {
    "mcp_youtube_extract": {
      "command": "mcp_youtube_extract"
    }
  }
}
```

**With optional API key:**
```json
{
  "mcpServers": {
    "mcp_youtube_extract": {
      "command": "mcp_youtube_extract",
      "env": {
        "YOUTUBE_API_KEY": "your_youtube_api_key"
      }
    }
  }
}
```

#### Using Development Setup

```json
{
  "mcpServers": {
    "mcp_youtube_extract": {
      "command": "uv",
      "args": [
        "--directory",
        "<your-project-directory>",
        "run",
        "mcp_youtube_extract"
      ]
    }
  }
}
```

**With optional API key:**
```json
{
  "mcpServers": {
    "mcp_youtube_extract": {
      "command": "uv",
      "args": [
        "--directory",
        "<your-project-directory>",
        "run",
        "mcp_youtube_extract"
      ],
      "env": {
        "YOUTUBE_API_KEY": "your_youtube_api_key"
      }
    }
  }
}
```

## Uploading to your channels

Three tools upload videos to channels you own: `upload_yt_video` (one video),
`upload_yt_series` (a batch, as a background job) and `get_yt_upload_status` (follow a
job). `edit_yt_video` changes an existing video, including its visibility (see
[Editing a video](#editing-a-video)), and `delete_yt_video` deletes one (see
[Deleting](#deleting)). `create_yt_playlist` builds a playlist from the channel's videos
(see [Playlists](#playlists)), `edit_yt_playlist` changes an existing one (name,
description, visibility, which videos it holds and their order; see
[Editing a playlist](#editing-a-playlist)) and `delete_yt_playlist` deletes a playlist
without deleting its videos (see [Deleting](#deleting)). They drive YouTube Studio in a
dedicated Brave profile per channel, logged in once. This is a bridge until the Google Cloud project passes YouTube's
API audit; automating Studio is outside YouTube's terms, so the channel carries that risk
until an official Data API backend replaces it.

**Uploads are public by default.** Pass `visibility` (`private`, `unlisted`) or
`publish_at` (ISO 8601 with a UTC offset) to change that.

### Configuration

| Variable | Default | |
|---|---|---|
| `YT_UPLOAD_CHANNELS` | required | `name=channel_id` pairs, e.g. `main=UCDzx6hNPpuha4fCwYA5WAyg,second=UC…` |
| `YT_UPLOAD_DEFAULT_CHANNEL` | first listed | channel used when a call names none |
| `YT_UPLOAD_BROWSER` | `/Applications/Brave Browser.app/Contents/MacOS/Brave Browser` | must be the browser that created the profiles |
| `YT_UPLOAD_HEADLESS` | `true` | `false` shows the browser, for debugging |
| `YT_UPLOAD_LOGIN_TIMEOUT` | `600` | seconds a job waits for you to sign in |
| `YT_UPLOAD_CALL_WAIT` | `600` | seconds `upload_yt_video`, `edit_yt_video` and the playlist and delete tools wait before handing back a job id |

```bash
claude mcp add-json mcp_youtube_extract '{"command":"uv","args":["--directory","<repo>","run","mcp_youtube_extract"],"env":{"YT_UPLOAD_CHANNELS":"main=UCDzx6hNPpuha4fCwYA5WAyg"}}'
```

Everything lives under `~/.mcp-youtube-extract/`: `profiles/<name>/` (one Brave profile
per channel, mode 700), `jobs/` (job state) and `failures/` (a screenshot and the page
text for any failed step).

### Signing in

Nothing to do up front: the first upload to a channel that is not signed in opens a
normal Brave window on that channel's profile. Sign in with the channel's Google account
there; the server notices, closes the window and carries on. To sign in ahead of time:

```bash
uv run mcp_youtube_extract --login main
```

### Video folders

`folder` takes the explainer-video pipeline's layout: exactly one `.mp4`, `title.txt`
(first line), `description.md` (used verbatim, chapters included), `captions.srt` and
`thumbnail.png` / `thumbnail.jpg`. Explicit parameters override the folder.

Studio's upload dialog sets only the video's spoken language and adds captions in that
language, so `language` and `captions_language` must match `audio_language`.

### Jobs

Uploads run one at a time across all channels. A batch pauses a random 1–10 minutes
between uploads, skips entries that are invalid or fail, and reports them at the end.
Each video ends `done`, `needs_attention` (it exists on the channel but something did not
apply — never re-uploaded) or `failed` (nothing was created). Re-uploading the same file
to the same channel within 24 hours is refused. If the server stops mid-job, the job is
marked `interrupted`; `upload_yt_series(resume_job_id=…)` finishes it.

**Uploads and "still checking your content".** Studio refuses to publish a just-uploaded
video until its content checks finish, and answers the wizard's Save with the dialog
described under [Editing a video](#editing-a-video). An upload never clicks "Publish
anyway" and never leaves that dialog hanging. It closes the dialog with "Got it" and
presses Save again every 25 seconds for up to 8 minutes, so a normal upload ends with the
visibility asked for. If the checks outlast that, it saves the video as **private**
instead, which publishes nothing and is never questioned, so the video is a complete
private video and not an unfinished draft. The result is then `needs_attention`: the
visibility is not listed under "Applied", and the problem says what the video is now
(private, or, if even the private save was refused, an unfinished draft) and how to finish
it: call `edit_yt_video` with the visibility in a few minutes (for a schedule, set it in
Studio, since `edit_yt_video` cannot schedule). The read-back also names an unfinished
draft as such, whatever the cause, rather than reporting an unreadable page.

### Editing a video

`edit_yt_video` changes an existing video on a configured channel, by `video_id`. One
call can change any combination of:

| Field | Parameter | Notes |
|---|---|---|
| Title | `title` | at most 100 characters, no `<` or `>` |
| Description | `description` | at most 5000 characters, no `<` or `>`; `""` clears it |
| Thumbnail | `thumbnail_path` | absolute path to a real PNG or JPEG, at most 2 MB |
| Captions | `captions_path` + `captions_language` | absolute path to an `.srt` or `.vtt` file with timed cues; the language must be the video's own (e.g. `en`) |
| Visibility | `visibility` | `private`, `unlisted` or `public` |

Fields you leave out stay untouched. Every input is checked before Studio opens, and
`captions_language` is checked against the video's language before anything is saved;
nothing changes if any input is invalid. The edit runs as a job in the same queue as
uploads, using the same browser profile and sign-in. Title, description, thumbnail and
visibility are saved together on the video's Details page (visibility through the dialog
its Visibility block opens). Captions are uploaded from its Languages
page ("Upload manual", with timing) and published. Afterwards every changed field is read back
from Studio and reported as applied or not. The result is `done` (all applied),
`needs_attention` (something did not apply, or could not be confirmed after saving) or
`failed` (nothing on the video changed).

The video file itself cannot be replaced: YouTube does not allow swapping an uploaded
video's media in place, and `edit_yt_video` never re-uploads or deletes a video
(`delete_yt_video` deletes). The publish schedule and playlist membership are not edited
by this tool (`edit_yt_playlist` changes a playlist's videos).

Setting a video public is not exercised by the live tests, because it would notify the
channel's subscribers; it is covered by unit tests only.

**"Still checking your content".** Right after an upload, Studio may refuse to publish
(`visibility='public'`, or any save that would publish) and show a dialog, "We're still
checking your content", offering "Publish anyway" and "Got it". The tools never click
"Publish anyway", since a video published before its checks finish can be limited or
removed. They close the dialog with "Got it", read the video afresh and report
`needs_attention` with "Studio is still checking this video's content and did not publish
it; retry in a few minutes", naming the visibility the video still shows. Nothing is
changed; call the same edit again after a few minutes (checks usually finish in about
four). The same guard covers the Save in `edit_yt_playlist` and `create_yt_playlist`
(the video pages they save to add videos to a playlist, and the playlist's own details).

**Drafts.** A video whose upload wizard was never finished is a draft. Its Video details
page says "This video is in a draft state", has no Visibility control, and offers "Edit
draft" instead. `edit_yt_video` recognises it. When `visibility` is asked for, it clicks
"Edit draft", walks the wizard to its Visibility step, chooses the visibility and saves,
with the same dialog rules as an upload (close it with "Got it", save again for up to 8
minutes, then save as private). Any other fields in the same call are then edited as usual.
If the draft cannot be finished it says so plainly: the video "is still an unfinished
draft" (or "still shows private", when the private save went through), with the retry-later
reason. Editing only a title, description or thumbnail on a
draft is applied as before, with a warning that the video is still an unfinished draft.
`delete_yt_video` opens drafts too; its preview shows the title, visibility `draft` and the
views, and notes that the draft was never published.

### Playlists

`create_yt_playlist` creates a playlist on a configured channel through the same Studio
profile. It takes `name`, `visibility` (`public`, `unlisted` or `private`, with no
default) and `video_ids`: the channel's own 11-character video ids, in playlist order.
Public, unlisted and private videos can all be added. The calling agent asks the user for
the visibility and the videos when they were not given, and proposes a name if the user
gave none.

The default call (`preview=true`) creates nothing. It opens each video in Studio and lists
its title and visibility in the planned order. After the user confirms the name,
visibility and order, the same call with `preview=false` creates the playlist from the
first video's Playlists picker with Studio's "Manually sorted" video order (Studio's
default for new playlists is newest first), adds the remaining videos one at a time in
order, and then reads the playlist back from Studio. It reports `done`, `needs_attention` (the playlist
exists but something did not apply, so fix it in Studio and do not create it again) or
`failed` (nothing was created). The picker selects playlists by name, so a name the channel
already uses is refused. To be sure of that, it scrolls through every playlist the picker
finds for the name, from the top, until two passes in a row agree; it treats an empty list
as "no such playlist" only when Studio shows "No playlists available". If it cannot read them all,
it creates nothing and reports `needs_attention` with the reason and a screenshot (check the
channel's playlists in Studio, or try again). Preview and create run as jobs on the same queue as uploads, one
at a time (a few seconds per video); like `upload_yt_video`, the call waits for the job and,
if it has not finished in time, returns a job id to follow with `get_yt_upload_status`.
A playlist job the server stops before it finishes is marked `interrupted` and is not
resumed: preview again, or check Studio for the playlist before creating it again.

### Editing a playlist

`edit_yt_playlist` changes an existing playlist on a configured channel. `playlist` is the
playlist's id (`PL…`) or its exact name; it must be one of the channel's own playlists as
Studio's Playlists list shows them, so another channel's playlist, a name nothing matches
and system lists such as Watch later are refused. If two playlists share a name, pass the
id. One call can change any combination of:

| Change | Parameter | Notes |
|---|---|---|
| Name | `name` | at most 150 characters, no `<` or `>`; a name another playlist of the channel already uses is refused |
| Description | `description` | Studio playlists do have one; at most 5000 characters, no `<` or `>`; `""` clears it |
| Visibility | `visibility` | `public`, `unlisted` or `private` |
| Videos added | `add_video_ids` | the channel's own videos, appended to the end when the playlist is manually sorted (otherwise the playlist's own sort order places them); a video already in the playlist is refused, and so is any add while another playlist of the channel shares this playlist's name (rename one first) |
| Videos removed | `remove_video_ids` | takes the video out of the playlist; the video itself is never deleted |
| Order | `video_order` | the playlist's **full** list of video ids in the wanted order, counting the videos added and removed in the same call |

Fields you leave out stay untouched. The default call (`preview=true`) changes nothing:
it reads the playlist from Studio and shows each planned change (before and after), the
resulting video order, or why the request cannot be applied; the calling agent shows it to
the user. After they confirm, the same call with `preview=false` applies it, and every
change is read back from fresh Studio and YouTube pages and reported as applied or not:
`done`, `needs_attention` (the playlist exists and part of the edit may have applied; fix
what is listed in Studio rather than repeating blindly) or `failed` (nothing changed).
Name, description, visibility and the order setting are saved together on the playlist's
Studio edit page (and read back from a fresh page, since Studio takes several seconds to
commit). Added videos are ticked in their own Playlists picker, as `create_yt_playlist`
does. Removing a video and reordering use the owner's menu on the playlist's youtube.com
page ("Remove from…", "Move to top", "Move to bottom"); `video_order` switches the
playlist to Studio's "Manually sorted" order first, and applies the fewest moves that
produce the order. Like uploads, edits run as jobs on the one queue and the call hands back
a job id for `get_yt_upload_status` if it takes longer than `YT_UPLOAD_CALL_WAIT`.

### Deleting

`delete_yt_video(video_id)` and `delete_yt_playlist(playlist)` delete permanently, so both
are two-step. The default call (`preview=true`) deletes nothing and reports what would
go: for a video its title, visibility and view count; for a playlist its name, visibility
and its videos in order, with an explicit statement that the videos stay on the channel.
Only a second call with `preview=false`, made after the user confirms, deletes.

- A video must belong to the configured `channel`: its watch page names the owning channel,
  and an id of another channel (or of no video) is refused with nothing deleted. The delete
  dialog must show the same title as the preview before it is confirmed. Afterwards the
  video's watch page must show it unavailable: `done` (gone), `needs_attention` (confirmed,
  but it still shows, or a step failed after the confirmation) or `failed` (nothing deleted).
  A playlist holding the video just loses it.
- Deleting a playlist removes only the playlist. Afterwards it must be gone from the
  channel's Playlists list, and every video it held must still show on YouTube (videos YouTube
  already listed as `[Private video]` or `[Deleted video]` cannot be told apart and are not
  checked).

Delete jobs (and playlist edit jobs) are never resumed: an interrupted one is marked
`interrupted`; check Studio and preview again.

### Live tests

`tests/live/` uploads real private (or unlisted) test videos and prints each id to delete
in Studio. They run only with `YT_UPLOAD_LIVE_TESTS=1` and the `YT_UPLOAD_*` variables set.
YouTube caps daily uploads on channels without the one-time upload verification. The edit
test also needs `YT_UPLOAD_LIVE_EDIT_VIDEO_ID`, a private test video whose title,
description, thumbnail and captions it may overwrite.

The edit and delete lifecycle test (`test_live_edit_delete_lifecycle`) uploads three private
videos, changes one's visibility, creates a playlist, edits its name, description,
visibility, videos and order, deletes the playlist and then the videos, always deleting
what it made (even when it fails). It names only items it created itself; it never edits,
reorders or deletes anything already on the channel. Do not run two live runs at once: they
share one browser profile and one queue.

## Development

### Project Structure

```
mcp_youtube_extract/
├── src/
│   └── mcp_youtube_extract/
│       ├── __init__.py
│       ├── server.py          # MCP server implementation
│       ├── google_api.py      # yt-info-extract integration
│       ├── transcript_api.py  # yt-ts-extract integration
│       ├── youtube.py         # Unified API facade
│       └── logger.py          # Logging configuration
├── tests/
│   ├── __init__.py
│   ├── test_context_fix.py    # Context API fallback tests
│   ├── test_inspector.py      # Server inspection tests
│   ├── test_with_api_key.py   # Full functionality tests
│   └── test_youtube_unit.py   # Unit tests for core functionality
├── logs/                      # Application logs
├── .env                       # Environment variables (create from .env.example)
├── .gitignore                 # Git ignore rules (includes coverage files)
├── pyproject.toml
├── LICENSE                    # MIT License
└── README.md
```

### Testing Strategy

The project uses a comprehensive testing approach:

1. **Unit Tests** (`test_youtube_unit.py`): Test core YouTube functionality with mocked yt-info-extract
2. **Integration Tests** (`test_context_fix.py`, `test_with_api_key.py`): Test full server functionality
3. **Manual Validation** (`test_inspector.py`): Interactive server inspection tool

### Error Handling

The project includes robust error handling:
- **Graceful extraction failures**: Returns appropriate error messages instead of crashing
- **Multiple fallback strategies**: yt-info-extract provides automatic fallback between YouTube Data API, yt-dlp, and pytubefix
- **Transcript fallback logic**: Multiple strategies for transcript retrieval via yt-ts-extract
- **Consistent error responses**: Standardized error message format
- **Comprehensive logging**: Detailed logs for debugging and monitoring

### Building

```bash
# Install build dependencies
uv add --dev hatch

# Build the package
uv run hatch build
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

### Getting Started

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add some amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## Support

If you encounter any issues or have questions, please:
1. Check the [existing issues](https://github.com/sinjab/mcp_youtube_extract/issues)
2. Create a new issue with detailed information about your problem
3. Include logs and error messages when applicable
