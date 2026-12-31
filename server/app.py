"""Discovery assistant local server: the Chrome extension talks only to this.

Run:  .venv/bin/uvicorn app:app --port 8787      (from server/)
Every request needs the X-DSC-Token header (or ?token= on the audio websocket) equal to LOCAL_TOKEN in .env.
"""
import csv
import io
import json
import logging
import secrets
import threading
import time
from typing import List, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel

import base64

import ai
import config
import library
import stt
from frameworks import DEAL_FIELDS, DEFAULT_FRAMEWORKS, FRAMEWORKS, checklist_items
from store import Store

log = logging.getLogger("dsc")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

app = FastAPI(title="Discovery assistant")
app.add_middleware(CORSMiddleware, allow_origin_regex=r"chrome-extension://[a-p]{32}",
                   allow_methods=["*"], allow_headers=["*"])

store = Store()
_claude: Optional[ai.Claude] = None
_live_locks: dict = {}


def claude() -> ai.Claude:
    global _claude
    if _claude is None:
        _claude = ai.Claude()
    return _claude


def set_claude(c) -> None:   # tests
    global _claude
    _claude = c


def _token_ok(token: Optional[str]) -> bool:
    expected = config.get("LOCAL_TOKEN")
    return bool(expected) and bool(token) and secrets.compare_digest(token, expected)


def auth(x_dsc_token: Optional[str] = Header(default=None)):
    if not config.get("LOCAL_TOKEN"):
        raise HTTPException(500, "LOCAL_TOKEN is not set in server/.env")
    if not _token_ok(x_dsc_token):
        raise HTTPException(401, "Wrong or missing token. Check the extension's Settings.")


def _get(call_id: str) -> dict:
    call = store.get(call_id)
    if call is None:
        raise HTTPException(404, "Call not found")
    return call


def _add_cost(call: dict, kind: str, entries) -> None:
    for e in entries if isinstance(entries, list) else [entries]:
        call["cost"]["calls"].append({"kind": kind, "at": time.time(), **e})
        call["cost"]["usd"] = round(call["cost"]["usd"] + e["usd"], 6)


def public(call: dict) -> dict:
    """What the extension sees: everything except the raw prompt chunks."""
    out = {k: v for k, v in call.items() if k != "chunks"}
    out["checklist_items"] = checklist_items(call.get("frameworks", []))
    lib = library.get(call.get("library_id") or "")
    out["library_name"] = lib["name"] if lib else ""
    return out


# ---------------------------------------------------------------- setup

@app.get("/health")
def health():
    return {"ok": True}


@app.get("/config", dependencies=[Depends(auth)])
def get_config():
    return {
        "anthropic_configured": bool(config.get("ANTHROPIC_API_KEY")),
        "deepgram_configured": bool(config.get("DEEPGRAM_API_KEY")),
        "models": {"prep": ai.PREP_MODEL, "live": ai.LIVE_MODEL, "after": ai.AFTER_MODEL},
        "efforts": {"prep": ai.PREP_EFFORT, "live": ai.LIVE_EFFORT, "after": ai.AFTER_EFFORT},
        "transcript_retention": config.get("TRANSCRIPT_RETENTION", "summary_only"),
        "frameworks": [{"id": k, "label": v["label"], "items": len(v["items"])} for k, v in FRAMEWORKS.items()],
        "default_frameworks": DEFAULT_FRAMEWORKS,
        "deal_fields": [{"key": k, "label": l} for k, l, _ in DEAL_FIELDS],
        "libraries": library.list_all(),
    }


# ---------------------------------------------------------------- calls

class Attendee(BaseModel):
    name: str
    title: str = ""


class NewCall(BaseModel):
    company: str
    website: str = ""
    attendees: List[Attendee] = []
    notes: str = ""
    frameworks: List[str] = DEFAULT_FRAMEWORKS
    meet_url: str = ""
    library_id: str = ""


@app.get("/calls", dependencies=[Depends(auth)])
def list_calls():
    return store.list()


@app.post("/calls", dependencies=[Depends(auth)])
def new_call(body: NewCall):
    lib_id = body.library_id if body.library_id and library.get(body.library_id) else ""
    fws = [f for f in body.frameworks if f in FRAMEWORKS or (library.checklist_for(f) and f == f"lib:{lib_id}")]
    call = store.create({"company": body.company.strip(), "website": body.website.strip(),
                         "attendees": [a.model_dump() for a in body.attendees if a.name.strip()],
                         "notes": body.notes, "frameworks": fws if (fws or (lib_id and not body.frameworks)) else DEFAULT_FRAMEWORKS, "meet_url": body.meet_url,
                         "library_id": lib_id})
    return public(call)


@app.get("/calls/{call_id}", dependencies=[Depends(auth)])
def read_call(call_id: str):
    return public(_get(call_id))


@app.delete("/calls/{call_id}", dependencies=[Depends(auth)])
def delete_call(call_id: str):
    _get(call_id)
    store.delete(call_id)
    return {"deleted": call_id}


# ---------------------------------------------------------------- before the call

def _prep_job(call_id: str) -> None:
    call = store.get(call_id)
    try:
        brief, costs = ai.run_prep(claude(), call)

        def done(c):
            c["prep"] = {"status": "done", "brief": brief, "error": "", "at": time.time()}
            _add_cost(c, "prep", costs)
        store.update(call_id, done)
    except Exception as e:   # shown in the panel; the call can go on without a brief
        log.exception("prep failed")
        store.update(call_id, lambda c: c.update(prep={"status": "error", "brief": "", "error": str(e)}))


@app.post("/calls/{call_id}/prep", dependencies=[Depends(auth)])
def start_prep(call_id: str, background: BackgroundTasks):
    call = _get(call_id)
    if call["prep"]["status"] == "running":
        return public(call)
    call = store.update(call_id, lambda c: c.update(prep={"status": "running", "brief": "", "error": ""}))
    background.add_task(_prep_job, call_id)
    return public(call)


# ---------------------------------------------------------------- consent

class Consent(BaseModel):
    everyone_agreed: bool
    how: str = "verbal"                 # verbal | chat | invite
    all_party_rules: bool = True        # anyone in an all-party consent state, or unknown
    note: str = ""


@app.post("/calls/{call_id}/consent", dependencies=[Depends(auth)])
def record_consent(call_id: str, body: Consent):
    _get(call_id)
    if not body.everyone_agreed:
        consent = {"given": False, "at": time.time(), "how": body.how, "note": body.note or "declined"}
    else:
        consent = {"given": True, "at": time.time(), "how": body.how, "all_party_rules": body.all_party_rules,
                   "note": body.note}

    def apply(c):
        c["consent"] = consent
        c["status"] = "live"
        c.setdefault("started", time.time())
    return public(store.update(call_id, apply))


def _consented(call: dict) -> bool:
    return bool(call.get("consent") and call["consent"].get("given"))


# ---------------------------------------------------------------- during the call

class Segment(BaseModel):
    speaker: str
    text: str
    t: Optional[float] = None


class Segments(BaseModel):
    source: str = "notes"               # notes (typed by the seller) | captions (Meet captions)
    segments: List[Segment]


@app.post("/calls/{call_id}/segments", dependencies=[Depends(auth)])
def add_segments(call_id: str, body: Segments):
    call = _get(call_id)
    if body.source != "notes" and not _consented(call):
        raise HTTPException(403, "Record consent before capturing the conversation.")

    def apply(c):
        start = c.get("started") or c["created"]
        for s in body.segments:
            if s.text.strip():
                c["segments"].append({"speaker": s.speaker or "Note", "text": s.text.strip(),
                                      "t": s.t if s.t is not None else time.time() - start, "source": body.source})
        c["status"] = "live" if c["status"] == "prep" else c["status"]
    return {"segments": len(store.update(call_id, apply)["segments"])}


@app.post("/calls/{call_id}/suggest", dependencies=[Depends(auth)])
def suggest(call_id: str, force: bool = False):
    """Refresh the checklist, next questions, objection hint and findings from the new transcript lines."""
    lock = _live_locks.setdefault(call_id, threading.Lock())
    if not lock.acquire(blocking=False):
        out = public(_get(call_id))
        out["busy"] = True
        return out
    try:
        call = _get(call_id)
        new = call["segments"][call["sent_segments"]:]
        if not new and not force:
            out = public(call)
            out["skipped"] = "no new speech"
            return out
        chunk = ai.format_segments(new) if new else None
        upto = len(call["segments"])
        try:
            result, cost = ai.run_live(claude(), call, chunk)
        except Exception as e:
            log.exception("live update failed")
            return public(store.update(call_id, lambda c: c["live"].update(error=str(e))))

        def apply(c):
            ai.merge_live(c, result, chunk, upto)
            _add_cost(c, "live", cost)
        return public(store.update(call_id, apply))
    finally:
        lock.release()


@app.post("/calls/{call_id}/suggest/stream", dependencies=[Depends(auth)])
def suggest_stream(call_id: str, force: bool = False):
    """Same as /suggest, but streams the suggestion as Claude writes it (server-sent events):
    `partial` events with the growing suggestion, then one `done` event with the whole call."""
    lock = _live_locks.setdefault(call_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return StreamingResponse(iter([_sse("busy", {})]), media_type="text/event-stream")
    try:
        call = _get(call_id)
    except HTTPException:
        lock.release()
        raise
    new = call["segments"][call["sent_segments"]:]
    if not new and not force:
        lock.release()
        return StreamingResponse(iter([_sse("skipped", {})]), media_type="text/event-stream")
    chunk = ai.format_segments(new) if new else None
    upto = len(call["segments"])

    def events():
        try:
            for item in ai.stream_live(claude(), call, chunk):
                if item[0] == "partial":
                    yield _sse("partial", item[1])
                else:
                    _, result, cost = item

                    def apply(c):
                        ai.merge_live(c, result, chunk, upto)
                        _add_cost(c, "live", cost)
                    yield _sse("done", public(store.update(call_id, apply)))
        except Exception as e:
            log.exception("live update failed")
            yield _sse("done", public(store.update(call_id, lambda c: c["live"].update(error=str(e)))))
        finally:
            lock.release()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


class ChecklistEdit(BaseModel):
    status: str


@app.patch("/calls/{call_id}/checklist/{item_id}", dependencies=[Depends(auth)])
def edit_checklist(call_id: str, item_id: str, body: ChecklistEdit):
    if body.status not in ai.STATUSES:
        raise HTTPException(400, f"status must be one of {ai.STATUSES}")

    def apply(c):
        old = c["live"]["checklist"].get(item_id, {"evidence": ""})
        c["live"]["checklist"][item_id] = {"status": body.status, "evidence": old.get("evidence", ""), "manual": True}
    _get(call_id)
    return public(store.update(call_id, apply))


class FindingEdit(BaseModel):
    status: Optional[str] = None        # suggested | confirmed | rejected
    text: Optional[str] = None


@app.patch("/calls/{call_id}/findings/{finding_id}", dependencies=[Depends(auth)])
def edit_finding(call_id: str, finding_id: str, body: FindingEdit):
    call = _get(call_id)
    if not any(f["id"] == finding_id for f in call["findings"]):
        raise HTTPException(404, "Finding not found")

    def apply(c):
        for f in c["findings"]:
            if f["id"] == finding_id:
                if body.status in ("suggested", "confirmed", "rejected"):
                    f["status"] = body.status
                if body.text is not None:
                    f["text"] = body.text
    return public(store.update(call_id, apply))


@app.websocket("/calls/{call_id}/audio")
async def audio(ws: WebSocket, call_id: str, token: str = ""):
    origin = ws.headers.get("origin", "")
    if not _token_ok(token) or (origin and not origin.startswith("chrome-extension://")):
        await ws.close(code=4401)
        return
    call = store.get(call_id)
    if call is None or not _consented(call):
        await ws.close(code=4403, reason="Record consent first")
        return
    await ws.accept()
    start = call.get("started") or time.time()

    def on_final(seg):
        store.update(call_id, lambda c: c["segments"].append(
            {"speaker": seg["speaker"], "text": seg["text"], "t": time.time() - start, "source": "audio"}))

    async def send(obj):
        try:
            await ws.send_text(json.dumps(obj))
        except Exception:
            pass

    try:
        await stt.relay(ws, on_final, send)
    except Exception as e:
        log.exception("audio relay failed")
        await send({"type": "error", "message": f"Transcription failed: {e}"})
    try:
        await ws.close()
    except Exception:
        pass


# ---------------------------------------------------------------- after the call

@app.post("/calls/{call_id}/finish", dependencies=[Depends(auth)])
def finish(call_id: str):
    call = _get(call_id)
    if not call["segments"] and not call["findings"]:
        raise HTTPException(400, "Nothing captured yet: no transcript or notes.")
    try:
        result, cost = ai.run_after(claude(), call)
    except Exception as e:
        log.exception("wrap-up failed")
        raise HTTPException(502, f"Wrap-up failed: {e}")
    keep = config.get("TRANSCRIPT_RETENTION", "summary_only") == "keep"

    def apply(c):
        sheet = {}
        for row in result.get("deal_sheet", []):
            sheet[row["field"]] = {"value": row["value"], "quote": row["quote"], "confidence": row["confidence"],
                                   "status": "suggested" if row["value"] else "empty"}
        c["after"] = {"summary": result["summary"], "deal_sheet": sheet, "qualification": result["qualification"],
                      "open_questions": result["open_questions"], "next_steps": result["next_steps"],
                      "email": result["email"], "at": time.time()}
        _add_cost(c, "after", cost)
        c["status"] = "review"
        c["ended"] = c.get("ended") or time.time()
        if not keep:
            c["segments"], c["chunks"] = [], []
            c["transcript_deleted"] = True
    return public(store.update(call_id, apply))


class DealEdit(BaseModel):
    value: Optional[str] = None
    status: Optional[str] = None        # accepted | rejected | suggested


@app.patch("/calls/{call_id}/deal/{field}", dependencies=[Depends(auth)])
def edit_deal(call_id: str, field: str, body: DealEdit):
    call = _get(call_id)
    if not call.get("after"):
        raise HTTPException(400, "Finish the call first.")
    if field not in [k for k, _, _ in DEAL_FIELDS]:
        raise HTTPException(404, "Unknown field")

    def apply(c):
        row = c["after"]["deal_sheet"].setdefault(field, {"value": "", "quote": "", "confidence": "low",
                                                          "status": "empty"})
        if body.value is not None:
            row["value"] = body.value
            row["status"] = "accepted"
        if body.status in ("accepted", "rejected", "suggested"):
            row["status"] = body.status
    return public(store.update(call_id, apply))


@app.post("/calls/{call_id}/done", dependencies=[Depends(auth)])
def mark_done(call_id: str):
    _get(call_id)
    return public(store.update(call_id, lambda c: c.update(status="done")))


# ---------------------------------------------------------------- library (your own documents, used on every call)

class NewLibrary(BaseModel):
    name: str


class Upload(BaseModel):
    filename: str
    data_base64: str


class ChecklistItem(BaseModel):
    key: str = ""
    label: str
    description: str = ""
    sample_questions: List[str] = []


class ChecklistBody(BaseModel):
    items: List[ChecklistItem]


def _lib(lib_id: str) -> dict:
    meta = library.get(lib_id)
    if meta is None:
        raise HTTPException(404, "Library not found")
    return meta


@app.get("/libraries", dependencies=[Depends(auth)])
def list_libraries():
    return library.list_all()


@app.post("/libraries", dependencies=[Depends(auth)])
def create_library(body: NewLibrary):
    return library.summary(library.create(body.name))


@app.get("/libraries/{lib_id}", dependencies=[Depends(auth)])
def read_library(lib_id: str):
    return library.summary(_lib(lib_id))


@app.delete("/libraries/{lib_id}", dependencies=[Depends(auth)])
def delete_library(lib_id: str):
    _lib(lib_id)
    library.delete(lib_id)
    return {"deleted": lib_id}


@app.post("/libraries/{lib_id}/files", dependencies=[Depends(auth)])
def upload_file(lib_id: str, body: Upload):
    _lib(lib_id)
    try:
        data = base64.b64decode(body.data_base64, validate=True)
    except Exception:
        raise HTTPException(400, "File data is not valid base64.")
    try:
        return library.summary(library.add_file(lib_id, body.filename, data))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        log.exception("could not read file")
        raise HTTPException(400, f"Could not read {body.filename}: {e}")


@app.delete("/libraries/{lib_id}/files/{file_id}", dependencies=[Depends(auth)])
def delete_file(lib_id: str, file_id: str):
    _lib(lib_id)
    return library.summary(library.remove_file(lib_id, file_id))


@app.post("/libraries/{lib_id}/draft-checklist", dependencies=[Depends(auth)])
def draft_checklist(lib_id: str):
    """Claude reads the whole library once and proposes checklist items; the seller edits and saves them."""
    _lib(lib_id)
    try:
        items, cost = ai.run_draft_checklist(claude(), lib_id)
    except Exception as e:
        log.exception("draft checklist failed")
        raise HTTPException(502, f"Could not draft a checklist: {e}")
    return {"items": items, "cost": cost}


@app.put("/libraries/{lib_id}/checklist", dependencies=[Depends(auth)])
def save_checklist(lib_id: str, body: ChecklistBody):
    meta = _lib(lib_id)
    meta["checklist"] = library.clean_checklist([i.model_dump() for i in body.items])
    meta["checklist_status"] = "saved" if meta["checklist"] else "none"
    return library.summary(library.save(meta))


# ---------------------------------------------------------------- export

def export_markdown(call: dict) -> str:
    a = call.get("after") or {}
    labels = {k: l for k, l, _ in DEAL_FIELDS}
    items = {i["id"]: i for i in checklist_items(call.get("frameworks", []))}
    lines = [f"# Discovery call: {call['company']}", ""]
    if call.get("started"):
        lines.append(time.strftime("Date: %Y-%m-%d %H:%M", time.localtime(call["started"])))
    if call.get("attendees"):
        lines.append("Attendees: " + ", ".join(x["name"] + (f" ({x['title']})" if x.get("title") else "")
                                               for x in call["attendees"]))
    if call.get("consent"):
        cs = call["consent"]
        lines.append(f"Recording consent: {'given' if cs.get('given') else 'not given'} ({cs.get('how', '')})")
    lines.append("")
    if a:
        lines += ["## Summary", a["summary"], "",
                  f"**Qualification:** {a['qualification']['score']}/100: {a['qualification']['rationale']}", "",
                  "## Deal sheet", "| Field | Value | Quote |", "|---|---|---|"]
        for k, l, _ in DEAL_FIELDS:
            row = a["deal_sheet"].get(k)
            if row and row["value"] and row["status"] != "rejected":
                lines.append(f"| {l} | {row['value']} | {row['quote']} |".replace("\n", " "))
        lines += ["", "## Next steps"] + [f"- {s['action']} ({s['owner']}{', ' + s['due'] if s['due'] else ''})"
                                         for s in a["next_steps"]]
        lines += ["", "## Open questions"] + [f"- {q}" for q in a["open_questions"]]
        lines += ["", "## Follow-up email", f"Subject: {a['email']['subject']}", "", a["email"]["body"]]
    lines += ["", "## Checklist"]
    for iid, item in items.items():
        st = call["live"]["checklist"].get(iid, {"status": "not_covered", "evidence": ""})
        lines.append(f"- {item['framework']} / {item['label']}: {st['status'].replace('_', ' ')}"
                     + (f" (\"{st['evidence']}\")" if st.get("evidence") else ""))
    kept = [f for f in call["findings"] if f["status"] != "rejected"]
    if kept:
        lines += ["", "## Findings"] + [f"- {f['type']}: {f['text']}" for f in kept]
    if call["segments"]:
        lines += ["", "## Transcript", ai.format_segments(call["segments"])]
    return "\n".join(lines) + "\n"


@app.get("/calls/{call_id}/export", dependencies=[Depends(auth)])
def export(call_id: str, fmt: str = "md"):
    call = _get(call_id)
    if fmt == "json":
        return public(call)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["field", "label", "value", "quote", "confidence", "status"])
        sheet = (call.get("after") or {}).get("deal_sheet", {})
        for k, l, _ in DEAL_FIELDS:
            row = sheet.get(k, {})
            w.writerow([k, l, row.get("value", ""), row.get("quote", ""), row.get("confidence", ""), row.get("status", "")])
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")
    return PlainTextResponse(export_markdown(call), media_type="text/markdown")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(config.get("PORT", "8787")))
