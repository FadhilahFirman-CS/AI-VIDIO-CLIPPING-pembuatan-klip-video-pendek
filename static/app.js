"use strict";

const $ = (selector, scope = document) => scope.querySelector(selector);
const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];
const form = $("#clipForm");
const dropzone = $("#dropzone");
const sourceType = $("#sourceType");
const videoInput = $("#videoFile");
const urlInput = $("#youtubeUrl");
const themePicker = $("#themePicker");
const subtitlesToggle = $("#subtitlesToggle");
const submitButton = $("#submitBtn");
const advancedSettings = $("#advancedSettings");
let activeJob = 0;
let resultFormat = "landscape";
let selectedIntensity = "balanced";
let selectedResolution = "1080";
let currentJob = null;

$("#previewTracking")?.addEventListener("click", async () => {
  const file = videoInput.files?.[0];
  const selectedFormat = form.querySelector('input[name="format"]:checked')?.value;
  const box = $("#trackingPreview");
  box.classList.remove("hidden");
  if (selectedFormat !== "vertical") { box.textContent = "Pilih format Vertikal 9:16 untuk mempreview trajectory portrait."; return; }
  if (!file) { box.textContent = "Pilih video sebelum melihat preview."; return; }
  box.textContent = "Menganalisis wajah dan trajectory crop...";
  const data = new FormData(); data.append("video", file);
  data.append("face_mode", form.elements.face_mode.value); data.append("face_strategy", form.elements.face_strategy.value);
  data.append("face_index", form.elements.face_index.value);
  try {
    const response = await fetch("/api/face-preview", { method:"POST", body:data });
    const result = await readJson(response);
    if (!response.ok) throw new Error(result.error || "Preview tracking gagal.");
    const pts = result.trajectory || [];
    box.replaceChildren();
    const canvas = document.createElement("canvas"); canvas.className = "trajectory-canvas"; canvas.width = 360; canvas.height = 150;
    const ctx = canvas.getContext("2d"); ctx.fillStyle = "#0b1020"; ctx.fillRect(0,0,360,150);
    ctx.strokeStyle = "rgba(255,255,255,.14)"; ctx.strokeRect(5,5,350,140);
    const sw = result.info.source_width || 1, cropW = result.info.crop_width || 1;
    ctx.fillStyle = "rgba(96,165,250,.25)"; ctx.strokeStyle = "#7dd3fc"; ctx.lineWidth = 2;
    pts.forEach((point, i) => { const x = 5 + 350 * point[1] / sw, w = Math.max(5,350 * cropW / sw); const left=Math.max(5,Math.min(355-w,x)); ctx.fillRect(left,5,w,140); ctx.strokeRect(left,5,w,140); });
    const summary = document.createElement("small"); summary.textContent = `${result.info.faces_detected} wajah · ${pts.length} posisi crop · preview ${result.duration.toFixed(1)} dtk${result.info.wide_group_switch ? " · grup terlalu lebar, crop beralih ke wajah dominan" : ""}${result.info.fallback ? " · fallback crop tengah" : ""}`;
    box.append(canvas,summary);
    const videoPreview = document.createElement("video"); videoPreview.className = "tracking-video-preview"; videoPreview.controls = true; videoPreview.src = result.preview_url;
    box.append(videoPreview);
  } catch (error) { box.textContent = error.message; }
});

async function loadProjects() {
  const host = $("#projectList");
  try {
    const response = await fetch("/api/projects", { cache: "no-store" });
    const projects = await readJson(response);
    host.replaceChildren();
    if (!projects.length) { host.innerHTML = '<p class="muted-copy">Belum ada proyek tersimpan. Hasil clipping akan muncul di sini.</p>'; return; }
    for (const project of projects) {
      const row = document.createElement("div"); row.className = "project-row";
      const title = document.createElement("span"); title.textContent = `${project.favorite ? "★ " : ""}${project.title}`;
      const actions = document.createElement("div"); actions.className = "project-actions";
      const favorite = document.createElement("button"); favorite.textContent = project.favorite ? "★" : "☆"; favorite.title = "Favorit";
      favorite.onclick = async () => { await fetch(`/api/projects/${project.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ favorite: !project.favorite }) }); loadProjects(); };
      const rename = document.createElement("button"); rename.textContent = "Ganti nama";
      rename.onclick = async () => { const value = prompt("Nama proyek", project.title); if (value?.trim()) { await fetch(`/api/projects/${project.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: value.trim() }) }); loadProjects(); } };
      const remove = document.createElement("button"); remove.textContent = "Hapus";
      remove.onclick = async () => { if (confirm(`Hapus proyek ${project.title} beserta file hasilnya?`)) { await fetch(`/api/projects/${project.id}`, { method: "DELETE" }); loadProjects(); } };
      actions.append(favorite, rename, remove); row.append(title, actions); host.append(row);
    }
  } catch { host.innerHTML = '<p class="muted-copy">Riwayat proyek belum dapat dimuat.</p>'; }
}
$("#refreshProjects")?.addEventListener("click", loadProjects);
loadProjects();

function setSource(type) {
  const useUrl = type === "url";
  if (useUrl && videoInput.value) {
    videoInput.value = "";
    $("#fileLabel").textContent = "Tarik video ke sini";
  }
  sourceType.value = type;
  $("#fileTab").classList.toggle("active", !useUrl);
  $("#urlTab").classList.toggle("active", useUrl);
  $("#fileTab").setAttribute("aria-selected", String(!useUrl));
  $("#urlTab").setAttribute("aria-selected", String(useUrl));
  dropzone.classList.toggle("hidden", useUrl);
  $("#urlBox").classList.toggle("hidden", !useUrl);
  videoInput.required = !useUrl;
  urlInput.required = useUrl;
  $("#timeEstimateTitle").textContent = useUrl
    ? "Estimasi proses: sekitar 10-30 menit"
    : "Estimasi proses: sekitar 5 menit";
  $("#timeEstimateDetail").textContent = useUrl
    ? "Termasuk mengunduh video dari YouTube."
    : "Video dari perangkat langsung diproses.";
}

$$(".tab").forEach((button) => {
  button.addEventListener("click", () => setSource(button.dataset.tab));
});

advancedSettings.addEventListener("toggle", () => {
  $(".summary-action i").textContent = advancedSettings.open ? "Tutup" : "Buka";
  $(".summary-action b").setAttribute("aria-label", advancedSettings.open ? "Tutup pengaturan" : "Buka pengaturan");
});

$$('.theme-option input[name="subtitle_theme"]').forEach((input) => {
  input.addEventListener("change", () => {
    $$(".theme-option").forEach((card) => {
      card.classList.toggle("selected", $("input", card).checked);
    });
  });
});

subtitlesToggle.addEventListener("change", () => {
  themePicker.classList.toggle("theme-disabled", !subtitlesToggle.checked);
  $("#subtitleOffNote").classList.toggle("hidden", subtitlesToggle.checked);
  $("#subtitleHelp").textContent = subtitlesToggle.checked
    ? "Aktif: checklist ini harus dicentang. Pilih satu tema di bawah. Transkrip dibuat lokal dengan Whisper."
    : "Nonaktif: checklist tidak dicentang, jadi subtitle tidak ditanam ke hasil video.";
});

$$('input[name="format"]').forEach((input) => {
  input.addEventListener("change", () => {
    resultFormat = input.value;
  });
});

$("#intensitySelect").addEventListener("change", (event) => {
  selectedIntensity = event.target.value;
});

$("#resolutionSelect").addEventListener("change", (event) => {
  selectedResolution = event.target.value;
});

videoInput.addEventListener("change", () => {
  const file = videoInput.files?.[0];
  if (file) $("#fileLabel").textContent = file.name;
});

for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  });
}
dropzone.addEventListener("drop", (event) => {
  const file = event.dataTransfer.files[0];
  if (!file) return;
  if (!file.type.startsWith("video/")) {
    showError("Pilih file video seperti MP4, MOV, atau MKV.");
    return;
  }
  const transfer = new DataTransfer();
  transfer.items.add(file);
  videoInput.files = transfer.files;
  $("#fileLabel").textContent = file.name;
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  if (!form.reportValidity()) return;
  const selectedFile = videoInput.files?.[0];
  if (selectedFile && selectedFile.size > 2 * 1024 ** 3) {
    showError("Ukuran video melebihi batas 2 GB.");
    return;
  }
  setBusy(true);
  $("#emptyState").classList.add("hidden");
  $("#results").classList.add("hidden");
  $("#resultToolbar").classList.add("hidden");
  $("#processing").classList.remove("hidden");
  $("#resultPill").textContent = "MEMPROSES";
  activeJob += 1;
  const requestId = activeJob;

  try {
    const response = await fetch("/api/clip", { method: "POST", body: new FormData(form) });
    const payload = await readJson(response);
    if (!response.ok) throw new Error(payload.error || "Tidak dapat memulai proses clipping.");
    await pollJob(payload.job_id, requestId);
  } catch (error) {
    if (requestId === activeJob) {
      showError(error.message || "Koneksi ke server terputus. Coba lagi.");
      setBusy(false);
    }
  }
});

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    throw new Error("Server mengirim respons yang tidak dapat dibaca. Periksa terminal Clipper.");
  }
}

async function pollJob(jobId, requestId) {
  if (requestId !== activeJob) return;
  let response;
  try {
    response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { cache: "no-store" });
  } catch {
    throw new Error("Koneksi ke server terputus saat memeriksa proses.");
  }
  const job = await readJson(response);
  if (!response.ok) throw new Error(job.error || "Status proses tidak dapat dibaca.");

  if (job.status === "done") {
    renderResults(job);
    setBusy(false);
    return;
  }
  if (job.status === "error") {
    showError(job.error || "Proses clipping gagal.");
    setBusy(false);
    return;
  }

  const progress = {
    queued: "Menyiapkan antrean proses...",
    downloading: "Mengunduh video dari YouTube...",
    analyzing: "Menganalisis scene dan audio...",
    rendering: "Merender video dan subtitle...",
    processing: "Memproses video...",
  };
  $("#progressText").textContent = progress[job.stage] || progress[job.status] || "Memproses video...";
  const percent = Math.max(0, Math.min(100, Number(job.progress) || 0));
  $("#progressPercent").textContent = `${Math.floor(percent)}%`;
  $("#progressStage").textContent = job.progress_label || "Menyiapkan proses";
  $("#progressFill").style.width = `${percent}%`;
  $("#progressBar").setAttribute("aria-valuenow", String(Math.floor(percent)));
  $("#progressCaption").textContent = job.progress_detail || "Progres mengikuti pekerjaan yang sudah selesai.";
  window.setTimeout(() => {
    pollJob(jobId, requestId).catch((error) => {
      if (requestId === activeJob) {
        showError(error.message || "Koneksi ke server terputus.");
        setBusy(false);
      }
    });
  }, 1800);
}

function renderResults(job) {
  currentJob = job;
  const results = $("#results");
  results.replaceChildren();
  results.className = `results ${resultFormat}-results`;
  $("#resultToolbar").classList.remove("hidden");
  $("#downloadAll").href = job.package_url || "#";
  $("#downloadAll").classList.toggle("disabled", !job.package_url);
  $("#resultSummary").textContent = `${job.urls.length} highlight dari ${job.source || "video"}`;
  const detail = $("#resultToolbar small");
  const intensityLabels = { balanced: "Seimbang", viral: "Dinamis", story: "Cerita" };
  const formatLabel = resultFormat === "vertical" ? "9:16" : "16:9";
  detail.textContent = `${intensityLabels[selectedIntensity]} · ${formatLabel} · ${selectedResolution}p${subtitlesToggle.checked ? " · subtitle aktif" : " · tanpa subtitle"} · siap ditinjau dan diunduh.`;
  $(".notice")?.remove();
  if (job.note) showNotice(job.note);

  job.urls.forEach((url, index) => {
    const clipData = Array.isArray(job.clips) ? job.clips[index] || {} : {};
    const card = document.createElement("article");
    card.className = "clip-card";
    const heading = document.createElement("div");
    heading.className = "clip-heading";
    const title = document.createElement("strong");
    title.textContent = job.clips?.[index]?.title || `Highlight ${String(index + 1).padStart(2, "0")}`;
    const score = document.createElement("span");
    const numericScore = job.clips?.[index]?.score;
    score.textContent = Number.isFinite(numericScore) ? `${Math.round(numericScore * 100)}% pilihan` : "Terpilih otomatis";
    heading.append(title, score);
    const video = document.createElement("video");
    video.controls = true;
    video.preload = "metadata";
    video.src = url;
    video.setAttribute("aria-label", `Pratinjau klip ${index + 1}`);
    if (clipData.trajectory) {
      const tracking = document.createElement("small");
      tracking.className = "tracking-preview";
      tracking.textContent = `Tracking ${clipData.face_tracking?.mode || "auto"} · ${clipData.face_tracking?.faces_detected || 0} wajah · crop mengikuti trajectory`;
      card.append(heading, video, tracking);
    }

    const transcript = clipData.transcript || "";
    const hashtags = [...new Set([...(job.options?.hashtags?.match(/#[\w]+/g) || []), ...((clipData.categories || []).slice(0, 3).map((x) => `#${x.replaceAll("_", "")}`))])];
    const sentences = transcript.split(/(?<=[.!?])\s+/).map((x) => x.trim()).filter(Boolean);
    const hook = sentences.find((x) => /\?|ternyata|kenapa|bagaimana|jangan|penting|because|why/i.test(x)) || sentences[0] || clipData.title || "Momen pilihan dari video ini";
    const summary = sentences.filter((x) => x !== hook).slice(0, 2).join(" ");
    const captionBox = document.createElement("div"); captionBox.className = "clip-caption";
    const hookInput = document.createElement("input"); hookInput.className = "text-input"; hookInput.value = hook; hookInput.setAttribute("aria-label", "Hook klip");
    const caption = document.createElement("textarea"); caption.value = transcript ? `${hookInput.value}\n\n${summary || transcript}\n\nMenurut kamu bagaimana?\n${hashtags.join(" ")}` : `Transkrip tidak tersedia. Aktifkan Whisper untuk membuat deskripsi berdasarkan isi ucapan.\n\n${hashtags.join(" ")}`; caption.setAttribute("aria-label", "Deskripsi klip");
    hookInput.addEventListener("input", () => { const lines = caption.value.split("\n"); lines[0] = hookInput.value; caption.value = lines.join("\n"); });
    captionBox.append(hookInput, caption);
    const copy = document.createElement("button"); copy.className = "small-button"; copy.textContent = "Salin caption"; copy.onclick = () => navigator.clipboard.writeText(caption.value);
    const footer = document.createElement("div");
    footer.className = "clip-footer";
    const label = document.createElement("span");
    label.textContent = clipData.start != null ? `${formatTime(clipData.start)} - ${formatTime(clipData.end)} | ${Math.round(clipData.duration)} dtk` : `Highlight ${String(index + 1).padStart(2, "0")}`;
    const download = document.createElement("a");
    download.href = url;
    download.download = `clip-${index + 1}.mp4`;
    download.textContent = "Unduh klip ↓";
    footer.append(label, download, copy);
    if (!clipData.trajectory) card.append(heading, video);
    card.append(captionBox, footer);
    results.append(card);
  });

  $("#processing").classList.add("hidden");
  $("#emptyState").classList.add("hidden");
  $("#resultPill").textContent = `${job.urls.length} KLIP SIAP`;
  results.classList.remove("hidden");

  results.querySelectorAll(".clip-card").forEach(revealCard);
  loadProjects();
}

function revealCard(card, index) {
  card.style.setProperty("--card-index", index);
}

function showNotice(message) {
  $(".notice")?.remove();
  const notice = document.createElement("div");
  notice.className = "notice";
  notice.textContent = message;
  $("#results").before(notice);
}

function formatTime(seconds) {
  const value = Math.max(0, Math.floor(seconds || 0));
  return `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
}

function showError(message) {
  $("#errorBox").textContent = message;
  $("#errorBox").classList.remove("hidden");
  $("#processing").classList.add("hidden");
  $("#resultToolbar").classList.add("hidden");
  $("#emptyState").classList.add("hidden");
  $("#resultPill").textContent = "PERLU PERHATIAN";
}

function clearError() {
  $("#errorBox").textContent = "";
  $("#errorBox").classList.add("hidden");
}

function setBusy(busy) {
  submitButton.disabled = busy;
  submitButton.setAttribute("aria-busy", String(busy));
}
