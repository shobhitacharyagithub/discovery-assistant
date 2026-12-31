"""Offline tests: no network, Claude replaced by a fake. Run: .venv/bin/pytest -q test_offline.py"""
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ["LOCAL_TOKEN"] = "test-token"
os.environ["TRANSCRIPT_RETENTION"] = "summary_only"

import pytest
from fastapi.testclient import TestClient

import ai
import app as server
import library
import stt
from store import Store

H = {"X-DSC-Token": "test-token"}
SAMPLE = json.loads((Path(__file__).parent / "sample_call.json").read_text())


def resp(text, stop="end_turn", content=None, model="claude-opus-5-5"):
    usage = SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=5000,
                            cache_creation_input_tokens=0, server_tool_use=None)
    return SimpleNamespace(content=content or [SimpleNamespace(type="text", text=text)], stop_reason=stop,
                           usage=usage, model=model, container=None)


class _FakeStream:
    def __init__(self, response):
        self.response = response
        text = response.content[0].text
        self.text_stream = [text[i:i + 7] for i in range(0, len(text), 7)]   # arrives in small pieces

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.response


class FakeClaude:
    def __init__(self):
        self.requests = []

    def stream(self, **kw):
        return _FakeStream(self.create(**kw))

    def create(self, **kw):
        self.requests.append(kw)
        if kw.get("tools"):   # prep
            return resp("## Snapshot\n- Fictional company")
        schema = kw["output_config"]["format"]["schema"]
        if "items" in schema["properties"]:   # checklist drafted from the library
            return resp(json.dumps({"items": [
                {"key": "pain", "label": "Business pain", "description": "Why now", "sample_questions": ["What hurts?"]},
                {"key": "Pain", "label": "Exec sponsor", "description": "", "sample_questions": []},
                {"key": "", "label": "", "description": "dropped", "sample_questions": []}]}))
        if "now" in schema["properties"]:
            extra = {"talking_points": [{"point": "We moved 2M Zendesk cases for Harbor Health", "source": "cases.md"}]} \
                if "talking_points" in schema["properties"] else {}
            return resp(json.dumps({**extra,
                "checklist": [{"item_id": "meddicc.identify_pain", "status": "covered",
                               "evidence": "nobody trusts the data"},
                              {"item_id": "sf_consulting.users", "status": "partial", "evidence": "120 sales users"},
                              {"item_id": "bogus.item", "status": "covered", "evidence": ""}],
                "now": {"moment": "They said the last partner was expensive", "type": "handle_objection",
                        "say": "That's fair. What made it expensive?", "why": "Turn concern into criteria",
                        "item_id": "meddicc.decision_criteria"},
                "new_findings": [{"type": "pain", "text": "Forecast missed by 18%", "quote": "missed the forecast by about eighteen percent",
                                  "speaker": "Them"}]}))
        return resp(json.dumps({
            "summary": "Cedar Ridge wants Service Cloud by March 1.",
            "deal_sheet": [{"field": "target_go_live", "value": "March 1", "quote": "March 1st is the hard date",
                            "confidence": "high"},
                           {"field": "budget_amount", "value": "", "quote": "", "confidence": "low"}],
            "qualification": {"score": 70, "rationale": "Pain, budget and date clear."},
            "open_questions": ["What did the last partner build?"],
            "next_steps": [{"action": "Send approach and references", "owner": "Me", "due": "Thursday"}],
            "email": {"subject": "Thanks, and next steps", "body": "Hi Dana, ..."}}))


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setattr(server, "store", Store(Path(tmp) / "t.db"))
    monkeypatch.setattr(library, "ROOT", Path(tmp) / "library")
    fake = FakeClaude()
    server.set_claude(fake)
    c = TestClient(server.app)
    c.fake = fake
    return c


def new_call(client):
    r = client.post("/calls", headers=H, json={"company": SAMPLE["company"], "attendees": SAMPLE["attendees"],
                                               "notes": SAMPLE["notes"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_auth_required(client):
    assert client.get("/calls").status_code == 401
    assert client.get("/calls", headers={"X-DSC-Token": "wrong"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_prep(client):
    call = new_call(client)
    r = client.post(f"/calls/{call['id']}/prep", headers=H)
    assert r.status_code == 200
    got = client.get(f"/calls/{call['id']}", headers=H).json()   # background task ran inside TestClient
    assert got["prep"]["status"] == "done" and "Snapshot" in got["prep"]["brief"]
    assert got["cost"]["usd"] > 0


def test_capture_needs_consent(client):
    call = new_call(client)
    seg = {"source": "captions", "segments": [{"speaker": "Them", "text": "hello"}]}
    assert client.post(f"/calls/{call['id']}/segments", headers=H, json=seg).status_code == 403
    # typed notes are fine without consent
    notes = {"source": "notes", "segments": [{"speaker": "Note", "text": "budget approved"}]}
    assert client.post(f"/calls/{call['id']}/segments", headers=H, json=notes).status_code == 200
    client.post(f"/calls/{call['id']}/consent", headers=H, json={"everyone_agreed": True})
    assert client.post(f"/calls/{call['id']}/segments", headers=H, json=seg).status_code == 200


def test_live_and_finish(client):
    call = new_call(client)
    cid = call["id"]
    client.post(f"/calls/{cid}/consent", headers=H, json={"everyone_agreed": True})
    segs = SAMPLE["segments"]
    client.post(f"/calls/{cid}/segments", headers=H, json={"source": "captions", "segments": segs[:8]})
    live = client.post(f"/calls/{cid}/suggest", headers=H).json()
    assert live["live"]["checklist"]["meddicc.identify_pain"]["status"] == "covered"
    assert "bogus.item" not in live["live"]["checklist"]
    assert live["live"]["now"]["type"] == "handle_objection" and live["live"]["now"]["say"].startswith("That's fair")
    assert any(f["type"] == "objection" for f in live["findings"])
    assert any(f["type"] == "pain" for f in live["findings"])

    # nothing new -> no Claude call
    n = len(client.fake.requests)
    assert client.post(f"/calls/{cid}/suggest", headers=H).json()["skipped"] == "no new speech"
    assert len(client.fake.requests) == n

    # second update: earlier chunk is re-sent unchanged (cache prefix), breakpoint on the newest chunk
    client.post(f"/calls/{cid}/segments", headers=H, json={"source": "captions", "segments": segs[8:]})
    client.post(f"/calls/{cid}/suggest", headers=H)
    first, second = client.fake.requests[-2]["messages"][0]["content"], client.fake.requests[-1]["messages"][0]["content"]
    assert second[1]["text"] == first[1]["text"]
    assert "cache_control" in second[2] and "cache_control" not in second[1]
    assert second[-1]["text"].startswith("STATE")

    # manual checklist override is not overwritten by Claude
    client.patch(f"/calls/{cid}/checklist/sf_consulting.users", headers=H, json={"status": "covered"})
    client.post(f"/calls/{cid}/segments", headers=H, json={"source": "notes", "segments": [{"speaker": "Note", "text": "x"}]})
    out = client.post(f"/calls/{cid}/suggest", headers=H).json()
    assert out["live"]["checklist"]["sf_consulting.users"] == {"status": "covered", "evidence": "120 sales users",
                                                               "manual": True}

    fid = out["findings"][0]["id"]
    assert client.patch(f"/calls/{cid}/findings/{fid}", headers=H, json={"status": "confirmed"}).status_code == 200

    done = client.post(f"/calls/{cid}/finish", headers=H).json()
    assert done["status"] == "review"
    assert done["after"]["deal_sheet"]["target_go_live"]["value"] == "March 1"
    assert done["after"]["deal_sheet"]["budget_amount"]["status"] == "empty"
    assert done["segments"] == [] and done["transcript_deleted"]   # summary_only retention

    client.patch(f"/calls/{cid}/deal/budget_amount", headers=H, json={"value": "$150-200k"})
    md = client.get(f"/calls/{cid}/export?fmt=md", headers=H).text
    assert "March 1" in md and "$150-200k" in md and "Follow-up email" in md
    csv_text = client.get(f"/calls/{cid}/export?fmt=csv", headers=H).text
    assert csv_text.startswith("field,label,value")


def test_schemas_are_strict():
    def walk(s):
        if s.get("type") == "object":
            assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
            for v in s["properties"].values():
                walk(v)
        if s.get("type") == "array":
            walk(s["items"])
    walk(ai._live_schema(["a"]))
    walk(ai._after_schema())


def test_cost():
    c = ai.usage_cost("claude-opus-5-5", {"input_tokens": 1_000_000, "output_tokens": 0})
    assert c["usd"] == 4.0
    c = ai.usage_cost("claude-opus-5-5", {"cache_read_input_tokens": 1_000_000,
                                          "server_tool_use": {"web_search_requests": 2}})
    assert abs(c["usd"] - 0.22) < 1e-9


def test_deepgram_parse():
    msg = {"type": "Results", "channel_index": [1, 2], "is_final": True, "start": 3.2,
           "channel": {"alternatives": [{"transcript": "We use NetSuite."}]}}
    assert stt.parse_result(msg) == {"speaker": "Them", "text": "We use NetSuite.", "final": True, "start": 3.2,
                                     "channel": 1}
    assert stt.parse_result({"type": "Metadata"}) is None
    assert "multichannel=true" in stt.deepgram_url() and "channels=2" in stt.deepgram_url()


def test_audio_ws_rejects_without_consent(client):
    call = new_call(client)
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/calls/{call['id']}/audio?token=test-token") as ws:
            ws.receive_text()


def _docx(text):
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


def test_library_flow(client):
    import base64
    b64 = lambda b: base64.b64encode(b).decode()
    lib = client.post("/libraries", headers=H, json={"name": "SF consulting playbook"}).json()
    lid = lib["id"]
    r = client.post(f"/libraries/{lid}/files", headers=H, json={"filename": "cases.md",
                    "data_base64": b64(b"# Case studies\nHarbor Health: 2M Zendesk cases moved in 6 weeks.")})
    assert r.status_code == 200 and r.json()["files"][0]["name"] == "cases.md"
    r = client.post(f"/libraries/{lid}/files", headers=H, json={"filename": "playbook.docx",
                    "data_base64": b64(_docx("Always ask who owns Salesforce after go-live."))})
    assert r.status_code == 200 and len(r.json()["files"]) == 2
    assert "owns Salesforce" in library.library_text(lid)
    bad = client.post(f"/libraries/{lid}/files", headers=H, json={"filename": "x.exe", "data_base64": b64(b"MZ")})
    assert bad.status_code == 400

    draft = client.post(f"/libraries/{lid}/draft-checklist", headers=H).json()
    assert [i["key"] for i in draft["items"]] == ["pain", "pain_2"]   # empty dropped, duplicate key renamed
    saved = client.put(f"/libraries/{lid}/checklist", headers=H, json={"items": draft["items"]}).json()
    assert saved["checklist_status"] == "saved"
    assert any(l["id"] == lid for l in client.get("/config", headers=H).json()["libraries"])

    call = client.post("/calls", headers=H, json={"company": "Acme", "frameworks": [f"lib:{lid}"],
                                                  "library_id": lid}).json()
    assert [i["id"] for i in call["checklist_items"]] == [f"lib:{lid}.pain", f"lib:{lid}.pain_2"]
    assert call["library_name"] == "SF consulting playbook"
    cid = call["id"]
    client.post(f"/calls/{cid}/consent", headers=H, json={"everyone_agreed": True})
    client.post(f"/calls/{cid}/segments", headers=H, json={"source": "captions", "segments": SAMPLE["segments"][:9]})
    out = client.post(f"/calls/{cid}/suggest", headers=H).json()
    req = client.fake.requests[-1]
    blocks = req["messages"][0]["content"]
    assert blocks[1]["text"].startswith("LIBRARY") and "cache_control" in blocks[1]
    assert "Harbor Health" in blocks[1]["text"] and "talking_points" in req["system"]
    assert out["live"]["talking_points"][0]["source"] == "cases.md"

    # a library checklist without that library chosen falls back to the defaults
    other = client.post("/calls", headers=H, json={"company": "B", "frameworks": [f"lib:{lid}"]}).json()
    assert not other["library_id"] and other["frameworks"] == ["meddicc", "sf_consulting"]

    f0 = saved["files"][0]["id"]
    assert len(client.delete(f"/libraries/{lid}/files/{f0}", headers=H).json()["files"]) == 1


def test_call_without_library_has_no_talking_points(client):
    call = new_call(client)
    req = ai.build_live_request(server.store.get(call["id"]), "[00:01] Them: hi")
    assert "talking_points" not in req["output_config"]["format"]["schema"]["properties"]
    assert "talking_points" not in req["system"]


def test_streaming_suggest(client):
    call = new_call(client)
    cid = call["id"]
    client.post(f"/calls/{cid}/consent", headers=H, json={"everyone_agreed": True})
    client.post(f"/calls/{cid}/segments", headers=H, json={"source": "captions", "segments": SAMPLE["segments"][:6]})
    with client.stream("POST", f"/calls/{cid}/suggest/stream", headers=H) as r:
        body = "".join(r.iter_text())
    events = [b for b in body.split("\n\n") if b.strip()]
    partials = [json.loads(e.split("data: ", 1)[1]) for e in events if e.startswith("event: partial")]
    assert len(partials) >= 3                                   # the suggestion grew in several steps
    assert partials[-1]["say"] == "That's fair. What made it expensive?"
    assert all(p["say"] in partials[-1]["say"] or partials[-1]["say"].startswith(p["say"]) for p in partials)
    done = json.loads([e for e in events if e.startswith("event: done")][0].split("data: ", 1)[1])
    assert done["live"]["now"]["type"] == "handle_objection" and len(done["live"]["history"]) == 1
    # nothing new -> skipped, no Claude call
    n = len(client.fake.requests)
    with client.stream("POST", f"/calls/{cid}/suggest/stream", headers=H) as r:
        assert "event: skipped" in "".join(r.iter_text())
    assert len(client.fake.requests) == n


def test_partial_json_reader():
    t = '{"now": {"moment": "They asked", "type": "answer", "say": "Sure, we helped \\"Acme\\" mo'
    assert ai._partial_string(t, "say") == 'Sure, we helped "Acme" mo'
    assert ai._partial_string(t, "why") is None
    assert ai._partial_string('{"say": "ends with \\', "say") == "ends with "
