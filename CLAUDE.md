# Discovery Assistant

Chrome MV3 side panel (`extension/`) + local FastAPI server (`server/`) for live help on Google Meet discovery calls. **Not linked to Salesforce or any CRM** (owner's decision, 2026-12-15). The seller's domain is Salesforce consulting; that only shapes prompts and checklist items.

## Rules
- Keys only in `server/.env` (gitignored, chmod 600), filled in by the owner. Never read `.env`, never put keys in the extension.
- Nothing is sent to prospects automatically; the email is copy-only.
- Listening (audio or captions) is refused server-side until consent is recorded (`/consent`); typed notes are allowed without it.

## How it works
- `server/app.py`: REST API, `X-DSC-Token` header = `LOCAL_TOKEN`. `/calls/{id}/audio` websocket (`?token=`, chrome-extension origin only) relays 16 kHz 2-channel PCM to Deepgram (`stt.py`, `multichannel=true`; ch0 = mic "You", ch1 = tab "Them"); final lines are saved as segments.
- `server/ai.py`: Claude via `client.beta.messages.create` with `fallbacks="default"` (beta `server-side-fallback-2026-07-01`).
  - Prep: `web_search_20260318`, Markdown output, `pause_turn` resume with the container id.
  - Live (default `claude-haiku-5-5`, chosen by the owner 2026-12-29 after measuring it 2x faster than Opus 5.5 with similar quality): structured JSON output: `now` (one move: answer / follow_up / handle_objection / ask_next / none, driven by the last few lines, per the owner's 2026-12-29 feedback that a question list was irrelevant), checklist, new findings, plus `talking_points` when a library is attached. The panel uses `/calls/{id}/suggest/stream` (server-sent events: `partial` events with the growing `now`, parsed from the JSON as it streams by `_partial_string`, then `done` with the call). It asks 0.8 s after a prospect line and 3 s after the seller's, with at least 3 s between updates. `live.history` keeps the last 12 moves on screen. Measured 2026-12-29 on Haiku: first words in 0.6–1.1 s, the whole move in about 2 s. Turning thinking off was not faster. Prompt is `[context][transcript part 1..n (cache_control on last)][STATE]`; the parts are stored in `call.chunks` and re-sent byte-identical so the earlier transcript is a cache read.
  - Wrap-up: structured JSON (summary, deal sheet with quotes, qualification, open questions, next steps, email).
- `merge_live`: checklist status never goes down; a status set by hand (`manual`) is never overwritten.
- `server/frameworks.py`: MEDDICC, BANT, Salesforce-consulting items and the deal-sheet fields. The ids are stored in saved calls, so don't rename them.
- `server/store.py`: SQLite, one JSON document per call.
- `server/library.py`: document library (`data/library/<id>/`), text pulled from PDF (pypdf, with `[page N]` markers), .docx (zip XML), .txt and .md. The whole library goes in the live prompt as its own cache breakpoint (no search, limit 600k chars). Custom checklist = framework id `lib:<id>`, drafted by Claude and edited by the seller.
- Never delete `server/data/`: it holds real calls and libraries.
- Retention: `TRANSCRIPT_RETENTION=summary_only` clears segments and chunks on `/finish`.
- `extension/sidepanel.js`: all UI. Audio is captured in the side panel itself: `tabCapture.getMediaStreamId` → `getUserMedia(tab)`, played back through an `<audio>` element, plus the mic. Both are merged in `pcm-worklet.js`. Mic permission is granted once via `permission.html` because the side panel can't prompt.
- `extension/content.js`: best-effort Meet captions reader and participant names. The selectors are brittle.

## Testing
- `server/test_offline.py` (pytest, fake Claude, no network): 8 tests.
- `server/simulate.py`: real Claude on the fictional `sample_call.json`; costs money.
- The UI was checked in a browser with stubbed `chrome.*` APIs and a fake Claude (2026-12-15).
- **Not yet tested in real Chrome:** tab capture, mic, the Deepgram relay, and Meet captions or participant reading.
