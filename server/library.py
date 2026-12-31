"""Your document library: playbooks, service descriptions, case studies, pricing rules.

Set up once in the side panel and used on every call. Files and their extracted text stay on this Mac under
server/data/library/<id>/. Claude drafts a custom checklist from the files (you review it once), and the live
suggestions read the whole library from the prompt cache, citing file and page.

v1 keeps the whole library in the prompt (no search index): accurate and cheap up to ~150k tokens of text.
"""
import io
import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree

import config

ROOT = config.DATA_DIR / "library"
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_LIBRARY_CHARS = 600_000          # ~150k tokens, the most v1 puts in a prompt
ALLOWED = {".pdf", ".docx", ".txt", ".md"}


def _root() -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT


def _meta_path(lib_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{12}", lib_id or ""):
        raise KeyError(lib_id)
    return _root() / lib_id / "meta.json"


def get(lib_id: str) -> Optional[dict]:
    try:
        p = _meta_path(lib_id)
    except KeyError:
        return None
    return json.loads(p.read_text()) if p.exists() else None


def save(meta: dict) -> dict:
    meta["updated"] = time.time()
    p = _meta_path(meta["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, indent=1))
    return meta


def create(name: str) -> dict:
    return save({"id": uuid.uuid4().hex[:12], "name": name.strip() or "My library", "created": time.time(),
                 "files": [], "checklist": [], "checklist_status": "none", "checklist_error": ""})


def list_all() -> list:
    out = []
    for p in sorted(_root().glob("*/meta.json")):
        m = json.loads(p.read_text())
        out.append(summary(m))
    return sorted(out, key=lambda m: m["created"])


def summary(m: dict) -> dict:
    return {"id": m["id"], "name": m["name"], "created": m["created"],
            "files": [{k: f[k] for k in ("id", "name", "chars", "pages")} for f in m["files"]],
            "chars": sum(f["chars"] for f in m["files"]), "max_chars": MAX_LIBRARY_CHARS,
            "checklist": m["checklist"], "checklist_status": m["checklist_status"],
            "checklist_error": m.get("checklist_error", "")}


def delete(lib_id: str) -> None:
    meta = get(lib_id)
    if meta:
        shutil.rmtree(_root() / lib_id, ignore_errors=True)


# ---------------------------------------------------------------- text extraction

def extract_text(filename: str, data: bytes) -> tuple:
    """Returns (text, pages). PDF text gets [page N] markers so answers can cite pages."""
    ext = Path(filename).suffix.lower()
    if ext in (".txt", ".md"):
        return data.decode("utf-8", errors="replace"), None
    if ext == ".docx":
        return _docx_text(data), None
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for i, page in enumerate(reader.pages, 1):
            t = (page.extract_text() or "").strip()
            if t:
                parts.append(f"[page {i}]\n{t}")
        return "\n\n".join(parts), len(reader.pages)
    raise ValueError(f"{ext or 'this file type'} is not supported; use PDF, Word (.docx), .txt or .md")


def _docx_text(data: bytes) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(f"{ns}p"):
        text = "".join(t.text or "" for t in p.iter(f"{ns}t"))
        if text.strip():
            paras.append(text)
    return "\n".join(paras)


def add_file(lib_id: str, filename: str, data: bytes) -> dict:
    meta = get(lib_id)
    if meta is None:
        raise KeyError(lib_id)
    filename = Path(filename).name[:120]
    if Path(filename).suffix.lower() not in ALLOWED:
        raise ValueError("Use PDF, Word (.docx), .txt or .md files.")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("File is over 10 MB.")
    text, pages = extract_text(filename, data)
    if not text.strip():
        raise ValueError(f"No text found in {filename} (scanned PDFs aren't supported yet).")
    used = sum(f["chars"] for f in meta["files"] if f["name"] != filename)
    if used + len(text) > MAX_LIBRARY_CHARS:
        raise ValueError(f"The library would hold {(used + len(text)) // 1000}k characters of text; the limit is "
                         f"{MAX_LIBRARY_CHARS // 1000}k (about 300 pages). Remove a file or split the library.")
    meta["files"] = [f for f in meta["files"] if f["name"] != filename]   # same name replaces
    fid = uuid.uuid4().hex[:8]
    folder = _root() / lib_id / "files"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{fid}.txt").write_text(text)
    meta["files"].append({"id": fid, "name": filename, "chars": len(text), "pages": pages, "added": time.time()})
    return save(meta)


def remove_file(lib_id: str, file_id: str) -> dict:
    meta = get(lib_id)
    if meta is None:
        raise KeyError(lib_id)
    meta["files"] = [f for f in meta["files"] if f["id"] != file_id]
    (_root() / lib_id / "files" / f"{file_id}.txt").unlink(missing_ok=True)
    return save(meta)


def library_text(lib_id: str) -> str:
    """All files as one block, in a stable order so it caches."""
    meta = get(lib_id)
    if not meta or not meta["files"]:
        return ""
    parts = []
    for f in sorted(meta["files"], key=lambda f: f["added"]):
        path = _root() / lib_id / "files" / f"{f['id']}.txt"
        if path.exists():
            parts.append(f'<document file="{f["name"]}">\n{path.read_text()}\n</document>')
    return "\n\n".join(parts)


# ---------------------------------------------------------------- custom checklist

def framework_id(lib_id: str) -> str:
    return f"lib:{lib_id}"


def checklist_for(fid: str) -> Optional[dict]:
    """'lib:<id>' -> {'label', 'items': [(key, label, description, [questions])]} or None."""
    if not fid.startswith("lib:"):
        return None
    meta = get(fid[4:])
    if not meta or not meta["checklist"]:
        return None
    return {"label": meta["name"],
            "items": [(i["key"], i["label"], i["description"], i.get("sample_questions") or [""])
                      for i in meta["checklist"]]}


def clean_checklist(items: list) -> list:
    out, seen = [], set()
    for i in items:
        label = (i.get("label") or "").strip()
        if not label:
            continue
        key = re.sub(r"[^a-z0-9]+", "_", (i.get("key") or label).lower()).strip("_")[:40] or "item"
        while key in seen:
            key += "_2"
        seen.add(key)
        qs = [q.strip() for q in (i.get("sample_questions") or []) if q and q.strip()][:3]
        out.append({"key": key, "label": label[:80], "description": (i.get("description") or "").strip()[:400],
                    "sample_questions": qs or [""]})
    return out[:20]
