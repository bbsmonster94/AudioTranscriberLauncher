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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxG+mhVIb?@^PZLl^1#2IjglxS(>kwdMP5=+!Bi=-?&qbV3W=-GvL27m#~UcBBaQH(98#ImB;sXU}ouDs;M4<RYhrYMQ5(ihDBg1;o^obCp?0nBif=q0KWchHy9r@PO+PxmB^XUy{^^L(Ci&tu^%iPN0<Q55HX9>!7DYN@hxC-KvatM6ZAaio4v<DH!_+EJfzrhcVG^K5sXhtuL~zMZ7;m}f=H?5Oye^I0+pr@S>m>;gac$5TJccvhg71>rbvmsLeeo`*B8nyGJ5oA~+eG~8B|H{erL<VOkMuF9`ON3GV)t*zT^Ky7ST9l*u&95>}zJl*HE<HADlC~pDIE`oK#DC22vciSw>QyY6b4r~1H96SB^^rOYo#e>sN*y5YT{nOvT#}|voi?0@sPw$-GV~ek`;PfsQu*I{}58?CC;t6!R-^$aYKKpL}onwo?E*=4tCyV<4@+o_JPJ6|!`eWW^P<2O)^jE0=0{;I7+AJQjaU4y;9T#_**-!z6j{&u3i>Id_A}(y=XE{&3gWWJoc<QupFpvA`^axfCySdZY4>FsUgI!>j2GPRB^aC&Fhq=w8aU1|f18bg7I<IuHaK~~4yl^5xx;s3#t=);oqacaHD7Tz`OHDD(TpsO*X&eo$x378|n{VFOy0&@S8UZ4>9|FYC=st2<{BX>ZoNdq_AoV^jRuuoz@3S|qZ*;po8X!UP5`<#TSP{${em>si!L?|@fhflOMwswv7{S`UFB-lZ2Ygz>-gv2dvDLb^`Nq~y0Y9}k{yYd{FO0V1L#uWB=9SG`>o>36xP41&lBa%@jngp6GpqIH*5*d7dk{z5YF*!YOYa7}3GLUnHm_cL%e!&q_S;&Wz9rCa{T<bSC|~g*E<XMa!qf)3R>O4^Lfbrry&msbtyb&rOP-{E*)6^^16~okmF0e#_t^v}Bc}q`5B(GAp^tkeS|{A!<0%!eU$ae^9iWDPsQMsIgRIY{VV0Y<I`I!}8ncZfwF$m6Vt@PakHCAtVt;{ufepV{e0BOML$*Bq80mlUIgmTB%za>r2SE0ZpztxYK<Z~$xp+uy@agG4AyW`Gw3Go7fSgbT<5nx+6NW6|iB-29)_I+wAREH`+9-HNVwDcUe3xk(=Eez+Y%8^J77e@t@{mnRb{J1~bPlv9f|t&*_mZ8|4>+6h9e;ep03Uxo&Dpy=2<IRMW0vo7wj1v3@+|N8<MBMjW|E2-5cznIn8%gy-r+m}RdK}lVKNQJVGa}?b!GzGjHrIR8;4`gW;pEj5e+a0QRyn~M)m}J1$$E$n4~2@fDmw@K1@L1PU8a(#K#7MqSl!3P<BR^x2B+~cxV5TRkY9-^B@g#E+h}FQ81q+86ttJo1q%?vvC*>uKLpqm^h4JQ}e+^r?&W(SXV?p<GEZ-+xq3)pN9F7hX~<h#6sqLNpr!uJlgevbdXb^4-MViJmsJRyg9T@b3crr@$GcJvMumGsM>8W-v#}(8&3o1)9Jb0=03PP9ug%8L_a-(w!=|#%OLdA@K<Cc7_htU%c27eKTjj<Cy5_*F>vE7u`>=lfXqvrLW}@AEoFqLgN>Z|hp1Aijp`y5!!A?<C8|<(;R3sKxhv;1la)p7nyAE9mt~u*0${DEk!Vk><K2GuVsO$wp2@!%{k7z5vNZSpf6Qo>Rl9femLSq!WW8?pjPq|F&)~<Uav>(bBAy^))E2-?B;WcK*+y%E!g`3xMT$D$LSQ<yGXce8_$oMk5~o-Th)Pprs92@wVvSC8j5E;2Jg^h$nqWs#vM#WDN~#M5PU40cp$VUU6u@^jpG?BTVqEA}j^M~C0tWjW_dE6u{C!&>f|g&OG$l<9fAkBvM%JzirowpFwkDHV!ckC%87YHObV<Y6<!KtHwsrL?He@fmJ@*i;!$)KyF1`c}1v<!Oi+?%&1eFk2Y^aewk`2Ia{D|ztFTqZ{i`E-7xDWd68_;KH`#o}{^r7YQ!;G_=^9ZSTLkui1MEp|z%XygcfNjrFp69Tdb66)>7L=X<hTu$4na&a~@@J^w3QJ+Om*H<)Eb72=VY%ecV5N<xamMXQAPS(0*03-)Bs?i@W&u<T)!Km|?Htj+p(U*BauXaZ_QzP;qb7bzzkx%#^t~U^A6V=u-xn%|7TjvLG)ozQDx92AOW&R_n#8uXE~o&F=d}#=W$*Id+rI)$7sWUk09)eZmNP-4y%?u-eB5*%*)Yqt(5!<}j!VN-Yr5`Fr#!eJzG%x(=WBEXB*$IB2cV-k`#aV>yej`grP)1PhsEgjF1^~<r(B`GR@He>1Sv=nJ%rD}?70iSz+VBX`xIP*C+Mzd12{mY{{jBN`ydwLgN(i6_SorNBvIj9fbAqG*QyWqUKGL#Xa1C}D*|Qjym9f>S6{t&@iIHS{1PLdNYJ#2k6;Ew2Aq`Bd#At0g3}LObCe1f=;A|dy<~Z*k%eF@=tA&&o2?LWr5vy<Yl}P!m=AOS&AJcja-XAN%g4KHJmr2gPhMkj8p19>tM{+`1kjm*V$T>%Kc1s!;Q|~bSCApM<9I4%tgxGwn-H3lRGp>b;^%R&f*Y)2<s2=pTrqM<`T!AxZzlb)I?kdV`4P=dbhQSP!4JD_5XS1`m2S7~PbPT~4Wh}QbMa-UoCi^y&IZ>8o!%?`+c%)JfBoi_L9eI$#^(x;g3n1@OrTVv`aDrG?)&&R8PB||cX`T}2^JbfEQ^#S-$4vu?;xJ%1FhMc8$a26@A`GBf-&@}8`o}ZIJzhh<GTD1v~4C8oh$=uCAZP8_OkF-oW0IodZ}3=2$6RMw~1+_#ry<peI97~M58V-h%Uqm@0tYG;kd5)4*WENzfEIJe4xnSHE<bF<`!H+w9^L}j1JM^xRkPLlJf{0@IBj*rdzj2ZuW&kznt&A1dQu^4hFkjc%!B{2kf}6b8~)_#Nb#ZyGJaJrbn-_Am$lyYRbvk5S}XF4_b5|=LL)a7Diq$HVy>znsP8kw(ZpVAUltw#4PEtDmO@%0)$+ZyRlG*h<}FNkvmTkGH%X`l3stLK+$)nHzJsz<Sq9HKmOZ?|D}0X1nNAvRqj$`?P1$}t^b1`j~u`lN_q<M#t!z-#isU;2gAibcNYJ>xO1iR4@FmI^wsAjorogna7Llrh8>P_Peuz+cmgs)JQfzI3{ps=lw3(Kg~4>WRk)arG!4f7R1ZgF+)u~5UK+<a3cO(h*Q@Yll6d1d<r*spSgOL6Atp~?f^(!OTDwH8WWS70`4|jey}v3G05UI&=PBqiVFjb{P-{q*yJ(<Gk^*=rDB84MtJ8J?E{_76w1DdBI7{V$45+3a3C$IvLE$T-3aTIINPiz>gugxIQXZHfrL}sFE&d3Gfnhj<{c?|N=TB9T^`Q!r_Q8S%JNp4efW9dj!N)VK77^ONK<kefhH=66zQ<1QKsA<sS+=APiss^Qi^pw+4E$a^z!1|NQ3(V61qMMl@bMYh^kj2E0|bMpKEd{PC8AJ;us?^Iy8sDr5fK&ie71eC?tzo_jnTMSr$^OgJWny6-3HD<4M?<rAVAL__|rWbnE=7+_JsNmyA1mncNqo*jC=(wMfwQ}ze>uNW6K2*h_<qofoSX`{&>&d;kb2{=OssDAJm}d;itP3=GMumHX@oA<StGOXK{ky3H6g&7r^9Lu&=vKK@%hL37>hq$0JaPsVF%CFA;=Q29^qqCRC_>Z0!T5ZqKKFdQ^0!BH0b>ZqdHJPCB0xf5=658e49s+}~?erXad6<-~eFQ}rRoWn(|8a$6(Et<w<@wU<mciKk$A0GCNlLxN~)041+A;Yq7UrRaT=kf}4fFgV^LRbPl50ZN4+1tQQNDyK)x2ES_@Cr6INh#HscSry}2HJ_4fYhsWF@7P!=Yw_>Ef^?Wt2oQ;1r(|~I<f{9QJpHgLS`2~ls9$l4&NJ&ZV1!@9VMI)rIAw4{N8hRTLLaP%Zx@8$)=zan%^F0Hu2qG+HRs7`@Q1I*K88c(wt!0vKxiY1m2VfZn}F|!W3H5^A%#TufpJ`7u6YU1C>AgW)gjDA<9L?LG2nZYluh-*T8Cs#@k~F+1{fvNy%wzwrumZNv?~j=%<64CS~47P)x)+-Y7e6@5B;f(v`UlMGL&?|Z^UarAINvh*zGJ{KltyDK-ti7;8%;M;#jicZ5Jn%lH3*6-~M?m`}Qm3$Pc0h51+Bcf1)lU2mTRq!yWkX`Qm9?D7=sGH0CJ<wC*BbfJ@JI#fjy_A9Hsc18M(>6glc(>Gnf^I#hiK8uIrhUdVEizfSLd5V7Tm*}^~o5Fe`vmdf}GnmHc*eBBUbK+XjM@eI4o1<Az3!ESlF`XwQ(okUj7T3s_H#fqb)(*7i;rzY*nct#=*Ac3WpolV*VYC!)=xjpqGJT}s)9gF6moUOv~2thi72MLgDtZWPCh@?Aw)=q0cO4$~jfz0z*Ke3gA6}IziKFvcw42DBVP>XQr_3Fq&j7y{r&<M;PsIQ%@>Hq*hEU=Byab5#L1Na5;D3^Vk`!n*6YwTat01hwf%)jpkGL|u@;a=7im}_I<1}zz^sDgg4=$+7&DUTj9F=XlF;EZ%YmF8t|NI(>uo1`ET^M*i;ls}$mV3GS^S*A-`o)=XpsCt@2y@#U)aw;1MqAF>{06sia1Ct^=6t<>n;AY7*%#pw|5$!Kp7ekhf%MnQH;lW{B*R_Yvs-e{3W!b7^#bPaO`HK{?MaK`K0DLlztB5s=Kanx;kV2~W$Rv<<!!yhXAv@tQ7Cl~kefrtrn>IWBNAfjDvY`3!m`N#wWfWlrI|4w{ywt?S$o=n>IP#1#QSOkn^Vib#k?u^Np-co(O%3n>9pvEY$K(t#Li=-pAvM6{k;jaZP0)j(2^1?P7<X7DHe_A#Q_Vsb1pQifLrh?2WVa^6MG62?vC?=X83m?Gc*ui7LS)PicrHv)RBoAw6F62Cm%0&8TWm|HsFxK?0)&1F0U;5jR5$g(5~u0pK#ZMvc%Fsl(vujMM@n>8i;GkOoG-p8*2l0=ZiD5sVfq1pjk$u#XOm*p4EPo5rqO-44T@0a%XCz}%&w0f0ee9o;{_HAJIRhX2hr7YFP?YYhNFS<M8cn9Uyz*RJv@WKbu0F$w#NFomzai|#7RY=IN$dgo7DDZ6}thL%6KI2Z-<yEFj#XhVFVgmyQ)p))6?2Zg`M&Yvp0%J6AGzJI0o7zjP1q!v@@3ia;QAT&q9FpD~2<;K+&8VYKJ0Q_JJ#tY7SgVt2uD7PRPjv()u9%{T!AE<LT57=7%IM6@W8RYFCS3;&fC5Ne1LZ^3EW0%Osvb<`$_u19Jjxf#QJvZEG1h105ZIe@Ep+D5M-C*eEb*wOZ#`=l}d4!?+U}yFzL{QqsJVMRfWbif)Re3hrgQJWc%Xa_mHLOtXAc#H$yd;c=Of`qyV-j7}UyhoGsB$l>Q5Nj>CkbS}AF&?E2jTOtz+R+x0v12VVo3v(UK<MkWwm8Vo9$O)+PmR=CeXUP%zLs6m^3oJau!f1{wA;Xs~8DHHI-#`YlZBKcPT02+f?}#rMF%?VJHh9u0)2t9pkzZ9k7D~58X4QegLI-HrMB`mpEgZvPKNzqc5;Ij~U|=1DLB1<0E;h)_%E7zvV#qas)uba;JOrdO<=$n6>1U@O=@JS?m~syjieU0I=p^-L91HAfGvwANaWQ#udp-dl05}(&SL%`3VlMIn%t02AlMFq;7VTYjT#(;TU?T|3Sh;i&lm9MV{Nd$S+^*OZ=?u&Kl9jG9wU4|k*=uMG#No+wKWyG5IiV6;RK^@yrzN$xTayV&Wl5WFmgz|ABEPOG)v0c<9KtQF83iG#aLBfkd~!xOH)L}ip76bp+zOJ`t$SJ~SPm6~kbkvEL-`XJfd`b5rlTYA*ie-lhoHE|d7Rb|C>RMgzhO*mr15l)%Dg(%RUnb|qN-`Z5UlK+4aD}NCZZp&v#zjtIz4m#MLyX;q)O?evMTS)X<VgQ7<mEa;9(aafv$ULS><E`wJ+<AkyM)n5xV>SGz^H_Rt60%3et-+1$lyiVS{hLcz?Y3oFe)6Pk&2krG_BZ4<k<RQM7>U{V%~g_(ZqA=>*`Rh!SNVe4s6hV=2ZtE63Qy^omLAf(Arc7Pwl;%9&5B(~m_?l28-uSnGMh7JoSXZJW^nhlo%vo<a)){E134su)rw!eGXfi$?KZR*H|h@wklcCel7H>Fv1O=#u2!qW(lK?G)%9O`%S2Brrwg4JO47w99PF!|tPu!x(E0o(ldZEgeSMp=~nGr6|M>A_)%!EG7w3w>IlJMxYNnT(|(ua7Pe@VRuxC?1@4&T2<Q>r~CSXD&%1;gS9o_Cjj77&zF_d*Zq>h4uw6G840#jKcIcVT1QKLpumH>4BFk>KJv(<qqu~<#4|aQlPVI6h?{`L1l!yZ+1d}t=us$~1>q&wiAlo(kokLTQKcnwJ?&Ijr)V>PWvUg!7Zysww1^6@wKS$q$X>>z0Ev>Y<H2~voOd$ih=kxD+|c8bmA*PM)7LcnyD;sqWv;rouJI{|3`z{d&re~IzEUaeeGJDw1BvtmyMiS{sqqx*RrV=VK0N)Mh%|`ID?GvYy6`#3MWn^iZe-vb^lagLSS-T`Y%wsmsEH)+WnlDPumTh7){TuT?`+)kj;Z%BAHE>#UjSoQB<HTCa*@oq7AR?9gO0;b8rae?6Thk4bPuRVCL<_wU0DU+pTYib6#oG!s?LZW5|KZ~xC&U^wsw616#IDhyh6dH>=+po!h<T<X~Xb$%Cr+a|ABQa@6QMg`}S4u_SQQan<89St9|dSx2|ozb@j^nhH7Tyr6ADNno+@5M}$Bp5{9^_WzIz1*OE?ns~Y206=ddupUlD7fzQCU6rc-ovpbrO1lI<$ROT6G_~pAEp*^5~9n-y5LzxbOK@v5QkT;8jye<+z9i7z9<ALeDHY1g#WCLX}qZzlC*+(It2Hw=)1}lyN$|I8;zaJ_@nF;7NgoJeqOtzx)eA38xYeUBW^(9)$DGED^*A`<ASh0JSP}NI3<D$Dt-;zt~;c}BSX`EtPTt!l~v^`LmcjZ>W&t79LKl0`uDi?shY~!WAd&qL==s%;V=Mxd_R6$+yu&c;nr2>qe{$4tN7&?87EG{IiIDi9jKFqs_)2QlZZv%UcbHNn5A)cL3fh+!aQ$CSFlnlFzE!pN7Oc4L|;(d7xgZ6W`5XK=9o*(US8-R9LuT547nCXnZU+Fq{iA2AHhk(GAwsUAh3qK4;L!y2pG-1?q^(w(JBg4P}D6cETOv9#%vj(TsEAhUPMA)#%w*L;%?q{^%kJYIm9(ID>B&GO(l<Q}xS|893|Amh8epl`&-kT%}_*$q}&Bs7Cg85?tUJsq<i!FU(YUyxJZMMgc22+2w9r!HogQbdDdc|_F9}Nf`{K@6=HpNPbWe}#no!MIN4t9pUlf~3u7CMf$md3pb%>Dr^6^r><7VboayKbv^W8ciBlY8CFf6G$ukiGCc1P?xt_#e~16lbah%v`qkS9N*y5uF&{6Bdp-V*urdT!&WCN5qe~kF-G|c}sF5?H2U@q&UN-m=@HEeXIrRXv3>n*%i}8t({yO!-A9-RT{TDuP}z-T{JtT3MuO=W|OoY=XqrxDiLD5<x%2Q3lBquD^evZS$;dpZUuNXA*;k`TQn5GTKtLn&Hx1XsTeQRJF6qkq~a*EacCa^@B<K22dEsEkB`kz)=<+7_zlF`%Rt*AHeJAwYapgta!@)i2p0blYqwf#3?(jYHWa{0Xhk?&&ZA#V=)&PB5RX65mn7G1zz&9&M)lmTq7i5Txr7Ji0wUKp_fs8)2pUlxX@a*R@q5Db#cn9MLCQCIU39p2pMsYU)fr`<$<&Ug#Bk`5efwwBdK4{wh(+Ii#jdb7;D1~4-940`uuGQ#rXwWnQ*t*Rr~^mIy~ex_G7nRV=RybcMzvHqm;khKP)=SH$$RiAR}UtIA6;B-XhDM)yFltrZG<d2FG`kdNhn%Zx|hPAr#rCsRjM*pKTC*OaSP^AR-+REf^ZZ+HCoA%I$ByIpcT5#2DFl$g;+$_f?N<W#2I^=sv1{VG^Sg*z5esmYxUanmrOo<@QvDaMJ8W?kBTlVrRhGw;!-l>QS_5S-mj2Rat*r1UVLW>WNwb!N;6a`vfC}0IdCw%I4T+cATtvs^g9|x{(b{;<`LLICZ;0Jzz&okkmq3dPh0u4gDf%K69B4Icaltx3h7Cys>{{)3a_C|K2^!Mx_@B67f$5yiLQa@az~>U$`aI%qF8NaO+_WoIjF>TI5c4ci&0Z$I&?fD!Nx%9C7slHV<v7eOy<++3=?zgv<ODn9|Y&|_5zGlW8C@<*N2~2MhxZ{qeL@zCynQc-E%NUq(^sczn|ks4Bk9M&Le^lm*Igxl6juh?zOhrQsU5kK)h2l&&r!JC3WCcGQ5{iUW>#MK{)XNp5DnPT3q<F9XHHkAdwlWb<9^v_;_H+Tgoy*FbmY3QT>sO3wT`_L7%v@K$vBiO!u6o;@JzrGtHmV7Ft*`CXMMuD8fr2VVz^5nHGDtwBHk}!*0<Pj6VDMapjWe$<He-*HaFw0vh8O7UiT;sRgs3L46mNp<tam$8Hx7h%_`Bos~fq*;WY|^TOWSd}nj({mn9cgBD9kw2AfNi^F66&b)*`v67P!ETVvQ(tq(q_>k2o+)lJ3Py?oA(uMxIgY`iqg);SMe853I@p6O@Wnhf8To!R<#_Ct^^lB?N78?a^V578hZC9**1E*+B)dEAi;qhLd?b8nIwc$q?$#;%yP$Dp?napY1!{EP6syL}<eaLL)6O##+ym}#L{=aznqF|eX9ZCWU+d2*LXfBVZ6^hbYAL#Le??_k0$jZ7w1!aeTDspV)Wd?)FK#0E1mNY?c<)rESsEp28C5=`ov<<wZyf!IMn#r+1zIkO^@+=7tCd5+(b-BFksvE{L16@R5ZYU<??^6m9f<(!Jr4>;Plx5dsUqx_}baje*rOWPc+}aD1MBb9$=3^g_V&&sS%%9@nGQJvvV3ysQFYTA6qd<8TUJSAfg!aI|(gz&m(UZL6teQ7p{w`yUOOx|3GF2vt8DPs)lrmL!P}whI>gkckBfQ!cG^Io@c?d>J0l^D%fykLHQ=!US)&gb9lhs;i7k5gF2(zXLB68?_W((*T%0fp#ec`#W7?uK1Dx_!}>7&I{JJf&9Q#FR?VJ;2jv57J9XNl*J$|0X~*XeqE(9!0vk*cjFi&2`M^O_hQ36JuJ%4G2#UJx&auU(G@l*PkLB+?Zr=-u0N2_Hozh~fdPU0cs9*WLs&p`MBK3IxtZeHwI}OtzegDma{pmP+WbT#}yj(G*pgWyQ`*ltkjltFOLVi>ef$UoZEgZit%#<tBD2@15DW+0dW%+-jFFmu_)I3YhD12FKe(=bA`_)@czS(z%wxZBQUrV5H$`Mt4@4bh=j}y;<!Nyk6sIN%>Wy27TZl%!ny1on5Oc$&BMH@jpt>10P!ey$nlJd2+y9u=mqA=b$zDG@ON$psy|6HlLtG(Cso4R_#`7gHl8D0ogt<j+4_B`o|bS#(t|ubf!*OLQKmd?lQz)@4L#+Up`{<rp9~LbC$+9U=O1(+vUL-m*%;zM6AY5+=dgk9q4=(pMxl_AsM$pFz=YM8L5d!i{g1Bry3qwaw*T4BaM278J>l@>l0H?r$qjAdbHx^wjv?(xeIMouL7EzaeftZ9yaQCev5}N)B{3>5d=;~ag1E!6|-#}fu-+m6!$nxgS4EadPs)ex4ckY+7*wSROA`GUQ-V+0BKApsmEIT+1hL^=&ZfH_U_uPsyL`%(O?O8j>QlsMvW-4mhYK-7YwIw*B-Ibo{U)~>fVLU0bYF|;*%Y!dw+wcvoOO)%r?$)+dH05#a%kY3;@3d3fSMLXK_hu=+Bcj5WMtR@OfYluR(~nE!B&`?j{PL1e4CCzYT@x>J<&Hq&suuhZ|HQ2}v|_{UAV?RBv0Ij(R0>mrs*{wFPE<3dV*MYD{H_yE`t+X23z<{Lp)mZB{%Bxf;BG*r8VhaBVRinsTsY9@C(!#+42T^Kr?t9BfT6b!PY&rs%wKj40MqQE)-&TG_zLa?n#=4u<?{0DGJ#9q|Zj7<GzmSq4SMfh90~o8->ni&M6lposOD{h~LPZy4-(!2H3~c#PGcbhAyIl?nF68?!*}P`>4@-`u!zoBdjRZ2WZny88Y8&8^MrKXdd)eo36#8gRifF$H>)Ft8o)P3iqJ+oDK@WxhRv@^FL1MTIAl6l1Ov>k4qdE>NcSuq__QpcRX2yU)SrFJ^Ee9*yDyd<9xO%2dmjyx1y&BJ%kJyc|Q%61Me7W1A#Ro8i;F?c#M_u#0CvB}h$u&74Cx?rab5b(8S(V)b}j(@yLtpO&5lMp;(Qu5-LhJicIv#}}Lv7a&<Re}CK0!f{j9H$8_nP|dDwUfpU}vz%srKCsqo*eD#)$=I4ry-1?q7s!mv-+|wih>Y0#G#d;ReB9W#MX9Z3+z?tRFM-_3Q*gXg7iUzx#$VpLhJ`cU>@BM0Gp`NlQPl@vxBV&UO3SGNA8I#>DaF&mD|1$#UDCVt*~|JfvVGR;p3q2gpf+1|Pr281O!t{C!I7A(9i!;C%!PQCElcVP#jTPhZ+<om<R6L_!aFyMUT59PV>AVL_&e-Z+K;LyK~%cx`LfMe=qd@gc*>GAC$VAUGiEZ)8UL$zFHMmcQ<PWkrqc|fScjoKe4!gbjrZP-7E7R`GVqjw7CPE+{z`3KypYp>zW1{v09i({Dl1bBGOo7s`)9GauL?UGEFB58YHl~=r#G6;;*E?#B`tkHr+C*;YkdYsu}}#s4dLfl<K<iPEqwJ}`X`hL>3OK1Jx@N$CQ@o|9ibfx>MXZ~_I6tT1J0-ad;', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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
