# TalentLens — AI Resume Screening Web App

FastAPI backend + HTML/CSS/JS frontend for the pipeline in `../main.ipynb`.

## Run
Double-click `run.bat`, or from this folder:

```powershell
.venv\Scripts\python -m uvicorn backend.main:app --port 8000
```

Open http://localhost:8000. The first start downloads `BAAI/bge-large-en-v1.5` (~1.3 GB)
and the NER model `yashpwr/resume-ner-bert` (~400 MB).

## Use
1. Pick a JD (upload PDF/DOCX/TXT, paste text, or click a sample chip).
2. Select resumes (multi-select / drag-drop, or "Load samples" from `../Data/Resumes`).
3. Choose shortlist size, click **Rank candidates**. Click any candidate for score breakdown,
   matched evidence, contacts and NER entities. Export the table as CSV.

## Scoring
- Each JD section's chunks are matched (max cosine sim) to the relevant resume sections, then averaged.
- Weighted: required skills 0.45, responsibilities 0.25, experience 0.15, preferred skills 0.15.
- Years check: if the candidate has fewer years than the JD minimum, the score is scaled down by up to 10%.
- Fit score = min-max normalised 0-100 across the uploaded pool.

## Options (env vars)
- `EMBED_MODEL=BAAI/bge-base-en-v1.5` — smaller/faster model.
- `DISABLE_NER=1` — skip loading the NER model.

## API
- `POST /api/rank` (multipart): `resumes` (files), `jd_file` or `jd_text`, `top_k`, `use_ner`
- `GET /api/health`, `GET /api/samples`, `GET /api/samples/{jd|resumes}/{name}`
