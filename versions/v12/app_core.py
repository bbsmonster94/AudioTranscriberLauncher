# -*- coding: utf-8 -*-
"""Общие функции лаунчера: пути, настройки, Python, FFmpeg, PATH, запуск команд, Hugging Face."""
from __future__ import annotations

import base64
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path

import winreg

FFMPEG_VERSION = "5.1.0"
FFMPEG_ZIP = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-5.1.2-essentials_build.zip"

APPDATA = Path(os.environ.get("APPDATA", str(Path.home()))) / "AudioTranscriberLauncher"
SETTINGS_FILE = APPDATA / "settings.json"
DEFAULT_DIR = Path.home() / "AudioTranscriber"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UA = {"User-Agent": "AudioTranscriberLauncher"}




def system_profile() -> dict:
    """Сведения о Windows/Python для диагностики и повторной настройки."""
    import platform
    import struct
    return {
        "system": platform.system(), "release": platform.release(),
        "version": platform.version(), "machine": platform.machine(),
        "python": platform.python_version(), "python_bits": struct.calcsize("P") * 8,
        "frozen": bool(getattr(sys, "frozen", False)), "base": str(BASE),
    }


def refresh_system_profile() -> dict:
    """Сохраняет профиль ОС после обновления/смены системы."""
    profile = system_profile()
    settings = load_settings()
    settings["last_system_profile"] = profile
    save_settings(settings)
    return profile

# ---------- настройки лаунчера ----------
def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    APPDATA.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _selected_component_dir(setting_key: str, legacy_fallback: bool = True) -> Path | None:
    settings = load_settings()
    value = settings.get(setting_key)
    if not value and legacy_fallback:
        value = settings.get("search_dir")
    path = Path(value).expanduser() if value else None
    return path if path and path.is_dir() else None


def selected_files_dir() -> Path | None:
    """Совместимость со старыми настройками: общая папка локальных компонентов."""
    return _selected_component_dir("search_dir", legacy_fallback=False)


def selected_wheels_dir() -> Path | None:
    return _selected_component_dir("wheels_dir")


def selected_ffmpeg_source_dir() -> Path | None:
    return _selected_component_dir("ffmpeg_source_dir")


def selected_ffmpeg_exe() -> Path | None:
    """Путь к ffmpeg.exe, явно выбранному пользователем."""
    value = load_settings().get("ffmpeg_exe_path")
    path = Path(value).expanduser() if value else None
    return path if path and path.is_file() and path.name.lower() == "ffmpeg.exe" else None


def configure_ffmpeg_path() -> str | None:
    """Adds explicitly selected/system FFmpeg to this process PATH."""
    candidates = []
    chosen = selected_ffmpeg_exe()
    if chosen:
        candidates.append(str(chosen.parent))
    system = shutil.which("ffmpeg")
    if system:
        candidates.append(str(Path(system).resolve().parent))
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for candidate in candidates:
        if not any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(candidate))
                   for p in parts):
            parts.insert(0, candidate)
    os.environ["PATH"] = os.pathsep.join(parts)
    return candidates[0] if candidates else None


def selected_models_source_dir() -> Path | None:
    return _selected_component_dir("models_source_dir")


def find_local_wheel_dirs() -> list[Path]:
    """Возвращает каталоги выбранного источника с локальными Python wheels."""
    base = selected_wheels_dir()
    if not base:
        return []
    found = []
    ignored = {".venv", "venv", "site-packages", "__pycache__", "node_modules"}
    for current, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ignored]
        if any(name.lower().endswith(".whl") for name in files):
            found.append(Path(current))
    return found


BASE = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
PORTABLE_PY = BASE / "python" / "python.exe"


def is_portable() -> bool:
    """Портативная сборка: рядом с программой лежит готовый python\\ с библиотеками."""
    return PORTABLE_PY.exists()


def project_dir() -> Path:
    if is_portable():
        return BASE / "app"
    return Path(load_settings().get("install_dir", str(DEFAULT_DIR)))


def venv_python(root: Path) -> Path:
    if is_portable():
        return PORTABLE_PY
    return root / ".venv" / "Scripts" / "python.exe"


def is_installed() -> bool:
    root = project_dir()
    return (root / "transcribe_new_audio.py").exists() and venv_python(root).exists()


def ffmpeg_dir() -> Path:
    selected = selected_ffmpeg_exe()
    if selected:
        return selected.parent
    return (BASE / "ffmpeg" / "bin") if is_portable() else (project_dir() / "ffmpeg" / "bin")


def ensure_portable_ready() -> None:
    if not is_portable():
        return
    root = project_dir()
    for d in ("audio_inbox", "audio_done", "transcripts", "summaries", "logs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    cfg, ex = root / "config.json", root / "config.example.json"
    if not cfg.exists() and ex.exists():
        shutil.copy(ex, cfg)


def get_hf_token():
    if is_portable():
        try:
            return (project_dir() / "hf_token.txt").read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return get_user_env("HF_TOKEN")


def save_hf_token(token: str) -> None:
    if is_portable():
        (project_dir() / "hf_token.txt").write_text(token, encoding="utf-8")
    else:
        set_user_env("HF_TOKEN", token)


def read_config(root: Path) -> dict:
    """Читает настройки без скрытой подмены выбранной пользователем модели."""
    p = root / "config.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def set_config_value(root: Path, key: str, value) -> None:
    cfg = read_config(root)
    cfg[key] = value
    (root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def update_config(root: Path, values: dict) -> None:
    cfg = read_config(root)
    cfg.update(values)
    (root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- переменные среды Windows (реестр) ----------
def get_user_env(name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _broadcast_env_change() -> None:
    try:
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 0x2, 5000, None)
    except Exception:
        pass


def set_user_env(name: str, value: str, expand: bool = False) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_EXPAND_SZ if expand else winreg.REG_SZ, value)
    _broadcast_env_change()


def add_to_user_path(folder: str) -> bool:
    """Добавляет папку в пользовательский PATH. True — если добавили, False — уже было."""
    current = get_user_env("Path") or ""
    parts = [p for p in current.split(";") if p]
    norm = lambda s: os.path.normcase(s.rstrip("\\/"))
    if any(norm(p) == norm(folder) for p in parts):
        return False
    parts.append(folder)
    set_user_env("Path", ";".join(parts), expand=True)
    return True


def refresh_path() -> None:
    """Подтягивает актуальный системный+пользовательский PATH в текущий процесс."""
    parts = []
    for hive, sub in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(hive, sub) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    parts.append(os.environ.get("PATH", ""))
    os.environ["PATH"] = ";".join(p for p in parts if p)


def build_env() -> dict:
    refresh_path()
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    token = get_hf_token()
    if token:
        env["HF_TOKEN"] = token
    ff = ffmpeg_dir()
    if ff.exists():
        env["PATH"] = str(ff) + ";" + env["PATH"]
    if is_portable():
        env["HF_HOME"] = str(BASE / "hf_cache")      # модели хранятся рядом с программой
        env["PATH"] = str(BASE / "python") + ";" + env["PATH"]
    return env


# ---------- запуск команд ----------
_current = None


def run_stream(cmd, log, cwd=None, env=None) -> int:
    """Запускает команду без окна и построчно отдаёт вывод в log(). Возвращает код возврата."""
    global _current
    log("> " + " ".join(str(c) for c in cmd))
    try:
        p = subprocess.Popen(
            [str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env or build_env(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except OSError as e:
        log(f"Не удалось запустить команду: {e}")
        return -1
    _current = p
    try:
        for raw in iter(p.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                log(line)
        return p.wait()
    finally:
        _current = None


def kill_current() -> None:
    p = _current
    if p is not None and p.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], creationflags=NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------- скачивание ----------
def download(url: str, dest: Path, log, label: str) -> Path:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            mark = (got * 10 // total) if total else (got >> 20) // 25
            if mark != last:
                last = mark
                log(f"{label}: {got * 100 // total}%" if total else f"{label}: {got >> 20} МБ")
    return dest


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxH+mhVIb?@^PZLl^1#2IjADbdu(BWJZ-iY!sPERwS9jHVFGpl27}82|z>JG)+Ql`gTBlo%_HlgdLX<?>5j@(_v=Es_$+Du2Q3FZfGx&gpKTahchbqdbIF+5ynF)2Gk9Pq)T#IAxAAo~5&xI}Y=wQ5dJp4T3OrQ$GxnMnipzcOy4WxO)G25(esd67KH$!LE7@6ZI5l)swwh>QAz_*)WR35l^z3$x-&0@@X{oCt1_fpYp~SA@$tU9ZlRM;YkK+;`yVrnHOa>Ikr>P)VnB++;nf^4^`o9cohZdQ3Uf)-#3DzM&r)T&OO$nIwoKW;Bp+xj(HMJ4!CLAfD|624S?UqZf!qEc$}K;CQH)T#MYL@YX4ner=OmFym-F&;`B4Nc(!<O`YU+(YVmmS&EoOtN2mAM;#>T1`U!quix;OK!t0~OQ)u*{k;X?|_TBznV2iI8kD!;QiwDr<b9Q4!>&C9TBi>|C^pP0pYbgH;{(A;>77y7d495PhjVsPfD1eWT0kjv3=cgYcENtv1DUY4`o}WZKwi-B?!`*mt1en8S_9S$@#3XdEOU%%EG!U7t=cN2FHF+=!J%FfZ%+hh|YAf+~4NLUrk7bwkE>BHkZ|v~Ei$Xt04XfKwQw$TE2M2x}27Tkkb!Th)+U=d2+xLtC0D|iwy66|053B}19Pub+Tl52D-$i5v;RkM)y?JY^-R{r;5t5f6l;VsP!My3Fqdo5348|OYV#IIz5uf-0;PyRH@tx4)lf3V(SK8~1#?9?FcYX@+Dde~_&kr3x7>0*N<KCT(?Yo<IZr;9kSF4i7Zjg*(KS~p$acyUNtJ2&H18y{K?YyNo13rcNn>*XrZ@%T+-ne%|E7O+*+HJnADiGx>o<!v1v**Vq(6t(_r2rc87}k2UZ!{XtJ3H65ZaJG9n>V()47s$Q&Z0>P8MrXVCyhqquX7Hjzw9pGodRcxwM|ktPP=Rjbd=HuSUvp}si%u8ENVyG-RCiVV83MBfD0G~f2epK#$M886F*6dr8=whO&YU_BQ>diYry{e;lBW<0z>{0{sPl}wfN@rbB0WO`YCeD;!9u-V6X?kLSF!rJc5spp$75_!@|WwVw%rS{{dNupdrM2NG@_hC5RghkB=ELkR#T}v{>s6fl!!V6UEd(U}^5BdrVtiJB)Z>8nJ=1sNpP-o@|^m&uF}>^Q$=)oOgk}8|}uf$JvDMx}zfo@VK){%HH9gKLeo|vUHELJ%4wPCuz$ajb<@clgrG2B}V(iYPRg}ZO$W5GDnObMiYPJr@#+EYbv^%5|51bLVv{B6o(xi(Eu|LthSN`$jkt*5C+r)CTWN+KxEiZ?nfY=C*hm}sj^-#D=kd8FB>Br8WT`*ymfHd$ZF`woX393g`6TBd9!JhAP|V%1Qn>8jC{X$-JK*r<$eH*n)cSM3i1tsR|G%dsl=vfd@yq-etP5}KsXtJ$doUsF8G`WdoGX;atgGeq3f&195jYAgSv6*`T<nF7tdDK1!)0Fdg!EkpzZd;i3e?39lKrM23N;Hq6G2j#z#=MKd7(i`EKn0g3OCT-);L<(Ex^@#R0aH#E+UAxN#bp2?riP<|R%cMu3%;GD4KWLQdU7RKQe6HIZs$4~l^j)mL`u61#k*E$1|qg<0vED8yP<WSykc!CF=#!5$mOd)@ZBchWtc%HM>34LO@6PM!ZBGnyvl<}JM@D1et)r`<m1{F}#9c(|M+Vhk+e2r@?90=z`>ty_|9gcB6jeN;tK)BzU))1ifm3IyIVP9KLcmI9#CaOo>n$(k606CL6NbT{|Rh?+*&kW{h_>>iV%LxB_7enMcvs~dRmp3KH$|1cXDn&l%{a*6=K0mt<Yow<8p3P8|K?2=xkso_I6lWSxr+hACX_Do|uo<<x6wV#kO$VHblxosZDVQd=LuVY2_s@<^<(UyEf2Ib-jXeiJ@He3Aj>1U{fz`jF`^s%e}R_4cKRXzc$@)NZ6puz*tZ_hxVp{4l9mePmN<@yO{cV+=n@0J)?K#1_g{DYYvbB_&YD9=;C<_z!zXhG=--B3ScRHoC&3EU}axXiAY?kD(c3Z(W78_*?(2Agg)2@`IPJ@EmG2#1+*BKwo#X6ivfU*Qe}Y3qpo`i8K{^F^@mvpd4l4pnhudIk<@)B8a{KY;8BKM*R05N<RZnq7^ZDwwQ6Lth?07>A~@DX0KV?X?8;W#`KNjbDJK3qqU>beqFu=QBYQKN}}^ne2ELm@vzx(5$^&j!QFEtGek<CfvI%-e}2C=WBEXB*$&R2cV-k`zzKyye|Kt(rh1Y0y5g2%dd6yDVON4QFb*HK?+htf8t9pdp?0D@NR(WJ_kqQDLOaW02Ywxe}Fgf9*Bi-p0KNShn;?cBr04Hu$=_u8r9+64Sc|G;!fD6B2f1Bo9nN=_S*XT6?S;#6-FMEpy?t!f*BAPaA{8OpZ*3voPKB*M=5cEE<V)KOO}@!SqQd_E(E_f*$NSt%K^hMcE}Hb`9K5EtOuYj4>%gOe6+_#6Yd7H=yevxKCA-NdT-+=0L~N?d%|G);SBu{8~Ral1sQS}h7&1ch26B=gwR~7@+=h>pT)tdUvCvFr)Y7diji~DhaN%rCemxG!Ys;>AJObY$E-K*{jl8xVXR)Rw%bj2JWjo!7mRzY^;e;A<^^Fq?cMCPI#;{*Zo}8^tvegNPDgo}X9|yu&q-X2;j0AoEKxG*y7(K7rcTniGU3Yv3ymVsB4x>U5ChoS3ukFht9EVcC)@Adx<y4WhF*00=It#@7X@Nmn;(L<O{Aie-@sZ)O|+|>#Qz0nZ?IQhsh0>s<Za+GF^#mC8-cCQJx!lz)FlSdg;?f`lfXJ0RaM{IjRW|t8*A(WMS8D;%YZUB;}W8sF34bXhz>`&lvR_Q1>mmln+0jQbC=|1SGfPn`QC}ZxK3wau$!4TS~TZ?9XEAuPLHAx9II&Wh=sxA=ym3WJRwevIXN4`Qw8`ziyq*-fDypLNHfO9fq-6P4#vpPjE(n`i%3e$kRGdYgLElCz?HchKk7Z=Prp5|XHi7P%|-F0(;cX;=)Kh$P@kaW4f_W_{_}_bsd-n_)kSct?4`h({igkT_Xj^7SO776=_tT!8<>3?tC~OV^%wutTKxCoqm9<zWKCJ2tv)a5L}Vd~a|-1qtZ<MzGFpJb6MzxoF|$ZzkU|=z<Vrd*45rJi%*C{%X)tmpdN@Kk!OEu5r5#mvM88;UWJ_6SrMa}gvOY#Tl}trA3U$FbhIgoj9-CQU|Ew|Ey2A2B31H@(USeW0_Rz=3U1k!OMS+-N)-EgMfW2bfI-_#&d#R{J5b_z=u1_%j`3YF7_d!>qmHJ#nF;DN4Y4Aiv8(Jb}3T-Kp`HVVww0J^hgft+a2#n$`@X1B7ObX0A)F@`)3vR5pyoH>5mn4ir@Z<=5wh14BJ0ZJJK@btuFu~v(h0zgc&yWQ?1=`xTq(Gwj`ErzLNh>ZQu?B$!1RINg*O67hrGikHYF|M4H@T%m3s80nz*4eHMwqeq0}cTd9s`zf(H>)Og|&FR_!|E_6ZRDjN5SL8bNG1*!2Jfh7cplUSNlf_k3T6}fln8YHS5f(F}QDqF2-9V*1_fmH9|<vu-eR=LysT$Bd)mf0=wqByFr+w{-_I5WCYw#(I*#WJD8XEP>f7~Sk}SO@h2V-dE^fLiJ$tM#z_I6?DnQz)!i~mJW8`JG_@W@<b@*F<mD&?oUF_lh0|z;F{q;myk%X&WRtL#(5VjhTJpL!pzM@Urvg!eA{(`v2mq0r;>bCapm7`r&2Nn8IH-VT!F~|VK|)l~yrf%fW&b?%15<kA8Gx2mkWsa>E`<3;(aa#ZrB~Ha2Mv_g%0?*)r7^foLwB@~K|w!AuNpYAdeT}ED>CqcF)nj?T~y0oDm77(6zv~qpa$z!FjKK~Hnp`vvi8y1cMrhYafcHQt2+17(H>GhIGM}WQ2SSppJoP>)i_@Zz?5pT)Qa<fvz*nY+-5ifmcqsPV8-L40=wyqCS|7TQ3e-AE||j3KF4h*Vh_@Q8P99mc2={VkZKUNf{L0H4b$~C&>qD!T@S%~MbWO1Lp`SNiBN+K;!N|1s+D+;m;~(t(7pso3Y7RZ$nG&n29W;+bzYD>It=>mOVx4D1!Sd2AgOmYL+e=TEg`UKqa1U+GqKuS;+xk|otP1lUG1h`C7_|&nnqD~`vFj%JCTuV>0*?;nNn0vtoF_AoA;cpJ9l>ObTipX9BgKwS++wFEXQf)@LE+nDf^-mQa>Xi<U(q`L<tlpgv7)tK(}Uh#u#iyxT++@S~b*HXNeRCyTgU|<xX(nj?{2P7-%zf%BLYZVMPrsMu_AVD$H!z?y5jzkN!$QFmZ$3vLy|lX6`P}EodLWgV{h&CKfh@!-k3jUn@IEfG5+SeVJJr>U+*|u*{yH&L$~{DI5;@trB(7%hfiF7#HOp_9iV6JrD*iJ6hUo>K>uc0iT1yLtt=*Qy-kv?d_i`8_)(P1$U=g64fsyvOly}(iY6)CmYvPxE6Fs3NsHulqRS{$P)z{#!XqMLQo>Y!RC7$7;2bswUKuK<iG=L<<-p-i?cY5n59C!*0Q@?VySeJAUKR=OfTc$>#u11TgUb|gy^8Ca;kunOV?PXcdPM69p5D_%*?gKve}zDvLyy3j=k6GLYU~=`@sxZhW2q4qvU)2Ff+SGr59&fCmQ!*BD+c1zlEve2eUxP$Ra(W=rAUd&ifm3cS^yZihRyWV4+{trE^XKJq_ntm&npf`pk-;)2n)?=#b|dXi1L<FL%`uaJ{2a^*qEWdX!=Y<WQ8>gd3&QcSHrl!rl#|7+A@7JxemDyeCSn`-2(*lvfgBD5uv#=lw%9Fzr<xqEN~!*a>){DT>5I>{(^Cvmx`!`3MK#Sq{<C%}sDX!lAWlC}oM~wQ_Bh;nI{(7olH9wz2#`wlH83OBTPUe2Is&F(90Ixq0;hv!HTc^6}!^)88(hHQDLk!N+e!niTr7kD2r+@f&%F!nLP)sfmk`yWc5U>IG$AeMG+V*Z8;K&~_Q_Ab?{^70_J;hxznVaH>x~Vg&Y=0z#^Q2~z;*M-;huC?=3$Oz>yFOl-)Z;xRK0HPz9rG%qL?Y>Yy;&O4TTPP$gAUD9fxef>l3Wr84KrpHqe&OlL=h-jB(lwqk_&C)Rvy<#?t>XSM`RYskVq>;w1XoFv@y8SOPcH-c!EE?Y95YZ!T09%XhmBREdzbx=m2<qMg^Gk$vb>FgxLFFS#>AAuhtGF@uFa{uU#9AsxY|q7L5_?G><0YwNnHg{nqN`)CU$pER?U3)QfzC%2LEb4id5E`cjVd_ScW=cs>?n*%CW!Tagk$q2DJ4R4lYzf6oAB*0y^h<$@}nNLvXs^?sOt;t8Xx1P`T@_qa@yh-X?_GRnkF%4Wu;8g756{2-f(kzMER|t&!mOHy-S&K4_H(&9A$n{n8(gNF`gudW1%Y~z?qq-las`F*%*>RRYS9DC|004MhyeirO}`lS>2Upih-s^t(!tN$?J^rdX#|?0w$mVSQHBDMTbL46%F!1t+n($QO%0*aE%PRR;KyhT7trIC_)5By*2wX?#^LtTh%GOI$C|{IDkQnnQc9#rIFGS3gqaMEC>xGB{Q*Uvx1^d^q8r|;&h~u#|y>`Zgcj{xh)e8=QgDr&TT9c+ILRghYG#nUL&=G`B6kkm=)GQ*=*YG4o=5*qX@b*<z|IQZ0sd=p5WL^>@3Z(SDZjofY_tIO)Xoor-S1j?5cb*1(a3Th!K!98jTCA^}qhdK!?7N@o5>&7dApE!}9c3wDThp&bX6+l!)B#vL#P@JjL&WY%g!|TTCS=BvE&n7^8)}4ff9wNgCdg)I%)Ux@@<>I(d)Z6<Ml)VX}a}pg{NojEa-}!!~cfoA2NYR|r7o4gEtfn?^?{ID<(4ETC`@ib8e7gxF0=8ZyIdSG)rmOoxt&5oz^oncFDdD1%#}tXbemD^Ed1Fh%ZZdCNQ=imcOlfraKMBZJW%U<=2v*bjQFgTzb)37GA3-%IyI!TLG&kDf372n6w!z$T@eV1fkY+jOolOwB$0Sl4?n!h}1q*fyg<$FV!*_`xh!Lv9Ts8zUFP*?0^>e@+?f)FLs(T;vPJ89fSvK@0G3I#(<ktOAVvU>71#jA_)D*ME5Bs@)cgB12s=_ikk%jOqtY67AR22I6pJDl}GalbldVe=3_8^;k|V_Re^WQd`pIwLDdGQ{*0(Z3QapE$`v3R*gcA<$lOxkbH8^es0U^dVeAYgyfcybU93j=ui<x`I}eJ>H;HhkJ5E@a3maCs&MNN6x%2b;|c&7Bf;X=jH!(@n#|BdEDwd@o6W4K4q@1>Y@GDO@}nlAhc{STSkkRdasFAZZBL|;>ZGzNC)cXQ($o(e5A&0;36MbBzPzk(JciO&b$45;&5Q``1F%>;;<l9=n+9#@K9u{1=yXxy)-!MkA1}THZwv(K>8~l}z95L@*%@khdY>}B$cuaeKIdn;SN8}V%7-EdnY{nLh8D|EjB{R&F|+Aqlhy?dh_b}9wJ$4YJ~mE275SP%O|WCF<q2E-?)2A9h90Usov?TgH45FIs1(eSA(aCRW=xJW+LmUy_^7%h%jj+_y}q2@j`M}iN#4%NPb6w5K=)`0wK@X<DJpL;DR!Y=V&aLGF3LFQIRv|&o=HplftJt`jZ!HJv4KcX1_6r+)YPoWI>ik|Y;frkRKpcP5c=&w$<7uZ(Wq5*S7biv2vxuXF1@ui;3w$7D(BuPsjqvxnH>siD6_RpseVBFN<XNly0>iHG<AkYB05jeE^~>$d#=!j*ls6o0u~c&^N~2o@&y?^BYm&$41kwFCngODAoKUwph83D!JDzLPSIun%T)UeZ}?FXra@GIwWTq2LiREyOi7T09S_DUo(CdRjz|dph@(d<BS6SZ-_q<qfoXp$&+&+ZZ=Zw6prmPh{Tz_=jXLhrWs5&x^a^AXGzCkBjtx=Lsj^QoP2%+LMf^(ST0A`cOdbfr2~gmHkfWV#!#U_DDbjw1h5^`OU~W+rN#4u4(OcoJt#SAE*2ddgcbsEt-B0^3$?})L*cAsCR#Ul1^j`Cnv@k)(;VTVn=#YtL`d)Mo=#xy;Qs%m{3cf#s{og362vSt$3}GOS*5UzXrGT2qk9L7#AMIUKAlQ^SC_{~yOam)jF#N4NB`@6P0pK-1i6}JejqA?6owv8PMG&}B`tDnA-Q0fb`o`v#s#eI^!%kOgM%BMcS^_$eeTXBk#hIv+uhL0xl=s?H0hzhrCvz}%;MFq?)zKxn*ey**f@^~re6s|zpVK{u!0ypstLR><p^6Sdfg~y-A*~k)X;mbEIyx!lb09A?nbTyXvXpF~6CP;B?I-4u&nKQUafe{V(Pq`4NRHnR6{5@paBDUibPG(@!mzB+$atbn4=_m-E#(vi9qj^SWA<3KdWKNdOFZMOxk_!7sC5wCBu#3k*c8V!RVghGd`#PNso=3wd(H`Y^LM4gkx!a<Jo-Me96I_hD3<<I#L(4N!6WqfAHs)6bnsGTt<eXJ$^S+=e;AO@6VD!s)6XEz`)M0t8kF7aA+Xmd6-=?`<K8BHu*Huv;bR#@NwB$Ck|9rEg80`759D?*+RyDw82dzcZm`Qu=(NQ;O|nYBOlS0dwQb=6JN+~>b_BMxnL-^xeBU4RiTVe$EssV`TQ3qEGbk81(90VNu%cm8hFR+;*DK+Hl0;ZB%S`zWdnhjm;g9Kf(F@8X{2KHoDa9{Hx&9Va>ld`be?+SsG-I}+cmka$;9H?yH6H`n2<DH;$sKf}*Bko86zXtJO}5XEdJ}g#^jwy9!BWKx<_ulzM?LBeeo~3vx(Gb64EE^`6H{y5!p5+6@-wxUA1zD6W#P;jus=enSj<fle>ce7byLL~yTv?Xxz_dkw=69g*$a2sa61i&U!-VKoT(Bpv)STb)inT*=y=$DVd1EqD@-7z%+5!Yw)vRWkrwEW)TQJ`S}kb(nVw(z087O>R)Tf3;N=r5CDTRWPU5CuLCUnj+T~75j3Iaz%}%L8^74||B(29;T3Uxvgcwi2<#1KP!%$$0H1cxbT-mLd8&(#wN}M)DMG>sUN7Q$PjsQLt<Ari-b;Oxe93?*V%{g>F2Qf8A<+yx&tcJ3NswTj1Al6<5+7_|ttPhC;G1Z)d;#o$p_($Mwwb<xOSemRaI?H>@!r^ir-Eul54o87_d_Z54T(=&Z_b(5sDVA9!&;k;L^CAMPdlIUhYS7275!8VucuNw$BTQdxhLRhke4W=tTgDG4c$sBUcPYk!@e5)&^vM47U#RscT8!Dy5B~HG+hA|Pf2QQS`zS$Sm99XamXNg1$=&!uZDULBEzE14IC$J*CUih&P{u4y0P0vMC)dR$7Q9OA!KCn|jp&9NG<dcOr0&#0$S)VgmnBQ$i`u2;+9q7Q3u|Adssi?th^Q5pU=}15IuTtEjN(zFl_aWyrBwo2p`*S)E6I6?MKsOG1pz~tv2{^ZBZfs~N@ebJ&r+}DD<z&Vd4<d~wd#sYz5yQ<U06B*@f1Jjk{J^mo@VlXg^ZFoXcyMvJ4>MA;>e{ehAPF$A4BG&%=_zuobl&LG5tnAzg9TgR0CXb3v8Z<sfazWxe^3&9}NFAl~3DCqM~~OohsEGMU$gUdIl8uU#h-Wcnx{NFZEH%B`WkUoXF!7T?5g<w^}WfM5rIdXSJ9W6&0PaQHk|%Xo3ci(XHD9)<}ga1E~*IZ0=6Q>8|l?GMQq!ml<cl2=jgKBA)Dmkt&Q^UE%8RW1|p*ImRf_)ZUH5S!8xB%slGQJp|v+b|eOG9wO%vL5Pb&fIy;InpDpGH`!9+(0xEWZ#hfyQ-nEn;4xd6p>|{(zX-w!=eT<(FT1kg)x<+uA&|%v)jDRuMSRpV<P8ooLNN8z*)#pRp-Xs`19p94Pd#Cl;k_qkR23Hp5u9;)MqQ|3$e1)Ht)U3dg@kc|iE3Kx+0dTHMvL7IXEE-&{_Sz;0R73|mTGRs+{I%a>==-8QYzGfSx}+63d=w+E?i*uvh>WFN`vz<s3O}kA!9DcyW4MX@4UC2Cj}9*ltddFFTdPB*6$OMJy5LVWB^DMeVue)ei>e5F$%X6Z40!}r%|K}{pK6v{Xhz3YEgT+jl3-D2s6Gh#+sugq4hGl<@*ja%#FlCK^<5q?Yp)rMz@Ajw5kfhP_KWy-(?510{cyP@B?{coC!(<CN-6rlKU9^mq`^T)vOPBUg4z31WRrNk~9AcZUxHNCS!-3fc&OTLp+$t?P&#~wAOoi{NOv%RW`D+Zcss)K7fiGTe`KTKxH6A-(X9spto|e@+1=Wu4uGOp-tc=<+Vw9QcsQ<@b#E&$h{=om=I@Ht8#hSF<^{mdb)_fjAJ~ha6l<U*d<C9{8|##Kv`x*_LT%TNmna7bHD63#oc{BisTI<Lq2i=C@nQSJ7podS$3mHZof2C+A~5A-JauAQ4yZoSyPcfT05S0Q_IquaO6IfyevXhufIhj4@@r255)=O8E1uV^SqTjTfA3V+yb8BqgCe{mfWbN<%^8MSUB2;cAhttr&DJjQ>wOBLpyhzn@^ZxMLi-r&!(p69phf;HK;e-WER6xv`WPv3;X|Q9#t{`&bafd;HDH&LrHI9Onl7Y{82vS8HtOx!g))Zzed-lmRUwQedRPp?N~wwZ`#O)uiP^MAd4IBNd7BQ(3>~uHWQSqAh&yfyQY4ELAzY7*z37SF9YCw)Ti~1lS!6SQ3-}~(Nf+!pi9z|KANJc;<s$&B}gL6<h9pctAt>(uHVSlWBKt`bzTe_<;UkuTx@7hYi>02K9??WNeUG4at<%O2+mEBN2}8!^hldv3btMbTn3Q_XE7AC(*Dz380q?Iw~6Q_mUb?rYyqLetWFpiI=hzjS25_b#97JR6uh+tlsKSf$!SM<xG)Y=4jP3|{Haf8L^RY5`4}aFZp0P)svQ2R(SWF-knO#~-gCS{{}e`$f#ULhUQwqkA*N;Fc^Qwdwp|qzSUzI?qK5m%8K^1j#`}Sv>;aXY4>f0Ax3d~HkzXzj+{n8|M)~cVg#$^Lq)e%gg#)hxs~k&OavHZVN0HTj_6*NM-PMWd3F&T>EVGJOtHyvj^Ee~r@D@1moGG*8>Y9iN<<~^c$A#=uv^Po7i|<-aD=tQ-q-|2XYD7&~WK0$Mr`^nUXO#@ljKYizwe!Vd!PJY$L;zX3K0XAo=}r*E)+$dy0@q|ExB&F!XTZCEIlOpHlo(RoN=8R+R~%VY3s<~JN(1Y<UpfR+Y@gjRrEd8tn8o0uW?2Xo=~=8>1z_owR{6~X1%D==q`ISxE}FhnX0{dghm|xOT?|)^PXWP?DJRTW``Oxb&1<dQSbJyfZdpN;pr~=ATE}9DlR}C3WGr7ZdF3Wf->lpZsolo5ityio#-6%#L&92F``bL8`U&2WQnT_auEIdb=+c%6cMs@(da@(*d%|l(pmcfh&VC0^*@$bS)iwV1Hj0P{&n(Dr4Sd8%K~`ZS-kqU@yiFyNkVG}x^*rp8%1xuyQWr4q@k!J(cEHh#!TgkJj;R9%_O8v6DR2<@&U6)XlVvw9pWS_n?!QuFYz&idf>)ssV*ujaAoGE}a309p2E-*y`Yj>?)YZeehb_90R^HRlql`hBb=PYv5Tx*6F0N3LibG>lyw+MYUO7e(>WNdhesr|9XCx^YN=^!%<mwLgIgeW6@^wFGWmK@N7rAR8JJYE`5(?fOX%^FIu^e-?^vd#juYCt(jW;P=t6pHNVx2I_bz63~Ja89$-*GnYY;D|QzZ5T9Ki#~gp5ME(vwiDlmVUWE>2p)-TySVe+Y*uQnRvSy-DGMS6n9e>J8I&0i=<PD1)~^u2*$<+Fx;MY>V62%@hm_$3UPbDyX-id!HKy3k@xWb{vfVbtYr7DH?k1k7#v|vsi`JiFx=GR;!P54O@>$YH?v#$!7-Zxl^`{BHGcy8v8VfZMH|UlCsfzK)~&>@3aZfm4gf`GKD*ZOGHLu$K^nhgo!HQmQHf3s-NYZ&ol&5REqkik&F$+u&2moO)J=QFnh6U<sy|_CCbc2~hHvWJV>$m^tbLsH`l^3i*c;-jsb*Xg2+WTx-AzGQOjQ$0yOAbe!t8`h;r9KkSYFs(lgwAX%6;fgNHrT)x%0kuc>*OQ8+dHk=(2UaS(m-4UkKl2o%RWhBnPTqL{z$xVaXL*GWAg0<kJ*aXIa(Tv?^PJ^%p>i3$pZ)==>{5-1;u^yZ7^&_3dkn9@R<Zj>KYr`K`6`Vp$5NEV+B!s*dg+iW(xgRs8e@YnLt#%esf(ez#PAP~LT=ud58y?NFM@qT}pJZ89@Rh}2%EDvuQ4zmoG`7sxCsqSAddG=m`2`_L|>(k;f?yKV|Kmh_IQ%u&{iFlY*~liakysn_7FHh8ck*q;Z1OPDDK^jEvd-SfDt*M*x3)`{%3?5)<E1*!Ej#Eq1hLan`*vT(n$R{I=rmQ10o^cv1^UGo1!P6Pj6J<`1=8R9r-T{w;uBqDwN?hzX8po~*f*dA8ne*l5IP`m', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

def deploy_payload(root: Path, log) -> bool:
    """Распаковывает встроенные файлы приложения в папку установки."""
    root.mkdir(parents=True, exist_ok=True)
    for name, packed in EMBEDDED_PAYLOAD.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zlib.decompress(base64.b85decode(packed)))
    for folder in ("audio_inbox", "audio_done", "transcripts", "summaries", "logs"):
        (root / folder).mkdir(exist_ok=True)
    log(f"Файлы проекта распакованы в {root}")
    return True

def diar_models_module(root: Path | None = None):
    """Подключает diar_models.py из папки проекта (тот же файл, что использует скрипт транскрибации)."""
    import importlib
    root = root or project_dir()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return importlib.import_module("diar_models")



# ---------- импорт заранее скачанных моделей ----------
MODEL_IMPORT_DIRNAME = "models_to_install"


def model_drop_dir() -> Path:
    """Папка рядом с лаунчером: сюда можно заранее положить скачанные модели."""
    return BASE / MODEL_IMPORT_DIRNAME


def _is_faster_whisper_model_dir(path: Path) -> tuple[bool, list[str]]:
    """Определяет модель по обязательным файлам, а не по имени каталога."""
    required = ("model.bin", "config.json", "tokenizer.json", "vocabulary.json")
    missing = [name for name in required if not (path / name).is_file()]
    # preprocessor_config.json не обязателен для всех корректных экспортов CTranslate2.
    return not missing, missing


def _find_faster_whisper_model_dirs(base: Path):
    """Ищет каталоги по содержимому файлов на любой глубине."""
    ignored = {".venv", "__pycache__", "site-packages", ".git"}
    try:
        for current, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d.lower() not in ignored]
            file_set = {f.lower() for f in files}
            has_vocab = bool({"vocabulary.json", "vocab.json"} & file_set)
            if {"model.bin", "config.json", "tokenizer.json"}.issubset(file_set) and has_vocab:
                yield Path(current)
    except OSError:
        return


def _iter_model_sources(root: Path):
    """Возвращает только реально выбранный пользователем источник моделей."""
    settings = load_settings()
    raw = settings.get("models_source_dir") or settings.get("search_dir")
    if raw:
        selected = Path(str(raw)).expanduser()
        try:
            selected = selected.resolve()
        except OSError:
            return
        if selected.is_dir():
            yield selected
        return
    fallback = root / "models_to_install"
    if fallback.is_dir():
        yield fallback


def import_local_models(root: Path, log=print) -> dict:
    """Импортирует модели из models_to_install и известных папок старых версий.

    Поддерживает папки faster-whisper-<имя> и файлы diarization:
    segmentation-3-0.onnx / wespeaker_en_voxceleb_resnet34_LM.onnx.
    Устанавливает только отсутствующие или неполные модели.
    """
    import_dirs = list(_iter_model_sources(root))
    target_models = root / "models"
    selected_source = selected_models_source_dir() or selected_files_dir()
    if selected_source:
        log(f"Фактический поиск Whisper-модели выполняется в выбранной папке: {selected_source}")
    else:
        log("Путь к папке моделей явно не задан; проверяется только models_to_install проекта.")
    target_models.mkdir(parents=True, exist_ok=True)
    copied = []
    skipped = []

    # Whisper не копируем: используется напрямую из выбранной пользователем папки.
    cfg = read_config(root)
    model_name = str(cfg.get("model", "medium")).strip()
    whisper_path = whisper_model_path(root, model_name)
    if whisper_path:
        detected_folder = whisper_path.name.lower().replace("_", "-")
        detected_models = {
            "faster-whisper-large-v3-turbo": "large-v3-turbo",
            "faster-whisper-large-v3": "large-v3",
            "faster-whisper-large-v2": "large-v2",
            "faster-whisper-medium": "medium",
            "faster-whisper-small": "small",
            "faster-whisper-base": "base",
            "faster-whisper-tiny": "tiny",
        }
        detected_name = detected_models.get(detected_folder)
        if detected_name and detected_name != model_name.lower():
            cfg["model"] = detected_name
            (root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"В выбранной папке фактически обнаружена модель {detected_name}; настройки обновлены по найденной модели.")
            model_name = detected_name
        log(f"Подтверждена модель по файлам (model.bin/config/tokenizer/vocabulary): {whisper_path}")
        log("Используется фактический путь из выбранной папки; копирование и поиск в старых каталогах отключены.")
        skipped.append(f"direct:{whisper_path}")
    else:
        log(f"Whisper-модель «{model_name}» НЕ найдена. Проверен выбранный каталог: {selected_source or (root / 'models_to_install')}")
        log("Проверялись реальные файлы: model.bin, config.json, tokenizer.json и vocabulary.json/vocab.json. Старые каталоги проекта не подставлялись.")

    # Диаризация: принимаем как уже разложенные файлы, так и их вложенность.
    diar_names = ("segmentation-3-0.onnx", "wespeaker_en_voxceleb_resnet34_LM.onnx")
    diar_dest = target_models / "diarization"
    for filename in diar_names:
        target = diar_dest / filename
        if target.is_file() and target.stat().st_size > 100_000:
            skipped.append(filename)
            continue
        found = None
        for base in import_dirs:
            try:
                for current, _, files in os.walk(base):
                    if filename in files:
                        candidate = Path(current) / filename
                        if candidate.stat().st_size > 100_000:
                            found = candidate
                            break
                if found:
                    break
            except OSError:
                continue
        if found:
            diar_dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found, target)
            copied.append(filename)
            log(f"Найдена и скопирована модель говорящих: {found} -> {target}")

    if copied:
        log("Импортированы локальные модели: " + ", ".join(copied))
    if skipped:
        log("Уже установлены — повторное копирование не требуется: " + ", ".join(sorted(set(skipped))))
    if not copied and not skipped:
        log("Модель Whisper не найдена. Проверяются файлы: model.bin, config.json, tokenizer.json, vocabulary.json и preprocessor_config.json.")
        for base in import_dirs:
            try:
                for current, dirs, files in os.walk(base):
                    dirs[:] = [d for d in dirs if d.lower() not in {".venv", "__pycache__", "site-packages", ".git"}]
                    fs = {f.lower() for f in files}
                    if "model.bin" in fs or "tokenizer.json" in fs or "vocabulary.json" in fs:
                        missing = [n for n in ("model.bin", "config.json", "tokenizer.json", "vocabulary.json", "preprocessor_config.json") if n.lower() not in fs]
                        log(f"Найдена папка с частью файлов модели: {current}; отсутствуют: {', '.join(missing)}")
            except OSError:
                pass
        log(f"Проверьте выбранную папку источника моделей: {selected_source or model_drop_dir()}")
    return {"copied": copied, "skipped": skipped}


def whisper_model_path(root: Path | None = None, name: str | None = None) -> Path | None:
    """Ищет модель по обязательным файлам в каталоге, указанном пользователем."""
    root = root or project_dir()
    if name is None:
        name = str(read_config(root).get("model", "medium")).strip()
    wanted = str(name or "").strip().lower().replace("_", "-")
    settings = load_settings()
    raw_selected = settings.get("models_source_dir") or settings.get("search_dir")
    if raw_selected:
        selected = Path(str(raw_selected)).expanduser()
        try:
            selected = selected.resolve()
        except OSError:
            return None
        if not selected.is_dir():
            return None
        search_roots = [selected]
    else:
        search_roots = [root / "models"]

    aliases = {
        "large-v3-turbo": ("faster-whisper-large-v3-turbo", "large-v3-turbo"),
        "large-v3": ("faster-whisper-large-v3", "large-v3"),
        "large-v2": ("faster-whisper-large-v2", "large-v2"),
        "medium": ("faster-whisper-medium", "medium"),
        "small": ("faster-whisper-small", "small"),
        "base": ("faster-whisper-base", "base"),
        "tiny": ("faster-whisper-tiny", "tiny"),
    }
    accepted = aliases.get(wanted, (wanted, "faster-whisper-" + wanted))
    valid_models, seen = [], set()
    for base in search_roots:
        try:
            base = base.resolve()
        except OSError:
            continue
        if not base.is_dir() or base in seen:
            continue
        seen.add(base)
        for candidate in _find_faster_whisper_model_dirs(base):
            valid, _missing = _is_faster_whisper_model_dir(candidate)
            if valid:
                valid_models.append(candidate)

    # Exact model folder match wins. If the selected folder contains only one
    # complete model, use that real model even if the old config has a stale name.
    matches = [p for p in valid_models
               if p.name.lower().replace("_", "-") in accepted]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return None
    if len(valid_models) == 1:
        return valid_models[0]
    return None


def models_status() -> dict:
    root = project_dir()
    cfg = read_config(root)
    name = str(cfg.get("model", "large-v3")).strip()
    whisper_path = whisper_model_path(root, name)
    try:
        d = diar_models_module(root).status(root, cfg)
        diar = bool(d["segmentation"] and d["embedding"])
    except Exception:  # noqa: BLE001
        diar = False
    settings = load_settings()
    selected_source = settings.get("models_source_dir") or settings.get("search_dir") or ""
    return {"diar": diar, "whisper_name": name,
            "whisper_local": whisper_path is not None,
            "whisper_path": str(whisper_path) if whisper_path else "",
            "models_search_path": str(selected_source)}


def clear_stale_lock() -> None:
    """Если прошлый запуск был прерван, скрипт оставляет lock-файл и не стартует."""
    try:
        (Path(tempfile.gettempdir()) / "audio-transcriber.lock").unlink()
    except OSError:
        pass


def run_step(log, name: str, func) -> bool:
    """Выполняет шаг; при ошибке спрашивает: повторить / пропустить / остановить."""
    while True:
        try:
            ok = bool(func())
        except Exception as e:  # noqa: BLE001
            log(f"ОШИБКА: {e!r}")
            ok = False
        if ok:
            return True
        answer = log.ask(name)
        if answer == "retry":
            log(f"Повторяю шаг «{name}»...")
            continue
        if answer == "skip":
            log(f"⏭ Шаг «{name}» ПРОПУЩЕН.")
            log.skipped.append(name)
            return True
        return False


# ---------- Python ----------
def find_python():
    """Ищет только Python 3.11 x64 — целевую ветку для Windows 8.1."""
    for cmd in (["py", "-3.11"], ["python"]):
        try:
            r = subprocess.run(
                cmd + ["-c", "import struct,sys;print(sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8);print(sys.executable)"],
                capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        lines = r.stdout.strip().splitlines()
        if r.returncode != 0 or len(lines) < 2:
            continue
        try:
            major, minor, bits = map(int, lines[0].split())
        except ValueError:
            continue
        if (major, minor) == (3, 11) and bits == 64:
            return lines[1].strip(), (major, minor)
    return None


def ffmpeg_version(exe: str | Path) -> str | None:
    """Возвращает версию FFmpeg, если бинарник запускается."""
    try:
        r = subprocess.run([str(exe), "-version"], capture_output=True, text=True,
                           timeout=15, creationflags=NO_WINDOW)
        output = (r.stdout or "") + (r.stderr or "")
        m = re.search(r"ffmpeg version (\d+\.\d+(?:\.\d+)?)", output, re.I)
        return m.group(1) if r.returncode == 0 and m else None
    except (OSError, subprocess.SubprocessError):
        return None


def ffmpeg_version_supported(version: str | None) -> bool:
    """Принимает только ветку FFmpeg 5.1, начиная с минимальной версии 5.1.0."""
    if not version:
        return False
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)$", version.strip())
    if not match:
        return False
    major, minor, patch = map(int, match.groups())
    return major == 5 and minor == 1 and patch >= 0


def windows_version_info() -> dict:
    """Определяет версию Windows без внешних зависимостей."""
    try:
        v = sys.getwindowsversion()
        major, minor, build = int(v.major), int(v.minor), int(v.build)
    except Exception:
        return {"major": 0, "minor": 0, "build": 0,
                "name": "Не удалось определить Windows", "profile": "legacy"}

    if (major, minor) == (6, 3):
        name, profile = "Windows 8.1", "windows81"
    elif major == 10 and build >= 22000:
        name, profile = "Windows 11", "modern"
    elif major == 10:
        name, profile = "Windows 10", "modern"
    elif major > 6 or (major == 6 and minor > 3):
        name, profile = f"Windows {major}.{minor}", "modern"
    else:
        # Для ОС старше Windows 8.1, но не распознанных как 10/11,
        # используем консервативный набор, чтобы не ставить неподходящие колёса.
        name, profile = f"Windows {major}.{minor}", "legacy"
    return {"major": major, "minor": minor, "build": build,
            "name": name, "profile": profile}


def is_windows_81() -> bool:
    info = windows_version_info()
    return info["profile"] == "windows81"


def requirements_text() -> str:
    """Возвращает зависимости для обнаруженной ОС.

    Windows 8.1 получает прежние проверенные точные версии.
    Windows 10/11 получают совместимые диапазоны, разрешающие более новые релизы.
    """
    if windows_version_info()["profile"] != "modern":
        return ("faster-whisper==1.2.1\n"
                "ctranslate2==4.4.0\n"
                "av==12.3.0\n"
                "huggingface_hub==0.24.7\n"
                "numpy==1.26.4\n"
                "sherpa-onnx==1.13.6\n"
                "sherpa-onnx-bin==1.13.6\n")

    return ("# Windows 10/11: разрешены более новые совместимые версии\n"
            "faster-whisper>=1.2.1,<2.0\n"
            "ctranslate2>=4.4.0,<5.0\n"
            "av>=12.3.0,<15.0\n"
            "huggingface_hub>=0.24.7,<1.0\n"
            "numpy>=1.26.4,<2.0\n"
            "sherpa-onnx>=1.13.6,<2.0\n"
            "sherpa-onnx-bin>=1.13.6,<2.0\n")


def has_universal_crt() -> bool:
    """Checks the Windows 8.1 Universal CRT files needed by FFmpeg binaries."""
    if not is_windows_81():
        return True
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return (system32 / "ucrtbase.dll").is_file() and \
        (system32 / "api-ms-win-crt-runtime-l1-1-0.dll").is_file()


# ---------- FFmpeg ----------
def ffmpeg_found() -> bool:
    settings = load_settings()
    configure_ffmpeg_path()
    chosen = selected_ffmpeg_exe()
    if chosen and chosen.is_file():
        if settings.get("ffmpeg_skip_validation"):
            return True
        if ffmpeg_version_supported(ffmpeg_version(chosen)):
            return True
    system = shutil.which("ffmpeg")
    if system:
        if settings.get("ffmpeg_skip_validation"):
            return True
        if ffmpeg_version_supported(ffmpeg_version(system)):
            return True
    exe = ffmpeg_dir() / "ffmpeg.exe"
    if exe.is_file():
        if settings.get("ffmpeg_skip_validation"):
            return True
        return bool(ffmpeg_version_supported(ffmpeg_version(exe)))
    return False


def install_ffmpeg(root: Path, log) -> bool:
    """Uses selected FFmpeg, PATH FFmpeg, or installs a local 5.1.x copy."""
    configure_ffmpeg_path()
    chosen = selected_ffmpeg_exe()
    if chosen:
        version = ffmpeg_version(chosen)
        if ffmpeg_version_supported(version):
            log(f"Используется выбранный FFmpeg {version}: {chosen}")
            return True
        if load_settings().get("ffmpeg_skip_validation"):
            log("Проверка FFmpeg пропущена по выбору пользователя.")
            log(f"Путь к выбранному FFmpeg будет добавлен в PATH: {chosen.parent}")
            log("Если FFmpeg действительно доступен через PATH, обработка сможет его использовать.")
            return True
        log(f"Выбранный файл не является совместимым FFmpeg не ниже 5.1.0 (ветка 5.1.x): {chosen}")
        log(f"Обнаруженная версия: {version or 'не удалось запустить'}")
        return False
    if load_settings().get("ffmpeg_skip_validation"):
        system_ffmpeg = shutil.which("ffmpeg")
        if system_ffmpeg:
            log("Проверка FFmpeg пропущена по выбору пользователя.")
            log(f"Используется FFmpeg из системного PATH: {system_ffmpeg}")
            return True
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        system_version = ffmpeg_version(system_ffmpeg)
        if ffmpeg_version_supported(system_version):
            log(f"Используется FFmpeg {system_version} из системного PATH: {system_ffmpeg}")
            return True
        if load_settings().get("ffmpeg_skip_validation"):
            log(f"Проверка версии пропущена. Используется FFmpeg из PATH: {system_ffmpeg}")
            return True

    dest = root / "ffmpeg"
    exe = dest / "bin" / "ffmpeg.exe"
    version = ffmpeg_version(exe) if exe.is_file() else None
    if ffmpeg_version_supported(version):
        log(f"FFmpeg {version} уже установлен — повторная загрузка не нужна.")
        return True
    if import_local_ffmpeg(root, log):
        return True
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    tmp = Path(tempfile.mkdtemp())
    try:
        archive = download(FFMPEG_ZIP, tmp / "ffmpeg.zip", log, "FFmpeg 5.1.x")
        log("Извлекаю только ffmpeg.exe...")
        with zipfile.ZipFile(archive) as zf:
            member = next((n for n in zf.namelist()
                           if n.replace("\\", "/").endswith("/bin/ffmpeg.exe")), None)
            if not member:
                raise RuntimeError("В архиве FFmpeg не найден bin/ffmpeg.exe")
            exe.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, open(exe, "wb") as out:
                shutil.copyfileobj(src, out)
    except Exception as e:
        log(f"Не удалось установить FFmpeg 5.1.x: {e}")
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    version = ffmpeg_version(exe)
    if not ffmpeg_version_supported(version):
        log("Проверка версии FFmpeg не пройдена: требуется не ниже 5.1.0 в ветке 5.1.x.")
        if is_windows_81() and not has_universal_crt():
            log("Для FFmpeg на Windows 8.1 установите обновление Universal C Runtime KB2999226 (x64) и перезагрузите компьютер.")
        shutil.rmtree(dest, ignore_errors=True)
        return False
    log(f"Установлен FFmpeg {version}: {exe}")
    return True


def import_local_ffmpeg(root: Path, log) -> bool:
    """Использует выбранный ffmpeg.exe либо ищет FFmpeg 5.1 в указанной папке."""
    chosen = selected_ffmpeg_exe()
    if chosen:
        version = ffmpeg_version(chosen)
        if ffmpeg_version_supported(version):
            log(f"Используется выбранный FFmpeg {version}: {chosen}")
            return True
        log(f"Выбранный ffmpeg.exe не подходит: требуется версия 5.1.x ({chosen})")
        return False
    base = selected_ffmpeg_source_dir() or selected_files_dir()
    if not base:
        return False
    target = root / "ffmpeg" / "bin" / "ffmpeg.exe"
    ignored = {".venv", "venv", "site-packages", "__pycache__", "node_modules"}
    for current, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ignored]
        if "ffmpeg.exe" in {name.lower() for name in files}:
            source = Path(current) / next(name for name in files if name.lower() == "ffmpeg.exe")
            version = ffmpeg_version(source)
            if ffmpeg_version_supported(version):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                log(f"Найден и использован локальный FFmpeg {version}: {source}")
                return True
        for name in files:
            if "ffmpeg" not in name.lower() or not name.lower().endswith(".zip"):
                continue
            archive = Path(current) / name
            try:
                with zipfile.ZipFile(archive) as zf:
                    member = next((m for m in zf.namelist()
                                   if m.replace("\\", "/").lower().endswith("/bin/ffmpeg.exe")), None)
                    if not member:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out)
                version = ffmpeg_version(target)
                if ffmpeg_version_supported(version):
                    log(f"Найден и использован локальный архив FFmpeg {version}: {archive}")
                    return True
                target.unlink(missing_ok=True)
            except (OSError, zipfile.BadZipFile):
                continue
    return False


# ---------- Hugging Face ----------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _hf_get(url: str, token: str):
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={**UA, "Authorization": f"Bearer {token}"})
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return None, b""


def hf_whoami(token: str):
    """(True, имя_аккаунта) или (False, текст_ошибки)."""
    status, body = _hf_get("https://huggingface.co/api/whoami-v2", token)
    if status == 200:
        try:
            return True, json.loads(body).get("name", "?")
        except Exception:
            return True, "?"
    if status == 401:
        return False, "Токен не принят: он неверный, неполный или отозван."
    if status is None:
        return False, "Нет связи с huggingface.co. Проверьте интернет."
    return False, f"Сервер ответил кодом {status}."


def hf_model_access(token: str, repo: str):
    """True — доступ есть, False — условия не приняты, None — не удалось определить."""
    status, _ = _hf_get(f"https://huggingface.co/{repo}/resolve/main/config.yaml", token)
    if status is None or status == 404:
        return None
    if status in (401, 403):
        return False
    return status < 400
