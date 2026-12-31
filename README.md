# Discovery Assistant

[![tests](https://github.com/shobhitacharyagithub/discovery-assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/shobhitacharyagithub/discovery-assistant/actions/workflows/tests.yml)

A Chrome side panel that listens to a live Google Meet call and tells you what to say next. It follows the conversation as it happens and grounds its answers in your own documents. It is not connected to Salesforce or any CRM.

## What it's for

You talk; the panel listens. A moment after someone asks a question, raises a problem or pushes back, the panel shows **one** suggestion you can say right away: an answer built from your documents, a follow-up question, or a reply to the objection. It stays quiet during small talk. You stay in control: nothing is ever said or sent for you.

## Use cases

| Use case | What it does on the call | What to put in the Library |
|---|---|---|
| **Sales discovery call** | Follows up on pains, numbers and goals in the prospect's own words, handles objections, and tracks a checklist (MEDDICC, BANT or Salesforce consulting) in the background. After the call: summary, deal sheet, follow-up email. | Playbook, service descriptions, case studies, references, pricing rules |
| **Qualifying call** | Keeps track of what is still unknown (budget, timeline, decision makers, need) and suggests the next question once a topic is finished, so you don't leave without the facts you need. | Qualification criteria, ideal customer profile, product fit notes |
| **Customer service call** | When the customer asks something, the panel gives the agent the right answer from your documents, so they don't have to search while the customer waits. | Product guides, FAQs, policies, troubleshooting steps, pricing and plans |
| **Product demo or follow-up meeting** | Answers technical or pricing questions from your material and suggests how to respond to concerns. | Product sheets, security and compliance answers, integration notes |
| **Partner or vendor meeting** | Brings up the facts that matter from your notes and past agreements when a topic comes up. | Contract summaries, account notes, past meeting notes |

For anything other than a sales call, choose your library on the new-call form and leave every checklist box unticked (**library only**). The panel then answers from your documents alone and makes no assumptions about what you sell.

## What's in it

- **Before the call:** a prep brief on the company (Claude with web search) from the company name, website, attendees and your notes.
- **During the call:** a consent step, a live transcript, and one **Right now** suggestion that follows the conversation: an answer when the prospect asks you something, a follow-up on what they just described, a reply to an objection, or the next topic once one is finished. It stays quiet during small talk. It streams word by word: the first words appear about 0.6–1.1 s after Claude starts, and Claude starts 0.3 s after the other person stops talking (1.5 s after you). Earlier suggestions stay below the newest one. The transcript is folded away. A checklist and the captured facts are kept in the background.
- **Library:** add your own documents once (playbook, services, case studies, references, pricing rules; PDF, Word, .txt, .md, up to about 300 pages). Every call can use them: suggestions are built from them, and for sales calls Claude can also draft a custom checklist from them that you edit once. Library files stay on your computer in `server/data/` and are never committed.
- **After the call:** a summary, a deal sheet where each value has a quote and you accept, edit or reject it, a follow-up email draft, next steps and open questions. Export as Markdown, CSV or JSON. Nothing is ever sent automatically.

```
Chrome extension (side panel)  ──HTTP + token──▶  local server (server/, Python)  ──▶  Claude API
        │  mic + Meet tab audio (16 kHz PCM)            │  keys in server/.env only  ──▶  Deepgram (live speech-to-text)
        └──────────── websocket ───────────────────────▶│  calls saved in server/data/calls.db
```

## Set up (once)

1. **Server keys.** Copy `server/.env.example` to `server/.env`, then `chmod 600 server/.env`. Fill in:
   - `ANTHROPIC_API_KEY`: from console.anthropic.com.
   - `DEEPGRAM_API_KEY`: from console.deepgram.com. Optional: without it, use Meet captions or typed notes.
   - `LOCAL_TOKEN`: any long random string. Generate one with `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`.
2. **Start the server.**
   ```bash
   cd server && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8787
   ```
3. **Load the extension.** Open `chrome://extensions`, turn on Developer mode, click **Load unpacked** and pick the `extension/` folder. Pin the icon.
4. **Connect.** Open a Meet tab and click the extension icon. Under **Settings**, paste the same `LOCAL_TOKEN` and click **Save and test**. Click **Allow microphone…** once.
   - If the Meet tab was open before you installed the extension, reload it once.

## On a call

1. **New call:** enter the company, attendees (**Read names from Meet** fills them from the People panel) and your notes. Click **Write prep brief** (1–2 minutes; optional).
2. **Live, consent first.** Read the consent line out or paste it in the Meet chat, then record how people agreed. If anyone declines, the panel works from typed notes only.
3. **Start listening.**
   - **Live audio (Deepgram):** transcribes your mic as **You** and the Meet tab as **Them**. Wear headphones, or your speakers leak into the mic and other people's words show up as yours.
   - **Meet captions:** turn on CC in Meet. Free, but it depends on Meet's page layout.
   - Suggestions refresh every 30 seconds while new speech comes in, or when you click **Refresh suggestions**.
   - Click a question to copy it. Click a checklist status to change it (your change wins over Claude's). Use ✓ / ✗ to mark captured facts right or wrong.
4. **Wrap-up:** **End call and write wrap-up** (20–60 s). Review the deal sheet, copy the email, and export.

## Settings (server/.env)

| Setting | Default | |
|---|---|---|
| `PREP_MODEL` / `PREP_EFFORT` | `claude-opus-5-5` / `medium` | prep brief with web search |
| `LIVE_MODEL` / `LIVE_EFFORT` | `claude-haiku-5-5` / `low` | live suggestions (4–6 s each); `claude-opus-5-5` is slower (8–11 s) and about 25x more expensive |
| `AFTER_MODEL` / `AFTER_EFFORT` | `claude-opus-5-5` / `medium` | wrap-up |
| `TRANSCRIPT_RETENTION` | `summary_only` | the transcript is deleted when the wrap-up is saved; `keep` keeps it |
| `DEEPGRAM_MODEL` / `DEEPGRAM_LANGUAGE` | `nova-3` / `en-US` | |

## Consent

The panel will not listen until you record consent. If anyone on the call may be in an all-party consent state (CA, CT, DE, FL, IL, MD, MA, MI, MT, NV, NH, OR, PA, WA), or you don't know where they are, everyone must agree. For EU/UK attendees, tell them what the transcript is for and how long it is kept. No audio is stored. This is not legal advice.

## Cost per 45-minute call (estimate)

| Part | Opus 5.5 live | Haiku 5.5 live |
|---|---|---|
| Prep brief (about 30k tokens in, 3k out, about 5 searches) | ~$0.25 | ~$0.25 |
| Live suggestions (about 70 refreshes, transcript cached) | ~$1.20–1.60 | ~$0.05–0.10 |
| Wrap-up | ~$0.12 | ~$0.12 |
| Deepgram Nova-3, 2 channels × 45 min ($0.0048/min, billed per channel; promo price, check it) | ~$0.43 | ~$0.43 |
| **Total** | **~$2.00–2.40** | **~$0.85–0.90** |

The real Claude cost of each call is shown at the top of the panel and saved with the call. Measured on the 4-minute sample call: $0.17–0.19 in total with Opus 5.5 for live, and $0.10 with Haiku 5.5 for live. The wrap-up took about 30 s and cost about $0.09.

## Tests

```bash
cd server && .venv/bin/pytest -q test_offline.py     # no network; Claude replaced by a fake
.venv/bin/python simulate.py                         # real Claude on the fictional sample_call.json; costs about $0.30–0.80
.venv/bin/python simulate.py --prep                  # also runs the web-search prep brief
```

## Known limits (v1)

- Runs on your Mac only. To use it elsewhere, host the server and change the URL in Settings.
- Meet captions mode and **Read names from Meet** read Meet's page, which Google changes. Fix the selectors in `extension/content.js` when they break.
- Speakers are only You and Them. People on the prospect side are not told apart in audio mode. Captions mode shows Meet's speaker names.
- Suggestions arrive as one block, not word by word. Measured on the sample call (2026-12-29): 8–11 s per update on Opus 5.5 at low effort ($0.02–0.03 each), 4–6 s on Haiku 5.5 (about $0.001 each). The questions were similar in quality.

## How this was built

I designed the architecture, data model, guardrails and evaluation, and built it with
Claude Code as my pair programmer. Key design decisions:
- API keys stay on a local server; the Chrome extension talks to it with a token and never calls the AI services directly.
- One suggestion at a time, grounded in your own document library, so the person on the call isn't flooded.
- A consent step before listening, and every value on the post-call deal sheet carries a quote you accept, edit or reject.
