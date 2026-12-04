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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': 'c-qxHU31*lb?^HtZlGZeSi8_JWh?SJYnP@dOJkYjNOGKX%|XCjEQxRzfB`H&!f?hPP27&vxM|wyL#LC;OJDj>Nw#cBwxpT-g5_VxFX=hwe&AjJyQEXUR5RuRxL@a<d%o|v*P}F^FwYxJ^JyA*9t$T)oaW4rqB!^SFpjcDLw-wl5<krX`Tol+j^y(=-q{JG9r+q(@+no-v)ySPj@8?AJ4xd~kg1y4k$TL7Niqt@s%aihg2o6T9s0RH82eckWD3-57!LAgQKV`H*iKfH@4Phe^WAZ{Eeki{l^5hk3Cu%&Ux|(yjoTX=cUh0>*nla3%kvyJ4YGK=AJ~oyNC~360r0!nts6#Jkmh!~$+A4Pv9;r{+J6_=>1U^(%%0C4oPN$`&t~^ee*-UH%^uIbojpGN`1Br|eTN@TKgADh_Tuy-czrZ`3XSeJ^7N?7zTdwKZ1&CU5%ltOb|1QY&TdR;-Pm=15HuMSeauJt2FkyJ|DHje*+Vvnqfxly;)*jH3gF{o0PV%>`RPXp3mf@a9;DvEZkQ!O>NIdLFYwdx5nv9Rx#QR$W;UUNU1FBjqlL)yhh82W=5`Pb;vqoPv!?l|b+wg+JC?)y3rC_$cPGegYj@-Y(J+a_D7Tz$LryWy+#uQy(>Ur|H?DhY>(@3nZm!?8wg3=Z58g%JXujn%g2O?O<ZO+8fb6@7tSJ7_@3OaUt+m@78X!UP;)G((SQ5-zem>X@hBu>807NkeHp3(shY{fReO~e1co>X}zSmx9FE<)D*WcRs8Nerz<4=cS?1j;Gd}uZ9-d<V1vwHjH=G{A5l|1#MY><XYo>`4+8|!P8=EFD&tj4X4xAkVgr%-=&WBvNgx4q4kyEn8leMz9*>N~OmQNH9!L_R(b!_)@4mcz9qK-)nIYdzSr8V&E=jcaSSyw#P}8*5#LT-wj4$+(0JT$tmNMx*h!1qah#b|=`G0B7;F&2m4@yKDq>l+y=TJ^dA_r;97hYbSxf7o_xo{hF-<E?^k^q2hx$9cEoN4zt`W)mf!))0j;hsY(4iTkJ0%{VQ-PFyz<p7nt^|*|(=(Fl6G>&yZVYUjlOggWU%fdH_uF2tGcB8ptaQ3uh0BX}&o9M`R&_h7dnQauE|MLELBzgAqdp^7tCr4r{%^5eoBbqL|v^SUL#vU8XIs8z(_zTd9S!sNpP-o@`Vw&tSBp^Q%4LoOgk}m+YkeFks_g#~&OqfXAPXbM|g945uJ8W0vm*Y&YE54YIuD4+hf|tBGZ1z!HN!Vl`Lv_f8Nbpk$6%aF~q4L6`$SM6C($ZbCdV*p0(Mz$Q5C_7M#*1;Oe{S%Az8@N!{5O<<B1?*c@I3*}(~;&~h&1VE~+*Hfj&g!`f~(xEj5B^R{zFI%dHj?9BJ%mXf`2uH)|B*_p6#BPQP)XxTC*t_nJGobP?f<?`H%T5LP7RM`sp9Q(Vrfq#V^~Yg;<RL&f8IH(2m{Xnec@XXTKsv}N(1wPtubu{=F}x|%O>;ktpz_^xy09)t3sBPAUcL+3ZZ{qep-rpfw(HyA>Uc<$AU^%{2<rB?>T3=|KMj9H=7rIB+kKTcfZ?ZUgzW_Jqvi%~oFsM@01qJZ5~mO&z)A}l!OLJFC;lNSV5%dV2sN?`#XyPjE4y@wUB1#5bDD@kRl39rvDOt)Co6TZq)G(XBkOp#+g=`?bdM+EH=|!m%qB~7@Bhb)CRw?8ORotE;APfnx6e8M=J5m`E*FRx0gHH?j8V4$FOhufmSh{@1ch}URgn;Nz=gncXrZD4fj7nJqd3J<08|(*eaR}SiM4g2L!5!`4u*C@O%rTLD%k~gPf5|Cz)9RNBQW9BkB0D`O-G~fP>l=CiV++!MSx&G!1a#31ApJ<fS{e&CA~^h!-uYtYh)+8U|0-xZEG}|BmoNQFe7D9h%RAryFr@9scl`qjuqLfZpS@DTk;VZl(Q$Gp+E<@Z1yjwpQ922`wlhIC!zvanV*nV`2?)WPtn$c3im<3Jp+A)mf|B<NFPF%A7%l&J&llh*Z9C3LWD03KAeVWFl5_Pl;=5Ma|(C@w4n5aZm6FTD$_~gMg9aeoU$t>dl^349H~9a1$2p_!KNFG<1Da8L;eAZ2#3lz5&a2qGZ{ibU*Zk~Y3qpoh8DNUi$!qovp>Mn4ps3}dIk<@)BAozKY;9Uu+LQtA>3*<G`ku*l`uJ54SjjSXcXJlDyIT8wU;u~mz^tnH+}`0E{bt7&}{*eTg(Jad^JwtGP&tAvSF4@u33A992aJ+R&~`MkAvYRf1@Qsov+amkX+z$J^&pRu)ksL!|UQ7D$VxcDj=iXx%^sJpK^)*8f8~Q5+o-@^e4Uqv*%NI0`CT>?h9}vo}zQ34d4Ko{wH`7?}J!~4>ESu?Xc5Nkwm#G0=5&UT&p_Vdr=4&&ipZ3l?2M(d29K#*Irv*zQPW#yu!$X;xui-!<hkr0hi|V-s$h~!|6w^IZBBObnzjVUa-8-$Xu`~y5RiYWD7)GAqOnW+8{p!<^v5tv+jes+z-&O4F<bxFb@1^n!L{9G=x=vTJNv?6u_B)V$T>%Kc1o=;zB=Ct{_8h$MIOmSZ+7XHz72asys`{#b<G_?02|`m2<SXa>>XA=|hhod^6#-Rbl4k$d71tqGQ$@^?uxLf-sgZSKIBTKN{u3s27cTt>ssta5{|Qbke)oYjv)6?{31^?ycJ^y-r7ZnP&<Q#pfh0M(|aDdX^{|bbb6y1`{vqTp0)R1PhJA(IRBY_YecvdKgdho>uMJ+E3TtyLF3-U<|!z^XBH7ql*GQt{WVJw#|g16W_pE$!)Z&y)67yz}{f5yizX_xX4?<Wnvm>F+TxYKNxEIM58V~h%UsGFHQpMa8Ol!2YwpCZ{1iUA1HG8I=Boda}}2m?Q}r~qeFB!D5R{M<TL_zea|+e>Bb$Bn_cey&*ytD0pmKKg28SpZ`3sBfE`zLZqARA7#yo)_lU*O_~>;ujDw6gH4Vtw;GQbL4_b5|=LL)a7DlcZ8wUb<O#?7Sw(ZpVAiId9#4O>lN;gQC0t8%{yYZvmBmVT;TkbST$hf)4zjV4=vMYLTb+)KaQ1X`hqc{KZ(SK>)6?JtH+$wi2uy()czTW-On_CV*3|~4D@Y)7;-^Hr-o4x+*pIfv4nSH#{`a9K>8Ey4>2`55@D9$OAo3O%B?ulpt3Qquri$`UViXeqBO39V<QW#8^Tgt_BglRDF$9gzII>FMW(WM<#_ISToY^kL*T4^pVuxyCYPAO9n4x=tO$M6o-&||X=_E(M3*5#HjN&vg)^b+HfakoQ^+$oc|EDHD(RXbH00QStfbw=gvk3v!NAmlT!U7uk5^HZ=^?}4sHEA=^#VxHb3)8L7WHne!m6xvcG^BHyWX!eB62w^}#5g5f?;FF7dnIxD+sFBYg<lI<qd2>1U9!VI9;PDaoY~x@6?u6(<20?gK!v=$I5GO~VJ!2LHIndUgBLouFFP5WBOIops#2N$|2)1Vbp(Cq;O9>%2)gD0kw}qud3s80nz*2HcMwm7G6Al3t9s`zf(H>)O##%g{eS?3Var+8~qu}xEIs7~Y;C_eQ^O&=UtNjy&$Dfp~z^Ajvnsw&X7~HpFALA_o>tJ((8X+VrtTvT%I1Ki~K_I#F0=pLaJ5ikF;h+mrWB}Yx(I+2eJD8VuQH+d%SeC)j3CBYq^2FZ`$6+1@G)@lqWSgsQRd<Uh@gP@SXlgx4$O}cTDaug@c&f}B#FJ!-F{q;iyk%X&s7W|;=v0S$DSKTTP;|<uQ;sN3k&W6-1c1oTapVF@&^Vrl<~K%kJXAo_XfKKnKtfc}Jf~Z1<^D1bBU^am3P8s(WK`{}jWFLJnOY>b^r|}Qpn=p{Y7|o_jlgZ%_6K_y6bz&Ms)ZxVC#@B+A_FfN<1&|*d9~uDQWGVKY5zb2Ias%XnTn;es;w20b%@r!zYo@qzda6MRS&{^u#1!rPUieI)c)1ur>TH)8s}>Pn37HAT5&_*EN`(Xw;E4@rEqaRoCfKU!EQRE37IK-6v2go52moU7vQ!Nu?J~D#q-*>oztu*q#A@RprR&4!*qQOv_~;be~93{B59Y)p&rxsM5uv+SZN+!wG!{)lb~Gy+Ls_nffC;Z**yZu0P^2Z=Z56bVbFJ9s*ZahAS*>2NxicfTE|jv4uMr06`1RtiPh#D-@K0M_>7S3YB%*N0S(#KwoKg}MnHM~SVXRci&64sN>Mq!+Bes4-u2dQ-`=?0RkD>h*jAu9u166p&ubR&I#oMKebEW2uZRe_kebg?0_KE}m;wsWExDZ$2AdJCDoL?c4fWMoBIaPX1MYqKV_di+Ih+XtZKh6wNsLaIsiFA@iP%Dgna$f><!J2DUm*y_eza4zq~X)l-w6r}It1`wHqeueg-!0Tq2j>T$_^6X$+l=;W}3(Pp0gNC+4Ga>I0rF>!y&&_qAq&5+=k)fqTIvYsGEI2b`YUlAJ+AP#VQKI`;ZgUT6X8l1DUK5MTe<~m?{3a{))yObxegr@D5CYUIm;Srp6+zR*mLutgrt}h4D-s$LyudaoJm7dgU!xlAo?z6A>6t1{n?ddR>4JJ?Ai*B0<tFsU*W<Cmm+y0xHd!)ySDWfO{t^JBu(={9qeYf%MiR@&Fee>7$Ta+kro!NJ>T6sS*I@RbA8-E8f#ktaXX}F{e*e1f5>hJ4Nrd*p141L}!KHi-7ALm8uu<Lf)g`SzziUuZi6W5$f>@mV>=pmKmiewh&7UT;5=$*8Qy-ZZ0Zuo-WAK=)8X@2d0gmL*($Hf}4R$m!o{i_y&-wt%fWr7bEP0o3@Q+V`0w%5)Pe3LrJr?s8xu5g-csJU4(ua8Jgk)8J2)WESde0k`EqIl%0FVVkhVYrW6&9+2h%Fr@x;)YqHb7hmYU!oFjA$A2Z>e;Wu)(xSve(k`w16cfVKW(F;mt`j{NiZ}6|-9d;Rp<H5_L3h4WR_j&pmc&MizGXncd4k1;*>>~j5V+sR2<P%UB<NVn#6B}|Ue^i#1CWpI~=7yBU#wcU!Tus5}q_~6*BNYLvEIbT`N)Tks9tJs&4WQ)7c<9Kn%CJ;TP~m0pUNJR9_DLOK1co{xNh2&r-Uh!ob(=|i?99V0PPAf2F``E(R96d?m15p6zs&JtL`d&~EyH7^x}#=dP&!;fdM+?+Dn7wobf|g4RZAvZ?fMv+VK3=pyu@OzpX?|IKy-E7<%^D6qYR2oD)3lPBao{H9uwkCtx*NX`c^2PhMUAmNuN7EG>%PbyH<v-2VNj%X>iZzsJG-^#!U&V?aDf(S5K=i>?QDvFrlX><tYlOjQm%962|i4dfJ&wF<NrA=}`$VbA^TW4Ggt|yE}dRz!iB`2QFn=9k^J=<>UbwT{7Z;TP)NL=0}b+R{+kI)UH}k8>i#?NdjHkB1X&exq6vf<aPBjS7mqg%n39(h&}q-)RMG%IynCRj!cu0KsiSInM2ZOG%m2#|M?#SY4<{e<wOvZOY>4<+39a6;LY=F0x#PQ(!~EhJCPLHHotGFEsWXkaR=4N9qlqcMhlHe&{Rj1KpeCL^^n8Vy6m<=kGvn;;mLV`VbWC(DE@aJgMp-}*y`qc#l|JKQ33Rzp?`>`ljI2P&?wPAb0|E7!l;gz;6e1PArfnL_&bonWZRRju~yF&DP8=H5?3Y4ng&lgMdlrX$y4siJB8^sPqsTSSm*!^n`p2L*upU!_M;x_ATd)x1_staILvo>!SXr6=Fewe13`Snu}Qn^xGzj;2AwMmGZIff(Ipg&Fb=$w?-tOYqZGVQ{9u=>A-6_}iw@iNbObIKa4tG_)FQL_T*M28SBB*MLkqA)J69YR<Ttv!*aeS|VfN_d<sV<U>bCi!2oGPR94++!sea^T$zDxuAP!GtfMWGF$qAY3B$Fu7IxVQh-58BfDht}YR%EEH@|4T6RHw4u{2uOT)hN<Z?uTqU!6)bJXH!(y`{S-JlA9vwa&!dIAp<Mox2T}i1x5&ll%=SHBj8w*g=>ePxCVKgRsc|p1dCrYrZ&=GJVj+*9_l)f$f_!;Ll|}|8fQJe{HTfO;SJX2HczW#&R?Y%_IUQ3PAZF15uI8rO~S|<Vp=9P0TO7tm**9ZMo{{y?idNRsff_s_s6vHq;H_rayIT`Jrvs}XdY9($}=$DAJ4u7yBP%O>2E31*bv0x$N)7wy+?^IWbZ!#@8EOY{(gj}|3e;o$v*f%LyKcc#yKy?*lK!e(z>7lQI-u|?aRWMkF3+rc$ykl6YN-PdBSFYIQ?ytp)VnlvS-hshSB|r%seX@QU$<Z#uP}S-8fc=kE-!FkM2goJ}>C)xLD|d<Xu&MB2YU9x<^x})!E{ZqVfilVh8GFHYW0SQN}^faSomeK9iOXBW)i)8RS9~VgsI+2?7@LMyXkob<BMfY;frkRKpcP5c=({(k?Flh(@cdyCC61N2mlIa5-FB0)B!HoN~&6l=`|~qU=yuLy@Fn3-trqSL`qJWcT1MW0+?9hzBJpE@98{OwQ$`@?A#aCSWnnHXri@{s(0A4D>CIGXS0g9iKEHfXv@xiwZ4~{%fb)Iz^iSEK}_>yx~Vdm=;k1))vOp3E9h-Cn7-Nc03rbcnpF}IU*tW!%ti+^wp7>zN6WH3e)~h9ADt)eZByZLAj#%`UN2ATY1W%%VvMVI0MKgXbP4LotB_nJ87Td?(pe9@JIvSVt#n~xi|-b6Cf9nkfR;x!8zy&<auAAVGC?AFt@0RAn$qI=&f+G%DS_;w(`!}ZSR;`_w)WsqWmQ=c6q+`Vk+nPtxH2GEo{(n_(}s?I%NErzMJj=eG>U8(p;BT!4GG!|2xHhK#Gb~2@ILgTHMFYcu*6?i55`ogWZb~1eX$~L{JEG2w<fR!`~?~k>b4|0=yOnu(*c3aoxMS@y^;h57$*n-+TM*o9l01Us+v~)r?dn>~yhal>N(G4WJXz2S4d&&O{#g6Ha)eyu~03$jk*lIRIk^UWc|NJGvwmyQS$!aBVPgX_{fuXTIwZ*gg8|nC`V4%5)G6lBkG;yj~>aRgnPd=)~N{MqX$#ugOSdN!dV&?P$jBW%f}RjECOX-v%p=b`iEra{OVa5M?HSTN4u2Eih3F187_$<3S#={i362E~iN7C|;|^>@l@^7FX4CJY&^dX7mZvdWde4Cbd&+^3!Rul$HlR=54W5@Ytz6-hsUNhtip_CrvyRdJkC+9sL&+^?b^soieEV2z~yC@Zk}iH<QUa^Z}!%zZ1?MhE9uon}__+Cy4WY-bR?V%5L^Hu-72xOtBl{rW1W|`HwdaMk0ukVRODD+d&2s#J^s=FLuGuer_va91`LA(N17Pr!CfLl2rm`I-~ciZ3oX4>4!M6Be13I9O@9_`{7ofsDF!gBhjd7>qVSnwhRLYdU-<vW*RnSn6-Wiy%O(BNrV;EhWz)4cE2EmKc-U^FDQZP8_=7i6d#as{XMGI2eiUpqg4)?QLQK*yd?_wj;mMA$3QlM`D0FI2c78UhCVTgI-FCJ?FC1@u|L@!`Yi8)rHYB03SI0cJ?ajAa)I8uSShg#_UUhDw${3ZjbZJ?XKF7#I*x`*<ERa=KSC*4%+IoLCsOXZE#r+{Grdx*bv^&h%f>|Z!u=53_(0<4nQ0VfsszkjHv2bu`uP!^in+%v9J$AUd2^J|_K3389@9F~0)0(g3T~v;g4UnwX?6Fpl&@nYSVs$9PSh`%E)sVFH--f%vZZR5J1;Q?=Up^Ag$gOkOJ<X>9;bO}9ZC^mJor<<RS6G6fy=XJ4YI<|V!<&brYvNoIBoKZJXnj5sPBx906rPxg>q+c#F<na?MV0S1L*t!#MA*Q$NA%9HIy|}H3NPFvGyv^HjhoKJ_HW<R0|GDr;1?l569hNvC$W>G+Cc_R`jOA;bI=$auyj5M}c^JKwpwvw;ns_U*4)_mZ?gh1q2EYOaxXlb!9u*ppRW6s9T!gElK<iH+``gN^X$ybzT>3?%k*0rAi*{Qj7!R7sPPrk^T9<QR`8(7?VKn|M^?C!rp@aY{7T;P=dlLU4cFwE@_{WyYWD7I127H=5>&Hm}NfYI-s*v#w<<%>NqGTmw7@oybA2Wr0}JU=!P0JxLO5LcXA=bmy7(%oFxf)?NakX_y_3@tbLiP4D4qKQ7bONG|DP;!n+_C`J+ZFSyBZ{s|2({CmexRvhxrNZ>q=z0YjLvwW+ER!@M$OaCW+9sn_yJ`X@}>obgPqx+Ift!AC_Gmh!%z;^#s#<5u)jCGQu=D1n2vu@>K30-1{=meLGW@&gZ+$Q(H6FK-o$e~_7p68f<n<48vhaOM`+LB^-T_rMOMAQ1at_@^m-+Fq8J?g?}%Rd<q%kCgO`DDXd5eJ}7DiabZ^qm=bw^v|8h;}cy2(RrU*EtDmwANgmwm=zV3oUu`f^>Ao{29QxvWqR+pMS_)q)VCHKd6@7+Eu-mpJi){qJ5|95`-9;{JkSCoRT#Ir!qwqNmJx$F#wgLm-AUtVVs{+O5$VwJ>mO!25`#Ank@JWk`27e#Ajve(Do350Y%X!=J|G@5n`Xt~se(H2bRo=8J1L7_IN`(xxO*q=_;KOY#<M9gkjMnpI_4`S!Jub}gX<zfFd51tH~K9rm+%BTc75VbhTJT}>mJUi%I{4fIMe)$x=_OsF=<RMLJ?jF3F`vm)wI~Nr9F?V7P}KqQ`~j^#c}D}@X0SqHCNNX$Lw}?3`jXC6>7mOs8C&nc_3I9F0i{QZ?2}&)_ECJl5LrgF)!@B^>@}c-d``$Hwal$qK&MVU+y34*C>b{C{}W^1xVz5opfJ*8D2y&3bzw&3)JY-GU-CU@Wc8b5<;0;)ZXbK?g%=<L|2Tl7HG+6y{vBen74+x0beMn0}G{n*H*>q)^LheRU#Pb^^f<uY@b$OuL%!fBreLbL5aYmCL*V84}<?Asp6!X^&!%<PfRA5a}kP|`CoAvieekZ4g~>)O`V2<Xezd+C5XaW@9FV_?@3o`WNF=?g0e#Z6*;zaS%*PoAVl9_bE=@Xa<cFM2KFv#v`nE*;3es`33*aajtcmC%r?Yc5^hZJqk2`jJn!@)#xsYyh``)XOwit^6e8>rB@2EniE5xMyCVBaf}5nPqmCNS%ObzC7bc0gIAJ>&_yClav#XNJc{lSeQYh?~hD=aJ=%L$l9Hubg*;Gw=s$cDR+65JJF8~qyRN{=htX_Y4KoOXno5_b0C^E{7Zi~E?BCoesT3iE9>CvLZ^Enp@Y55|9IOUG^p<Col6^XA3WJ;>lYG}tT3-bw6tf)t1=jp`ey<^-9y$1P)o6LMzidM<^qp|;w=20aB;Ebz|3^&C@4JEztG4Zj0^C!iS-Gzzo)~)!UrOjWXYg@}KqntkHbw0dGU@sELJ9xo>8oqM89zf<7dy)K?q@Xu%(j^WkS3z#~0C!D2*Ic_(%Ix)Aq^AHlAN6Uy<7Be=R8)fDT(ng54(Jl}q>m=4%KWBQUVy~2OkR8KwMqy^b^S)M9`jH2$zw9ms5muj<6=X5T63#e^f`BlOH#nZ%Q?Js6P%koYg(s8=#e(TBy2qeoPtP$(+mYIwEuJ$M!3G(B?@|pqh;`yEg*E5<<SpIXV<d+GJ`&IoRz{&!OJ>8i34ip9P$!ps?s<QK%)fXa1v5BzlOT)V1yDuH{#5`DyMR4G$3jyWc#79_na=!KgI|mP+Z>6Gj+-wVwxA87xDON+eJZv`6JdZYP@Hiff{2sK8(U_7pU}ns5$eNk;Sm_(|`PEgt%g1P+U4_938<VWlDWC&iQRQ<yg|3Lx{#4Y1DJf@I2IAotSoxa_lGBJgbPcY7D3|&zVsUufc)mOqm^3*Mv`~xE=3cWMrSBy-A9mf7fzaaWOh2ZIj~-3v$9dW6J2Cb~D?ZMKVA$3Kbb@$13@P$rql90J3y>bO>V8A0vvLMV^8HuE|Pp0qFCOzIOk5c=2`|KBT;iDe}kTqXlOP<-(a4=xAVF2f|&C^Xr&0Q#vZ5Zr0VWBs0un@KIG3LPdI-b*li(y~(FIaBcWA#U$m`RCK@Yr82WExHhSz;pjfBYJ3U^endH8*3!?HCQHNC(v78em+q7mL<x!-N2+zqhd41x_$O=rnu(hRar$=UT0HF%szrqVE;Js>y9NZTm9^gt(n*-%<q$P1zu*P{gpBU07zh47UCT{&gnm78jR+JjFJ4vd;VBw^Tdusl++9Zzk>HsH5w3xc7%5N{R??j*O2|zr5ro96x&Cm7eNwq?wOaDt+1+5A^sEhV^inWCg_>jXfPuT?vTOnz1imxfK-*;MqS>>%Z_%|sa*UPjEFR+x5X2aOct27;@Gw4z#35^b_l$md0ta>RaQ<P7?%@>2(|eRLD6;N)Z3%)99?ZuT%5r|+$pmln<&77P5yg7q6s{i~g6vsY4u+DKgD1JTgS{X~TKvxGFls3(nAeNgwGf@@R3QijugtT}bXqLOTrIt_xYcOS16ea18@EXtjAhn|vqHD2E46{U;QNNRdV6i<F8eiqS^L@QE&2TZ?Tz(YKX>#y%}JlzTIZZYW7?KT!l8|qI?)A=wncF_d7qsoe%DAkl~^!Iafe`JtpLOAYR93s;W?c~=td!K_k%7wRx>!^x84Oky!4*mDp$$wU2dol-UuAwfKpR!x>vQS$Hki@*qRJ)DsQUG$iXq20F@v$bv1ti`*A0Gcrz8rS}&HjU)HU}jtr{ME$ApZi`lh~=Skz23~Bt5bK*izRwX*M?PuYj?u-K6=hu_fZmwV7XqI#GCVt+tmTXukQvDfQvZ)mbFnj|MmH9jHT(S!I+NW8sFZ;)Zy}`fQa>g}*z~ac#og9S4L^g4>i#UoUR3~JNOUG5QxTm@%nXi0<^|n7I)oeNC&imRicS=aM@PMb)Wy^ZAE_+qK2fNEU?GqYF3{<^;rF3|H&dot0^^jj+(&RS=In_&qDqDl~_ulY(f%K8+Y$!?G`Ywtq$BUZv?Q4u4*-7PUIJ3XvvQBZICIwUGT)FI2NB0kT4IbPwKfS@)rTdap_wd{Amg;YncU|f0A_H|j7G^T<SluK{W(En7+FK;Wkplcza{lWAnWiEtUBf{$h+@4D?JgeOVywO5!>BQ*cT{Dbv}U+LW5iAh(*~zrgR|P;!JJ@!5d<z_rX0{;>?U{5<Fa1oZYo$OqSvywT5}ep*3aM<@hOE`dmW!~t*lo29B~$<&=z_PXSgoK{}`l!|BDjg-jfXRJhU!6PY4p8zJBKjjdoDRxy@}4r}4kT{#d5', 'diar_models.py': 'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': 'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': 'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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



def available_whisper_models(root: Path | None = None) -> list[dict]:
    """Возвращает только реально найденные полноценные faster-whisper модели."""
    root = root or project_dir()
    found = {}
    for base in _iter_model_sources(root):
        for candidate in _find_faster_whisper_model_dirs(base):
            valid, _missing = _is_faster_whisper_model_dir(candidate)
            if not valid:
                continue
            folder = candidate.name.lower().replace("_", "-")
            aliases = {
                "faster-whisper-large-v3-turbo": ("large-v3-turbo", "Whisper Large-v3 Turbo"),
                "faster-whisper-large-v3": ("large-v3", "Whisper Large-v3"),
                "faster-whisper-large-v2": ("large-v2", "Whisper Large-v2"),
                "faster-whisper-medium": ("medium", "Whisper Medium"),
                "faster-whisper-small": ("small", "Whisper Small"),
                "faster-whisper-base": ("base", "Whisper Base"),
                "faster-whisper-tiny": ("tiny", "Whisper Tiny"),
            }
            if folder in aliases:
                model_id, label = aliases[folder]
            else:
                model_id = folder.replace("faster-whisper-", "")
                label = "Whisper " + model_id.replace("-", " ").title()
            found[model_id] = {"id": model_id, "label": label, "path": str(candidate.resolve())}
    return sorted(found.values(), key=lambda item: item["label"].lower())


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
