# Inbound media in the WhatsApp inbox: design and plan

Approved 2026-12-28. Extends `spec.md`; `data-model.md` and `contracts/openapi.yaml` stay the reference once built.

## Why

A customer's photo, voice note or document arrives as a reference, not a file. The webhook ignored the
reference and stored `[media]`, so staff had to open the phone. Staff must see what the customer sent, in the chat.

**Goals:** show photos, stickers, voice notes, audio, video, documents, locations and contacts; keep captions;
name the kind in the chat list; let staff retry a failed download.
**Not in scope:** sending media, recovering old `[media]` rows (their references were never stored), automatic
cleanup of old files, animated stickers (the first frame is shown), transcoding audio.

## Approaches

- **Save our own copy after the webhook (chosen):** always available; costs disk space.
- **Fetch from Meta on every view:** no storage, but Meta deletes a received file after about 7 days, and each view is slow.

## Decisions

- **Storage:** `BOS_UPLOAD_DIR`, through `app.core.storage`. The path is kept on the message row, not in `files`
  (that table needs a staff author and allows only 2 MB).
- **Download:** in a small background pool, after the webhook's transaction commits. The webhook answer never waits.
- **Meta:** `GET https://graph.facebook.com/v21.0/{media_id}` (bearer token) gives JSON with a `url` valid for 5 minutes;
  `GET url` (same token) gives the bytes. The `url` in the webhook itself is ignored.
- **The token only goes to Meta:** the url must be `https` with a host equal to or under `facebook.com`, `fbsbx.com`,
  `fbcdn.net` or `whatsapp.net`, on the default port, and redirects are refused. `media_id` must match `[A-Za-z0-9_-]{1,160}`.
- **Limits:** 25 MB for any file, read at most limit + 1 bytes. Photos and stickers are decoded and re-saved as WebP
  (fits 1600x1600, 40 megapixel limit). A picture that cannot be decoded is `failed`.
- **What the browser may run:** only these types are served as themselves: `image/webp`; `audio/ogg`, `audio/mpeg`,
  `audio/mp4`, `audio/aac`, `audio/amr`; `video/mp4`, `video/3gpp`. Everything else, and every document, is
  `application/octet-stream` with `Content-Disposition: attachment`.
- **Access:** same rule as the conversation (`chat.view`, store-filtered), checked on every request.

## Data (migration `0008_whatsapp_media`)

`whatsapp_messages`:
- `message_type` also allows `image`, `sticker`, `audio`, `video`, `document`, `location`, `contacts`, `unsupported`.
- `body` may be empty for those eight types (it holds the caption); the old types still need 1 to 4096 characters.
- `media_id text` (<= 160), `media_status text` (`pending`, `ready`, `failed`, `expired`, `too_large`), `media_mime text`
  (<= 120), `media_filename text` (<= 255), `media_size integer`, `media_width integer`, `media_height integer`,
  `media_path text`, `media_attempts integer NOT NULL DEFAULT 0`, `media_claimed_at timestamptz`, `details jsonb`.
- `media_status = 'ready'` if and only if `media_path` is not null.

`whatsapp_conversations.last_message_type text`: the type of the newest message, null for old rows.

Downgrade: rows of the new types become `text` with their caption, or `[media]` when empty.

## Behaviour

| Webhook `type` | Stored as |
|---|---|
| `text` | `text` |
| `button`, `interactive` | `text` with the button text or the reply's title |
| `reaction` | `text` with the emoji; a removed reaction stores nothing |
| `image`, `sticker`, `audio`, `video`, `document` | that type, `body` = caption or empty, `media_status` = `pending` (`failed` when the id is missing or malformed) |
| `location` | `details` = `{latitude, longitude, name, address}`; numbers must be finite and in range, else `unsupported` |
| `contacts` | `details` = `{contacts: [{name, phones: []}]}`, at most 10 contacts of 5 phones |
| anything else, or an empty text | `unsupported`, empty body |

**Download.** Claim the row in a short transaction (`pending`, and not claimed in the last 2 minutes; sets
`media_claimed_at`, adds 1 to `media_attempts`), call Meta with no transaction open, save the file, then record the
result in a second short transaction. If that write fails or the row is gone, delete the file. Never raise; never log a
token, url or exception text. Outcomes: `ready`; `too_large`; `expired` when Meta answers 4xx (not 401, 403 or 429) for
a message at least 7 days old; otherwise `failed`.

**A stopped server must not strand a file.** Opening a conversation queues its `pending` media that nobody claimed in the
last 2 minutes. After 3 attempts it becomes `failed` instead.

**API.** Each message gains `media` (`{status, mime, filename, size, width, height}` or null) and `details` (object or
null). Conversation summaries gain `last_message_type`. `media_id` and `media_path` are never returned.
- `GET /chat/conversations/{id}/messages/{messageId}/media` (`chat.view`): the file. Supports `Range` (iPhones need it to
  play sound and video), `ETag` = message id, `Cache-Control: private, no-cache`, `Content-Security-Policy: default-src 'none'; sandbox`.
  `?download=1` always answers as an attachment. 404 unless `ready`.
- `POST /chat/conversations/{id}/messages/{messageId}/media/retry` (`chat.view`): `failed` becomes `pending` with 0
  attempts and is queued; answers 202 `{"status": "pending"}`. Any other state answers 200 with its current status.

**Screen.** Photo or sticker: the picture, lazy-loaded with its size reserved; tapping opens it full size in a new tab.
Audio: player plus Download. Video: player plus Download. Document: file name, size, Download. Location: name, address and
an "Open map" link to `https://www.google.com/maps?q=lat,lng`. Contact: name and `tel:` links. Captions sit under the file.
`pending`: "Downloading…". `failed`: "Could not download this file." and **Try again**. `expired`: "WhatsApp no longer
has this file." `too_large`: "This file is over 25 MB. Open it in WhatsApp." `unsupported`: "This message type can't be
shown here. Open it in WhatsApp." The chat list shows the kind, and the caption when there is one ("Photo · blue one?").
English and Arabic.

## Review focus

1. A media url or redirect pointing elsewhere: no request carrying the token leaves Meta's hosts.
2. An HTML or SVG file sent as a "document" or with a false type: it downloads and never runs in the app.
3. The same webhook delivered twice, or two downloads at once: one message, one file.
4. The server stops mid-download: opening the chat tries again.
5. Staff of another store or business asks for the file: 404/403 exactly as for the conversation.

## Tasks

Tests first in each task. Neither task commits.

- **Server** (`backend/`, `data-model.md`, `contracts/openapi.yaml`): migration 0008; `save(..., suffix=".webp" | ".bin")`
  and `prepare_chat_photo` in `app/core/storage.py`; new `app/services/whatsapp_media.py` (parsing, download, claims,
  queueing); webhook, list and thread changes in `app/services/whatsapp.py`; two routes in `app/api/whatsapp.py`.
- **Screen** (`frontend/`): types and `mediaUrl` / `retryMedia` in `src/lib/chat.ts`; new
  `sales/inbox/MessageMedia.tsx`; bubble and list changes in `InboxWorkspace.tsx`; seed check in
  `src/lib/serverOperationalScreens.ts`; both message files.
