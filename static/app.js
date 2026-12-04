// Voice-to-Insight front end: record -> transcribe -> classify -> act, showing each step.

const $ = (id) => document.getElementById(id);
const micBtn = $("micBtn"), micLabel = $("micLabel"), timerEl = $("timer");
const textIn = $("textIn"), sendText = $("sendText"), resetBtn = $("resetBtn");

let recorder = null, chunks = [], stream = null, startedAt = 0, tick = null;
let audioCtx = null, analyser = null, rafId = null;
let busy = false;

const CAT_AR = { task: "مهمة", content: "محتوى", summary: "ملخّص" };
const LANG_AR = { ar: "عربي", en: "إنجليزي", mixed: "مختلط" };
const PRIO_AR = { high: "عالية", medium: "متوسطة", low: "منخفضة" };
const MIC_IDLE = "اضغط وابدأ الكلام";

// ---------- Step UI ----------
function step(name, state, detail) {
  const li = document.querySelector(`[data-step="${name}"]`);
  li.className = state || "";
  if (detail !== undefined) li.querySelector(".detail").textContent = detail;
}
function resetSteps() {
  step("capture", "", "بانتظار صوت أو نص");
  ["transcribe", "classify", "act"].forEach((s) => step(s, "", "—"));
  ["transcriptCard", "jsonCard", "resultCard"].forEach((id) => $(id).classList.add("hidden"));
}
function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), 2400);
}
function setBusy(b) {
  busy = b;
  sendText.disabled = b;
  micBtn.disabled = b && !recorder;
  if (!recorder) micLabel.textContent = b ? "جارٍ المعالجة…" : MIC_IDLE;
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}
const postJSON = (url, body) =>
  api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

// ---------- Recording ----------
function pickMime() {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  return types.find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
}

micBtn.addEventListener("click", async () => {
  if (recorder && recorder.state === "recording") return recorder.stop();
  if (busy) return;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    toast("المايك غير مسموح. تقدر تكتب الملاحظة بدلاً منه.");
    return;
  }
  resetSteps();
  const mime = pickMime();
  recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = onRecordingDone;
  recorder.start();
  startedAt = Date.now();
  tick = setInterval(updateTimer, 250);
  micBtn.classList.add("recording");
  micLabel.textContent = "جارٍ التسجيل… اضغط للإيقاف والتحليل";
  step("capture", "running", "جارٍ التسجيل");
  drawWave();
});

function updateTimer() {
  const s = Math.floor((Date.now() - startedAt) / 1000);
  timerEl.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function drawWave() {
  const canvas = $("wave"), ctx = canvas.getContext("2d");
  audioCtx = new AudioContext();
  analyser = audioCtx.createAnalyser();
  analyser.fftSize = 256;
  audioCtx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Uint8Array(analyser.frequencyBinCount);
  const bars = 40, gap = 4;
  const w = (canvas.width - gap * (bars - 1)) / bars;
  const grad = ctx.createLinearGradient(0, 0, canvas.width, 0);
  grad.addColorStop(0, "#8b7cf6");
  grad.addColorStop(1, "#f6b49a");
  const loop = () => {
    analyser.getByteFrequencyData(buf);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = grad;
    for (let i = 0; i < bars; i++) {
      const v = buf[Math.floor((i / bars) * buf.length * 0.7)] / 255;
      const h = Math.max(4, v * canvas.height);
      const x = i * (w + gap), y = (canvas.height - h) / 2;
      ctx.beginPath();
      ctx.roundRect(x, y, w, h, w / 2);
      ctx.fill();
    }
    rafId = requestAnimationFrame(loop);
  };
  loop();
}

function stopMedia() {
  clearInterval(tick);
  cancelAnimationFrame(rafId);
  if (audioCtx) audioCtx.close();
  if (stream) stream.getTracks().forEach((t) => t.stop());
  const c = $("wave");
  c.getContext("2d").clearRect(0, 0, c.width, c.height);
  micBtn.classList.remove("recording");
}

async function onRecordingDone() {
  stopMedia();
  const type = recorder.mimeType || "audio/webm";
  recorder = null;
  const blob = new Blob(chunks, { type });
  const secs = ((Date.now() - startedAt) / 1000).toFixed(1);
  step("capture", "done", `تسجيل ${secs} ثانية (${Math.round(blob.size / 1024)} KB)`);

  setBusy(true);
  try {
    step("transcribe", "running", "جارٍ تحويل الصوت لنص…");
    const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
    const fd = new FormData();
    fd.append("audio", blob, `note.${ext}`);
    const { text, model } = await api("/api/transcribe", { method: "POST", body: fd });
    step("transcribe", "done", `تم عبر ${model}`);
    await analyse(text);
  } catch (e) {
    step("transcribe", "error", e.message);
  } finally {
    setBusy(false);
  }
}

// ---------- Text path ----------
sendText.addEventListener("click", async () => {
  const text = textIn.value.trim();
  if (!text) return toast("اكتب ملاحظة أولاً.");
  if (busy) return;
  resetSteps();
  step("capture", "done", `نص مكتوب (${text.length} حرف)`);
  step("transcribe", "done", "تم التخطّي: النص مكتوب");
  setBusy(true);
  try {
    await analyse(text);
  } finally {
    setBusy(false);
  }
});
textIn.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendText.click();
});
resetBtn.addEventListener("click", () => {
  textIn.value = "";
  timerEl.textContent = "00:00";
  resetSteps();
});

// ---------- Classify + act ----------
async function analyse(text) {
  $("transcript").textContent = text;
  $("transcriptCard").classList.remove("hidden");

  let cls;
  try {
    step("classify", "running", "جارٍ التصنيف…");
    cls = await postJSON("/api/classify", { text });
    step("classify", "done", `${CAT_AR[cls.category]} · ${LANG_AR[cls.language]}`);
    showClassification(cls);
  } catch (e) {
    return step("classify", "error", e.message);
  }

  try {
    const label = { task: "جارٍ حفظ المهام…", content: "جارٍ كتابة المنشورات…", summary: "جارٍ التلخيص…" }[cls.category];
    step("act", "running", label);
    const out = await postJSON("/api/act", { text, category: cls.category, reply_language: cls.reply_language });
    renderResult(out, cls.reply_language);
    const n = out.saved?.length || 0;
    const nOk = (out.saved || []).filter((t) => t.notion?.ok).length;
    const done = {
      task: `حُفظت ${n} مهمة` + (out.notion_enabled ? ` · Notion: ${nOk}/${n}` : ""),
      content: "منشور إنستغرام + لينكدإن جاهزين",
      summary: `ملخّص مع ${out.key_points?.length || 0} نقاط`,
    }[cls.category];
    step("act", "done", done);
  } catch (e) {
    step("act", "error", e.message);
  }
}

function showClassification(cls) {
  $("badges").innerHTML = `
    <span class="badge ${cls.category}">${CAT_AR[cls.category]}</span>
    <span class="badge">اللغة: ${LANG_AR[cls.language]}</span>
    <span class="badge">الرد: ${cls.reply_language === "ar" ? "عربي" : "English"}</span>
    <span class="badge">الثقة: ${Math.round(cls.confidence * 100)}%</span>`;
  $("jsonOut").textContent = JSON.stringify(cls, null, 2);
  $("jsonCard").classList.remove("hidden");
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDue = (d) => esc(String(d).replace("T", " · "));

function renderResult(out, lang) {
  const box = $("result");
  box.dir = lang === "ar" ? "rtl" : "ltr";
  const titles = { task: "✅ المهام", content: "✍️ منشورات جاهزة", summary: "📝 الملخّص" };
  $("resultTitle").textContent = titles[out.category];

  if (out.category === "task") {
    box.innerHTML = `<p>${esc(out.message)}</p>` +
      `<ul class="points">${out.saved.map((t) => `<li><bdi>${esc(t.title)}</bdi>${t.due ? ` <span class="meta" dir="ltr">${fmtDue(t.due)}</span>` : ""}${notionTag(t)}</li>`).join("")}</ul>`;
    renderTasks(out.all_tasks);
  } else if (out.category === "content") {
    box.innerHTML = ["instagram", "linkedin"].map((p) => {
      const c = out[p];
      const tags = c.hashtags.map((h) => "#" + h.replace(/^#/, "").replace(/\s+/g, "_")).join(" ");
      const full = `${c.caption}\n\n${tags}`;
      return `<div class="caption-box ${p === "instagram" ? "ig" : "li"}">
        <header><h3><span class="dot"></span>${p === "instagram" ? "Instagram" : "LinkedIn"}</h3>
        <button class="copy" data-copy="${esc(full)}">نسخ</button></header>
        <div class="text">${esc(c.caption)}</div>
        <div class="tags">${esc(tags)}</div></div>`;
    }).join("");
  } else {
    box.innerHTML = `<h3 class="result-title">${esc(out.title)}</h3><p>${esc(out.summary)}</p>` +
      `<ul class="points">${out.key_points.map((k) => `<li>${esc(k)}</li>`).join("")}</ul>`;
  }
  $("resultCard").classList.remove("hidden");
}

$("result").addEventListener("click", async (e) => {
  const b = e.target.closest(".copy");
  if (!b) return;
  await navigator.clipboard.writeText(b.dataset.copy);
  toast("تم النسخ ✓");
});

// ---------- Tasks ----------
function notionTag(t) {
  if (!t.notion) return "";
  if (t.notion.ok) return `<a class="nlink" dir="ltr" href="${esc(t.notion.url)}" target="_blank" rel="noopener">Notion ↗</a>`;
  return `<span class="nerr" title="${esc(t.notion.error)}">Notion ✕</span>`;
}

function renderTasks(tasks) {
  const ul = $("taskList");
  if (!tasks.length) {
    ul.innerHTML = `<li class="empty">لا توجد مهام بعد.</li>`;
    return;
  }
  ul.innerHTML = tasks.map((t) => `
    <li class="${t.done ? "done" : ""}" data-id="${t.id}">
      <input type="checkbox" ${t.done ? "checked" : ""} aria-label="تم">
      <span class="t-title" dir="auto">${esc(t.title)}</span>
      ${t.due ? `<span class="meta" dir="ltr">${fmtDue(t.due)}</span>` : ""}
      <span class="prio ${t.priority}">${PRIO_AR[t.priority] || t.priority}</span>
      ${notionTag(t)}
      <button class="del" title="حذف">✕</button>
    </li>`).join("");
}

$("taskList").addEventListener("click", async (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  const id = li.dataset.id;
  try {
    if (e.target.matches("input")) await api(`/api/tasks/${id}`, { method: "PATCH" });
    else if (e.target.closest(".del")) await api(`/api/tasks/${id}`, { method: "DELETE" });
    else return;
    renderTasks(await api("/api/tasks"));
  } catch (err) {
    toast(err.message);
  }
});

api("/api/tasks").then(renderTasks).catch(() => {});
api("/api/config").then((c) => {
  $("modelInfo").textContent = `${c.provider} · ${c.transcribe_model} · ${c.text_model}`;
  const b = $("notionBadge"), n = c.notion;
  if (!n.enabled) { b.textContent = "Notion غير مربوط"; return; }
  b.textContent = n.ok ? `● Notion: ${n.database}` : "Notion: خطأ";
  b.className = "pill " + (n.ok ? "ok" : "err");
  if (!n.ok) b.title = n.error;
}).catch(() => {});
