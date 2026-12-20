"""FastAPI backend for the Resume Screening web app.

Run from the `webapp` folder:
    .venv\\Scripts\\python -m uvicorn backend.main:app --port 8000
then open http://localhost:8000
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import pipeline as P

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
DATA_DIR = BASE_DIR.parent.parent / "Data"          # Project 12/Data (sample JD + resumes)
SAMPLE_DIRS = {"jd": DATA_DIR / "JD", "resumes": DATA_DIR / "Resumes"}

MAX_FILE_MB = 10

app = FastAPI(title="Resume Screening AI", version="1.0")

embedder = P.Embedder()
ner = P.NerModel()


@app.on_event("startup")
def warm_up():
    """Load models in the background so the UI comes up immediately."""

    def _load():
        try:
            embedder.load()
        except Exception:  # noqa: BLE001 - status is reported by /api/health
            pass
        if os.environ.get("DISABLE_NER") != "1":
            ner.load()

    threading.Thread(target=_load, daemon=True).start()


@app.get("/api/health")
def health():
    return {
        "embedder": {"model": embedder.model_name, "status": embedder.status,
                     "device": embedder.device, "error": embedder.error},
        "ner": {"model": ner.model_name, "status": ner.status, "error": ner.error},
    }


@app.get("/api/samples")
def list_samples():
    out = {}
    for kind, folder in SAMPLE_DIRS.items():
        out[kind] = sorted(
            f.name for f in folder.glob("*")
            if f.is_file() and f.suffix.lower() in P.SUPPORTED_EXT and not f.name.startswith("~$")
        ) if folder.exists() else []
    return out


@app.get("/api/samples/{kind}/{name}")
def get_sample(kind: str, name: str):
    folder = SAMPLE_DIRS.get(kind)
    if folder is None:
        raise HTTPException(404, "Unknown sample kind")
    path = (folder / name).resolve()
    if path.parent != folder.resolve() or not path.is_file():
        raise HTTPException(404, "Sample not found")
    return FileResponse(path, filename=name)


async def _read_upload(f: UploadFile) -> str:
    ext = os.path.splitext(f.filename or "")[1].lower()
    if ext not in P.SUPPORTED_EXT:
        raise HTTPException(400, f"'{f.filename}': only PDF, DOCX and TXT are supported")
    data = await f.read()
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(400, f"'{f.filename}' is larger than {MAX_FILE_MB} MB")
    try:
        return P.extract_text(f.filename, data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read '{f.filename}': {e}") from e


@app.post("/api/rank")
async def rank(
    resumes: list[UploadFile] = File(...),
    jd_file: UploadFile | None = File(None),
    jd_text: str = Form(""),
    top_k: int = Form(5),
    use_ner: bool = Form(True),
):
    if jd_file is not None and jd_file.filename:
        jd = await _read_upload(jd_file)
    else:
        jd = jd_text
    if not jd.strip():
        raise HTTPException(400, "Please provide a job description (file or text).")

    docs = []
    for f in resumes:
        if not f.filename or f.filename.startswith("~$"):
            continue
        text = await _read_upload(f)
        if text.strip():
            docs.append((f.filename, text))
    if not docs:
        raise HTTPException(400, "No readable resumes were uploaded.")

    if embedder.status == "error":
        raise HTTPException(503, f"Embedding model failed to load: {embedder.error}")

    t0 = time.perf_counter()
    import anyio  # heavy CPU work off the event loop

    result = await anyio.to_thread.run_sync(
        lambda: P.rank_resumes(embedder, ner if use_ner else None, jd, docs, max(1, top_k))
    )
    result["elapsed_sec"] = round(time.perf_counter() - t0, 2)
    result["model"] = embedder.model_name
    result["device"] = embedder.device
    result["ner_used"] = bool(use_ner and ner.status == "ready")
    return result


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
