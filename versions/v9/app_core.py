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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxG+mai{b?^9!_NX=*h`<n7N;Cx-a#pLQ$P%^7A}Pxbgc{Fc8oT2KX2vsvy?DJ<y2MseVyrk$Di5iY%P)D!Lr6-LNJ^xt`~|=-_)Bum>F$~CnE|+R^b%Exi|Om>)92o&dz?g5=DOoqHcPncvS1oVNyfY|j503^qA+bVR9UhYdr8XG_b<{YRKF+D-d+&ysm~}?zmmLpx<AW;N&Yq4jgx4^)4XMRlK;&3G#&?&ylWOrd1H)_`d;RZCSIEIGzT^HgHhHhs`8c``>AH?Thzv0wm%7WRpm|i6cyP?4C_$k8{tW#acgJi4(n4J8!!cMxo*=*cp6O(x!rUCDLl*?0KbF7IzgE7B(pm$mS%~Ky_-!|``-&}@yX(&`Lp@`#iwlkbbfE~8~FHQ{%HR7{L$jW#a%Z41`8G+V*#6gyZ8V;AI_gZr+bYoIq9+Q_TLL^{?+^;jPhiD4~BfkuFYuQ*i~=DTMVi`6f=DV^<TjMPod5H0UJf(IM{P=$C(WkQ1}Qy`*!|p@d3iZ#$KB7#68*%(wHaB22SR3FPWSG=CGSHi9A2G2_5Vrv$PQ{M5gDv89&Z!9*!a(AnIGQY}~%mPJ=zGDaH%Na!6;7XSTIJc6sQ>Q4nTUv)52dj8cb(hd~mB1MAvVcWe92n>*LH?^r_s1ouM>F)+Fhn+<+E;&H~d=ns&650Mo{zw~<SjT>8?PM0Q#k-P+<m@8HU^M;p=_PKvO9CILw5x*J4d=i9!+xJAncOsupim|s|?yNT&*SFu;`6<AskmJq#Aaa9nH#)W&cW!NL-`>1+{pOw9T9YjC!gQ1bah6(*H+QzTD&74k<W}Rx&Rcpn;8SS7xwC!s`djYJjXT%0I(<u^-{#w@0a3o<Nkl&W_JhO*x>nP*6+pW@fxR9bSdE7J&d!@#H{8vQ&1+jdhFm(xX7Qwi4BVL0vqq!ww*?2&zw9>On*wKvy-hPO$$D%Ibd*s6?4JIK)YHQq7Oi9M9q@z-*ss|(-~y(>KU94bC4SmtlOWB^TAft}HqF_>nOZb{bIAVk!M_5h0z-ZY{{qu~G5>n;8AB#se1hCE{~VYD80;Rf(0yQ%hfw$kS|G15teig}rul5~kH|s<4I$n~a*+!vLELEge9Vx6T(L)XleJ$L2!-{vP)rR4mX3mKpK06cL@^I-E3t4DHJk;~lZ^}J8IAXJeznJf^Il-@#(Rn9b2j07-spq@Jl<@Qv3Iy1%s^;HEZgU7KiJ#nY1Z~eqgjH@<Tf*4iO~VEnj^=1oAVfy%n9Si@gx`p8Sq2co{Hh7#3Q5qC>U`z#c6j>Xo49CR!7MKWM+U@2m|T@i?qZLATk`N4`L9{ljw*8sj_}QuQe7tke!hZtqCYO-afo!<t=n%9wkA>g`6TB`Lk)9A`pn(6cwnKj)I_n)tjV1<v|FWn)TP4735n2uLyq1Gl@;x`sK`<1lfs;0O4W;A~U|Ex!`ji?t4Hw$SKf=rmk<EaL^d;4B94{7lhFGPBL5B7Ni9z>0LM52W__>O?>Fn?mC_NKDawB5+#UFFFAp>gJFG3Kk$;^S7croV|ScaL<g9DmW0?(5<hBg;KpferyO_ynU^?)7y))#$_P;h8#(okQ2|pM)kUh2eW(UXRHf|VMRw_ON3LlqEA!elQHiZC%Qk6gfVI3vf<3lQ_j{dn|Eza9m48$EYsuB5N#_3lSkW{scW>)0K>@tPx}DBB*WWsw!jDS@BF4ZXt{`L7Ex=18-+Cq4MmRxXJwR0?MICS<FdbT`s6gN==k#%uU@ZVD4VQspmAs2JJkudgL3eZCj;U*m9Z4lS!0rhtIutmu6Ql$te0re|-|1{T4vzDAp<6LSQ!Wu8IOMqBk$dDF+5!-?6MLjrX=(VQm&-M>lN~TDM*Frk9#3PAf;vb^85E*Rn%oXgk|?pQt5>lhd&TKG$7oAFB!hDP7&H{<AcxKWW$`I0A+YaIBYh+rfR*_XS(T5$s{9yjJ!o(b^xIR=XJ{!tbfoklba_F_*{xZK)Vn1n77!wQ3IF9RNVv~-XDH7zz~&6_1ZY9&3B%AhV^pTo*bTiYYPj64m>#6~+ZIUeTMnR0P7OBQXcDE|9{ZvIstAX<aU#c);%4eY#X#W>1Zn$({tYZ)lNX!N#A0uRwOwlBCG;COq(k3_A^iblPxzrwF@$id)zIu}98|&795(dr3Bqw?TbqIk(9~W_QD1g1A6)wtXu2@M#lWxyOir;9H1YF!3YW=AW}ywMYzfWUFXXs1W3{H6-eki4o8pVM40XOnM?iAi5qtnTinG6Ao#U(WKUA8X<4r(Dr+ewup1$M~{WZ$2h9XEois(;#4rb5C@C&>fpt{e%k$8g6jW$6O$n-zKn|KezLUfd}D^8a!K1LE1t_avpf^x0ubnk`%U^w+AY*P^^d;5*`S6_W~ef=^!zWg#H4@%Iq36Ed~1O{B1#ofj4uwe0lW6o0I0$qHlt(Pn>HL?(FIb8^TZ?P33u8;$kW$ln30_%Yepji(=T^@2YZ24%PjV9a+XYp$+N&?sgX!YL4PXL@LDE5@W@}n90Ar6eA<O(w6ZWK+Vj1_j%auY&xsmiNVT>Lx^R^$4sSUE$BD^rYIkUoqE!Z(#(TNP$ekNk*cCpu>RasP*%76@bYai!B~dE;^Bhy8HeZ?C@sl`}t#l4<{XzumpkyK@stdpB-v^t)Z<Wj<GU<a|!zVhp7c)aQwkQP0D_@o4I%-OCfcOt8=_0xeROd<QXrz5QsG^|fYiZvABY-5WQk3g*zOZeG8+)zn3SnAhRQplwsB=wumKE18XUwVMXN;_P+y^2_xSL5RE!+$N@x7V~1T^|`O<6OFpWB)SmGeQ^?4$D^w1JMxkc{?^Sk_JAV&*T7{!nVWM7(M}I!FgirXqe9B6Mb1KS*AHw%n(o{tx!Du$|8l-}V=%6>85rz#?v0w}9I)f2&du3L9D!pM@1L+JoSeMI{D`N-sR<`%LwKqHKWNcITo*6`SQuH(*f<f;Yr?@8*|ihv{qzEo60@Yos@x!53J`E*?#4oWMEo=844qjVlW}uFlyrMTH57ffyF(fil)UBq;KzUY;J-BQiiWxXZk4kXSbNZNUhDnf$HOK-3?*F!cx?xJ;9yhx$Nj<lpWE~QnSZ#^{=2*@Gy3Z5l1@Y(qBy5eZov+RnJc3OC_DieAs%y!R0b)eQA)0)o4{nc+{#_drZf#k-b4>aC?{CiG`h5-#;zC_tF3%1jb55d3oIL8v{T7cgu`eH&M|yLGxXSOgZ=Z)XzL2g7bSpQ40@4?#W=eGM(%QxxGW0967zm}EeGtGZR?E6`5&dC7D33TV7orX_~*x9t=<J)jaKS25yf2GCDY)siZ--G%oO@kB=ac^@^Jo`%m`^fKouCpJ>ZiIVw)70MW|7%AQ0SGZ+Qzj_by2oh2Y5v_-qqC0(U|Vp@JYHs$qk{H;UpD(4G+sc?Ps~(3Ap++85hVrX{V~L}CpB4Fp^B|Im?D!KH#wm}>W-{_Db0q75iJ1z;&TB_qt5{|Tpn29E&CxM`1YG-EFw&A-Bbo(lU4r=#HU{2Bat0>J$ahZiwt8CUx!3XeZ7TY*pJk2LG7Sz~bDh&+t9NUVd+4QhmtoMW|>JBL0$3`SgW=g0$X>K<^6TodmQ6Xo5s$bYkC@OVB<t74rR?MBfwo?#s6B&OEnQ0pu|if0rS@q7gM<)$P`v6Md3!>ZIFhd3u*(X`?+ibYT$kwTjsO&uf}2eyCgj=){Z42fVE9y$zq0Jm!U7dWm|2_*H)IIA|)vDB|eT}`I~bN%OHwY9{&Ki^S6#SK!;ZOi2NAPlm=o5*;VG)&4iQ0`IC!HKrPgM4!_K1m}kkwfOJxXGM+?=`18#yAox$LdzIb`4e32^n*;TU;1c-UJbPqNX!ppmUNbpGIh3nan3<h~?=BtZdoAiD0}w{VM|q6EEB=D@iDtd3(H2jsbuNtAUYhtZWHe40RcPR)WKTC)=Ws>nw}(<0Ls*uBxZANfrQLFdgzi#i7#cRfJW{i+Th{qhSufblpqK_67`y1-3CeuB%UAfE9>v6m+}Gy(t;v6=Kh80ESm|Qa^-U7XC`V0(()HL$1w*8?<DyybAhV(L15#R75&cF=b&>;fnNuO3e#jRE#Kz2B<2|YWzaUXs&2rHF0#yGA-aDJYAxoa`2jZ4~8}5R5TJqRnUqt_~2MgOhLtCB(b7_lY+UBA%UkNxR|%jrz{#5GaP~mu#4vuK&j3zq97y%b=+Jvl{zaaS{1S<$E7WQU4U`HD#B=|C_o{ASj3w7AL(H00Yz|x)g_~h-{Ns~q4Xckzghf#{<Oswe-DM<i1TbTIvz2p`mu~uxv;@#U25TC=H7QY)&7=_$v-3`=PUfzusnJULp@+YPy@6pz_M9<0@lysLq=eKE+C`^c(M(Een=+f1F?V{V}fx9Wnx3t6+d$otO<f%rMn>}ursn-of#tq07*_ML`g=0EDesipG%08**?#N-H8%76>dq>D#KE>O=yd4IVv7IsxfIGwC-sT5<$|W5Ph(uSr@1jbEhtb&(XXYM~EIN(H+eVE5%b@dP(5N@V@VWt{48d?x>g;R4%9#t1EPCC3J8HRF*u<Z>z)neGkok_M$$=i!2hs2s`8)L|4~YztD7QB9TP^)SF;mkes6f4EZA7@;$2HSP!#{WjJvZmlR6#`^K?JZEu#L>x1EpCxG5=fCrQPHRlorys)*S+LS(Bt-Vy(U@+rhabL+(6jCW}m$3+AdvQPQ)FJ;Lm8bZb3ovtsF(wj(Gj6CIj2sT^BS)U$A31c2f8=1DkdsHG^+Ec38K4NmchnEoha@f)Ky#?nt`;!C<v3m(!;rT0|3$7qKXr<nfqv@bnFD=u0WASypZ;xW2>^W^9Pe;X9l<J~nnr9xK+<S5USRG2^MBxmQG(G!DK#G|X<kZNSp0^9DdG&5yXihpV(+^|xhZU7mJjpr*!=exoj3B5dQ8mGj>7O5G}Q?ur}4I=9x|)jmz)mhk@xs*k@x`^CS7%(e9L?2Xp*L4n>XJrg5n})2SDcyy&#-T;}Z-zhOu5Opl}fiqd8(i1ZdKRJha^t-#`Y_U03-`T02Lk3y3dDic%<R89do6vN{k<k<L+$LMOW-k>ki<p(8YG!qGlp3+HIEAM{xliJ2-=FtCmSA3R&CSU*Qd=Gpv9Ac!vnHt7Th&m8Cot9zMYw#(upT|&VO6YeG=5=E1a6K~3~z%DmKZVh7xJ%-)c7<>TWT=XocM{0|;$Pe_peR2z-2iT(B%S{L5Hx$@71RjuITF1<!OY1+pe8uUAO_8pjJkDO}7*hMtP2+=_)<7Jt%r3&_9g-9399<>opmkbMi?cHxqg0l(`DT&*uqo1c%2J)``pZYStu-STygUxsc9KudInGVlTpv&PUPx{^NtfMbM2GUY<=>)#))p9n`;-BrgCpVCQk7fBptwd^lvDu783{JOW=?IU(PW0oygb!aAd$_yst#c|tn8fj#rC5nq93obj<9*!U32|;`buA9X6U4{D$S)?i=}B0x<01-U>6{Pj&o^Q<#-IWujr1ERGT>wI)~nbf|`18wwALoM*2X8<j_2(v(Tqtyg!<M4t6sL(#3Bni_H+kG98sVF7DDHD%tyw!8`a=x4$2v>Hk1D|LObhYiMa&igC`%F?PPZe9^j~0a2Fvj#jdA<zs8{iAaGEYJ#0=J<r(u4~yTn82S=2;cxy7S{TEhsjP;QAyohjW=w%JiuAHVd{m9cWpp=|_IW{Xr^QAWB=6+)XA-p&pnEih+TEdm6qPra6noGvwJ}MwhcXUEjxz96@Hc7cAk@x?;!!3=A$AZsKOkT+CyBbXShs1MBVdP%7oi#M2!b%^3`-{jq7aQ%)po^UqK;4nJmAt_TLXTA0h;CGEG6}Iza+OqVGrd2s4dkGXkW0_(NgcL;lW)7?e6ZLh^QFFCF~`h$+?_V5y2*I0u~c&^Pxx%y-!Au0^vLWFM&=h8W2F{@2N$VmP{?P6JedA%>b6ERt#TQC<)UdD!|s#m^veS8P6akNWzW>;}uhE$&@1!f`3Fd?@C`Cnduu^{l~EEZ)9q$$R+;_L<Z#{;pb<7q_0&5ZI8|WgmDItP0$rA8Op?^JPu`_;>p9}A4H@<9A7+Gd@6HnaRKBa5^}V3aa@C*oR|%AGz`HO19OX-Nb+7bjNS_{Ft%>r+}e11>y~>;y$9LgMOptM7`q}Da5a^S+^IERNedfv9DdTomJXTtP35M0Kt=NGQ<>|^D){~k_J61N4@gmY42K~T+KYR5&;x3s$d(4hKH9&aKyc_VUIvBmd<u5jF#MavDR*?hL%?g1+%GijwX5!(owv8PMYyg~`|ewBUEhA|>c-}lYGxdR<DjcGqZ(hG0|K4MF~ltrb0z9BiFCpn<rufBATt;IWDdp-eEPPf2D&IWyRGR+aBc8Ve3oKDQMT_A*nRr9X}Z^HD$_wQNTMPVvU-t_RYd}*qccN76EC!w+hU}$lx(1+Ni^dQQu`#}6W^V9yI{ppKzV4A<M%^_C^G@vnvk$=fyq`FKoc4nlf-5GUq{hWPEpWNyf&Y+&+^@~gsNWR8Ry+qwunTni|8h4QoF>KxcQ)JX?vhB>&UHwpWWKjVdTv}l<pfmZsCoiyU23r=zmL5&nF_<se-x>(dT~v1rO;igE|PN0*s#iPC9=WIxWs}ABYP@AkGI_2VokP-RxapuTdtLVn4vM6Dn}TA9upXGKi95cd;eAJcR|~zixCWk73Y$?&QKaAj0#)J#NFGZPsm(RRU%@qwg!7Cg!Z`7ld#iu%+z`+7RLg!Eiv-KcwR@G-^6}mEf46Vc@_huPeYz!=?<gHcp{eqC+K#uwi~u`yHa)-x9(fQO54KbU6PN=uJ|J_er__9#!jo+TkzJDhJJ&?<ijCA`19Ms8`L$KsJK)W4=!po#^$3zA%M4TvLl3@RR<;o9_A^%X(m`Vp33!F7~574F`WRiQc+cDX|QW>FuVr*1L_JVee!y^_PXsriM!+jT_h>p;Rp9rD?Di=I*+!;*C8sbw}=XJ^wAs^g;H*^AJ4vK;jo!4-{vr1k4;Z|2K8B?jdDd-xU^)I%B|`3`&-GNSP3iXdh{VzN8@~H_~oF?@#rVjeA%t_OTMIqYW=7ftE}cg*%BG!-AA~@wMBXl^8?tE}ETEg%tHAvq@Tyv#hiar3f)5l^1YT!oyJEh|Da5tgu*aIOa-}g{%^%EzwW}Yw;)QJ7XY#PsMnlzPUQ$Oe&7jDF*ft41NS+>IjwN^7*kD${K2#0>6P+dj)7)#HRBxBo4$<3l2(VIl<yT0(Yy$#z4Z-VgoT)F<KrDm+LT53JAyPC=ic7(3d3Ft<R1Imr8z}0*)Gi7LX`BG7(tK0#p4|hXD?apbj;`Tax%)Vftb>l-wZY>%1;H+`C7?%RDiuM==hJUl7BgNA~CcMy*HDVoWf)_vf$K273ekw<X`*MF|SKbQ#8M3Q7Bn+>QI{z)^Cqv96=k#SF%o&;i|H8MC+mXwyVFxh|6J;8S7`7KI-jL^rgc$@5(xb*DB$mRt}eOSU8stxMet;m?yj*!wb78Q4!_qE_63S(sMnL<~VNik}*-q;VB2tr5@)-JStjNzX$pqH9hr2pGbQy-ih(7#5A`5@5IYJoQ?>rTLi2TiH+5t}8P68hliAVJWBZ2^JTU8IPi$<nn%njFLF$7<=)ZC6Ku}ax2YHrAVf=WahxpV0~CH{!wZsO6V!!M!IkfaOM%%Q7V=q&cKe8Adu%^_)kmuwEZ+T-4hs8sqQ$QoaE9oq`?1D^}WJtC=%dkj8fKzF}`pjPtSA>M7iX(S}2WCKZ;_tnH3ckKj)wl+u_s%4IrbU%Jk9khy)u0sSj7A(@sUg^msOzOffOXPV!)c{l0$zlciy%3gcFHxH|pVGGZ{N7$urIdr35l?QRouM7ngf@B2B9#Nf>X<UAq>arYJoB%Wny<r-a!EhP@!2gEB3v$ROeFQ@}=uD}YlTUb~k2q!wi(>wWogae;8<~>J1B2!fBn6DJ`QQwl6B4vbN>Z^2a{RaO<yd8-{pE*-sm}PjC_&H6*oqU2b$)3{|T39kBjp;=w!V4i`y}(2>E%t0_zsFXa-Hv7np1S`0v~(x!?B}JHn+XT3fW|llq@0y1wO|%BsP4it5UdwoV0ZG@4Qd(<&&!~SY|Dg<d13EvzrDTl-gc3`LC8`PZEU^t(%@9TqAN$BSjpKCkSNAF>%H_6e8_4PZfDvNs4=Ex(uIDR+<HHhLYaEh-WQkePn=+;CB|3_w4}6OR<C@8P{Z6vY!tMCjnc}sU9oyKoT4>V2!?ip(}Ny6q#ZbD!H*!6kFeOFL|{=<nbUTF!GD=laaPUxkomi3CKD{VWG`3#S6sBu*(PU)f`EdSPD4DL$>V7SqO{igdi>x!(p5gQvTjg8*#Urx99y~wZcrHr(bw6MCg`o4)tw&|(K)N2(K3a$fR~ilCgn*zIp)CEW40mBlJH<cTmz}f<z+W(FrMk_A_8+mF+=!}QiyO!lq^_U64gLic18A;1UE_7W`2!rSsL^0gCLIOrQBUU@&G7SysVOEH;ZAGUD7S=mxfAEMd)GJb7a|@@Z8M1id4Va`LxT=OD~tpb1HfNQZ=u?m|6rTmuB+e0*Z_>W7r~ZrO4~;mp0eHQ*z?+(AyQ>awP|O$s-k7zQ`y_grj}z6nRrc;%g2vCDm#zw5vRY`GhG}G$OL|Y-)?qG46$4gZjclW-%>At5p2aIR8iUsFDHjoM$u)H^oE^CB2C`@n-?&kBTYlZ(rt_jW?pBwzhtau5B%|jB@&#uZiiA@F>}+$Sm*T<<)%p%GFH(Sv(p;@?VjH-n~T^gi)@7-0lPJT6z+?_FjoO>bXcS2jG0vr;Uz_NtaVm35IjgQZYK9OVX1*o1!YSEZ=zvlE^Z7_0?A^A((vV*NgqATJ7a~8qle@k!Is&Lx0+Ht5uA-bc;(;z{JZrymS+s>mqAfr$rc%4#5;`{T#R)A`MP66tvR*(_I+p`f3++^_r%Z!C$t3&|&t2l$g@e*|n^{%%IN_XQgmc@FF-UaX?M!Dp2WCPZDJuGzy;t(}1%1HPr3$F-ip8h%?8kT;HnEfT*F6?S13yIa#59j2UF0xO|>x>XaqKv@AR?<MGwLtAYZ{XRP1U=)igoYK+tPAPmxdpwjc9=D9c6SHmXmh>5Ea^7`(mc+kqYI)X{cl=?_bTtbTL4x8mz(vquc#u{nXbFA<@)LmVecEN7q#pyDuh_!1BsO1+D^&DP<1J9W<JFf1DSWxlu($Uz+K1F+z6ul_da$0dSx+QIs;q6_uV39Fpj8CVTo$e|bpc#cZ8EW_X#D=L4k%<7ZbbWjbV$+)-ikquE1qob>mEZ!<SKNvG>*2+h7sQn6p^wm;OtfvS?6KN7^Kk|ZtgAq{+fjBEQ)Wt6Me<i0_2+I3vlx8TJPV;BJ<YaN0G7TIQQX8e{F!2r>e&-|yYXU~*;YKsQPObq)=D)#1q45)oG@$cXKT|nzrA*C?VYvTWd%`!qQ;SGpNc8Yj2cm7E#EWwiWM&3t~|M<J#ey$@ZW*XKHi)maU?sG_x>hNra_8NZq@93#U|d2W)pE06Cs0vUjviOJESLH$&S#U-mDRU(&fcxa9zAbBVJ-uFXKAfC?aCKvmnDYP>7L&yun7YH$w?|lWHU(iDr)H`#2`m+g7`+-Zb3jlell~fTNdy`6<;LQx^=JJ%^=J;2`jw>2<>v%O5d({_t&jQbNtKv71Jd85$hO7=U;$%za=#Itt}2U-7QNCI#sxKz8c_nCDFA9k=O?H{420-lvQ~nRVCiC=jIZU>@#Jnt`(ew)PZXiWHq!&Jjj>;uP*5U4raeX$FRpn}H{}dVmAY<F<IuGzi-{6)YP?o?6JkbgGbqg3mG8W;!j_W3HCoSiYEX;DW62C&o*q24k6RqO{O$`E#wnT~NN`Zr<A3xWj%eKDK_kc|-kv@7B)tjh{93_i{;}+uGoQLnAtthy&lo2Sey_Fx#TIn|dor6Te#|ok}biCwM|Iwl;v__JI+!H)8Sl5Zx%m?IG{6(|iSI;zcFi#|M?gi$#^}-t|Tv!W)Al%qcb1rZ@XqdR)9kg002y72H<-&@DJ-Q=k&0rk>_c;5g3o0AD>JS?fmXWwpAU*i%6jdSMquXR*5W=`v~jq9Ki6Y@RtVl2wUL?Rsf2s=K2=Z$<T0v+LVecUt9~ys4M<tu-4qid28f)@<rU0t~-EM5W#y{4QAqV(*i*KTzZ2#$FSpwpwvbAh5WybUOoKF;!if+6xWE7Unl(j0bJ=YWW6gO)_8kb<|yNLaNznmIohb_unZY*}@B+R*$Xg-Foa5{f*Tg>vqm)COJ{{VUE(RdLw*ONj(%VTfhvXc&4QqQpO+_RgMO0UbsMK0D!n+c%F1Olq7Eb5XE!0Ma%mBHAasbr1I>LIbQJ)oP4W|f+<U$^K4dU_l`vi5!^D1US}N>reb*bJLr|#56h>nRJzJQ-HxQ0EC$YBsU$Olgh=fRW%5b^{#SDT>jIgkA}YNDK`RI&eGKi97Tsd3ePhCCv1D{qWv;Sjgh6A(P72comtKRj+Tg*GV1E$=E@7q|&|mE)_s-+8UKMUCSSNDSvbS1u7o^tD5RW|N3bppBC*#RNt@SzLEV)8k=`}pZbtxX5Z{YLy(!D1c;<{*ExULi=B7Ob#2^#I7j5Ax<9?i!80wa5*VE', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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
    selected = selected_models_source_dir() or selected_files_dir()
    if selected is not None:
        candidates.insert(0, selected)
    seen = set()
    for base in candidates:
        try:
            base = base.resolve()
        except OSError:
            continue
        if base in seen or not base.is_dir():
            continue
        seen.add(base)
        found_models = list(_find_faster_whisper_model_dirs(base))
        # Match explicit checkpoint names where folder names are informative.
        # Content-based file validation remains mandatory.
        wanted = name.lower().replace("_", "-")
        for found in found_models:
            valid, missing = _is_faster_whisper_model_dir(found)
            folder = found.name.lower().replace("_", "-")
            if valid and (wanted in folder or folder in (wanted, "model", "whisper")):
                return found
        # If caller asks for a specific known checkpoint, do not return a different one.
        if wanted in ("medium", "large-v3", "large-v2", "small", "base", "tiny"):
            continue
        for found in found_models:
            valid, _ = _is_faster_whisper_model_dir(found)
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
