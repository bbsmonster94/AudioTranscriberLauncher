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
    p = root / "config.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))
        # Upgrade the former default only; preserve any deliberate model selection.
        if str(cfg.get("model", "medium")).strip().lower() == "medium":
            cfg["model"] = "large-v3"
            cfg.setdefault("quality_mode", "accurate")
            cfg.setdefault("beam_size", 10)
            p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg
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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxG+mhSHmGAtD4qUSaED|C|wqnzvz4CZut1Qo`Bsor&W+51&IYfp85CEJ@CR1hEn>br`#p}&(?bB9jU-l&rE6b51S(a4gFCc#*U$W<%?gqL+kQ(p$WmTmi(AU$a&%IA$l*Uu$d81iAOS$K<aGJzv&ip8fb3YH`C~GuSS-PM2X~xz2FS9sO&y#q6KaBR(Yn-X4v}m4<XL&d&-e!AA8V`9^w9HP5$DB`-Q8?j^5keRExj&rvS;n&hyetTZd9$o4TJk)ca@9<|i`vA`$CGeRRo;MCQIVe{0J|!`5}h;}H+Oe$vmUjv0XqPT=Q(c5vv_jIZN~*f@F;Hp%q|Y=hEc}T+-^5nmZvuMb{tmw?>V;kWbx7b$^6U3r)>Uses}R(c=^lx!Tizu!Q#&1GdBMg3l<+^0h>Qvd<d`i=ifl5yNx_O>9X(l?>RRA>-;{9^3D7%4Ecn;J)^y1SN$PxGN`&EX8J4C{{{X(hBotiY#2wQaNosUW;Rqn;R68e>HNv!LxhEm{4D3GcQg*Ogr`meC-b<UPEG)G*v*~9evsLO4t9}Q+K3h+(+|9yALllYhH(H8^{iPwYQ5ab!hOpT<AozRq`S{^+ZvBN9tBApM!Ds58)}Jh=JMz;Oyj6;y?xc&-g)!J?zNrU)&Ky({SZU+jqU@d!H<VL$=Npj0I7EoSyB8ezsugZzTIwjXo3XEOAv~=Vnr}-`1x?mgKN=<15ph5jWFSpFaq4ZFB-lZ2YgbFz5QZ)v(dP=^TzJa06v8re-?zX7e;&WvDLVJ^UBVxt((_w+`gqX$x}bdhH04Onbml6cV~O4dk{z5YFyuaOYa7}3GKIbcdlN0%e!&q_S;&Wz9rCa>mAjAC|~g*A|IcFFtvfM)pRWd&>l}=uZIU#qtW>Lk|*geyT$jXz$;?6vfNMeE*k-5<WvCrp}!(MbaBr_>xBCUJf#Bm8@2<h1JLk?s*mC{$hvG2X1Q6b6Mx^PIh#0Blg4)j>~A0bEASq$*w^qE*zhm&M~lxHvgP6vr2qL>K<>aYcY!Is1hT&mg%6+wQa{7W`8{HT&lmrMOhM2PDgz_{xu6QfjYhyn3|YbxShpS4dX1qV>%;n*D0l_}OGjZoX4;0ial#|pN-bPP4X=PaWTTQDhNFF*1MQLErRUgt$$shwoK5(?KRjUok3XB_>|Gv&GZ2F@%g3CJ!~HSO@|Hgw&Qfe9sh9zg4-bfWTshu5oF||vP8dH<CgCv5fx@HKR17yIsvnNyaLCydr`<cD31%QFUB%tVo&c|4Z|VYzw8Rh~1YD>O6A-wQ_=p4Xv0ksJH5S~Loss3O38*UGI=o~REp%iarD4v6<RKgdvuTnc5QyCj)u5jZ!?1VNpJc$qVFa6+_com+<XZx-2!6(MiA~%3)y$uS`H6=B;bH_LbH1Xv;9MS!eIOm=6zD@!*Edf&=m2j9ZPVNjBWQd(ovm#P{12*j&&$W4zsB(-fIh8`+ph0}yW=5If<W}s6KLBX)VB;mKMj9PMuIVR+kHuNfazyxg#9G(qb>$+oF;b0fd`OziBpIXV5g;w5OuJTQ~wxMDz#Bvq+%FDHBh1|Wfw29OPAYnO;cG})NY7MY;{?-$tnYE6g3j;k##!mwl{;b?&(ziX7p>x)nsYz{r_0eG^=)R=`BH|zrZ@}_Bq$zJe|VBr4kV%U=dG{F=`9oC6aI5ifkjCps?<va*?7AxDc2Q?Mwji6y6F>AH^xw0-(|q=_^(#x>$oV9pVhMF%Rs7x+d6>l&lNvo|5W9fs?plMqt9L9|iE9%|@f}xR@8Zl`}YUi2%VN$Ni4IBmdAAfS~2qB~3|7!-sAm*T~v+!BiNIZEG}|CL9HIn2|ClMVB<3U7n_KYFk&YVng<l+i{Q4I=oLN;`||KD9}MJoBzw=Q&d7=v7tu#NHzew@guSmAA+6uF<NiX;4bL5$Dq&9_Pg&&=|kx9!;G_=vk0koTTCn<MEFwvt67-xfbGptp67tg8Q=-fg3=R)p>am2Os9z#`BT(zg{3e($ne<~NbOlJpi52-R@!h9XWSkIq5!H0hlRNz$CKh_8bC!~;SL08>xBM>mawwRO>nT-A7X8Xn)oR_1BbNf{V<{*K=y<m3Kc^Lx0(&jQpQ0QOwOR8Z%-JFV%yphRDj0wMuz&bbNS%yUxTKLVq6RiTf*d)D?y{Zn5T4n+;kS%u*#;;ti4i>OT$!ay5&zMJh&m=Xv<LNYjgx8$6dh(prbhZJJvqFD*vI<Y#(m{GTNO>uXOb#SLm-%bsiK!3Q|N5;VUqEK87doSAgn12iM>mbXT+q93a#G0RP~95DW29#$I+iZ1FLYsBkX8b`q3pEl>Ae6at1bf5NsDfwFhr*nH)cS2i~<v*XJzGV+N8O`GrtW<X%TNm+ch_yZO!K6K4lDqNt854H7@<)uazf~}wn!S7ABM#PnJz_P4e@+@FI&;c~-A*jnkj)pBCj@fX+{b-iF%HlMHU4T~aU->D3GX=$-F<5>)L(js6ag<y^hTMzeiIlOzZdz?ZXiidfm5Pg>#ldRaU>z&xXmRC=kxSBt5kdH7(hpmPS=1vxqS=YAR&Uh%ak~k^SiQX5Za4kWC=a4uH0rfBUxLb65XI@VcdggzyxhHg14_HsZ(iwjI?8W+rtm2EoW#WlN+qbz5+%c~kH5)q>SdkF6TV8Y&@2KiQkHxVF@U{;c$W9HW^Zo)bmzV6*QpBT(5r4-yRq%)qCm{+@?+4pnN)PL46K#hM!VX}!e4Xt8hi1@dWj%J-WA*?rjZu&6R`Dppy?Bhy2K>95G%ZE5?IH>Wz~1&rxE<t%{B6YB7;}KWk8u*a0$^)7i2IxM90HY%Bn@qB5=SDY(tvv-Xgi#6%PGszV{L^uJaif>~`Uen&up^<Cf0N`AHIkW0j0gSR74GUS&bdGvd^gld~Z_Re&F~=pn8P7y&GdykKmc2<SECV2te9sr5m20ZEBj(qmO_kS+xXxGHyJp*|x1^xFe>mLz1{To5Il?m!Ji@2$>&#snpAxj%aSZy)}b=3UWH7r?D@R|0GIo9?UKAH6<s0AeWVD8Oqw*nJn9+OPNe^M7v5|9gJtO6wnruFUAGuS+@+MbP1#Lb(Y$9Oa&j7NGD1V1#%qEK(VykVYxFl3ogv>2j-ZF&$|d4E>27jxhLJ1uBySy#17GL@#=&3Reb`JTWJ(hT>(-5(uZ3ow`dy7J!5!Sr!T^q$mW604hcMm#pDsP82Nv9x+?SCwvIzv>ZwW0fbi%{h@Ml!fdd7hH-M@NN%LYrDUigQmZ!SydL}LSj*wTxB_`W0~RAR3ojtxhvAT`Z7{Gdy7!F0n`zXP;~B+b%wBa0v(Ye~CNm5joFrvay>O{RG9%B}53(NmTe|+!>R_2KI!@WuSt~zlgOr9Tr+V0yxocq*=Al24KD!jImZ3Nbx*?hYfra$5ifqnfKY}HAAFMwLEI*n*5drRs-B!fB!K8ZxFAD1K{=AWW_XsKLgQ&(<WNiMQXz!6J2&Uh?#T|I~YW}22=IY`jjO#ri*XUy~8SjE|$i^b}J@SX#9mZg&{)v34C-bkB0SWynJbw>N)<2kVp<4yxz<+SEK8V<Az--~8!4RLQ1>RqLL9QAAMJvZ3;<q*S>im9}0fBgiTyTNIm^dOR<Ma;+U@fLyiQ2oScf*PxWhu!>eJ*irX&EOnlnpGkD#~rsP(Au9eZz?#VE|I6b}X9t`zi(oloo=N0b2w{vazx$)GSFUcwLJ7fo8HTil)u-Sdab7$qL~&olU^;4skk^1WUHEUax{@VqPM37>$NG0IOs_tEv(h5DRQ$c3fAFzyN+hI7+ndaeqp7))M;{H2}j)I`bd;fwYQyOR$%91?1XXxIrr>E2^O1%X%kNie(Th6H}Jz5?7=TRB2wi8Dd1SxnPw}lf1^{m-5FG4J-#ow=C1RDI<>+3aZ8>sds-+Lr!HQK~yEJ7=!nZ)x;DpIz|#J8@L%*xj7PeCgMg#>tf2XaXG^waMB)zpn+1|UjkFwh=gNj-Bc<JUbZS(vB0G*pDw_-AYm|&B?>s;AF+rv^FPs<#XWM)KO<jT29TcO*&?~$53uOL{M*GB^T$oL_(v%GR!EllLv*gC6v8s{)w?j;1+gx*a4~cDdmTYOr8CVtbO`xZ{Hux9`GYP)nFykq8sJe3$ic-YAU79x7=itjfRGyCF(d$bhXnUMv48?&f^qv*Vnfyyk7^aVAm}c2H^c;XMs}++T%-UX6)TM(l2Kr~gvUH6Bt*vSfak)bLgkhTi_@{Huq?@JvBkC=74@<jlLkVkodzKhq*OQc!4jt~1|{asJdBLu3CAc#^hk;BY8H0IRes?Gfgi&{xeb<&aIJJp!o;BRE~HpBUB^P*)Ov-tK@rN6*OoeY9s6k6vgh?Vo@cSJlkA9d5M3R2^Md2n1ewa%mOsJ1AUTHz7|lbx6??RVV?BZ@mf<FGQc)<*4~=7!+TN@}*8@`-4|n{%5YL=?8}22HWngPpwW+*%T6?LmQ=Z{DU{A?Y6jB*(m$3+AdvQPQ%q7<jm8W<t1X#CXI7fLH&A6d<Feucwk6d{?d*spq?U9RhLQWo$)(7eD=YS%N%uqjAACkCK0M0<EUCkH9<+$Kt!H~9e?Zh!~FLTS|;9lkyhr&H`0Zjp7kN!5bv)!H!j(@nXPS+Grj^VZnNWgJ@j<x>J{}@QSr)2C3sd-;X^U8Vj;<w}{i{m-&Wn-Qu{`U!Bl1FTo4~odg{0j`c8c8HwCgy0xQFIKN>V&d~cuP_bc^j=uZX5K-`}~$T(+3QbuKJS9?YqKUNAq~=#(QPFQ#jE8I&bI&(QKNWpg$BPda;1QLnw^qhzVgwXAOBCw=dp-45oXY@*1^vt~?1AZ_*<dC~F!#>68cd2&OoxuLc;?J#j{VWU$Z?8aB~z4A{as9QLCg>mV^xMFs}eQ5fW7QL$MgGb=|p!iyo-0I*5Hc?>7h=|tx;!$gL~N4kW987ADrqiI+?O*%^bDaQi4+6=ihN?c5X*_(~P2LR4R=aqV7wpfdN0dtTA<Rn86uthtU9T(&`6xcWfo_${0#59sin?Jt%vfCD$BAsD*Qn}VuruLDSB?mRFfjB&wID*aFBq!7nsmi@T>$Id6cXu>GsVr&p&GKM-OJr(Pr8?F1R*!H?Yeqqc>NsTENj^E}I5%W-eLUfNA-NSKty}kmCP0UZLC9Y%(ojAEBk+Kd8+33a9NVgL`xq40FptwE018He&99kLn`t<ip)#*dbrncttEj3&7!E5tXFaj~sEO#|HP#k3Ppf0DzsOAJi9>gtRMurMIJH=shLIOwHV1YA5@@@ZR#lEhQ2UbZ7)iBR5TSeMPr`t>t-JPc7Q-1J;n6OCOy)6#4IYE>{$TzU*v%kF7r&zfB|{L)+(GKN_>7_jWbZ!&@8DD2{=Sc<|2+{U%0Bo&LyKc6#yKy?*v0aSMeBkFL|GQNTFKg#kF3Qf;&fZ633jUWJY(}eE`HZ!=u604uK5#aVGMt!4y-GNR0%McF(uL{j>$^#v1~l9qPvl_&r5ncEjPL(dAF!Plc=2l-J>bg>I?*=sJy|X*oStRjTwDilyNX}oP(!=&!nZpNDKcb!(56&>>$!PK)_<U33Y3-j$;J+u*1cR&<uA3LFl&!mB^kbM59%;U2{&PBUAwoxC}NnfS+Ihr+QMMq`vN#6m}@=p*-8NrTPKw3)VVX>OD0)xXYm3y}c8UOgf57*eg7fb2+Kvh?=+wSWK|Z9g+9<B^f;mg!2Hr0y?p1KmeJ)rxsOOGHb|Ag>{NH16Zb7F}z`+ButB_09#9A>Wu7VJYJF@2|FH)SInLyQ;tXo{@{k5o~`xOk(s`w)qf1j{#Ir^ip1Z~L1a*h3BG;~NP47_BfA)meF_rk8|(^}3?*4os8`viP<e0hdl6|6XZZIPpUU(}TmZR<gd8om7uTTYo#p)k4Fj;nz}%uHlDt<9qxS*~jI3KXwy(UiebYOo-u=A)ysUp7j9roDwVujFTFgeEq=gMS4qs_vONUH6Q@QCLP?0>=Qs%m{3Vt|){og7615%U%Iw<Lh$RA)_1*~pcON0f*J{(_AAh>kSDuY5#a9`(-4a46l4>02c9syp<Ol+ZH-@fYI-hF3#M}+H^YTtY7t!q1PUA?lkt(qApoH*!u&8Ws#M_oWCatx93Z>~gT{!1skQH^n{3NmxSPv&6kz-wSzYM_g9vs;>u1lI=7J7*c@isWOD!0yps$8@jNRHlPqki?Qm$m>NyzAO?z9i15xns}kfye1=+rDOx;!=V{>kl808p9J2--vcX-0?GrE9Df)pM41WT)`Wz03rx1c0GiOqnExx||2m3Ra*BeE;<d$`Jyz_VB~<ka&$#HW5&<M?Jw!K2liDRVMN+$}rR{;jye+p19y_&Jp~#zmtfZ1ZY~uBh&yeNN(SJ%&&u>JuQw4R+!>%G5iV84#`UmO!Vd(S$vbd16;s6fBc|UI>OoOVMy$9?y%mq`7Lp(d70$2Qa6F!nblnlFzE!pE4ED-;C@u571LHoH~2;-0l&yV)G4TH8=r%6@`nCXn(Uv4{?j;!D2z=6P)wsUAhi0_AkK2bjsnlNhGdX?aqfnnglD6c8NOv9!Mvo=ntSK>n@iLhajxA{Gy-A@VO57en49(ID>B&GNzDc3JhwSGxE{52it{l45$yn#a$@U2j<nva2O1nb9Cjt)A}n+<(o3U#=qCOhCKy@@~F3w)M$!BWM1j{;rnCp{VtesYQ4x>zZ(436pVWwzG4g`HvVWHI%Zg^r`)(#X&S_D3ici}_g=?ni~YZmW1>*UZY0dtJ|etCBd7z3@B)4?d9iAJAWlGc5(oTsHqVbq(r1ofv;6EF5*l0Ll@$4y~e(h#zquX@kC|Atg7`Zb9!)i!*GBX+f>n$E9E$ZFn`muVT6=+)3OR7NkshuHEju!We>g(d?8eq^z%)P11Ut<&}M?M2In8xP)sdJPZ}CNV+k|3XA22!+1+VR*BQ5XeffU_=x(>7zp4~F<z*5)<>L4#qmJIoMG@I5K~8}99Pee%}~}*(+v0x#M(<h+afkyj3IF#mRfR9Ix7ek{|MZz7aM&EOOy4*VC85<I9#s7L@6K~r=vhTKA<m2u3L{C^)FTYIt3gx0xcj>cw{0FxxT)i>d?ob5!8Vucq<aWBTQfHhLRhke4W=thkJJ^czI8qQFfV3?RY{AhaTB?e@3lG(c*hp^xY$Ng}nj)ZOM0^p#+6px(s7FLef4VcjHTS;3&D*Sl3bJVRG6`=zz|kidkF$v~f^QZW4;|Rbmeog)ePHH?*M1i(Mdfr#3>CTo5HIwj>m-E8R=s&(nR_`zlo#*v}H8R@{PFlr7PT7=mCFj~cCH$ud}4BcK(!7y-1BorhRN*MeLSFoYR<o2nWyEE?1Ou1@z^>a}_S?;(>{XdkOxS7h=Cd{lH{(Fg*+6^cvAj7QPm6!LzJjFLEL8+-A+C6Ku}ax2YHrO1=CWahw8e{)bW{!wNoO6b|XMkZ(taOM%%Q6`om&cKe8Adu%^_@}9S+Fq8J?g<R4RCkh0P73K6QQ&{2`d;HTl-FTsj7rvrF}`pjPtSA>L}|jcS}03UKZ;_tnM*1vdB#B{w!^6j8bHR9D$_^DBNA*3q+Zg=GH*;pF6?MFnM^S;$4-l2g#AHq0rOyCrX|K*-r?oxN0t$TImIZ^)ZI_xSz>n_%n|9(t*syCI1+<5_mK05AjGvwAdqC1XG=GvnrtO;=sqB3r_Zu7=end0yp(`>v*iUFED?kgAK~epyzKA7tL?a976XY)QLSUXQo@HlOWt>r5rS!;ZXfB_tuNxmHyrxRod&`z!(_T=G!+-93C=WsMq6lM$(S^z7oi9*g@pAS6V0^Pv!y+ctQNZ!&r&>f{l#hJy3yG$DlNBC4p;$=aSBK|t5j;iENHO23#&k|o_mhnF0P{2G#Z?jK^56n2^sUk-rIR+XZQV`GJS)Pr6k(Odf|osseb!XjzF=JvjHGcjCIz1;RSe+)hOJ~v?EYsOv|JT{hqM(K_rDT^{BlHEI$@-f>*9F##*8!qy4hF)!Shj=7wUUpbc!4R<7-e)ve(at*JsVwCkT9blD;8z(Erp!bpBG!v-Y+i<-)uwgU|Q%cP34<*W~x&3tAu!HWCSa^?SvJJbc+6zotEP}tOIh(|MdJgq>K)_PBmAAC=`DrQ#J4Js%*1W=J<D|dViDgz<<8e7o>y_K`N^P@64XO%QsrO+nulJeT5JgFzg0{D8&Hso0n9!!W!ugh|I)ujoHX9l{6z}!$w$UmeMA{-JW3zk+yHBgqlB>O6Yo208#+)!F|7va`Hm?ZMP<sKjU02C`fgTed>9xmhe2XL5G_b*HPrS2$DUaAz6tQtbQs=D$jusnK_x8+px`fG$`tZ`*>9!93hBr#*yG8Lsv)$LXG%UF7P;_=Ae6AtiFTJefc3TP=HcvB@1IkROdRGG_KfJ}L^S_|z0N@)>c))bA196FoYVss2;p(CK)@Z4BTO93bqQZ$bA(c)P;)PKfD4-C)4L=EM!i8=AHg!3oml=ZhCie$y>@li`#zecLImMlhTdd{n2dL%r`A1af@J9yQwn11P^9e^x8@j)V8k%Hd6N!K}1RDvk(0q&Z5Ub*&l33JqQkzN77`KV7D9T$_WrlJZA=c1)@bU>G+Cw(?WRc2YS^AaSHIP%IXuPjAXilJXC_hZ=*HwDT~>{Q;LvT?JaKkd2IEXQ2A#T6-F;^iEUw+YTQkqE8RB8*7qS_-ya0bBu*2B#U_S!>eiUWxQ(wd<66jiV*ySB)C<frBt3rnGc+t*Rt5j<dr5C_N9nwhMY0P*b_QY9j3YG|o9_O+E>yAtmT*sN3TslnA<AW{zdZ@)b%A%?D)rz&K7$*XSQ(1{wRU9?_XPWd$*<inz-V`*PoPe*Wqi>o+w%u%3Y$<A6Pk!fXswdOp-V^S<$V*u-r(aod5;XYpcjaSh414T5>cl+8#@JVJ`+4V-FtXvL*GV~sTHIaYWc>Rw)$x`ZG3lZi%_OEjuT$h<hMVf8A2xfADCG3TL@>tB2$P5%^yVFZDbQ5+*L@rv1Y8Gw~HxQlxnra@XRQhkzuzLa*cirO{T<ty@xzJstFU;xq>QBse!@$-%8M$p=Ld*j`WTUBvTfuhC|Zk>uL&WsvSWUbya`Gpx=zP<E06z$^!>qOnV&^f@X4@7*jLv`<O@N^nx_&J=KonNwmw&K}D+@(XvVBl9l0sDvafko09`iJgn2wwUu_@PM;uR(~fq^WODx;rR<5==Um{x%e%t5-C*lJ3utA8t^MBqY(y^@9M%q<Y(Gwbb{<#(a|WtX(kcQ!qB9P-7}X+}(FsHU$m>=ZC&L)?~#8#?}w-AGhd(NQhfZho&4Xna9*?t9hjZ!hA$omV>Pcrp^>Ut0p?Hog<3%R1`!gT`TKZSq^&2%fXOeKfnR!NlSdrFN|8nwyYXO#)0Kv`Zmd(!*7?^W`ZKtWA=;QSYBK|@PPS)314}S-fR<RWrBV2wL&0wDBtzAZf;+>&3+?Zwtu#DT|K{lb9d+Z&mH}9kt9xSZE(RdF$H>)Ft8o)P3cQIwndQ)^<fcB9&VGksPIIRV$5}9T>%al17&KTNW=pfv|<srha7zVVg+a7^CP^6-xC#|_gKo8+-wv<krDVIoRa-)`oL9Fk2E$((li-<1hQFt=Mn7UDNqSgQ&%(Ra2$7ffcLsd_<6DV3{l-q>?@y^J}`;0tXy5|bd`8~-Vl$^J7+G8WG(sodwv!U>$1M-!zw-1?Ap%N-DWk*Y3k=aYr}?(!Wo^6ZP?U{BnrNP%*gzGc&<cb#NMY_udl|(jeT2`+G@o$p_TFy$gMmD$4hl_2Gwi)<*jQ#obmO?qFR11uqHjK`YFLZe?q#_a;k&(wHw8h;%VWPIjhSq>D{{QCH;ehUDj!z(M)opCR=w;xzlz`_n9uik(gXMM$vDX3-K&lmed!DTO}*L9#=Dwe=J%E@7yeUjkQe}%HiR+->tMCR8NAablrz=c4DEc<iN#8(MWR=8`gdhN2WRBzl!%#7l|=NdF5_8tssi^F|-d~=tfZOy?3L<iqTOScuGMF9c?&&rMAYU*Wj$y`&kiyETdQz%v6Jn>+SsRd2H^h!p;UuM~+%Gw`=m#YfWeIjf_GiX+a4Sj^YbhTI+K-iiJv8YY0EX8ZW<E+`#WAOaFv2Aw3WEv**dr`-qg<TPJ9Tf;!7>p}n2P{{T;_&=v', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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
    # preprocessor_config.json нужен для корректной работы feature extractor.
    if not (path / "preprocessor_config.json").is_file():
        missing.append("preprocessor_config.json")
    return not missing, missing


def _find_faster_whisper_model_dirs(base: Path):
    """Ищет каталоги по содержимому файлов на любой глубине."""
    ignored = {".venv", "__pycache__", "site-packages", ".git"}
    try:
        for current, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d.lower() not in ignored]
            file_set = {f.lower() for f in files}
            if {"model.bin", "config.json", "tokenizer.json", "vocabulary.json"}.issubset(file_set):
                yield Path(current)
    except OSError:
        return


def _iter_model_sources(root: Path):
    """Возвращает источники моделей. Выбранная пользователем папка — главный и единственный внешний источник."""
    selected = selected_models_source_dir()
    if selected is None:
        # Совместимость: если отдельная папка моделей ещё не задана,
        # используем общую папку, выбранную при первоначальной настройке.
        selected = selected_files_dir()
    if selected is not None:
        # Не подмешиваем старые/default-папки: импортируем только из явно выбранного каталога.
        yield selected
        return

    # Автоматические каталоги используются только если пользователь ничего не выбрал.
    candidates = [
        model_drop_dir(),
        BASE / "hash",
        BASE / "models",
        BASE / "app" / "models",
        BASE / "AudioTranscriber" / "app" / "models",
        DEFAULT_DIR / "models",
        root / "models_to_install",
    ]
    seen = set()
    for base in candidates:
        try:
            base = base.resolve()
        except OSError:
            continue
        if base == (root / "models").resolve() or not base.is_dir() or base in seen:
            continue
        seen.add(base)
        yield base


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
        log(f"Ищу модели только в выбранной папке: {selected_source}")
    target_models.mkdir(parents=True, exist_ok=True)
    copied = []
    skipped = []

    # Whisper не копируем: используется напрямую из выбранной пользователем папки.
    cfg = read_config(root)
    model_name = str(cfg.get("model", "large-v3")).strip()
    whisper_path = whisper_model_path(root, model_name)
    if whisper_path:
        log(f"Whisper-модель используется напрямую, без копирования: {whisper_path}")
        skipped.append(f"direct:{whisper_path}")
    else:
        log("Whisper-модель не найдена в выбранной папке. Проверьте model.bin и файлы конфигурации.")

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
    """Возвращает путь к модели в выбранной пользователем папке без копирования."""
    root = root or project_dir()
    if name is None:
        name = str(read_config(root).get("model", "large-v3")).strip()
    expected = root / "models" / f"faster-whisper-{name}"
    valid, _ = _is_faster_whisper_model_dir(expected)
    if valid:
        return expected

    candidates = list(_iter_model_sources(root))
    seen = set()
    for base in candidates:
        try:
            base = base.resolve()
        except OSError:
            continue
        if base in seen or not base.is_dir():
            continue
        seen.add(base)
        for found in _find_faster_whisper_model_dirs(base):
            valid, missing = _is_faster_whisper_model_dir(found)
            if valid:
                return found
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
    return {"diar": diar, "whisper_name": name,
            "whisper_local": whisper_path is not None,
            "whisper_path": str(whisper_path) if whisper_path else ""}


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
