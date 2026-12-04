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

    const footer = document.createElement("div");
    footer.className = "clip-footer";
    const label = document.createElement("span");
    const metadata = job.clips?.[index];
    label.textContent = metadata ? `${formatTime(metadata.start)} – ${formatTime(metadata.end)} · ${Math.round(metadata.duration)} dtk` : `Highlight ${String(index + 1).padStart(2, "0")}`;
    const download = document.createElement("a");
    download.href = url;
    download.download = `clip-${index + 1}.mp4`;
    download.textContent = "Unduh klip ↓";
    footer.append(label, download);
    card.append(heading, video, footer);
    results.append(card);
  });

  $("#processing").classList.add("hidden");
  $("#emptyState").classList.add("hidden");
  $("#resultPill").textContent = `${job.urls.length} KLIP SIAP`;
  results.classList.remove("hidden");

  results.querySelectorAll(".clip-card").forEach(revealCard);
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
