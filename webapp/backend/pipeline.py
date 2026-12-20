"""
Resume screening pipeline — ported from main.ipynb (Tasks 1-9).

  1. read files (pdf / docx / txt)
  2. load JD
  3. preprocess
  4. split resume into sections
  5. split JD into sections
  6. chunk + embed with BGE
  7. compare JD sections with relevant resume sections (mean of max-sim) + evidence
  8. weighted score + years-of-experience check, normalise, rank, shortlist
  9. NER + regex contact extraction
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import threading
from datetime import date

import numpy as np

# --------------------------------------------------------------------------- #
# Task 1 - reading files
# --------------------------------------------------------------------------- #

SUPPORTED_EXT = {".pdf", ".docx", ".txt"}


def extract_text_from_pdf(data: bytes) -> str:
    import fitz  # PyMuPDF

    with fitz.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def extract_text_from_docx(data: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def extract_text_from_txt(data: bytes) -> str:
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def extract_text(file_name: str, data: bytes) -> str:
    ext = os.path.splitext(file_name)[1].lower()
    if ext == ".pdf":
        return extract_text_from_pdf(data)
    if ext == ".docx":
        return extract_text_from_docx(data)
    if ext == ".txt":
        return extract_text_from_txt(data)
    raise ValueError(f"Unsupported file type: {ext}")


# --------------------------------------------------------------------------- #
# Task 3 - preprocessing
# --------------------------------------------------------------------------- #

def preprocess(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = text.lower()
    text = text.replace("\t", " ")
    text = re.sub(r"[•‣▪◦●·∙]", "-", text)
    text = re.sub(r"http\S+|www\.\S+", " ", text)
    text = re.sub(r"[^a-z0-9+#./\-,()&@:\n ]", " ", text)
    text = re.sub(r"[ ]{2,}", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_separator(line: str) -> bool:
    s = line.strip()
    return bool(s) and set(s) <= set("-=_#* ")


# --------------------------------------------------------------------------- #
# Task 4 - split resume into sections
# --------------------------------------------------------------------------- #

SECTION_HEADINGS = {
    "summary": ["summary", "professional summary", "career summary", "profile",
                "about me", "objective", "career objective"],
    "skills": ["skills", "technical skills", "key skills", "core competencies",
               "technical expertise", "technologies", "tech stack", "skill set"],
    "experience": ["experience", "work experience", "professional experience",
                   "employment history", "work history", "career history", "employment"],
    "projects": ["projects", "academic projects", "personal projects",
                 "key projects", "project experience"],
    "education": ["education", "academic background", "academic qualifications",
                  "educational qualification", "qualifications"],
    "certifications": ["certifications", "certification", "courses", "training",
                       "licenses and certifications"],
    "achievements": ["achievements", "awards", "accomplishments", "honors",
                     "publications", "extracurricular"],
}


def match_heading(line: str):
    line = line.strip().strip(":").strip("-").strip()
    if len(line.split()) > 5 or len(line) < 3:
        return None
    for section, variants in SECTION_HEADINGS.items():
        for v in variants:
            if line == v or line.startswith(v):
                return section
    return None


def split_into_sections(text: str):
    sections: dict[str, str] = {}
    current = "header"
    buffer: list[str] = []

    for line in text.split("\n"):
        if is_separator(line):
            continue
        heading = match_heading(line)
        if heading:
            if buffer:
                sections[current] = sections.get(current, "") + "\n" + "\n".join(buffer)
            current = heading
            buffer = []
        elif line.strip():
            buffer.append(line.strip())

    if buffer:
        sections[current] = sections.get(current, "") + "\n" + "\n".join(buffer)

    sections = {k: v.strip() for k, v in sections.items() if v.strip()}

    real = [k for k in sections if k != "header"]
    if len(real) < 2:  # fallback for unstructured resumes
        return {"full_text": text.strip()}, True
    return sections, False


# --------------------------------------------------------------------------- #
# Task 5 - split JD into sections
# --------------------------------------------------------------------------- #

JD_HEADING_MAP = {
    "role": ["job title", "title", "role", "position", "designation",
             "about the role", "role overview", "job summary",
             "about the job", "overview"],
    "required_skills": ["required skills", "requirements", "must have", "must haves",
                        "required qualifications", "skills required", "key skills",
                        "technical skills", "what we are looking for", "who you are",
                        "essential skills", "mandatory skills", "technical requirements"],
    "preferred_skills": ["preferred skills", "nice to have", "good to have", "bonus",
                         "preferred qualifications", "desirable", "plus points",
                         "added advantage"],
    "responsibilities": ["responsibilities", "key responsibilities", "what you will do",
                         "what you'll do", "duties", "job description", "your role",
                         "day to day"],
    "experience": ["experience", "experience required", "work experience",
                   "years of experience", "eligibility"],
    "education": ["education", "qualification", "qualifications",
                  "educational qualification", "academic requirements"],
    "company": ["about us", "about the company", "who we are", "company overview"],
    "benefits": ["benefits", "what we offer", "perks", "compensation", "salary"],
}

DROP_SECTIONS = ["company", "benefits"]


def clean_heading_candidate(line: str) -> str:
    s = line.strip().strip("#").strip()
    s = s.replace("*", "").replace("_", "")
    s = s.strip("-").strip("=").strip().strip(":").strip()
    return s.lower().strip()


def lookup_section(candidate: str):
    if len(candidate) < 3 or len(candidate.split()) > 6:
        return None
    for section, variants in JD_HEADING_MAP.items():
        for v in variants:
            if candidate == v or candidate.startswith(v):
                return section
    return None


def match_jd_heading(line: str):
    raw = line.strip()
    if not raw or is_separator(raw):
        return None, ""
    head, sep, rest = raw.partition(":")
    if sep:
        section = lookup_section(clean_heading_candidate(head))
        if section:
            return section, rest.strip()
    section = lookup_section(clean_heading_candidate(raw))
    if section:
        return section, ""
    return None, ""


def split_jd_into_sections(text: str):
    sections: dict[str, str] = {}
    current = "role"
    buffer: list[str] = []

    def flush():
        if buffer:
            sections[current] = (sections.get(current, "") + "\n" + "\n".join(buffer)).strip()

    for line in text.split("\n"):
        section, inline = match_jd_heading(line)
        if section:
            flush()
            current = section
            buffer = [inline] if inline else []
        elif line.strip() and not is_separator(line):
            buffer.append(line.strip())
    flush()

    sections = {k: v.strip() for k, v in sections.items() if v.strip()}
    for noise in DROP_SECTIONS:
        sections.pop(noise, None)

    if len([k for k in sections if k != "role"]) < 1:
        return {"full_text": text.strip()}, True
    return sections, False


# --------------------------------------------------------------------------- #
# Task 6 - chunk + embed
# --------------------------------------------------------------------------- #

MODEL_NAME = os.environ.get("EMBED_MODEL", "BAAI/bge-large-en-v1.5")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
MAX_WORDS = 60


class Embedder:
    """Lazy, thread-safe holder for the SentenceTransformer model, with a
    small cache so re-ranking the same resumes doesn't re-embed them."""

    def __init__(self, model_name: str = MODEL_NAME):
        self.model_name = model_name
        self.model = None
        self.device = None
        self.dim = None
        self.status = "idle"   # idle | loading | ready | error
        self.error = ""
        self._lock = threading.Lock()
        self._cache: dict[str, np.ndarray] = {}

    def load(self):
        with self._lock:
            if self.model is not None:
                return
            self.status = "loading"
            try:
                import torch
                from sentence_transformers import SentenceTransformer

                self.device = "cuda" if torch.cuda.is_available() else "cpu"
                self.model = SentenceTransformer(self.model_name, device=self.device)
                get_dim = getattr(self.model, "get_embedding_dimension", None) or \
                    self.model.get_sentence_embedding_dimension
                self.dim = get_dim()
                self.status = "ready"
            except Exception as e:  # noqa: BLE001
                self.status = "error"
                self.error = str(e)
                raise

    def encode(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        self.load()
        if not texts:
            return np.zeros((0, self.dim), dtype="float32")
        if is_query:
            texts = [QUERY_PREFIX + t for t in texts]

        keys = [hashlib.sha1(t.encode("utf-8")).hexdigest() for t in texts]
        missing = [i for i, k in enumerate(keys) if k not in self._cache]
        if missing:
            vecs = self.model.encode([texts[i] for i in missing], batch_size=16,
                                     normalize_embeddings=True, convert_to_numpy=True,
                                     show_progress_bar=False)
            for i, v in zip(missing, vecs):
                self._cache[keys[i]] = v
        return np.vstack([self._cache[k] for k in keys]).astype("float32")


def chunk_text(text: str, max_words: int = MAX_WORDS) -> list[str]:
    chunks, buffer, count = [], [], 0
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        n = len(line.split())
        if count + n > max_words and buffer:
            chunks.append(" ".join(buffer))
            buffer, count = [], 0
        buffer.append(line)
        count += n
    if buffer:
        chunks.append(" ".join(buffer))
    return chunks


def embed_sections(embedder: Embedder, sections: dict, is_query: bool = False):
    chunks = {s: chunk_text(t) for s, t in sections.items()}
    vecs = {s: embedder.encode(c, is_query=is_query) for s, c in chunks.items()}
    return chunks, vecs


# --------------------------------------------------------------------------- #
# Task 7 - compare JD sections with resume sections
# --------------------------------------------------------------------------- #

SECTION_MAP = {
    "required_skills": ["skills", "experience", "projects"],
    "experience": ["experience", "summary"],
    "responsibilities": ["experience", "projects"],
    "preferred_skills": ["skills", "projects", "experience"],
}

TOP_EVIDENCE = 3


def compare_section(jd_vecs_sec, jd_chunks_sec, res_vecs, res_chunks, targets):
    if "full_text" in res_vecs:
        targets = ["full_text"]

    mats, texts, srcs = [], [], []
    for t in targets:
        if t in res_vecs and len(res_vecs[t]) > 0:
            mats.append(res_vecs[t])
            texts.extend(res_chunks[t])
            srcs.extend([t] * len(res_chunks[t]))

    if not mats or len(jd_vecs_sec) == 0:
        return None, []

    R = np.vstack(mats)
    sim = jd_vecs_sec @ R.T
    best_idx = sim.argmax(axis=1)
    best_val = sim.max(axis=1)
    score = float(best_val.mean())

    evidence = []
    for i in range(len(best_val)):
        j = int(best_idx[i])
        evidence.append({
            "jd_chunk": jd_chunks_sec[i],
            "resume_chunk": texts[j],
            "resume_section": srcs[j],
            "sim": round(float(best_val[i]), 4),
        })
    evidence.sort(key=lambda e: e["sim"], reverse=True)
    return score, evidence[:TOP_EVIDENCE]


# --------------------------------------------------------------------------- #
# Task 8 - weighted score + years check
# --------------------------------------------------------------------------- #

SECTION_WEIGHTS = {
    "required_skills": 0.45,
    "responsibilities": 0.25,
    "experience": 0.15,
    "preferred_skills": 0.15,
}

# A candidate who falls short of the JD's minimum years has their semantic
# score scaled down by up to this fraction (0 years -> full penalty).
YEARS_MAX_PENALTY = 0.10

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def jd_required_years(jd_text: str):
    """'5+ years', '2-5 years', '2–5 Years', 'minimum 3 years' -> lower bound."""
    m = re.search(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:[-–—to]+\s*\d{1,2}\s*)?\+?\s*(?:years|yrs)",
                  jd_text, flags=re.I)
    return int(m.group(1)) if m else None


def _ym(mon: str, yr: str):
    return int(yr) * 12 + _MONTHS.get(mon[:3].lower(), 1) - 1


def resume_years(text: str):
    """Explicit 'N+ years of experience' wins; otherwise sum merged date ranges."""
    head = "\n".join(text.split("\n")[:40])
    explicit = re.findall(r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years|yrs)(?:\s+of)?\s+(?:experience|exp)",
                          head, flags=re.I)
    if explicit:
        return float(max(float(x) for x in explicit))

    today = date.today()
    now = today.year * 12 + today.month - 1
    mon = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    pat = re.compile(mon + r"\s+(\d{4})\s*[-–—to]+\s*(?:" + mon + r"\s+(\d{4})|(present|current|now))",
                     flags=re.I)
    ranges = []
    for m in pat.finditer(text):
        start = _ym(m.group(1), m.group(2))
        end = now if m.group(5) else _ym(m.group(3), m.group(4))
        if end >= start:
            ranges.append((start, end))
    if not ranges:
        return None
    ranges.sort()
    merged = [list(ranges[0])]
    for s, e in ranges[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    months = sum(e - s + 1 for s, e in merged)
    return round(months / 12, 1)


def weighted_score(section_scores: dict, years, req_years):
    num = den = 0.0
    for sec, w in SECTION_WEIGHTS.items():
        s = section_scores.get(sec)
        if s is not None:
            num += w * s
            den += w
    semantic = num / den if den else 0.0

    if req_years and req_years > 0:
        years_fit = 1.0 if years is None else min(1.0, years / req_years)
        if years is None:
            years_fit = 0.5  # unknown -> partial credit
    else:
        years_fit = 1.0

    factor = (1 - YEARS_MAX_PENALTY) + YEARS_MAX_PENALTY * years_fit
    return semantic * factor, semantic, years_fit


# --------------------------------------------------------------------------- #
# Task 9 - NER + regex contact extraction
# --------------------------------------------------------------------------- #

NER_MODEL = os.environ.get("NER_MODEL", "yashpwr/resume-ner-bert")
HEADER_LINES = 40


class NerModel:
    def __init__(self, model_name: str = NER_MODEL):
        self.model_name = model_name
        self.pipe = None
        self.status = "idle"
        self.error = ""
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self.pipe is not None or self.status == "error":
                return
            self.status = "loading"
            try:
                import torch
                from transformers import pipeline

                self.pipe = pipeline("ner", model=self.model_name, aggregation_strategy="simple",
                                     device=0 if torch.cuda.is_available() else -1)
                self.status = "ready"
            except Exception as e:  # noqa: BLE001
                self.status = "error"
                self.error = str(e)

    def run(self, text: str) -> dict:
        self.load()
        if self.pipe is None:
            return {}
        try:
            ents = self.pipe(text)
        except Exception:  # noqa: BLE001
            return {}
        out: dict[str, list[str]] = {}
        for e in ents:
            if e["score"] < 0.60:
                continue
            v = e["word"].replace(" ##", "").strip()
            if len(v) < 2:
                continue
            out.setdefault(e["entity_group"], [])
            if v not in out[e["entity_group"]]:
                out[e["entity_group"]].append(v)
        return out


def header_text(text: str, n: int = HEADER_LINES) -> str:
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    return "\n".join(lines[:n])[:1500]


def extract_contact(text: str) -> dict:
    email = re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", text)
    phone = []
    for cand in re.findall(r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,5}\)?[\s\-]?)?\d{3,5}[\s\-]?\d{4,6}", text):
        digits = re.sub(r"\D", "", cand)
        if 10 <= len(digits) <= 13:
            phone.append(cand.strip())
    linkedin = re.findall(r"linkedin\.com/in/[A-Za-z0-9\-_%]+", text, flags=re.I)
    github = re.findall(r"github\.com/[A-Za-z0-9\-_]+", text, flags=re.I)
    return {
        "email": email[0] if email else "",
        "phone": phone[0] if phone else "",
        "linkedin": linkedin[0] if linkedin else "",
        "github": github[0] if github else "",
    }


def pick_name(ner_out: dict, head: str) -> str:
    for key in ner_out:
        if "NAME" in key.upper() or key.upper() in ("PER", "PERSON"):
            return ner_out[key][0].title()
    for line in head.split("\n")[:5]:
        line = line.strip()
        if 1 < len(line.split()) <= 4 and "@" not in line and not re.search(r"\d{4}", line):
            return line.title()
    return ""


def pick_designation(ner_out: dict, head: str) -> str:
    """The title line under the name is the most reliable source; NER is the fallback
    (its subword merges sometimes glue part of the name onto the designation)."""
    lines = [l.strip() for l in head.split("\n") if l.strip()]
    if len(lines) > 1 and len(lines[1].split()) <= 7 and "@" not in lines[1] \
            and not re.search(r"\d", lines[1]):
        return lines[1]
    for key in ner_out:
        if "DESIGNATION" in key.upper():
            return ner_out[key][0]
    return ""


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

def rank_resumes(embedder: Embedder, ner: NerModel | None, jd_text: str,
                 resumes: list[tuple[str, str]], top_k: int = 5) -> dict:
    """resumes: list of (file_name, raw_text)."""

    jd_text = jd_text.strip()
    jd_clean = preprocess(jd_text)
    jd_sections, jd_fallback = split_jd_into_sections(jd_clean)
    req_years = jd_required_years(jd_text)

    # with an unstructured JD every comparison runs on the whole JD
    section_map = SECTION_MAP
    if jd_fallback:
        jd_sections = {"required_skills": jd_sections["full_text"]}
        section_map = {"required_skills": ["skills", "experience", "projects", "summary"]}

    jd_chunks, jd_vecs = embed_sections(embedder, jd_sections, is_query=True)

    rows = []
    for file_name, text in resumes:
        clean = preprocess(text)
        sections, used_fallback = split_into_sections(clean)
        chunks, vecs = embed_sections(embedder, sections, is_query=False)

        scores, evid = {}, {}
        for jd_sec, targets in section_map.items():
            if jd_sec not in jd_vecs:
                continue
            s, e = compare_section(jd_vecs[jd_sec], jd_chunks[jd_sec], vecs, chunks, targets)
            if s is not None:
                scores[jd_sec] = round(s, 4)
                evid[jd_sec] = e

        years = resume_years(text)
        raw, semantic, years_fit = weighted_score(scores, years, req_years)

        head = header_text(text)
        ents = ner.run(head) if ner else {}
        contact = extract_contact(text)

        rows.append({
            "file_name": file_name,
            "name": pick_name(ents, head) or os.path.splitext(file_name)[0].title(),
            "designation": pick_designation(ents, head),
            **contact,
            "years": years,
            "years_fit": round(years_fit, 3),
            "semantic_score": round(semantic, 4),
            "raw_score": round(raw, 4),
            "section_scores": scores,
            "evidence": evid,
            "sections_found": [k for k in sections if k != "header"],
            "used_fallback": used_fallback,
            "n_words": len(text.split()),
            "ner": ents,
        })

    # normalise 0-100 across the pool (BGE sims live in a narrow band)
    if rows:
        raws = [r["raw_score"] for r in rows]
        lo, hi = min(raws), max(raws)
        for r in rows:
            r["fit_score"] = 50.0 if hi - lo < 1e-6 else round((r["raw_score"] - lo) / (hi - lo) * 100, 1)

    rows.sort(key=lambda r: r["raw_score"], reverse=True)
    for i, r in enumerate(rows):
        r["rank"] = i + 1
        r["shortlisted"] = i < top_k

    return {
        "jd": {
            "sections": {k: v for k, v in jd_sections.items()},
            "chunks": {k: len(v) for k, v in jd_chunks.items()},
            "required_years": req_years,
            "used_fallback": jd_fallback,
            "title": _jd_title(jd_text),
        },
        "weights": SECTION_WEIGHTS,
        "top_k": top_k,
        "results": rows,
    }


def _jd_title(jd_text: str) -> str:
    for line in jd_text.split("\n"):
        s = line.strip().strip("#").replace("*", "").strip()
        if not s:
            continue
        head, sep, rest = s.partition(":")
        if sep and head.strip().lower() in ("title", "job title", "role", "position"):
            return rest.strip()
        return s[:90]
    return "Job Description"
