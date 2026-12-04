#!/usr/bin/env python3
"""
Video Clipper Engine
--------------------
Otomatis memotong video panjang (misalnya 10 menit) menjadi klip ringkasan 20–30 detik
yang hanya berisi bagian paling "inti".

Cara kerja (skor per jendela waktu):
  1. Energi audio   -> bagian yang lantang / ada aksi suara
  2. Aktivitas suara-> bagian yang ada orang bicara (bukan hening)
  3. Perubahan scene-> bagian yang visualnya banyak berubah
  4. (opsional) Transkrip Whisper -> bagian dengan kata kunci / kalimat padat

Segmen skor tertinggi dipilih, dibatasi total durasi target, lalu
dipilih sesuai skor, lalu diberi fade audio singkat pada awal dan akhir.

Kebutuhan: ffmpeg, ffprobe, Python 3.13, numpy, faster-whisper

Contoh:
  python cliper.py input.mp4 -o hasil --subtitles         # 4 video dengan subtitle
  python cliper.py input.mp4 --clips 3 --target 30
  python cliper.py input.mp4 --vertical                   # format 9:16
  python cliper.py input.mp4 --whisper                    # gunakan transkrip untuk pemilihan
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import queue
from concurrent.futures import ThreadPoolExecutor, as_completed
import wave
import threading

import numpy as np


_whisper_model = None
_whisper_model_lock = threading.Lock()
_transcription_lock = threading.Lock()


# ----------------------------------------------------------------- util ----
def run(cmd, capture=True):
    try:
        r = subprocess.run(cmd, capture_output=capture, text=True,
                           encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        name = cmd[0] if cmd else "program"
        raise RuntimeError(f"Program tidak ditemukan: {name}. Pastikan dependensi Clipper terpasang.") from exc
    if r.returncode != 0:
        raise RuntimeError(f"Perintah gagal:\n{' '.join(cmd)}\n{r.stderr[-1500:]}")
    return r


def write_progress(percent, label, detail=""):
    progress_path = os.environ.get("CLIPPER_PROGRESS_FILE")
    if not progress_path:
        return
    try:
        with open(progress_path, "w", encoding="utf-8") as progress_file:
            json.dump({"progress": round(float(percent), 1), "label": label, "detail": detail}, progress_file)
    except OSError:
        pass


def run_render(cmd, duration, progress_callback=None):
    """Run FFmpeg with machine-readable timestamps and report render progress."""
    progress_cmd = [*cmd[:-1], "-progress", "pipe:1", "-nostats", cmd[-1]]
    try:
        process = subprocess.Popen(progress_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="replace", bufsize=1)
    except FileNotFoundError as exc:
        raise RuntimeError("Program tidak ditemukan: ffmpeg. Pastikan dependensi Clipper terpasang.") from exc

    progress_queue = queue.Queue()
    stderr_lines = []

    def read_progress():
        for line in process.stdout:
            progress_queue.put(line)

    def read_errors():
        for line in process.stderr:
            stderr_lines.append(line)

    stdout_thread = threading.Thread(target=read_progress, daemon=True)
    stderr_thread = threading.Thread(target=read_errors, daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    last_fraction = 0.0
    started = time.monotonic()
    timeout_seconds = max(600.0, duration * 20.0)

    while process.poll() is None:
        while True:
            try:
                line = progress_queue.get_nowait()
            except queue.Empty:
                break
            key, _, value = line.strip().partition("=")
            if key == "out_time_ms":
                try:
                    fraction = min(1.0, max(last_fraction, int(value) / 1_000_000 / max(duration, 0.01)))
                    if fraction - last_fraction >= 0.01 or fraction >= 1:
                        last_fraction = fraction
                        if progress_callback:
                            progress_callback(fraction)
                except ValueError:
                    pass
        if time.monotonic() - started > timeout_seconds:
            process.kill()
            process.wait(timeout=10)
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            raise RuntimeError(f"FFmpeg hang/terlalu lama; render dihentikan setelah {timeout_seconds:.0f} detik.")
        time.sleep(0.25)

    while True:
        try:
            line = progress_queue.get_nowait()
        except queue.Empty:
            break
        key, _, value = line.strip().partition("=")
        if key == "out_time_ms":
            try:
                fraction = min(1.0, max(last_fraction, int(value) / 1_000_000 / max(duration, 0.01)))
                if fraction - last_fraction >= 0.01 or fraction >= 1:
                    last_fraction = fraction
                    if progress_callback:
                        progress_callback(fraction)
            except ValueError:
                pass

    return_code = process.wait()
    stdout_thread.join(timeout=2)
    stderr_thread.join(timeout=2)
    stderr = "".join(stderr_lines)
    if return_code:
        raise RuntimeError(f"Perintah render gagal:\n{' '.join(progress_cmd)}\n{stderr[-1500:]}")
    if progress_callback:
        progress_callback(1.0)


def audio_fade_filter(duration, fade):
    fade = min(max(fade, 0.0), duration / 2)
    if fade <= 0:
        return "anull"
    return f"afade=t=in:d={fade:.3f},afade=t=out:st={duration-fade:.3f}:d={fade:.3f}"


def probe_duration(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "json", path])
    return float(json.loads(r.stdout)["format"]["duration"])


def has_audio(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=codec_type", "-of", "json", path])
    return bool(json.loads(r.stdout).get("streams"))


def norm(x):
    """Normalisasi 0..1 (robust terhadap outlier)."""
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return x
    lo, hi = np.percentile(x, 5), np.percentile(x, 95)
    if hi - lo < 1e-9:
        return np.zeros_like(x)
    return np.clip((x - lo) / (hi - lo), 0, 1)


# ------------------------------------------------------------- analisis ----
def audio_features(path, n_win, win, tmpdir, wav=None):
    """Energi RMS per jendela dan rasio 'bersuara' (non-hening)."""
    wav = wav or os.path.join(tmpdir, "a.wav")
    if not os.path.isfile(wav):
        run(["ffmpeg", "-y", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
             "-f", "wav", wav])
    sr = 16000
    with wave.open(wav, "rb") as audio_file:
        if audio_file.getnchannels() != 1 or audio_file.getsampwidth() != 2:
            raise RuntimeError("FFmpeg menghasilkan WAV yang tidak sesuai untuk analisis audio.")
        raw = np.frombuffer(audio_file.readframes(audio_file.getnframes()), dtype="<i2")
    raw = raw.astype(np.float32) / 32768.0
    per = int(sr * win)
    energy = np.zeros(n_win)
    voiced = np.zeros(n_win)
    for i in range(n_win):
        chunk = raw[i * per:(i + 1) * per]
        if chunk.size == 0:
            continue
        rms = np.sqrt(np.mean(chunk ** 2))
        energy[i] = rms
        # frame 25ms: berapa persen frame di atas ambang hening
        fl = int(sr * 0.025)
        frames = chunk[:len(chunk) // fl * fl].reshape(-1, fl)
        if not len(frames):
            continue
        fr = np.sqrt((frames ** 2).mean(axis=1))
        voiced[i] = (fr > 0.01).mean()
    return energy, voiced


def scene_features(path, n_win, win, duration, sample_fps=1.0):
    """Estimate scene changes using duration-aware, rate-limited frame sampling."""
    sample_fps = min(sample_fps, max(0.2, 2400 / max(duration, 1)))
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", path, "-vf",
         f"scale=480:-2,fps={sample_fps:.4f},select='gt(scene,0.20)',showinfo",
         "-an", "-f", "null", "-"], capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("Analisis perubahan scene gagal: " + r.stderr[-1000:])
    times = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
    counts = np.zeros(n_win)
    for t in times:
        idx = int(t // win)
        if 0 <= idx < n_win:
            counts[idx] += 1
    return counts


def extract_audio(path, wav):
    """Decode source audio once for both scoring and optional speech recognition."""
    run(["ffmpeg", "-y", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", "-f", "wav", wav])


def transcribe_audio(path, audio_path=None):
    """Transcribe once and return segments plus word-level timestamps."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(f"Gagal mengimpor faster-whisper: {exc}") from exc
    global _whisper_model
    with _whisper_model_lock:
        if _whisper_model is None:
            cpu_count = os.cpu_count() or 2
            _whisper_model = WhisperModel(
                "tiny",
                compute_type="int8",
                cpu_threads=max(1, min(6, cpu_count)),
                num_workers=1,
            )
        model = _whisper_model
    with _transcription_lock:
        try:
            segments, _ = model.transcribe(audio_path or path, vad_filter=True, word_timestamps=True)
            segments = list(segments)
        except TypeError as exc:
            # Some PyAV releases reject faster-whisper's metadata_errors argument.
            # Decode with FFmpeg and pass PCM samples so PyAV is bypassed.
            if "metadata_errors" not in str(exc) or not audio_path:
                raise
            with tempfile.TemporaryDirectory(prefix="clipper-whisper-") as tmp:
                wav = os.path.join(tmp, "audio.wav")
                if not audio_path:
                    run(["ffmpeg", "-y", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                         "-c:a", "pcm_s16le", wav])
                with wave.open(wav, "rb") as audio_file:
                    if audio_file.getnchannels() != 1 or audio_file.getsampwidth() != 2 or audio_file.getframerate() != 16000:
                        raise RuntimeError("FFmpeg menghasilkan format audio yang tidak sesuai untuk Whisper.")
                    pcm = audio_file.readframes(audio_file.getnframes())
                # faster-whisper treats ndarray audio as 16 kHz mono and skips PyAV.
                samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
                segments, _ = model.transcribe(samples, vad_filter=True, word_timestamps=True)
                segments = list(segments)
    words = []
    for segment in segments:
        for item in (segment.words or []):
            if item.word and item.start is not None and item.end is not None and item.end > item.start:
                words.append({"start": float(item.start), "end": float(item.end), "text": item.word.strip()})
    return segments, words


def transcript_features(segments, n_win, win):
    """Score speech density and likely engaging moments from a transcription."""
    words = np.zeros(n_win)
    signals = np.zeros(n_win)
    # Lightweight language cues; these enrich audio/scene ranking, not semantic claims.
    cues = {
        "insight": ("intinya", "ternyata", "pelajaran", "rahasia", "kuncinya", "faktanya", "insight", "kesimpulan", "ingat", "penting", "the truth", "the key", "the lesson", "turns out", "here's why", "here is why", "most important"),
        "opinion": ("menurut saya", "menurutku", "jujur", "saya tidak setuju", "gue nggak setuju", "kontroversial", "unpopular opinion", "i disagree", "honestly", "hot take", "wrong about", "people are wrong"),
        "relatable": ("pernah nggak", "siapa yang", "kalian pernah", "relate", "rasanya", "waktu saya", "pengalaman saya", "aku pernah", "gue pernah", "have you ever", "we all", "you know that feeling", "when you", "i used to"),
        "hook": ("jangan", "stop", "ternyata", "kenapa", "bagaimana", "bayangkan", "coba pikir", "yang paling", "what if", "why you", "never do", "nobody talks", "the biggest mistake", "here's the thing"),
    }
    cue_patterns = [(kind, re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"))
                    for kind, phrases in cues.items() for phrase in phrases]
    for s in segments:
        text = s.text.lower()
        toks = re.findall(r"\w+", text)
        if not toks:
            continue
        a, b = int(s.start // win), int(min(s.end, n_win * win - 1e-3) // win)
        matched = {kind for kind, pattern in cue_patterns if pattern.search(text)}
        # Questions, contrast, personal stakes and concrete numbers often mark a clip-worthy beat.
        if "?" in text or re.search(r"\b(tapi|namun|padahal|but|however|instead)\b", text):
            matched.add("hook")
        if re.search(r"\b(saya|aku|gue|gua|my|i|we|kami|kita)\b", text):
            matched.add("relatable")
        if re.search(r"\b\d+(?:[.,]\d+)?\b", text):
            matched.add("insight")
        signal = min(1.0, 0.38 * ("hook" in matched) + 0.36 * ("insight" in matched)
                     + 0.34 * ("opinion" in matched) + 0.30 * ("relatable" in matched))
        for i in range(a, b + 1):
            if 0 <= i < n_win:
                words[i] += len(toks) / (b - a + 1)
                signals[i] += signal / (b - a + 1)
    return 0.50 * norm(words) + 0.50 * norm(signals)


def ass_time(seconds):
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    secs, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02}:{secs:02}.{fraction:02}"


def ass_escape(text):
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def write_karaoke_ass(words, start, end, out, vertical, theme="pop"):
    """Create compact two-line ASS captions, with the spoken word highlighted yellow."""
    selected = [w for w in words if w["end"] > start and w["start"] < end]
    if not selected:
        return False
    width, height = (1080, 1920) if vertical else (1920, 1080)
    # Keep captions short so they read like edited creator subtitles, not a transcript block.
    max_chars = 23 if vertical else 40
    groups, group = [], []
    for word in selected:
        phrase_chars = sum(len(item["text"].strip()) for item in group)
        needs_wrap = group and phrase_chars + len(word["text"].strip()) + len(group) > max_chars
        if group and (len(group) >= 4 or needs_wrap or word["start"] - group[-1]["end"] > 0.65):
            groups.append(group)
            group = []
        group.append(word)
    if group:
        groups.append(group)
    themes = {
        "pop": ("&H0000D7FF", "&H00FFFFFF", "&H00101010", 4, 2),
        "clean": ("&H00FFFFFF", "&H00D5D1DC", "&H00201D29", 2, 1),
        "neon": ("&H0000FF55", "&H00FFFFFF", "&H00502B18", 3, 2),
    }
    primary, secondary, outline, outline_size, shadow = themes.get(theme, themes["pop"])
    header = ("[Script Info]\nScriptType: v4.00+\n" +
              f"PlayResX: {width}\nPlayResY: {height}\nScaledBorderAndShadow: yes\n\n" +
              "[V4+ Styles]\n" +
              "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n" +
              f"Style: Karaoke,Arial,{62 if vertical else 54},{primary},{secondary},{outline},&H99000000,-1,0,0,0,100,100,0.8,0,1,{outline_size},{shadow},2,72,72,{320 if vertical else 104},1\n\n" +
              "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")
    lines = [header]
    for phrase in groups:
        a, b = max(start, phrase[0]["start"]), min(end, phrase[-1]["end"])
        if b <= a:
            continue
        pieces = []
        for index, w in enumerate(phrase):
            # Carry short pauses into the preceding karaoke word so highlighting
            # stays aligned with Whisper timestamps instead of drifting forward.
            word_end = phrase[index + 1]["start"] if index + 1 < len(phrase) else w["end"]
            duration = max(1, round((min(word_end, end) - max(w["start"], start)) * 100))
            # ASS karaoke uses centiseconds; primary yellow and secondary white.
            pieces.append("{\\k" + str(duration) + "}" + ass_escape(w["text"]))
        lines.append(f"Dialogue: 0,{ass_time(a-start)},{ass_time(b-start)},Karaoke,,0,0,0,," + " ".join(pieces) + "\n")
    with open(out, "w", encoding="utf-8-sig") as f:
        f.writelines(lines)
    return len(lines) > 1


def ass_filter(path):
    """Escape path for FFmpeg subtitles filter on Windows and POSIX."""
    return os.path.abspath(path).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


# ------------------------------------------------------------- seleksi ----
def pick_segments(score, win, seg_len, min_gap, count):
    """Pilih sejumlah segmen non-overlap dengan skor rata-rata tertinggi."""
    n = len(score)
    k = max(1, int(round(seg_len / win)))
    if n < k:
        return [(0.0, n * win)]
    kernel = np.ones(k) / k
    avg = np.convolve(score, kernel, mode="valid")
    chosen = []
    avg = avg.copy()
    avg[0] *= 1.15
    gap_w = int(round(min_gap / win))
    for _ in range(count):
        i = int(np.argmax(avg))
        if avg[i] <= -1:
            break
        chosen.append(i)
        lo, hi = max(0, i - k - gap_w), min(len(avg), i + k + gap_w)
        avg[lo:hi] = -2
    chosen.sort()
    return [(i * win, i * win + k * win) for i in chosen]


# ----------------------------------------------------------------- render ----
def render_single(path, start, end, out, vertical, has_a, fade, title=None, subtitle=None,
                  progress_callback=None, resolution=1080, threads=2):
    """Render satu klip utuh (kontinu) dari start..end."""
    height = int(resolution)
    width = int(height * 16 / 9)
    vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    if vertical:
        vertical_width = int(height * 9 / 16)
        vf = f"scale={vertical_width}:{height}:force_original_aspect_ratio=increase,crop={vertical_width}:{height},setsar=1"
    if subtitle:
        vf += f",subtitles='{ass_filter(subtitle)}'"
    dur = end - start
    if not vertical and not subtitle:
        cmd = ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", path,
               "-t", f"{dur:.3f}", "-map", "0:v:0"]
        if has_a:
            cmd += ["-map", "0:a?"]
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        if title:
            cmd += ["-metadata", f"title={title}"]
        cmd += ["-movflags", "+faststart", out]
        run_render(cmd, dur, progress_callback)
        return
    cmd = ["ffmpeg", "-y", "-threads", str(threads), "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path,
           "-vf", vf]
    if has_a:
        cmd += ["-af", audio_fade_filter(dur, fade)]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p"]
    if has_a:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    if title:
        cmd += ["-metadata", f"title={title}"]
    cmd += ["-movflags", "+faststart", out]
    run_render(cmd, dur, progress_callback)


# ------------------------------------------------------------------ main ----
def main():
    ap = argparse.ArgumentParser(description="Auto-clip video ke ringkasan inti.")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", default=None,
                    help="nama dasar output; klip jadi NAMA_1.mp4, NAMA_2.mp4, ...")
    ap.add_argument("--clips", type=int, default=4,
                    help="jumlah video terpisah yang dihasilkan, default 4")
    ap.add_argument("--target", type=float, default=25,
                    help="durasi tiap klip (detik), default 25")
    ap.add_argument("--resolution", type=int, choices=[720, 1080], default=1080,
                    help="tinggi resolusi ekspor dalam p; pilihan 720 atau 1080")
    ap.add_argument("--gap", type=float, default=8, help="jarak minimum antar klip (detik)")
    ap.add_argument("--intensity", choices=["balanced", "viral", "story"], default="balanced",
                    help="gaya pemilihan: seimbang, dinamis, atau tersebar untuk cerita")
    ap.add_argument("--fade", type=float, default=0.15, help="fade audio di sambungan (detik)")
    ap.add_argument("--whisper", action="store_true", help="pakai transkrip untuk ranking (faster-whisper; fallback ke audio/scene jika gagal)")
    ap.add_argument("--subtitles", action="store_true", help="buat subtitle karaoke (butuh faster-whisper)")
    ap.add_argument("--subtitle-theme", choices=["pop", "clean", "neon"], default="pop",
                    help="tema subtitle karaoke")
    ap.add_argument("--vertical", action="store_true", help="output 9:16 untuk Reels/TikTok/Shorts")
    ap.add_argument("--manifest", default=None,
                    help="simpan metadata output untuk UI web")
    ap.add_argument("--titles", action="store_true",
                    help="simpan judul sumber sebagai metadata pada video output")
    a = ap.parse_args()
    cpu_count = os.cpu_count() or 2
    render_workers = 1 if cpu_count < 4 else min(3, max(2, cpu_count // 4))
    ffmpeg_threads = max(1, min(4, cpu_count // render_workers))

    if not os.path.isfile(a.input):
        sys.exit(f"File tidak ditemukan: {a.input}")

    numeric_options = (a.target, a.gap, a.fade)
    if (a.clips < 1 or not all(math.isfinite(value) for value in numeric_options)
            or a.target <= 0 or a.gap < 0 or a.fade < 0):
        sys.exit("--clips dan --target harus positif; --gap dan --fade tidak boleh negatif.")

    base = a.output or os.path.splitext(a.input)[0] + "_clip"
    if base.lower().endswith(".mp4"):
        base = base[:-4]
    os.makedirs(os.path.dirname(os.path.abspath(base)), exist_ok=True)
    out = base + ".mp4"

    dur = probe_duration(a.input)
    if dur < 5:
        sys.exit(f"Video terlalu pendek ({dur:.1f}s). Durasi minimum untuk clipping adalah 5 detik.")
    if dur <= a.target:
        sys.exit(f"Video ({dur:.1f}s) sudah lebih pendek dari target ({a.target}s).")
    win = 1.0
    n_win = int(np.ceil(dur / win))
    audio = has_audio(a.input)
    if a.subtitles and not audio:
        sys.exit("Subtitle otomatis membutuhkan audio pada video sumber.")
    if a.whisper and not audio:
        sys.exit("Analisis transkrip membutuhkan audio pada video sumber.")
    print(f"[1/4] Menganalisis video {dur/60:.1f} menit ...")
    write_progress(8, "Analisis", "Membaca durasi dan struktur video")

    transcript_words = None
    transcript_segments = None
    with tempfile.TemporaryDirectory() as tmp:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="clip-analysis") as analysis_pool:
            scene_future = analysis_pool.submit(scene_features, a.input, n_win, win, dur)
            wav_path = os.path.join(tmp, "audio.wav")
            audio_future = analysis_pool.submit(extract_audio, a.input, wav_path) if audio else None
            write_progress(10, "Analisis", "Menganalisis visual dan audio secara bersamaan")
            scene_raw = scene_future.result()
            scene = norm(scene_raw)
            if audio_future:
                audio_future.result()
        if audio:
            write_progress(27, "Analisis audio", "Mengukur energi dan aktivitas suara")
        if audio:
            energy, voiced = audio_features(a.input, n_win, win, tmp, wav_path)
            energy, voiced = norm(energy), norm(voiced)
        else:
            energy = voiced = np.zeros(n_win)
        write_progress(43, "Analisis audio", "Energi dan aktivitas suara selesai dianalisis")
        if (a.whisper or a.subtitles) and audio:
            write_progress(45, "Transkrip", "Mengenali ucapan dengan Whisper lokal")
            print("[1/4] Membuat transkrip bertimestamp ...")
            try:
                transcript_segments, transcript_words = transcribe_audio(a.input, wav_path)
            except Exception as exc:
                if a.subtitles:
                    print(f"[!] Subtitle dilewati karena transkripsi gagal: {exc}")
                    a.subtitles = False
                print(f"[!] Analisis transkrip dilewati: {exc}")
        tr = transcript_features(transcript_segments, n_win, win) if (a.whisper and transcript_segments) else None
        if a.whisper or a.subtitles:
            write_progress(59, "Transkrip", "Analisis ucapan selesai")

    if a.subtitles and not transcript_words:
        print("[!] Tidak ada ucapan terdeteksi; klip akan dirender tanpa subtitle.")
        a.subtitles = False

    # bobot gabungan
    if tr is not None:
        score = 0.30 * energy + 0.15 * voiced + 0.20 * scene + 0.35 * tr
    elif audio:
        score = 0.45 * energy + 0.25 * voiced + 0.30 * scene
    else:
        score = scene
    # haluskan agar tidak memilih lonjakan sesaat
    score = np.convolve(score, np.ones(3) / 3, mode="same")

    print("[2/4] Memilih bagian inti ...")
    selection_score = score.copy()
    if a.intensity == "viral":
        selection_score = 0.65 * score + 0.35 * scene
    elif a.intensity == "story":
        temporal = np.linspace(0.15, 0.85, len(score))
        selection_score = 0.75 * score + 0.25 * temporal

    gap = a.gap * (0.7 if a.intensity == "viral" else 1.5 if a.intensity == "story" else 1.0)
    segs = pick_segments(selection_score, win, a.target, gap, count=a.clips)
    k = max(1, int(round(a.target / win)))
    segs.sort(key=lambda se: -selection_score[int(se[0] // win):int(se[0] // win) + k].mean())

    segs = [(s, min(e, dur)) for s, e in segs if s < dur and min(e, dur) > s]
    if not segs:
        sys.exit("Tidak ditemukan segmen video yang dapat diproses.")
    write_progress(65, "Pemilihan momen", f"{len(segs)} bagian terbaik siap dirender")
    total = sum(e - s for s, e in segs)
    for s, e in segs:
        print(f"      {s:7.1f}s -> {e:7.1f}s")
    print(f"      total {total:.1f}s dari {len(segs)} potongan")
    if len(segs) < a.clips:
        print(f"[!] Hanya {len(segs)} klip yang muat (diminta {a.clips}). "
              f"Kecilkan --target atau --gap untuk mendapat lebih banyak.")

    print("[3/4] Merender ...")
    write_progress(66, "Rendering", "Menyiapkan ekspor video")
    outputs = []
    clip_metadata = []
    source_title = os.path.splitext(os.path.basename(a.input))[0]

    def render_clip(clip):
        n, s, e = clip
        o = f"{base}_{n}.mp4"
        title = f"{source_title} - Clip {n}" if a.titles else None
        subtitle_path = None

        def report_render(fraction):
            overall = 66 + 28 * (((n - 1) + min(1.0, max(0.0, fraction))) / len(segs))
            write_progress(overall, "Rendering", f"Merender klip {n} dari {len(segs)}")

        if transcript_words:
            with tempfile.TemporaryDirectory(prefix="clipper-subtitle-") as subtitle_tmp:
                subtitle_path = os.path.join(subtitle_tmp, f"clip_{n}.ass")
                if not write_karaoke_ass(transcript_words, s, e, subtitle_path, a.vertical, a.subtitle_theme):
                    subtitle_path = None
                render_single(a.input, s, e, o, a.vertical, audio, a.fade, title, subtitle_path,
                              report_render, a.resolution, ffmpeg_threads)
        else:
            render_single(a.input, s, e, o, a.vertical, audio, a.fade, title,
                          progress_callback=report_render,
                          resolution=a.resolution, threads=ffmpeg_threads)

        clip_score = float(np.mean(score[int(s // win):max(int(s // win) + 1, int(np.ceil(e / win)))]))
        return o, {"file": os.path.basename(o), "start": round(s, 2), "end": round(e, 2),
                   "duration": round(e - s, 2), "score": round(max(0, min(1, clip_score)), 3),
                   "title": f"Highlight {n:02d}"}

    jobs = [(n, s, e) for n, (s, e) in enumerate(segs, 1)]
    with ThreadPoolExecutor(max_workers=render_workers, thread_name_prefix="clip-render") as pool:
        futures = {pool.submit(render_clip, job): job[0] for job in jobs}
        completed = 0
        for future in as_completed(futures):
            output, metadata = future.result()
            outputs.append(output)
            clip_metadata.append(metadata)
            completed += 1
            write_progress(66 + 28 * completed / len(segs), "Rendering",
                           f"Selesai merender {completed} dari {len(segs)} klip")
    outputs.sort(key=lambda output: int(os.path.splitext(output)[0].rsplit("_", 1)[-1]))
    clip_metadata.sort(key=lambda item: int(item["file"].rsplit("_", 1)[-1].split(".")[0]))

    if a.manifest:
        write_progress(96, "Mengemas hasil", "Menyimpan informasi klip")
        with open(a.manifest, "w", encoding="utf-8") as f:
            json.dump({"source": source_title, "duration": round(dur, 2), "clips": clip_metadata},
                      f, ensure_ascii=False, indent=2)

    print("[4/4] Selesai:")
    for o in outputs:
        print(f"      {o}  ({probe_duration(o):.1f}s)")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"Clipper gagal: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
