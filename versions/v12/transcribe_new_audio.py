from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))                      # чтобы находились модули проекта
try:                                               # зеркало Hugging Face, если задано в config.json (до импорта faster_whisper)
    _early = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    if _early.get("hf_endpoint"):
        os.environ["HF_ENDPOINT"] = str(_early["hf_endpoint"])
except Exception:  # noqa: BLE001
    pass

from faster_whisper import BatchedInferencePipeline, WhisperModel  # noqa: E402

INBOX = ROOT / "audio_inbox"
TRANSCRIPTS = ROOT / "transcripts"
DONE = ROOT / "audio_done"
LOGS = ROOT / "logs"
CONFIG_PATH = ROOT / "config.json"
LOCK_PATH = Path(tempfile.gettempdir()) / "audio-transcriber.lock"

_MODEL_CACHE: dict[tuple, WhisperModel] = {}


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str | None = None
    words: list | None = None          # [(start, end, text)] — нужны для точного разбиения по говорящим
    confidence: float | None = None


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    # Upgrade legacy default Medium to the highest-accuracy Whisper checkpoint.
    # Keep any explicit non-medium model choice made by the user.
    if str(cfg.get("model", "medium")).strip().lower() == "medium":
        cfg["model"] = "large-v3"
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    cfg.setdefault("quality_mode", "accurate")
    cfg.setdefault("audio_enhancement", False)
    cfg.setdefault("retry_uncertain", True)
    cfg.setdefault("retry_logprob_threshold", -1.0)
    cfg.setdefault("user_dictionary", [])
    cfg.setdefault("diarization_threshold", 0.5)
    return cfg


def timestamp(seconds: float) -> str:
    seconds = max(0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def srt_timestamp(seconds: float) -> str:
    seconds = max(0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def find_audio_files(config: dict[str, Any]) -> list[Path]:
    extensions = {ext.lower() for ext in config["audio_extensions"]}
    return sorted(p for p in INBOX.iterdir() if p.is_file() and p.suffix.lower() in extensions)


def convert_to_wav(audio_path: Path) -> Path:
    if shutil.which("ffmpeg") is None:
        logging.error("FFmpeg 5.1.x не найден. Выполните настройку в лаунчере.")
        raise RuntimeError("ffmpeg is required but not found in PATH")

    fd, tmp_name = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    wav_path = Path(tmp_name)
    cmd = ["ffmpeg", "-y", "-i", str(audio_path), "-ac", "1", "-ar", "16000", "-vn", "-loglevel", "error",
           str(wav_path)]
    logging.info("Converting %s to 16kHz mono wav", audio_path.name)
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        if e.returncode & 0xFFFFFFFF == 0xC0000139:
            logging.error(
                "FFmpeg не загрузился (код 0xC0000139). На Windows 8.1 установите "
                "Universal C Runtime KB2999226 x64 и перезагрузите компьютер."
            )
        raise
    return wav_path


def enhance_audio(wav_path: Path, config: dict[str, Any]) -> Path:
    """Optional conservative speech cleanup; original WAV remains untouched."""
    if not bool(config.get("audio_enhancement", False)):
        return wav_path
    fd, name = tempfile.mkstemp(suffix="_enhanced.wav")
    os.close(fd)
    target = Path(name)
    filters = str(config.get("audio_filter", "highpass=f=70,lowpass=f=7800,afftdn=nf=-25,loudnorm=I=-18:TP=-2:LRA=11"))
    cmd = ["ffmpeg", "-y", "-i", str(wav_path), "-af", filters, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-loglevel", "error", str(target)]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if target.exists() and target.stat().st_size > 44:
            logging.info("Audio enhancement applied")
            return target
    except Exception as exc:
        logging.warning("Audio enhancement failed; using original audio: %s", exc)
    try: target.unlink()
    except OSError: pass
    return wav_path


def _punctuate(text: str) -> str:
    """Conservative typography only; does not rewrite words or invent content."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return text
    text = text[0].upper() + text[1:]
    if text[-1] not in ".!?…":
        text += "."
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([.!?])(?=[А-ЯЁA-Z])", r"\1 ", text)
    return text


def transcribe(wav_path: Path, config: dict[str, Any], want_words: bool = False) -> list[Segment]:
    model_ref = str(config["model"])
    local = None
    explicit_path = config.get("local_model_path")
    if explicit_path:
        candidate = Path(str(explicit_path)).expanduser()
        if candidate.is_dir() and (candidate / "model.bin").is_file():
            local = candidate
        else:
            raise RuntimeError("Переданный путь к локальной Whisper-модели недействителен: " + str(candidate))
    if local is not None:
        logging.info("Using explicitly selected local Whisper model (no copy, no network): %s", local)
        model_ref = str(local)
    else:
        raise RuntimeError(
            "Локальный путь к Whisper не был передан лаунчером. "
            "Скачивание модели из интернета отключено для этой установки."
        )
    logging.info("Loading model %s on %s", model_ref, config["device"])
    # Diagnostic: record the actual CTranslate2 build capabilities on this PC.
    try:
        import ctranslate2
        supported = ctranslate2.get_supported_compute_types(str(config["device"]))
        logging.info("CTranslate2 %s; supported compute types on %s: %s",
                     getattr(ctranslate2, "__version__", "unknown"), config["device"],
                     ", ".join(sorted(supported)))
        if str(config["device"]).lower() == "cpu" and str(config["compute_type"]) not in supported:
            fallback = "int8" if "int8" in supported else ("float32" if "float32" in supported else None)
            if fallback:
                logging.warning("Compute type %s is unavailable; switching to %s",
                                config["compute_type"], fallback)
                config["compute_type"] = fallback
    except Exception as diag_exc:
        logging.warning("Could not query CTranslate2 capabilities: %s", diag_exc)

    cache_key = (str(Path(model_ref).resolve()), str(config["device"]),
                 str(config["compute_type"]), int(config.get("cpu_threads", 4)))
    model = _MODEL_CACHE.get(cache_key)
    if model is None:
        model_load_started = time.perf_counter()
        try:
            model = WhisperModel(
                model_ref,
                device=config["device"],
                compute_type=config["compute_type"],
                cpu_threads=int(config.get("cpu_threads", 4)),
            )
        except Exception as model_exc:  # noqa: BLE001
            logging.exception("Whisper model initialization failed")
            logging.error("MODEL_INIT_ERROR: %s: %s", type(model_exc).__name__, model_exc)
            raise
        _MODEL_CACHE[cache_key] = model
        logging.info("Whisper model loaded in %.1f sec", time.perf_counter() - model_load_started)
    else:
        logging.info("Reusing already loaded Whisper model from memory: %s", model_ref)
    pipeline = BatchedInferencePipeline(model=model)

    lang = config.get("language")
    if isinstance(lang, str) and lang.strip().lower() in ("", "auto"):
        lang = None
    multilingual = bool(config.get("multilingual", True)) and not lang
    # Windows 8.1 profile may intentionally omit ONNX Runtime. Faster-Whisper's
    # built-in VAD requires it, so disable only that optional filter when absent.
    vad_enabled = bool(config.get("vad_filter", True))
    if vad_enabled:
        try:
            import onnxruntime  # noqa: F401
        except Exception as vad_import_exc:
            vad_enabled = False
            logging.warning(
                "ONNX Runtime is unavailable (%s). Built-in VAD filter disabled; "
                "continuing with Whisper transcription.",
                vad_import_exc,
            )
    kwargs: dict[str, Any] = dict(
        language=lang or None,
        beam_size=int(config.get("beam_size", 5)),
        vad_filter=vad_enabled,
        batch_size=int(config.get("batch_size", 8)),
        word_timestamps=bool(want_words or config.get("word_timestamps", False)),
    )
    prompt = str(config.get("initial_prompt") or "").strip()
    dictionary = config.get("user_dictionary") or []
    if isinstance(dictionary, str):
        dictionary = [x.strip() for x in dictionary.splitlines() if x.strip()]
    if dictionary:
        vocab = ", ".join(str(x).strip() for x in dictionary if str(x).strip())
        prompt = (prompt + ". " if prompt else "") + "Правильное написание имён, фамилий и терминов: " + vocab
    if prompt:                                          # подсказка модели: русская речь с английскими словами
        kwargs["initial_prompt"] = prompt
    if multilingual:
        kwargs["multilingual"] = True
    logging.info("Language mode: %s", "auto, mixed languages (detected per segment)" if multilingual
                 else ("auto, one language per file" if lang is None else lang))
    try:
        segments_iter, info = pipeline.transcribe(str(wav_path), **kwargs)
    except TypeError:
        if "multilingual" not in kwargs:
            raise
        logging.warning("This faster-whisper has no 'multilingual' option (needs 1.2+). "
                        "Falling back to one detected language per file.")
        kwargs.pop("multilingual")
        segments_iter, info = pipeline.transcribe(str(wav_path), **kwargs)
    except (ImportError, ModuleNotFoundError, RuntimeError) as vad_exc:
        # Defensive fallback for environments where ONNX Runtime is installed
        # but cannot be imported/initialized on this Windows build.
        message = str(vad_exc).lower()
        if kwargs.get("vad_filter") and ("onnxruntime" in message or "vad filter" in message):
            logging.warning("VAD initialization failed (%s); retrying without VAD.", vad_exc)
            kwargs["vad_filter"] = False
            segments_iter, info = pipeline.transcribe(str(wav_path), **kwargs)
        else:
            raise
    logging.info("Detected language=%s probability=%.3f", info.language, info.language_probability)

    result = []
    for s in segments_iter:
        if not (s.text and s.text.strip()):
            continue
        words = [(w.start, w.end, w.word) for w in (getattr(s, "words", None) or [])] or None
        result.append(Segment(start=s.start, end=s.end, text=s.text.strip(), words=words, confidence=getattr(s, "avg_logprob", None)))
    return result


# ------------------------------------------------------------------ определение говорящих
def diarize_sherpa(wav_path: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Без Hugging Face: sherpa-onnx (pyannote-segmentation-3.0 + WeSpeaker), работает на CPU."""
    import wave

    import numpy as np
    import sherpa_onnx

    import diar_models

    seg_model, emb_model = diar_models.ensure_models(ROOT, config, logging.info)
    with wave.open(str(wav_path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise RuntimeError("ожидается WAV mono 16 бит")
        sample_rate = w.getframerate()
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

    threads = int(config.get("cpu_threads", 4))
    n_spk = int(config.get("num_speakers", 0) or 0)
    sd_config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg_model)),
            num_threads=threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb_model), num_threads=threads),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=n_spk if n_spk > 0 else -1,
            threshold=float(config.get("diarization_threshold", 0.5)),
        ),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not sd_config.validate():
        raise RuntimeError("неверная конфигурация sherpa-onnx (проверьте файлы моделей в models\\diarization)")
    sd = sherpa_onnx.OfflineSpeakerDiarization(sd_config)
    if sample_rate != sd.sample_rate:
        raise RuntimeError(f"частота {sample_rate} Гц, а нужно {sd.sample_rate}")

    logging.info("Diarization (sherpa-onnx): %s speakers",
                 n_spk if n_spk > 0 else f"auto, threshold={sd_config.clustering.threshold}")
    last = [-1]

    def progress(done: int, total: int) -> int:
        pct = int(done * 100 / max(total, 1))
        if pct // 10 != last[0]:
            last[0] = pct // 10
            logging.info("Diarization progress: %d%%", pct)
        return 0

    try:
        result = sd.process(samples, callback=progress).sort_by_start_time()
    except TypeError:                                   # старая версия без callback
        result = sd.process(samples).sort_by_start_time()

    turns = [{"start": float(r.start), "end": float(r.end), "speaker": int(r.speaker)} for r in result]
    order: dict[int, int] = {}                          # нумеруем по порядку появления: Спикер 1 — заговоривший первым
    for t in turns:
        order.setdefault(t["speaker"], len(order))
    for t in turns:
        t["speaker"] = f"SPEAKER_{order[t['speaker']]:02d}"
    logging.info("Diarization found %d speaker(s), %d turns", len(order), len(turns))
    return turns


def diarize_pyannote(wav_path: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Запасной вариант (нужны torch+pyannote.audio и токен Hugging Face)."""
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN")
    if not token:
        raise RuntimeError("HF_TOKEN is not set")
    from pyannote.audio import Pipeline

    pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=token)
    result = pipeline(str(wav_path))
    return [{"start": float(t.start), "end": float(t.end), "speaker": spk}
            for t, _, spk in result.itertracks(yield_label=True)]


def diarize(wav_path: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    backend = str(config.get("diarization_backend", "sherpa")).lower()
    return diarize_pyannote(wav_path, config) if backend == "pyannote" else diarize_sherpa(wav_path, config)


def _speaker_at(turns: list[dict[str, Any]], starts: list[float], t0: float, t1: float) -> str:
    """Говорящий, чьи реплики сильнее всего пересекаются с интервалом [t0, t1]."""
    import bisect

    hi = bisect.bisect_left(starts, t1)
    best, best_ov = None, 0.0
    for i in range(hi - 1, max(-1, hi - 80), -1):
        ov = min(t1, turns[i]["end"]) - max(t0, turns[i]["start"])
        if ov > best_ov:
            best, best_ov = turns[i]["speaker"], ov
    if best is None:                                    # попали в паузу — берём ближайшего по времени
        mid = (t0 + t1) / 2
        best = min(turns, key=lambda t: 0 if t["start"] <= mid <= t["end"]
                   else min(abs(t["start"] - mid), abs(t["end"] - mid)))["speaker"]
    return str(best)


def assign_speakers(segments: list[Segment], turns: list[dict[str, Any]]) -> list[Segment]:
    """Присваивает говорящих. Если есть пословные метки — режет сегменты Whisper на смене говорящего."""
    if not turns:
        return segments
    turns = sorted(turns, key=lambda t: t["start"])
    starts = [float(t["start"]) for t in turns]
    out: list[Segment] = []
    for seg in segments:
        if not seg.words:
            seg.speaker = _speaker_at(turns, starts, seg.start, seg.end)
            out.append(seg)
            continue
        labeled = [(ws, we, wt, _speaker_at(turns, starts, ws, max(we, ws + 0.05))) for ws, we, wt in seg.words]
        runs: list[list] = []                            # [speaker, [words]]
        for w in labeled:
            if runs and runs[-1][0] == w[3]:
                runs[-1][1].append(w)
            else:
                runs.append([w[3], [w]])
        for i in range(1, len(runs) - 1):                # сглаживание: короткая «вставка» A B A (меньше 0.6 с) — ошибка метки
            ws_ = runs[i][1]
            if len(ws_) <= 2 and (ws_[-1][1] - ws_[0][0]) < 0.6 and runs[i - 1][0] == runs[i + 1][0]:
                runs[i][0] = runs[i - 1][0]
        merged: list[list] = []
        for sp, ws in runs:
            if merged and merged[-1][0] == sp:
                merged[-1][1].extend(ws)
            else:
                merged.append([sp, list(ws)])
        if len(merged) == 1:                             # говорящий один — оставляем текст Whisper как есть
            seg.speaker = merged[0][0]
            out.append(seg)
            continue
        for sp, ws in merged:
            text = "".join(w[2] for w in ws).strip()
            if text:
                out.append(Segment(start=ws[0][0], end=ws[-1][1], text=text, speaker=sp))
    return out


def apply_speaker_names(segments: list[Segment], config: dict[str, Any]) -> None:
    names = config.get("speaker_names") or {}
    for segment in segments:
        sp = segment.speaker
        if not sp:
            continue
        if names.get(sp):
            segment.speaker = names[sp]
        else:
            m = re.fullmatch(r"SPEAKER_(\d+)", sp)
            if m:
                segment.speaker = f"Спикер {int(m.group(1)) + 1}"


# ------------------------------------------------------------------ вывод
def write_outputs(audio_path: Path, segments: list[Segment], diarization_status: str) -> None:
    stem = audio_path.stem
    now = datetime.now().isoformat(timespec="seconds")
    md_path = TRANSCRIPTS / f"{stem}.md"
    json_path = TRANSCRIPTS / f"{stem}.json"
    srt_path = TRANSCRIPTS / f"{stem}.srt"

    lines = [
        f"# {stem}",
        "",
        f"- Source: `{audio_path.name}`",
        f"- Created: {now}",
        f"- Diarization: {diarization_status}",
        "",
        "## Transcript",
        "",
    ]
    for segment in segments:
        speaker = segment.speaker or "UNKNOWN"
        lines.append(f"**[{timestamp(segment.start)}] {speaker}:** {segment.text}")
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")

    payload = {
        "source": audio_path.name,
        "created": now,
        "diarization": diarization_status,
        "segments": [{k: v for k, v in asdict(s).items() if k != "words"} for s in segments],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    srt_lines = []
    for i, segment in enumerate(segments, start=1):
        speaker = segment.speaker or "UNKNOWN"
        srt_lines.extend([str(i), f"{srt_timestamp(segment.start)} --> {srt_timestamp(segment.end)}",
                          f"{speaker}: {segment.text}", ""])
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")


def process_file(audio_path: Path, config: dict[str, Any], use_diarization: bool, move_processed: bool) -> None:
    if (TRANSCRIPTS / f"{audio_path.stem}.md").exists():
        logging.info("Skipping %s because transcript already exists", audio_path.name)
        return

    processing_started = time.perf_counter()
    logging.info("Processing %s", audio_path.name)
    wav_path = convert_to_wav(audio_path)
    enhanced_path = enhance_audio(wav_path, config)
    try:
        segments = transcribe(enhanced_path, config, want_words=use_diarization)
        retry_enabled = bool(config.get("retry_uncertain", True))
        scored = [x.confidence for x in segments if x.confidence is not None]
        avg_score = sum(scored) / len(scored) if scored else 0.0
        threshold = float(config.get("retry_logprob_threshold", -1.0))
        if retry_enabled and scored and avg_score < threshold:
            logging.warning("Low-confidence transcript (avg_logprob=%.3f); retrying with beam_size=10", avg_score)
            retry_cfg = dict(config, beam_size=10, temperature=0.0, vad_filter=False)
            retry_segments = transcribe(enhanced_path, retry_cfg, want_words=use_diarization)
            retry_scores = [x.confidence for x in retry_segments if x.confidence is not None]
            retry_avg = sum(retry_scores) / len(retry_scores) if retry_scores else -999
            if retry_avg > avg_score:
                logging.info("Retry selected (%.3f > %.3f)", retry_avg, avg_score)
                segments = retry_segments
            else:
                logging.info("Initial transcript retained (%.3f >= %.3f)", avg_score, retry_avg)
        for segment in segments:
            segment.text = _punctuate(segment.text)
        diarization_status = "disabled"
        if use_diarization:
            write_outputs(audio_path, segments, "pending")
            logging.info("Wrote preliminary transcript before diarization")
            try:
                logging.info("Starting diarization for %s", audio_path.name)
                turns = diarize(wav_path, config)
                segments = assign_speakers(segments, turns)
                apply_speaker_names(segments, config)
                diarization_status = "ok"
                logging.info("Diarization finished for %s", audio_path.name)
            except Exception as exc:
                diarization_status = "failed: " + (str(exc).strip().splitlines() or [type(exc).__name__])[0]
                logging.exception("Diarization failed for %s", audio_path.name)
        write_outputs(audio_path, segments, diarization_status)
        elapsed = time.perf_counter() - processing_started
        try:
            import wave
            with wave.open(str(wav_path), "rb") as wf:
                audio_seconds = wf.getnframes() / float(wf.getframerate() or 1)
            rtf = elapsed / max(audio_seconds, 0.001)
            logging.info("Processing finished in %.1f sec for %.1f sec audio (%.2fx realtime)",
                         elapsed, audio_seconds, rtf)
        except Exception:
            logging.info("Processing finished in %.1f sec", elapsed)
    finally:
        try:
            wav_path.unlink()
        except FileNotFoundError:
            pass
        if enhanced_path != wav_path:
            try: enhanced_path.unlink()
            except OSError: pass

    if move_processed:
        target = DONE / audio_path.name
        if target.exists():
            suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
            target = DONE / f"{audio_path.stem}-{suffix}{audio_path.suffix}"
        try:
            shutil.move(str(audio_path), str(target))
            logging.info("Moved to %s", target)
        except PermissionError:
            logging.warning("Could not move %s; leaving it in audio_inbox", audio_path.name)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="Override config model, e.g. small, medium, large-v3")
    parser.add_argument("--model-path", help="Absolute path to an already downloaded local CTranslate2 model")
    parser.add_argument("--max-files", type=int, default=0, help="Process at most this many files")
    parser.add_argument("--no-diarization", action="store_true")
    parser.add_argument("--keep-audio-in-inbox", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    lock_handle = None
    try:
        lock_handle = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(lock_handle, str(os.getpid()).encode("ascii"))
    except FileExistsError:
        print(f"Another transcriber run is active: {LOCK_PATH}", file=sys.stderr)
        return 2

    for folder in (INBOX, TRANSCRIPTS, DONE, LOGS, ROOT / "summaries"):
        folder.mkdir(exist_ok=True)

    try:
        log_path = LOGS / f"transcribe-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
            handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler()],
        )
        config = load_config()
        quality = str(config.get("quality_mode", "balanced"))
        config["beam_size"] = {"fast": 2, "balanced": 5, "accurate": 10}.get(quality, int(config.get("beam_size", 5)))
        if str(config.get("device", "cpu")).lower() == "cpu":
            config["compute_type"] = "int8"
        if args.model:
            config["model"] = args.model
        if args.model_path:
            config["local_model_path"] = args.model_path
        files = find_audio_files(config)
        if args.max_files and args.max_files > 0:
            files = files[: args.max_files]
        if not files:
            logging.info("No audio files found in %s", INBOX)
            return 0

        use_diarization = bool(config.get("diarization", True)) and not args.no_diarization
        move_processed = bool(config.get("move_processed", True)) and not args.keep_audio_in_inbox
        for audio_path in files:
            try:
                process_file(audio_path, config, use_diarization, move_processed)
            except Exception:
                logging.exception("Failed to process %s", audio_path)
        return 0
    finally:
        if lock_handle is not None:
            os.close(lock_handle)
            try:
                LOCK_PATH.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
