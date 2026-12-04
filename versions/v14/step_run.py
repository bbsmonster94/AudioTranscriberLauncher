# -*- coding: utf-8 -*-
"""Кнопка «Запуск»: один или несколько файлов (аудио/видео) -> параметры (формат, язык, объединить/раздельно)
-> извлечение голоса -> транскрибация -> отчёт(ы) в docx/txt/pdf -> открытие результата."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import app_core as core
from step_install import TaskWindow

# -*- coding: utf-8 -*-
"""Сохранение расшифровки в TXT, DOCX или PDF без сторонних библиотек.

Источник данных — <имя>.json, который создаёт transcribe_new_audio.py.
PDF: встраивается TrueType-шрифт Windows с кириллицей (Arial, Segoe UI, Calibri...).
"""
import json
import os
import re
import struct
import zipfile
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

FORMATS = ("docx", "txt", "pdf", "srt")


# ---------------------------------------------------------------- данные
def _ts(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _diar_text(status: str) -> str:
    if status == "ok":
        return "определены"
    if status == "disabled":
        return "не определялись"
    return "не удалось определить"


def load(json_path: Path) -> dict:
    data = json.loads(Path(json_path).read_text(encoding="utf-8-sig"))
    parts = data.get("parts") or []
    multi = len(parts) > 1

    def part_of(t: float) -> int:
        idx = 0
        for i, p in enumerate(parts):
            if t >= float(p.get("start", 0)) - 0.5:
                idx = i
        return idx

    blocks: list[dict] = []
    cur = -1
    for s in data.get("segments", []):
        text = (s.get("text") or "").strip()
        if not text:
            continue
        if multi:                                   # объединённая запись: отмечаем начало каждого файла
            pi = part_of(float(s.get("start", 0)))
            if pi != cur:
                blocks.append({"marker": f"Файл {pi + 1}: {parts[pi].get('name', '')}"})
                cur = pi
        sp = s.get("speaker")
        last = blocks[-1] if blocks else None
        if last and "marker" not in last and sp and last["speaker"] == sp:
            last["text"] += " " + text
            last["end"] = s.get("end", last.get("end", 0))
        elif last and "marker" not in last and not sp and not last["speaker"] and len(last["text"]) < 400:
            last["text"] += " " + text
            last["end"] = s.get("end", last.get("end", 0))
        else:
            blocks.append({"start": s.get("start", 0), "end": s.get("end", s.get("start", 0) + 2), "speaker": sp, "text": text})
    for b in blocks:
        if "marker" not in b:
            b["label"] = f"[{_ts(b['start'])}]" + (f" {b['speaker']}:" if b["speaker"] else "")
    return {
        "title": Path(json_path).stem,
        "meta": [f"Файл: {data.get('source', '')}", f"Создано: {data.get('created', '')}",
                 f"Спикеры: {_diar_text(str(data.get('diarization', '')))}"],
        "blocks": blocks,
    }


# ---------------------------------------------------------------- TXT
def write_txt(doc: dict, out: Path) -> None:
    lines = [doc["title"], "=" * len(doc["title"]), *doc["meta"], ""]
    for b in doc["blocks"]:
        if "marker" in b:
            lines += [f"=== {b['marker']} ===", ""]
        else:
            lines += [f"{b['label']} {b['text']}", ""]
    out.write_text("\n".join(lines), encoding="utf-8-sig")   # BOM — чтобы Блокнот верно показал кириллицу


# ---------------------------------------------------------------- DOCX
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _run(text: str, bold=False, size=22, color: str | None = None) -> str:
    rpr = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
    if bold:
        rpr += "<w:b/>"
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    rpr += f'<w:sz w:val="{size}"/>'
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(_BAD_XML.sub("", text))}</w:t></w:r>'


def write_docx(doc: dict, out: Path) -> None:
    paras = [f'<w:p><w:pPr><w:spacing w:after="160"/></w:pPr>{_run(doc["title"], True, 36)}</w:p>']
    for m in doc["meta"]:
        paras.append(f'<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run(m, False, 20, "666666")}</w:p>')
    paras.append("<w:p/>")
    for b in doc["blocks"]:
        if "marker" in b:
            paras.append(f'<w:p><w:pPr><w:spacing w:before="240" w:after="160"/></w:pPr>{_run(b["marker"], True, 26, "1F4E79")}</w:p>')
        else:
            paras.append(f'<w:p><w:pPr><w:spacing w:after="140"/></w:pPr>{_run(b["label"] + " ", True)}{_run(b["text"])}</w:p>')
    body = "".join(paras)
    sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" '
            'w:bottom="1134" w:left="1134" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>')
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body>{body}{sect}</w:body></w:document>")
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
             'wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)


def write_srt(doc: dict, out: Path) -> None:
    def stamp(value):
        ms = int(max(0.0, float(value or 0)) * 1000)
        h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); sec, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"
    rows = []
    idx = 0
    for b in doc["blocks"]:
        if "marker" in b: continue
        idx += 1
        start = float(b.get("start", 0) or 0)
        end = float(b.get("end", start + 2) or start + 2)
        text = ((b.get("speaker") + ": ") if b.get("speaker") else "") + b["text"]
        rows.extend([str(idx), f"{stamp(start)} --> {stamp(max(end, start + .1))}", text, ""])
    out.write_text("\n".join(rows), encoding="utf-8-sig")


# ---------------------------------------------------------------- PDF (минимальный писатель)
class _TTF:
    """Читает из TrueType: таблицу символов (cmap), ширины глифов, метрики."""

    def __init__(self, path: Path):
        self.raw = Path(path).read_bytes()
        d = self.raw
        if d[:4] not in (b"\x00\x01\x00\x00", b"true"):
            raise ValueError("не TrueType (TTC/OTF не поддерживаются)")
        n = struct.unpack(">H", d[4:6])[0]
        self.tables = {}
        for i in range(n):
            tag, _, off, ln = struct.unpack(">4sLLL", d[12 + 16 * i:28 + 16 * i])
            self.tables[tag.decode("latin1")] = (off, ln)
        head = self.tables["head"][0]
        self.upem = struct.unpack(">H", d[head + 18:head + 20])[0]
        self.bbox = struct.unpack(">4h", d[head + 36:head + 44])
        hhea = self.tables["hhea"][0]
        self.ascent, self.descent = struct.unpack(">2h", d[hhea + 4:hhea + 8])
        self.n_hm = struct.unpack(">H", d[hhea + 34:hhea + 36])[0]
        self.cmap = self._read_cmap()

    def _u16(self, o): return struct.unpack(">H", self.raw[o:o + 2])[0]
    def _u32(self, o): return struct.unpack(">L", self.raw[o:o + 4])[0]

    def _read_cmap(self) -> dict[int, int]:
        base = self.tables["cmap"][0]
        subs = []
        for i in range(self._u16(base + 2)):
            pid, eid, off = self._u16(base + 4 + 8 * i), self._u16(base + 6 + 8 * i), self._u32(base + 8 + 8 * i)
            subs.append((pid, eid, base + off))
        subs.sort(key=lambda s: 0 if (s[0], s[1]) in ((3, 10), (0, 4), (0, 6)) else 1 if (s[0], s[1]) in ((3, 1), (0, 3)) else 2)
        result: dict[int, int] = {}
        for pid, eid, so in subs:
            if (pid, eid) not in ((3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 1), (0, 2)):
                continue
            fmt = self._u16(so)
            if fmt == 4:
                segx2 = self._u16(so + 6)
                end_o, start_o = so + 14, so + 16 + segx2
                delta_o, range_o = start_o + segx2, start_o + 2 * segx2
                for i in range(segx2 // 2):
                    end, start = self._u16(end_o + 2 * i), self._u16(start_o + 2 * i)
                    delta, ro = self._u16(delta_o + 2 * i), self._u16(range_o + 2 * i)
                    for c in range(start, min(end, 0xFFFE) + 1):
                        if ro == 0:
                            g = (c + delta) & 0xFFFF
                        else:
                            g = self._u16(range_o + 2 * i + ro + 2 * (c - start))
                            g = (g + delta) & 0xFFFF if g else 0
                        if g:
                            result.setdefault(c, g)
            elif fmt == 12:
                for i in range(self._u32(so + 12)):
                    s, e, g = struct.unpack(">LLL", self.raw[so + 16 + 12 * i:so + 28 + 12 * i])
                    for c in range(s, e + 1):
                        result.setdefault(c, g + c - s)
        return result

    def advance(self, gid: int) -> int:
        hmtx = self.tables["hmtx"][0]
        idx = gid if gid < self.n_hm else self.n_hm - 1
        return self._u16(hmtx + 4 * idx)


FONT_CANDIDATES = ("arial.ttf", "segoeui.ttf", "calibri.ttf", "tahoma.ttf", "verdana.ttf", "times.ttf",
                   "DejaVuSans.ttf", "LiberationSans-Regular.ttf")


def find_font() -> _TTF:
    dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
            Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/truetype/liberation")]
    custom = os.environ.get("TRANSCRIBER_PDF_FONT")
    paths = [Path(custom)] if custom else []
    paths += [d / n for d in dirs for n in FONT_CANDIDATES]
    for p in paths:
        if p.is_file():
            try:
                f = _TTF(p)
                if 0x0416 in f.cmap and 0x0041 in f.cmap:      # есть кириллица и латиница
                    return f
            except Exception:  # noqa: BLE001
                continue
    raise RuntimeError("не найден шрифт TrueType с кириллицей (Arial / Segoe UI / Calibri)")


def write_pdf(doc: dict, out: Path) -> None:
    font = find_font()
    PW, PH, M = 595.0, 842.0, 56.0
    width_cache: dict[int, float] = {}

    def gid(ch: str) -> int:
        return font.cmap.get(ord(ch), 0)

    def cw(ch: str, size: float) -> float:
        g = gid(ch)
        if g not in width_cache:
            width_cache[g] = font.advance(g) / font.upem
        return width_cache[g] * size

    def wrap(text: str, size: float, maxw: float) -> list[str]:
        lines, cur, curw = [], "", 0.0
        for word in text.replace("\t", " ").split(" "):
            token = word if not cur else " " + word
            tw = sum(cw(c, size) for c in token)
            if cur and curw + tw > maxw:
                lines.append(cur)
                cur, curw, token = "", 0.0, word
                tw = sum(cw(c, size) for c in token)
            while tw > maxw and len(token) > 1:           # очень длинное слово — режем по символам
                k, acc = 0, 0.0
                while k < len(token) and acc + cw(token[k], size) <= maxw:
                    acc += cw(token[k], size)
                    k += 1
                k = max(k, 1)
                lines.append(cur + token[:k])
                cur, curw, token = "", 0.0, token[k:]
                tw = sum(cw(c, size) for c in token)
            cur += token
            curw += tw
        lines.append(cur)
        return lines

    # раскладка: список (размер, строка, отступ_после)
    items: list[tuple[float, str, float]] = []
    items += [(18.0, ln, 0) for ln in wrap(doc["title"], 18.0, PW - 2 * M)]
    items.append((6.0, "", 0))
    for m in doc["meta"]:
        items += [(9.5, ln, 0) for ln in wrap(m, 9.5, PW - 2 * M)]
    items.append((10.0, "", 4))
    for b in doc["blocks"]:
        if "marker" in b:
            items.append((8.0, "", 6))
            items += [(12.5, ln, 0) for ln in wrap(b["marker"], 12.5, PW - 2 * M)]
            items.append((5.0, "", 0))
            continue
        ls = wrap(f"{b['label']} {b['text']}", 11.0, PW - 2 * M)
        items += [(11.0, ln, 0) for ln in ls]
        items.append((5.0, "", 0))

    pages: list[list[tuple[float, float, str]]] = [[]]
    y = PH - M
    used: set[int] = set()
    uni: dict[int, int] = {}
    for size, line, gap in items:
        lead = size * 1.35 + gap
        if y - lead < M:
            pages.append([])
            y = PH - M
        y -= lead
        if line:
            pages[-1].append((size, y, line))
            for ch in line:
                g = gid(ch)
                used.add(g)
                uni.setdefault(g, ord(ch))

    def hexs(text: str) -> str:
        return "".join(f"{gid(c):04X}" for c in text)

    streams = []
    for pg in pages:
        ops = ["BT"]
        for size, yy, line in pg:
            ops.append(f"/F1 {size:.1f} Tf 1 0 0 1 {M:.1f} {yy:.1f} Tm <{hexs(line)}> Tj")
        ops.append("ET")
        streams.append("\n".join(ops).encode("ascii"))

    # ToUnicode (для копирования/поиска текста)
    pairs = sorted((g, u) for g, u in uni.items() if g and u <= 0xFFFF)
    bf = []
    for i in range(0, len(pairs), 100):
        chunk = pairs[i:i + 100]
        bf.append(f"{len(chunk)} beginbfchar\n" + "\n".join(f"<{g:04X}> <{u:04X}>" for g, u in chunk) + "\nendbfchar")
    tounicode = ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                 "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
                 "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n" + "\n".join(bf) +
                 "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend").encode("ascii")

    scale = 1000.0 / font.upem
    warr = " ".join(f"{g} [{round(font.advance(g) * scale)}]" for g in sorted(used | {0}))
    dw = round(font.advance(gid(" ")) * scale)
    fontfile = zlib.compress(font.raw, 9)
    name = "TranscriberFont"

    objs: list[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    def stream(d: str, data: bytes, compress=True) -> bytes:
        if compress:
            data = zlib.compress(data, 9)
            d += " /Filter /FlateDecode"
        return f"<< {d} /Length {len(data)} >>\nstream\n".encode("latin1") + data + b"\nendstream"

    n_pages = len(pages)
    first_page_obj = 8
    kids = " ".join(f"{first_page_obj + 2 * i} 0 R" for i in range(n_pages))
    add(b"<< /Type /Catalog /Pages 2 0 R >>")                                                    # 1
    add(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())                          # 2
    add(f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /Identity-H "
        f"/DescendantFonts [4 0 R] /ToUnicode 7 0 R >>".encode())                                # 3
    add(f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{name} "
        f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        f"/FontDescriptor 5 0 R /CIDToGIDMap /Identity /DW {dw} /W [{warr}] >>".encode())       # 4
    bb = " ".join(str(round(v * scale)) for v in font.bbox)
    add(f"<< /Type /FontDescriptor /FontName /{name} /Flags 32 /FontBBox [{bb}] /ItalicAngle 0 "
        f"/Ascent {round(font.ascent * scale)} /Descent {round(font.descent * scale)} "
        f"/CapHeight {round(font.ascent * scale)} /StemV 80 /FontFile2 6 0 R >>".encode())      # 5
    add(stream(f"/Length1 {len(font.raw)}", font.raw))                                          # 6
    add(stream("", tounicode))                                                                   # 7
    for i, content in enumerate(streams):
        page_no = first_page_obj + 2 * i
        add((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PW:.0f} {PH:.0f}] "
             f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_no + 1} 0 R >>").encode())
        add(stream("", content))

    buf = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(buf))
        buf += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(buf)
    buf += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        buf += f"{off:010d} 00000 n \n".encode()
    buf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    out.write_bytes(bytes(buf))
    del fontfile  # (шрифт сжимается внутри stream())


# ---------------------------------------------------------------- вход
def export(json_path: Path, fmt: str, output_path: Path | None = None) -> Path:
    """Экспортирует внутренний JSON в выбранный пользователем формат."""
    fmt = fmt.lower()
    if fmt not in FORMATS:
        raise ValueError(f"неизвестный формат: {fmt}")
    json_path = Path(json_path)
    doc = load(json_path)
    out = Path(output_path) if output_path else json_path.with_suffix("." + fmt)
    out.parent.mkdir(parents=True, exist_ok=True)
    {"txt": write_txt, "docx": write_docx, "pdf": write_pdf, "srt": write_srt}[fmt](doc, out)
    return out


# -*- coding: utf-8 -*-
"""Работа с видео: поиск звуковых дорожек и извлечение голоса в WAV через ffmpeg."""
import re
import shutil
import subprocess
from pathlib import Path

AUDIO_EXTS = [".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac", ".wma", ".opus"]
VIDEO_EXTS = [".mp4", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".ts", ".3gp"]
ALL_EXTS = AUDIO_EXTS + VIDEO_EXTS

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LANGS = {"rus": "Русский", "eng": "English", "ukr": "Українська", "tat": "Татарча", "deu": "Deutsch",
         "ger": "Deutsch", "fra": "Français", "fre": "Français", "spa": "Español", "ita": "Italiano",
         "tur": "Türkçe", "chi": "中文", "zho": "中文", "jpn": "日本語", "und": "язык не указан"}
_STREAM = re.compile(r"Stream #\d+:(\d+)(?:\[[^\]]*\])?(?:\(([^)]*)\))?[^:\n]*: Audio: ([^\n]*)")


def find_ffmpeg(env: dict | None = None) -> str | None:
    return shutil.which("ffmpeg", path=(env or {}).get("PATH"))


def probe(src: Path, env: dict | None = None):
    """Возвращает список звуковых дорожек [{'index', 'lang', 'desc'}].
    None — ffmpeg не найден или файл не удалось прочитать (тогда просто пробуем без проверки)."""
    exe = find_ffmpeg(env)
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-hide_banner", "-i", str(src)], capture_output=True, env=env,
                           creationflags=NO_WINDOW, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    text = r.stderr.decode("utf-8", "replace")
    if "Stream #" not in text:
        return None
    tracks = []
    for m in _STREAM.finditer(text):
        desc = m.group(3).strip()
        desc = re.sub(r"\s*\((default|forced|dub|original|comment)[^)]*\)\s*$", "", desc).strip()
        desc = re.sub(r"\s*\([^)]*0x[0-9A-Fa-f]+[^)]*\)", "", desc)          # убираем «(mp4a / 0x6134706D)»
        tracks.append({"index": int(m.group(1)), "lang": (m.group(2) or "").lower(), "desc": desc[:70]})
    return tracks


def track_label(n: int, t: dict) -> str:
    lang = LANGS.get(t["lang"], t["lang"] or "язык не указан")
    return f"Дорожка {n}: {lang} — {t['desc']}"


def extract_voice(src: Path, dest_wav: Path, stream_index: int | None, log, env: dict | None = None) -> bool:
    """Достаёт звук (16 кГц, моно) из видео. stream_index=None — дорожка по умолчанию."""
    import app_core as core  # локальный импорт, чтобы модуль легко проверялся отдельно
    exe = find_ffmpeg(env) or "ffmpeg"
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if stream_index is not None:
        cmd += ["-map", f"0:{stream_index}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", str(dest_wav)]
    return core.run_stream(cmd, log, env=env) == 0 and dest_wav.exists()


def merge_wavs(wavs: list, dest: Path) -> list[float]:
    """Склеивает WAV (одинакового формата) в один файл. Возвращает время начала каждой части, сек."""
    import wave
    offsets: list[float] = []
    with wave.open(str(wavs[0]), "rb") as first:
        params = first.getparams()
    total_frames = 0
    with wave.open(str(dest), "wb") as out:
        out.setnchannels(params.nchannels)
        out.setsampwidth(params.sampwidth)
        out.setframerate(params.framerate)
        for w in wavs:
            offsets.append(total_frames / params.framerate)
            with wave.open(str(w), "rb") as r:
                while True:
                    data = r.readframes(1 << 16)
                    if not data:
                        break
                    out.writeframes(data)
                total_frames += r.getnframes()
    return offsets


FORMAT_LABELS = (("docx", "Word (.docx)"), ("txt", "Текстовый файл (.txt)"), ("pdf", "PDF (.pdf)"))
RU_HINT = "Разговор на русском языке; встречаются английские слова и термины: meeting, project, deadline."
LANG_LABELS = (("ru", "Русский (английские слова и термины допускаются) — рекомендуется"),
               ("file", "Определить язык автоматически (один язык на весь файл)"),
               ("mixed", "Русский и английский вперемешку (экспериментально, может ошибаться)"),
               ("en", "Только английский"))
MODE_LABELS = (("merge", "Объединить в один отчёт (как одну запись)"),
               ("separate", "Отдельный отчёт на каждый файл"))
LANG_CONFIG = {"ru": {"language": "ru", "multilingual": False, "initial_prompt": RU_HINT},
               "file": {"language": "auto", "multilingual": False, "initial_prompt": ""},
               "mixed": {"language": "auto", "multilingual": True, "initial_prompt": ""},
               "en": {"language": "en", "multilingual": False, "initial_prompt": ""}}


# ------------------------------------------------------------------ окна выбора
def _masks(exts) -> str:
    return " ".join("*" + e for e in exts)


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def _modal(dlg):
    dlg.wait_visibility()
    dlg.grab_set()
    dlg.wait_window()


def _ask_track(master, tracks, filename: str):
    """Встроенный экран выбора звуковой дорожки."""
    page = tk.Frame(master, bg="#f4f0e7", padx=28, pady=24)
    page.place(x=0, y=0, relwidth=1, relheight=1)
    page.lift()
    result = {"idx": None}
    done = tk.BooleanVar(value=False)
    tk.Label(page, text="Выбор звуковой дорожки", bg="#f4f0e7", fg="#302f29",
             font=("Segoe UI", 20, "bold")).pack(anchor="w")
    tk.Label(page, text=f"В видео «{filename}» найдено несколько звуковых дорожек. "
                        "Выберите дорожку для расшифровки.",
             bg="#f4f0e7", fg="#827d72", font=("Segoe UI", 9),
             wraplength=720, justify="left").pack(anchor="w", pady=(8, 18))
    card = tk.Frame(page, bg="#ddd5c8", padx=1, pady=1)
    card.pack(fill="x")
    inner = tk.Frame(card, bg="#fffdf8", padx=16, pady=14)
    inner.pack(fill="x")
    var = tk.IntVar(value=tracks[0]["index"])
    for n, track in enumerate(tracks, start=1):
        tk.Radiobutton(inner, text=track_label(n, track), value=track["index"],
                       variable=var, bg="#fffdf8", fg="#302f29",
                       activebackground="#fffdf8", selectcolor="#e7eee6",
                       font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=5)

    def finish():
        result["idx"] = var.get()
        page.destroy()
        done.set(True)

    def cancel():
        page.destroy()
        done.set(True)

    row = tk.Frame(page, bg="#f4f0e7")
    row.pack(fill="x", side="bottom", pady=(18, 0))
    tk.Button(row, text="Продолжить", command=finish, bg="#dce9df",
              fg="#302f29", relief="flat", padx=18, pady=10,
              font=("Segoe UI", 9, "bold")).pack(side="right")
    tk.Button(row, text="Отмена", command=cancel, bg="#fffdf8",
              fg="#302f29", relief="flat", padx=18, pady=10,
              font=("Segoe UI", 9)).pack(side="right", padx=8)
    master.wait_variable(done)
    return result["idx"]


def _ask_options(master, items: list, cfg: dict):
    """Встроенная страница параметров транскрибации."""
    page = tk.Frame(master, bg="#f4f0e7", padx=24, pady=20)
    page.place(x=0, y=0, relwidth=1, relheight=1)
    page.lift()
    result = {}
    done = tk.BooleanVar(value=False)
    fmt = tk.StringVar(value=cfg.get("output_format", "docx") if cfg.get("output_format") in FORMATS else "docx")
    lang = tk.StringVar(value=cfg.get("language_mode", "ru") if cfg.get("language_mode") in LANG_CONFIG else "ru")
    mode = tk.StringVar(value=cfg.get("multi_file_mode", "separate") if cfg.get("multi_file_mode") in ("merge", "separate") else "separate")
    diar = tk.BooleanVar(value=bool(cfg.get("diarization", True)))
    n0 = int(cfg.get("num_speakers", 0) or 0)
    spk = tk.StringVar(value=str(n0) if n0 > 0 else "Авто")
    available_models = core.available_whisper_models(core.project_dir())
    model_ids = [item["id"] for item in available_models]
    configured_model = str(cfg.get("model", "medium")).strip()
    if configured_model not in model_ids and model_ids:
        configured_model = model_ids[0]
    model_choice = tk.StringVar(value=configured_model)
    enhance = tk.BooleanVar(value=bool(cfg.get("audio_enhancement", False)))
    retry = tk.BooleanVar(value=bool(cfg.get("retry_uncertain", True)))

    tk.Label(page, text="Параметры расшифровки", bg="#f4f0e7", fg="#302f29",
             font=("Segoe UI", 20, "bold")).pack(anchor="w")
    tk.Label(page, text=f"Подготовлено файлов: {len(items)} · Настройки можно изменить перед запуском",
             bg="#f4f0e7", fg="#827d72", font=("Segoe UI", 9)).pack(anchor="w", pady=(5, 12))

    body = tk.Frame(page, bg="#f4f0e7")
    body.pack(fill="both", expand=True)
    body.columnconfigure((0, 1), weight=1)

    def section(parent, title, column, row):
        outer = tk.Frame(parent, bg="#ddd5c8", padx=1, pady=1)
        outer.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)
        inner = tk.Frame(outer, bg="#fffdf8", padx=13, pady=10)
        inner.pack(fill="both", expand=True)
        tk.Label(inner, text=title.upper(), bg="#fffdf8", fg="#827d72",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 6))
        return inner

    def radio(parent, label, variable, value):
        tk.Radiobutton(parent, text=label, variable=variable, value=value,
                       bg="#fffdf8", fg="#302f29", activebackground="#fffdf8",
                       selectcolor="#e7eee6", font=("Segoe UI", 9),
                       anchor="w", justify="left", wraplength=480).pack(fill="x", pady=2)

    box = section(body, "Формат результата", 0, 0)
    for key, label in FORMAT_LABELS:
        radio(box, label, fmt, key)

    box = section(body, "Язык записи", 1, 0)
    for key, label in LANG_LABELS:
        radio(box, label, lang, key)

    box = section(body, "Разметка говорящих", 0, 1)
    tk.Checkbutton(box, text="Определять, кто говорит (Спикер 1, Спикер 2 …)",
                   variable=diar, bg="#fffdf8", fg="#302f29",
                   activebackground="#fffdf8", selectcolor="#e7eee6",
                   font=("Segoe UI", 9), wraplength=440, justify="left").pack(anchor="w")
    row_spk = tk.Frame(box, bg="#fffdf8")
    row_spk.pack(anchor="w", pady=(8, 0))
    tk.Label(row_spk, text="Число говорящих:", bg="#fffdf8", fg="#514f47",
             font=("Segoe UI", 9)).pack(side="left")
    ttk.Combobox(row_spk, textvariable=spk, width=8, state="readonly",
                 values=["Авто", "2", "3", "4", "5", "6", "7", "8", "9", "10"]).pack(side="left", padx=8)

    if len(items) > 1:
        box = section(body, f"Несколько файлов · {len(items)}", 1, 1)
        for key, label in MODE_LABELS:
            radio(box, label, mode, key)
        tk.Label(box, text="Порядок файлов:", bg="#fffdf8", fg="#514f47",
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(6, 2))
        row = tk.Frame(box, bg="#fffdf8")
        row.pack(fill="x")
        lb = tk.Listbox(row, height=min(len(items), 4), width=40,
                        exportselection=False, bg="#fbfaf6", fg="#302f29",
                        relief="flat", highlightthickness=1,
                        highlightbackground="#ddd5c8", font=("Segoe UI", 8))
        lb.pack(side="left", fill="both", expand=True)

        def refresh(sel=None):
            lb.delete(0, "end")
            for i, it in enumerate(items, 1):
                lb.insert("end", f"{i}. {it['src'].name}")
            if sel is not None:
                lb.selection_set(sel)

        def move(delta):
            cur = lb.curselection()
            if not cur:
                return
            i, j = cur[0], cur[0] + delta
            if 0 <= j < len(items):
                items[i], items[j] = items[j], items[i]
                refresh(j)

        side = tk.Frame(row, bg="#fffdf8")
        side.pack(side="left", padx=5)
        tk.Button(side, text="↑", command=lambda: move(-1), bg="#eee9df",
                  relief="flat", width=3).pack(pady=2)
        tk.Button(side, text="↓", command=lambda: move(1), bg="#eee9df",
                  relief="flat", width=3).pack(pady=2)
        refresh()
    else:
        box = section(body, "Выбранный файл", 1, 1)
        tk.Label(box, text=items[0]["src"].name, bg="#fffdf8", fg="#302f29",
                 font=("Segoe UI", 9), wraplength=420, justify="left").pack(anchor="w")

    box = section(body, "Выбор модели", 1, 2)
    model_names = {item["id"]: item["label"] for item in available_models}
    model_paths = {item["id"]: item["path"] for item in available_models}
    if model_ids:
        display_to_id = {model_names[mid]: mid for mid in model_ids}
        id_to_display = {mid: model_names[mid] for mid in model_ids}
        model_display = tk.StringVar(value=id_to_display.get(model_choice.get(), model_ids[0]))
        ttk.Combobox(box, textvariable=model_display, values=list(display_to_id),
                     state="readonly", width=34).pack(anchor="w", fill="x", pady=(3, 5))
        selected_label = tk.Label(box, text="", bg="#fffdf8", fg="#827d72",
                                  font=("Segoe UI", 8), wraplength=420, justify="left")
        selected_label.pack(anchor="w")
        def update_model_hint(*_):
            current = display_to_id.get(model_display.get(), model_ids[0])
            model_choice.set(current)
            selected_label.configure(text="Найденная локальная модель\\nПуть: " + model_paths.get(current, ""))
        model_display.trace_add("write", update_model_hint)
        update_model_hint()
    else:
        tk.Label(box, text="Полноценные локальные Whisper-модели не найдены. "
                           "Проверьте выбранную папку моделей и наличие model.bin, config.json, "
                           "tokenizer.json и vocabulary.json.",
                 bg="#fffdf8", fg="#a04b3d", font=("Segoe UI", 8),
                 wraplength=420, justify="left").pack(anchor="w")
    tk.Checkbutton(box, text="Улучшать звук (фильтр шума и нормализация)", variable=enhance, bg="#fffdf8", fg="#302f29", activebackground="#fffdf8", selectcolor="#e7eee6", font=("Segoe UI", 8), wraplength=420, justify="left").pack(anchor="w", pady=(5, 0))
    tk.Checkbutton(box, text="Повторять распознавание при низкой уверенности", variable=retry, bg="#fffdf8", fg="#302f29", activebackground="#fffdf8", selectcolor="#e7eee6", font=("Segoe UI", 8), wraplength=420, justify="left").pack(anchor="w")

    def finish():
        n = spk.get().strip()
        result.update(fmt=fmt.get(), lang=lang.get(),
                      merge=(len(items) > 1 and mode.get() == "merge"),
                      mode=mode.get(), items=items, diar=bool(diar.get()),
                      speakers=int(n) if n.isdigit() and int(n) > 0 else 0,
                      model=model_choice.get(), enhance=bool(enhance.get()), retry=bool(retry.get()))
        page.destroy()
        done.set(True)

    def cancel():
        page.destroy()
        done.set(True)

    footer = tk.Frame(page, bg="#f4f0e7")
    footer.pack(fill="x", pady=(10, 0))
    tk.Button(footer, text="Начать транскрибацию", command=finish,
              bg="#dce9df", fg="#302f29", relief="flat", padx=20, pady=10,
              font=("Segoe UI", 9, "bold")).pack(side="right")
    tk.Button(footer, text="Назад", command=cancel,
              bg="#fffdf8", fg="#302f29", relief="flat", padx=18, pady=10,
              font=("Segoe UI", 9)).pack(side="right", padx=8)
    master.wait_variable(done)
    return result or None


def open_transcript_editor(json_path: Path, audio_path: Path | None = None, parent=None):
    """Simple segment editor; timestamps and speaker labels remain editable and are re-exported."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8-sig"))
    win = tk.Toplevel(parent) if parent else tk.Tk()
    win.title("Редактор расшифровки — " + Path(json_path).stem)
    win.geometry("900x650")
    win.columnconfigure(0, weight=1); win.rowconfigure(1, weight=1)
    tk.Label(win, text="Редактируйте текст, временные метки и говорящих. Одна строка — один сегмент.", anchor="w").grid(row=0,column=0,sticky="ew",padx=10,pady=8)
    editor = tk.Text(win, wrap="word", font=("Segoe UI", 10), undo=True)
    editor.grid(row=1,column=0,sticky="nsew",padx=10,pady=4)
    for seg in data.get("segments", []):
        editor.insert("end", "{:.3f}\t{:.3f}\t{}\t{}\n".format(float(seg.get("start",0)),float(seg.get("end",0)),seg.get("speaker") or "",seg.get("text","").replace("\n"," ")))
    def play_selected():
        if not audio_path or not Path(audio_path).exists():
            messagebox.showinfo("Аудио", "Исходный аудиофайл недоступен.", parent=win); return
        try:
            line = editor.get("insert linestart", "insert lineend").split("\t", 2)
            start = max(0.0, float(line[0])); end = max(start + .1, float(line[1]))
            player = shutil.which("ffplay")
            if player:
                subprocess.Popen([player,"-nodisp","-autoexit","-ss",str(start),"-t",str(end-start),str(audio_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                _open(Path(audio_path))
        except Exception as exc:
            messagebox.showerror("Воспроизведение", str(exc), parent=win)
    def save():
        rows=[]
        for line in editor.get("1.0","end").splitlines():
            if not line.strip(): continue
            bits=line.split("\t",3)
            if len(bits)!=4: raise ValueError("Формат строки: начало<TAB>конец<TAB>говорящий<TAB>текст")
            start,end=float(bits[0]),float(bits[1])
            if start<0 or end<=start: raise ValueError("Некорректные временные метки")
            rows.append({"start":start,"end":end,"speaker":bits[2].strip() or None,"text":bits[3].strip()})
        data["segments"]=rows
        Path(json_path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
        doc=load(Path(json_path)); folder=Path(json_path).parent
        write_txt(doc,folder/(Path(json_path).stem+".txt")); write_srt(doc,folder/(Path(json_path).stem+".srt")); write_docx(doc,folder/(Path(json_path).stem+".docx"))
        messagebox.showinfo("Сохранено", "Расшифровка и файлы TXT, SRT, DOCX обновлены.", parent=win)
    foot=tk.Frame(win); foot.grid(row=2,column=0,sticky="ew",padx=10,pady=8)
    tk.Button(foot,text="Прослушать текущий фрагмент",command=play_selected).pack(side="left")
    tk.Button(foot,text="Сохранить и обновить TXT / SRT / DOCX",command=lambda: _safe_save(save,win)).pack(side="right")
    return win

def _safe_save(fn, parent):
    try: fn()
    except Exception as exc: messagebox.showerror("Не удалось сохранить", str(exc), parent=parent)


def _open(path: Path) -> None:
    """Открывает файл программой, назначенной в Windows для его расширения."""
    path = Path(path)
    if os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _open_many(paths: list) -> None:
    for path in paths:
        try:
            _open(path)
        except OSError:
            pass


def _clean_intermediates(transcript_dir: Path, stem: str) -> None:
    """Удаляет внутренние артефакты распознавания, не затрагивая готовый результат."""
    for ext in (".json", ".md", ".srt"):
        try:
            (transcript_dir / (stem + ext)).unlink()
        except OSError:
            pass


def _result_file(results_dir: Path, stem: str, fmt: str) -> Path:
    """Для каждого исходного файла создаёт отдельную папку и оставляет в ней выбранный формат."""
    folder = results_dir / (_safe(stem) or "Результат")
    folder.mkdir(parents=True, exist_ok=True)
    # В папке результата не оставляем старые экспорты и внутренние файлы движка.
    for old in folder.iterdir():
        if old.is_file() and old.suffix.lower() in (".docx", ".txt", ".pdf", ".json", ".md", ".srt") \
                and old.suffix.lower() != ("." + fmt.lower()):
            try:
                old.unlink()
            except OSError:
                pass
    return folder / (folder.name + "." + fmt)


def _diar_status(md: Path) -> str:
    try:
        for line in md.read_text(encoding="utf-8").splitlines()[:8]:
            if line.startswith("- Diarization:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip(" .")


def _display_source_name(path: Path) -> str:
    """Убирает случайно продублированное расширение (например, запись.m4a.m4a)."""
    name = path.name
    suffix = path.suffix
    if suffix and name.lower().endswith((suffix + suffix).lower()):
        return name[:-len(suffix)]
    return name


def _assign_stems(items: list) -> None:
    used: set = set()
    for it in items:
        src = it["src"]
        base = _safe(src.stem) or "file"
        # Если исходное имя уже содержит расширение перед настоящим расширением,
        # убираем только точное повторение, не затрагивая обычные имена.
        if src.suffix and base.lower().endswith(src.suffix.lower()):
            base = base[:-len(src.suffix)].rstrip(" .") or "file"
        stem, n = base, 2
        while stem.lower() in used:
            stem, n = f"{base}_{n}", n + 1
        used.add(stem.lower())
        it["stem"] = stem


def _merged_stem(items: list) -> str:
    names = [_safe(it["src"].stem) for it in items]
    s = f"{names[0]}_и_{names[1]}" if len(items) == 2 else f"{names[0]}_и_ещё_{len(items) - 1}"
    return s[:90].rstrip(" .")


def _patch_doc(js: Path, md: Path, source: str, parts: list | None = None) -> None:
    """Возвращает в документ имена исходных файлов (скрипт видит только временный WAV) и границы частей."""
    try:
        data = json.loads(js.read_text(encoding="utf-8"))
        data["source"] = source
        if parts:
            data["parts"] = parts
        js.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        md.write_text(re.sub(r"(?m)^- Source: .*$", lambda m: f"- Source: `{source}`",
                             md.read_text(encoding="utf-8"), count=1), encoding="utf-8")
    except (OSError, ValueError):
        pass


# ------------------------------------------------------------------ основная работа
def _job(root: Path, items: list, fmt: str, merge_stem, results_dir: Path, log, result: dict) -> bool:
    """items: [{'src', 'track', 'stem'}]. merge_stem — имя общего отчёта или None (каждый файл отдельно)."""
    exts = {e.lower() for e in core.read_config(root).get("audio_extensions", ALL_EXTS)}
    inbox = root / "audio_inbox"
    hold = inbox / "_hold"          # скрипт обрабатывает только файлы прямо в audio_inbox
    work = root / "_work"
    inbox.mkdir(exist_ok=True)
    core.clear_stale_lock()
    env = core.build_env()
    staged: list = []
    moved: list = []
    prepared: list = []             # элементы, для которых подготовлен звук
    parts: list = []
    rc = -1
    try:
        hold.mkdir(exist_ok=True)
        for p in list(inbox.iterdir()):               # всё из inbox убираем в сторону (в т.ч. выбранные оттуда файлы)
            if p.is_file() and p.suffix.lower() in exts:
                for it in items:
                    if it["src"].parent.resolve() == inbox.resolve() and it["src"].name == p.name:
                        it["src"] = hold / p.name
                shutil.move(str(p), str(hold / p.name))
                moved.append(p.name)

        total = len(items)
        if merge_stem:
            work.mkdir(exist_ok=True)
            wavs = []
            for i, it in enumerate(items, 1):
                log(f"[{i}/{total}] Извлекаю звук: {it['src'].name}")
                w = work / f"part{i}.wav"
                if not extract_voice(it["src"], w, it["track"], log, env):
                    log(f"Не удалось извлечь звук из {it['src'].name} — объединение отменено.")
                    return False
                wavs.append(w)
            merged = inbox / f"{merge_stem}.wav"
            log("Склеиваю файлы в одну запись...")
            offsets = merge_wavs(wavs, merged)
            parts = [{"name": it["src"].name, "start": off} for it, off in zip(items, offsets)]
            staged.append(merged)
            prepared.append({"stem": merge_stem, "source": " + ".join(it["src"].name for it in items), "parts": parts})
        else:
            for i, it in enumerate(items, 1):
                src = it["src"]
                is_video = src.suffix.lower() in VIDEO_EXTS
                if is_video or it["track"] is not None:
                    dest = inbox / f"{it['stem']}.wav"
                    log(f"[{i}/{total}] Извлекаю голос из видео: {src.name}")
                    if not extract_voice(src, dest, it["track"], log, env):
                        log(f"Не удалось извлечь звук из {src.name} — файл пропущен.")
                        result.setdefault("failed", []).append(src.name)
                        continue
                else:
                    dest = inbox / f"{it['stem']}{src.suffix}"
                    log(f"[{i}/{total}] Копирую {src.name} в audio_inbox...")
                    shutil.copy2(src, dest)
                staged.append(dest)
                prepared.append({"stem": it["stem"], "source": src.name if (is_video or it["track"] is not None) else None,
                                 "parts": None})
        if not staged:
            return False
        log("\nПри первом запуске скачиваются модели Whisper и pyannote — это может занять время.")
        log("Распознавание на CPU идёт медленно (иногда дольше длины записи). Окно можно свернуть.\n")
        cfg_now = core.read_config(root)
        quality_now = str(cfg_now.get("quality_mode", "balanced")).lower()
        requested_model = str(cfg_now.get("model", "large-v3")).strip()
        # Fast mode prefers local Medium if present; balanced preserves the configured model;
        # accurate mode prefers local Large-v3. Never download a missing alternate checkpoint.
        if quality_now == "fast":
            candidate = core.whisper_model_path(root, "medium")
            if candidate:
                requested_model = "medium"
            else:
                candidate = core.whisper_model_path(root, requested_model)
                log("Локальная Medium не найдена; использую выбранную локальную модель без скачивания.")
        elif quality_now == "accurate":
            candidate = core.whisper_model_path(root, "large-v3")
            if candidate:
                requested_model = "large-v3"
            else:
                candidate = core.whisper_model_path(root, requested_model)
                log("Локальная Large-v3 не найдена; использую выбранную локальную модель.")
        else:
            candidate = core.whisper_model_path(root, requested_model)
        if not candidate:
            raise RuntimeError("Не удалось определить путь к локальной Whisper-модели. Проверьте выбранную папку.")
        log(f"Модель: {requested_model}; локальный каталог: {candidate}")
        rc = core.run_stream([core.venv_python(root), "-X", "utf8", "-u", "transcribe_new_audio.py",
                              "--keep-audio-in-inbox", "--model", requested_model,
                              "--model-path", str(candidate)], log, cwd=root)
        if rc != 0:
            # Native CTranslate2 failures can terminate Python before a traceback is emitted.
            log(f"ОШИБКА: процесс Whisper завершился с кодом {rc} (0x{rc & 0xFFFFFFFF:08X}).")
            log("Полный журнал Python находится в папке проекта: logs.")
    finally:
        for p in staged:
            try:
                p.unlink()
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        for name in moved:
            try:
                shutil.move(str(hold / name), str(inbox / name))
            except OSError:
                pass
        try:
            hold.rmdir()
        except OSError:
            pass

    reports = result.setdefault("reports", [])
    for pr in prepared:
        md = root / "transcripts" / f"{pr['stem']}.md"
        js = root / "transcripts" / f"{pr['stem']}.json"
        if not md.exists() or not js.exists():
            log(f"Расшифровка «{pr['stem']}» не создана — смотрите ошибки выше.")
            result.setdefault("failed", []).append(pr["stem"])
            continue
        if pr["source"]:
            _patch_doc(js, md, pr["source"], pr["parts"])
        rep = {"name": pr["stem"], "diar": _diar_status(md)}
        target = _result_file(results_dir, pr["stem"], fmt)
        log(f"Расшифровка готова. Сохраняю в: {target.parent}")
        try:
            rep["out"] = export(js, fmt, target)
            # Always provide all requested interchange formats in the result folder.
            structured = target.parent / (target.stem + ".transcript.json")
            shutil.copy2(js, structured)
            doc = load(js)
            for extra_fmt, writer in (("txt", write_txt), ("srt", write_srt), ("docx", write_docx)):
                extra_path = target.parent / (target.stem + "." + extra_fmt)
                if extra_fmt != fmt:
                    writer(doc, extra_path)
            rep["json"] = structured
            log(f"Сохранены TXT, SRT и DOCX; основной формат: {fmt.upper()}")
        except Exception as e:  # noqa: BLE001
            rep["export_error"] = str(e)
            log(f"Не удалось сохранить в {fmt.upper()}: {e}")
        finally:
            _clean_intermediates(root / "transcripts", pr["stem"])
        reports.append(rep)
    return rc == 0 and bool(reports)


# ------------------------------------------------------------------ кнопка «Запуск»
def start(master, on_done, results_dir: Path | str | None = None):
    if not core.is_installed():
        messagebox.showwarning("Запуск", "Сначала выполните «Установку» и «Настройку».", parent=master)
        return
    root = core.project_dir()
    if results_dir is None:
        settings = core.load_settings()
        results_dir = Path(settings.get("results_dir") or (Path.home() / "Documents" / "AudioTranscriber Results"))
    results_dir = Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    cfg = core.read_config(root)
    have = {e.lower() for e in cfg.get("audio_extensions", [])}
    exts = sorted(have | set(ALL_EXTS))
    if have != set(exts):                                       # скрипт ищет файлы именно по этому списку
        try:
            core.update_config(root, {"audio_extensions": exts})
        except OSError:
            pass

    paths = filedialog.askopenfilenames(
        parent=master, title="Выберите один или несколько файлов (аудио или видео)",
        filetypes=[("Аудио и видео", _masks(exts)), ("Видео", _masks(VIDEO_EXTS)),
                   ("Аудио", _masks(AUDIO_EXTS)), ("Все файлы", "*.*")])
    if not paths:
        return
    if isinstance(paths, str):
        paths = master.tk.splitlist(paths)
    srcs = sorted({Path(p) for p in paths}, key=_natural_key)
    bad = [s.name for s in srcs if s.suffix.lower() not in exts]
    if bad:
        messagebox.showerror("Запуск", "Формат не поддерживается: " + ", ".join(bad) + "\n\n"
                             f"Аудио: {' '.join(AUDIO_EXTS)}\nВидео: {' '.join(VIDEO_EXTS)}",
                             parent=master)
        return

    items, no_audio = [], []
    for s in srcs:
        track = None
        if s.suffix.lower() in VIDEO_EXTS:
            tracks = probe(s, core.build_env())
            if tracks is not None and not tracks:
                no_audio.append(s.name)
                continue
            if tracks and len(tracks) > 1:
                track = _ask_track(master, tracks, s.name)
                if track is None:
                    return
        items.append({"src": s, "track": track})
    if no_audio:
        messagebox.showwarning("Запуск", "В этих видео нет звуковой дорожки, они пропущены:\n" + "\n".join(no_audio),
                               parent=master)
    if not items:
        return

    opts = _ask_options(master, items, cfg)
    if not opts:
        return
    items, fmt, merge = opts["items"], opts["fmt"], opts["merge"]
    try:                                                         # запоминаем выбор на следующий раз
        core.update_config(root, {"output_format": fmt, "language_mode": opts["lang"], "multi_file_mode": opts["mode"],
                                  "diarization": opts["diar"], "num_speakers": opts["speakers"],
                                  "model": opts["model"], "audio_enhancement": opts["enhance"], "retry_uncertain": opts["retry"],
                                  **LANG_CONFIG[opts["lang"]]})
    except OSError:
        pass

    _assign_stems(items)
    merge_stem = _merged_stem(items) if merge else None
    tdir = root / "transcripts"
    check = [merge_stem] if merge_stem else [it["stem"] for it in items]
    dup = [s for s in check if (tdir / f"{s}.json").exists() or (tdir / f"{s}.md").exists()]
    if dup:
        if messagebox.askyesno("Запуск", "Расшифровки уже есть:\n" + "\n".join(dup) +
                               "\n\nСделать заново (старые будут заменены)?\n«Нет» — просто сохранить готовые в выбранном формате.",
                               parent=master):
            for s in dup:
                for ext in (".md", ".json", ".srt"):
                    try:
                        (tdir / f"{s}{ext}").unlink()
                    except OSError:
                        pass
        else:
            outs = []
            for s in dup:
                try:
                    target = _result_file(results_dir, s, fmt)
                    js_existing = tdir / f"{s}.json"
                    outs.append(export(js_existing, fmt, target))
                    doc_existing = load(js_existing)
                    shutil.copy2(js_existing, target.parent / (target.stem + ".transcript.json"))
                    for ef, wr in (("txt",write_txt),("srt",write_srt),("docx",write_docx)):
                        if ef != fmt: wr(doc_existing, target.parent / (target.stem + "." + ef))
                    _clean_intermediates(tdir, s)
                except Exception as e:  # noqa: BLE001
                    messagebox.showerror("Запуск", f"Не удалось сохранить «{s}» в {fmt.upper()}: {e}", parent=master)
            _open_many(outs)
            if merge_stem:
                return
            items = [it for it in items if it["stem"] not in dup]
            if not items:
                return

    result: dict = {}

    def done(ok):
        on_done()
        reports = result.get("reports", [])
        if not reports:
            messagebox.showerror("Запуск", "Транскрибация не завершилась. Подробности — в журнале.", parent=master)
            return
        outs = [r["out"] for r in reports if "out" in r]
        _open_many(outs)
        if reports and messagebox.askyesno("Редактор расшифровки", "Открыть редактор готовой расшифровки?", parent=master):
            first = reports[0]
            if first.get("json"):
                audio_candidate = root / "audio_done" / str(json.loads(Path(first["json"]).read_text(encoding="utf-8")).get("source", ""))
                open_transcript_editor(first["json"], audio_candidate if audio_candidate.exists() else None, parent=master)
        for r in reports:
            if "out" not in r:
                messagebox.showerror("Формат не сохранён",
                                     f"Не удалось создать {fmt.upper()} для «{r['name']}»: "
                                     f"{r.get('export_error', '')[:300]}", parent=master)
        if result.get("failed"):
            messagebox.showwarning("Часть файлов не обработана", "Не удалось обработать:\n" + "\n".join(result["failed"]),
                                   parent=master)
        bad_diar = [r["name"] for r in reports if r["diar"].startswith("failed") or r["diar"] == "pending"]
        if bad_diar:
            messagebox.showwarning(
                "Спикеры не размечены",
                "Текст готов, но определить спикеров не удалось для:\n" + "\n".join(bad_diar) +
                "\n\nПроверьте токен и принятие условий моделей (кнопка «Настройка»).", parent=master)

    title = f"Транскрибация: {_display_source_name(items[0]['src'])}" if len(items) == 1 else f"Транскрибация: {len(items)} файла(ов)"
    TaskWindow(master, title, lambda log: _job(root, items, fmt, merge_stem, results_dir, log, result), done)
