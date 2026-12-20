// TalentLens frontend
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = {
  jdFile: null,
  jdMode: "file",
  resumes: [],          // File[]
  result: null,
};

const SEC_LABEL = {
  required_skills: "Required skills",
  responsibilities: "Responsibilities",
  experience: "Experience",
  preferred_skills: "Preferred skills",
  role: "Role",
  education: "Education",
  full_text: "Full text",
};
const ALLOWED = ["pdf", "docx", "txt"];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ext = (n) => n.split(".").pop().toLowerCase();
const fmtSize = (b) => (b < 1024 ? b + " B" : b < 1048576 ? (b / 1024).toFixed(1) + " KB" : (b / 1048576).toFixed(1) + " MB");
const initials = (n) => n.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
function hue(str) { let h = 0; for (const c of str) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
const avatarStyle = (n) => { const h = hue(n); return `background:linear-gradient(135deg,hsl(${h} 70% 55%),hsl(${(h + 50) % 360} 70% 45%))`; };
const scoreColor = (p) => (p >= 75 ? "var(--good)" : p >= 45 ? "var(--mid)" : "var(--low)");
const simPct = (s) => (s == null ? null : Math.max(0, Math.min(100, s * 100)));

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 7000);
}

// ---------------- model status ----------------
async function pollHealth() {
  const el = $("#modelStatus");
  try {
    const h = await (await fetch("/api/health")).json();
    const e = h.embedder;
    el.classList.remove("ready", "error");
    if (e.status === "ready") {
      el.classList.add("ready");
      const nerTxt = h.ner.status === "ready" ? " · NER ready" : h.ner.status === "loading" ? " · NER loading" : "";
      $(".label", el).textContent = `${e.model.split("/").pop()} on ${e.device}${nerTxt}`;
    } else if (e.status === "error") {
      el.classList.add("error");
      $(".label", el).textContent = "Model failed to load";
      el.title = e.error;
    } else {
      $(".label", el).textContent = "Loading embedding model… (first run downloads it)";
    }
    if (e.status !== "ready" || h.ner.status === "loading") setTimeout(pollHealth, 3000);
  } catch {
    $(".label", el).textContent = "Backend offline";
    el.classList.add("error");
    setTimeout(pollHealth, 4000);
  }
}

// ---------------- JD input ----------------
$$(".tab").forEach((t) =>
  t.addEventListener("click", () => {
    $$(".tab").forEach((x) => x.classList.toggle("active", x === t));
    state.jdMode = t.dataset.tab;
    $("#jdFilePanel").classList.toggle("hidden", state.jdMode !== "file");
    $("#jdTextPanel").classList.toggle("hidden", state.jdMode !== "text");
    refresh();
  })
);

function setJdFile(file) {
  if (file && !ALLOWED.includes(ext(file.name))) return toast(`Unsupported JD file: ${file.name}`);
  state.jdFile = file;
  const pill = $("#jdChosen");
  if (file) {
    pill.innerHTML = `<span class="ext ${ext(file.name)}">${ext(file.name)}</span><span>${esc(file.name)}</span><span class="size">${fmtSize(file.size)}</span><button class="x" title="Remove">&times;</button>`;
    pill.classList.remove("hidden");
    $(".x", pill).onclick = () => setJdFile(null);
  } else {
    pill.classList.add("hidden");
    $("#jdInput").value = "";
  }
  refresh();
}
$("#jdInput").addEventListener("change", (e) => setJdFile(e.target.files[0] || null));
$("#jdText").addEventListener("input", refresh);

// ---------------- resumes ----------------
function addResumes(files) {
  const bad = [];
  for (const f of files) {
    if (f.name.startsWith("~$")) continue;
    if (!ALLOWED.includes(ext(f.name))) { bad.push(f.name); continue; }
    if (!state.resumes.some((r) => r.name === f.name && r.size === f.size)) state.resumes.push(f);
  }
  if (bad.length) toast(`Skipped unsupported files: ${bad.join(", ")}`);
  renderResumes();
}
function renderResumes() {
  const list = $("#resList");
  list.innerHTML = state.resumes
    .map((f, i) => `<li><span class="ext ${ext(f.name)}">${ext(f.name)}</span><span>${esc(f.name)}</span><span class="size">${fmtSize(f.size)}</span><button class="x" data-i="${i}" title="Remove">&times;</button></li>`)
    .join("");
  $$(".x", list).forEach((b) => (b.onclick = () => { state.resumes.splice(+b.dataset.i, 1); renderResumes(); }));
  $("#resCount").textContent = state.resumes.length;
  $("#resHead").classList.toggle("hidden", !state.resumes.length);
  refresh();
}
$("#resInput").addEventListener("change", (e) => { addResumes(e.target.files); e.target.value = ""; });
$("#clearRes").onclick = () => { state.resumes = []; renderResumes(); };

// drag & drop
function wireDrop(zone, onFiles) {
  ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("drag"); }));
  zone.addEventListener("drop", (e) => onFiles(e.dataTransfer.files));
}
wireDrop($("#jdDrop"), (files) => files[0] && setJdFile(files[0]));
wireDrop($("#resDrop"), addResumes);

// ---------------- samples ----------------
async function fetchSample(kind, name) {
  const r = await fetch(`/api/samples/${kind}/${encodeURIComponent(name)}`);
  if (!r.ok) throw new Error(`Could not load ${name}`);
  return new File([await r.blob()], name);
}
async function loadSamples() {
  try {
    const s = await (await fetch("/api/samples")).json();
    const box = $("#jdSamples");
    s.jd.forEach((name) => {
      const b = document.createElement("button");
      b.className = "chip";
      b.textContent = name.replace(/\.(txt|pdf|docx)$/i, "");
      b.onclick = async () => {
        setJdFile(await fetchSample("jd", name));
        $$(".tab")[0].click();
      };
      box.appendChild(b);
    });
    if (!s.jd.length) box.classList.add("hidden");
    $("#loadSampleResumes").onclick = async () => {
      const btn = $("#loadSampleResumes");
      btn.disabled = true; btn.textContent = "Loading…";
      try { addResumes(await Promise.all(s.resumes.map((n) => fetchSample("resumes", n)))); }
      catch (e) { toast(e.message); }
      btn.disabled = false; btn.textContent = "Load samples";
    };
    if (!s.resumes.length) $("#loadSampleResumes").classList.add("hidden");
  } catch { /* samples are optional */ }
}

// ---------------- controls ----------------
$("#topK").addEventListener("input", (e) => ($("#topKVal").textContent = e.target.value));

function hasJd() {
  return state.jdMode === "file" ? !!state.jdFile : $("#jdText").value.trim().length > 20;
}
function refresh() {
  $("#rankBtn").disabled = !(hasJd() && state.resumes.length);
}

// fake progress through pipeline steps while the request runs
let stepTimer;
function startSteps() {
  const items = $$("#pipelineSteps li");
  items.forEach((li) => li.classList.remove("active", "done"));
  let i = 0;
  items[0].classList.add("active");
  const per = Math.max(700, state.resumes.length * 180);
  stepTimer = setInterval(() => {
    if (i < items.length - 1) {
      items[i].classList.replace("active", "done");
      items[++i].classList.add("active");
    }
  }, per);
}
function stopSteps() {
  clearInterval(stepTimer);
  $$("#pipelineSteps li").forEach((li) => { li.classList.remove("active"); li.classList.add("done"); });
}

$("#rankBtn").addEventListener("click", async () => {
  const fd = new FormData();
  if (state.jdMode === "file") fd.append("jd_file", state.jdFile);
  else fd.append("jd_text", $("#jdText").value);
  state.resumes.forEach((f) => fd.append("resumes", f));
  fd.append("top_k", $("#topK").value);
  fd.append("use_ner", $("#useNer").checked);

  $("#rankBtn").disabled = true;
  $("#toast").classList.add("hidden");
  $("#loading").classList.remove("hidden");
  $("#loadTitle").textContent = `Analyzing ${state.resumes.length} resumes…`;
  $("#loading").scrollIntoView({ behavior: "smooth", block: "center" });
  startSteps();

  try {
    const r = await fetch("/api/rank", { method: "POST", body: fd });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Request failed (${r.status})`);
    stopSteps();
    state.result = data;
    renderResults(data);
  } catch (e) {
    toast(e.message);
  } finally {
    clearInterval(stepTimer);
    $("#loading").classList.add("hidden");
    refresh();
  }
});

// ---------------- results ----------------
function bar(pct, color) {
  if (pct == null) return `<span class="muted">—</span>`;
  return `<div class="bar-wrap"><div class="bar"><i data-w="${pct}" style="background:${color}"></i></div><b>${pct.toFixed(0)}</b></div>`;
}
function animateBars(root = document) {
  requestAnimationFrame(() => $$(".bar > i[data-w]", root).forEach((i) => (i.style.width = i.dataset.w + "%")));
}

function renderResults(data) {
  const res = data.results;
  const jd = data.jd;
  $("#results").classList.remove("hidden");

  const req = jd.required_years != null ? `${jd.required_years}+ yrs required` : "no years requirement found";
  $("#jdSummary").innerHTML = `<b>${esc(jd.title)}</b> · ${req} · ${esc(data.model.split("/").pop())} on ${data.device} · ${data.elapsed_sec}s`;

  const short = res.filter((r) => r.shortlisted);
  const avgSem = res.reduce((a, r) => a + r.semantic_score, 0) / res.length;
  $("#stats").innerHTML = [
    ["Candidates", res.length, ""],
    ["Shortlisted", short.length, `of ${res.length}`],
    ["Top match", esc(res[0].name.split(" ")[0]), `${(res[0].semantic_score * 100).toFixed(1)}% sim`],
    ["Avg similarity", (avgSem * 100).toFixed(1), "%"],
  ].map(([k, v, s]) => `<div class="stat"><div class="k">${k}</div><div class="v">${v} <small>${s}</small></div></div>`).join("");

  // podium: 2nd, 1st, 3rd
  const top = res.slice(0, 3);
  const order = top.length === 3 ? [top[1], top[0], top[2]] : top;
  const medals = { 1: "🥇", 2: "🥈", 3: "🥉" };
  $("#podium").innerHTML = order.map((r) => `
    <div class="pod ${r.rank === 1 ? "first" : ""}" data-file="${esc(r.file_name)}">
      <span class="medal">${medals[r.rank]}</span>
      <div class="avatar" style="${avatarStyle(r.name)}">${initials(r.name)}</div>
      <h4>${esc(r.name)}</h4>
      <div class="role">${esc(r.designation || "")}</div>
      <div class="ring" style="--c:${scoreColor(r.fit_score)}" data-p="${r.fit_score}"><div><div><b>${r.fit_score.toFixed(0)}</b><span>FIT</span></div></div></div>
    </div>`).join("");
  $$(".pod").forEach((p) => (p.onclick = () => openDrawer(p.dataset.file)));
  requestAnimationFrame(() => $$(".ring").forEach((r) => animateRing(r, +r.dataset.p)));

  renderTable(res);
  renderJd(jd);
  setTimeout(() => $("#results").scrollIntoView({ behavior: "smooth" }), 80);
}

function animateRing(el, target) {
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / 900);
    el.style.setProperty("--p", (target * (1 - Math.pow(1 - k, 3))).toFixed(1));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function renderTable(rows) {
  const q = $("#search").value.trim().toLowerCase();
  const filtered = rows.filter((r) => !q || [r.name, r.designation, r.file_name, r.email].join(" ").toLowerCase().includes(q));
  const ss = (r, k) => simPct(r.section_scores[k]);
  $("#rankBody").innerHTML = filtered.map((r) => `
    <tr class="${r.shortlisted ? "short" : ""}" data-file="${esc(r.file_name)}">
      <td><div class="rank-badge">${r.rank}</div></td>
      <td><div class="cand">
        <div class="avatar" style="${avatarStyle(r.name)}">${initials(r.name)}</div>
        <div><div class="nm">${esc(r.name)}${r.shortlisted ? '<span class="tag sl">SHORTLIST</span>' : ""}${r.used_fallback ? '<span class="tag fb">UNSTRUCTURED</span>' : ""}</div>
        <div class="sub">${esc(r.designation || r.file_name)}</div></div>
      </div></td>
      <td>${bar(r.fit_score, scoreColor(r.fit_score))}</td>
      ${["required_skills", "responsibilities", "experience", "preferred_skills"].map((k) => `<td class="sim">${ss(r, k) == null ? "—" : ss(r, k).toFixed(1)}</td>`).join("")}
      <td>${r.years != null ? r.years + "y" : "—"}</td>
      <td class="chev">›</td>
    </tr>`).join("") || `<tr><td colspan="9" class="muted" style="text-align:center;padding:24px">No candidates match “${esc(q)}”.</td></tr>`;
  $$("#rankBody tr[data-file]").forEach((tr) => (tr.onclick = () => openDrawer(tr.dataset.file)));
  animateBars($("#rankBody"));
}
$("#search").addEventListener("input", () => state.result && renderTable(state.result.results));

function renderJd(jd) {
  $("#jdSections").innerHTML = Object.entries(jd.sections).map(([k, v]) => `
    <div class="jd-sec"><h5><span>${esc(SEC_LABEL[k] || k)}</span><span class="muted">${jd.chunks[k] || 0} chunks</span></h5><p>${esc(v)}</p></div>`).join("");
}

// ---------------- drawer ----------------
function openDrawer(file) {
  const r = state.result.results.find((x) => x.file_name === file);
  if (!r) return;
  const req = state.result.jd.required_years;
  const contact = (icon, val, href) => `<div class="contact"><span>${icon}</span>${val ? (href ? `<a href="${href}" target="_blank" rel="noopener">${esc(val)}</a>` : `<em>${esc(val)}</em>`) : '<em class="muted">—</em>'}</div>`;
  const evidence = Object.entries(r.evidence).flatMap(([sec, items]) => items.map((e) => ({ sec, ...e })))
    .sort((a, b) => b.sim - a.sim).slice(0, 6);

  $("#drawerBody").innerHTML = `
    <div class="d-head">
      <div class="avatar" style="${avatarStyle(r.name)};width:64px;height:64px">${initials(r.name)}</div>
      <div><h3>${esc(r.name)}</h3><p>${esc(r.designation || "")}</p>
        <p class="small">Rank #${r.rank} · ${esc(r.file_name)} · ${r.n_words} words</p></div>
      <div class="ring" style="--c:${scoreColor(r.fit_score)};margin-left:auto;width:84px;height:84px" id="dRing"><div style="width:68px;height:68px"><div><b>${r.fit_score.toFixed(0)}</b><span>FIT</span></div></div></div>
    </div>

    <div class="contacts">
      ${contact("✉️", r.email, r.email && "mailto:" + r.email)}
      ${contact("📞", r.phone, r.phone && "tel:" + r.phone.replace(/[^\d+]/g, ""))}
      ${contact("in", r.linkedin, r.linkedin && "https://" + r.linkedin)}
      ${contact("⌥", r.github, r.github && "https://" + r.github)}
    </div>

    <div class="d-section">
      <h4>Score breakdown</h4>
      <div class="score-rows">
        ${Object.entries(state.result.weights).map(([k, w]) => {
          const p = simPct(r.section_scores[k]);
          return `<div class="score-row"><span>${SEC_LABEL[k]} <span class="muted small">×${w}</span></span>${bar(p, "linear-gradient(90deg,var(--primary),var(--primary-2))")}<span></span></div>`;
        }).join("")}
        <div class="score-row"><span>Years fit</span>${bar(r.years_fit * 100, scoreColor(r.years_fit * 100))}<span></span></div>
      </div>
      <p class="muted small" style="margin-top:12px">
        Experience: <b>${r.years != null ? r.years + " yrs" : "not found"}</b>${req != null ? ` vs ${req}+ required` : ""} ·
        Semantic ${(r.semantic_score * 100).toFixed(1)}% · Weighted raw ${r.raw_score.toFixed(4)}
      </p>
    </div>

    <div class="d-section">
      <h4>Strongest evidence</h4>
      ${evidence.map((e) => `
        <div class="ev">
          <div class="ev-top"><span>${esc(SEC_LABEL[e.sec] || e.sec)} → resume ${esc(e.resume_section)}</span><span class="sim">${(e.sim * 100).toFixed(1)}%</span></div>
          <p class="q"><span class="lbl">JD</span>${esc(e.jd_chunk)}</p>
          <p class="a"><span class="lbl">RESUME</span>${esc(e.resume_chunk)}</p>
        </div>`).join("") || '<p class="muted">No evidence.</p>'}
    </div>

    <div class="d-section">
      <h4>Sections detected</h4>
      <div class="pills">${r.sections_found.map((s) => `<span class="pill">${esc(s)}</span>`).join("")}</div>
    </div>
    ${Object.keys(r.ner || {}).length ? `
    <div class="d-section">
      <h4>NER entities</h4>
      <div class="pills">${Object.entries(r.ner).flatMap(([g, vs]) => vs.slice(0, 4).map((v) => `<span class="pill"><span class="muted">${esc(g)}:</span> ${esc(v)}</span>`)).join("")}</div>
    </div>` : ""}
  `;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#drawerBackdrop").classList.remove("hidden");
  animateBars($("#drawerBody"));
  animateRing($("#dRing"), r.fit_score);
}
function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#drawerBackdrop").classList.add("hidden");
}
$("#drawerClose").onclick = closeDrawer;
$("#drawerBackdrop").onclick = closeDrawer;
document.addEventListener("keydown", (e) => e.key === "Escape" && closeDrawer());

// ---------------- export ----------------
$("#exportCsv").onclick = () => {
  if (!state.result) return;
  const cols = ["rank", "name", "designation", "fit_score", "raw_score", "semantic_score", "years", "email", "phone", "linkedin", "github", "shortlisted", "file_name"];
  const secs = Object.keys(state.result.weights);
  const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [[...cols, ...secs].join(",")];
  state.result.results.forEach((r) => lines.push([...cols.map((c) => q(r[c])), ...secs.map((s) => q(r.section_scores[s]))].join(",")));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  a.download = "resume_ranking.csv";
  a.click();
};

pollHealth();
loadSamples();
