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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxG+mai{b?^9!_NX?RA%P*VlxPVu<WQ@n$P%@?MN*a>XlpWyX)MMI%#3FSd+~a!L@BnM63dF>r1F$<<s~nE2t|nwMN(vyz5w_Ie@V_c-96Ji7=WupFHx1an7*DqeeQj_hiN=vo;RH4)0BH23nxjO=FE?xIQR1~j<QBWm8JWMpJrTr|1ygs^?Mxe?}yR8`iwL6D=nI5qiG(Fi?8WklEwp`6)m%q;%Ck$$uJ!A#t@+k{M;Xm{Vd~I0bUk_gS=T*6)kxlPPl5OzC~@~=c94Brz&^gQ&i+93Baz(uSO@0#;xt`JFG`-Y`_k{;(3mn@+=-7a@%nM5j@Hp0JDq3x?z;@G`HJLmgT99y&Z?u{`V4_e>(qo_H6d${4+NDc6NXMTln~T_GtEGes}&k3qn8jCUL;WF!TwtXAc;k?C~JrL2KtEAH@-yJ)C_tdxo7K&Oc_*VD^0e35@y3Y2@iimwmtgUShNVhJiksJ)Yg4J%MqrPiZgNHGjaHFxmVr6hFdN_W{oPFzqv(bPz|waNk8L04Tr4!bh{Gv*)vC^N#?S`)ufEIZwT#QJ5t>bs9LC$NhAC0+_{a?l|^?%qDcPOU%+nv=G^T;N|={w|O*(1AwS!P4i*vwN@7HTaFkn9LgcxeV*IaXz1}MNa8TcEvMU1ON=v@M~7h=M}6!1HE(n4?Var#TX(Eo00j3-4AD2b?>Y^BJm5*rHt7$rLKl%0#lP~q?5&%d?RJMINRa#lA(<;y1of7m4@Nw=5e+#I&4BNO2_J_M;PwO2@IBn^a_r4l+Ut$Rjjgw~e-7{|<oMGdjJ+`0i;u0wom*G8Zg1SWv2*9P)+A5;C>x|<l4n-q?d`42h3-KdajS82`yIU-@Gi99*xtH!;~j73>YeLaoxUZ|Z{uCnfH*_(DIy<#2VrUh-K*(Z3ZOln!d?#!tVW~pw<XWgzw9>Op8zk3-O6%5&AV&}l#x>b?1%n|^w7mU6Ri{OAMlh4*l*YttPViKKU94br$N?b<1ow3TAld&HqF_@nVK}dv&;Va(Z2wD%|Ds_1^xv#{Ti6_bB1g?{}kz;_zzg-J}||XK=u!z@Da2?>StIvdq8aP`TQS|DF_-uWq<@A7gT|`(FpjEAxn4y>$byMZ!#2geOO-;1=Fs;(ovX?n6_bVobbrDQVUm6!z&;!*|21X!Ej&aKzk^7=_U4lvY+|^XJfwa4^9}s<4?yqdyfa<6vSlA@)2jFaDT+JyyXuD(-fOYDrP|Bg9Bn7SC02C=Lx8i6UL8|aX1Kbpzx?Q5yO#;gHCZc;B11^?w!yCQxK)D;%;P5fLE|Lb%8}%Vh9idF4Tt!2;^~m#DVx&uUFI>3+~I#$nw@0R2gp_Ubc!BIx>&aFy}(@5RQWBB*_p6#BPRa($5BA*t_PBGhpH{f=$hP>&^o5ErC}AKjXQ?rfvOd>W{<xgoHdUMj$fhOPUML<<ZCo(m_svJ~VZG^OS=Q@TSl<&HXTf#&^=`%C^A&po;grd<6P!6psVw)9SeG`aZZj9ug%8L_a-&w*B4umZ-_XUy~7GjNNu$6&+yuX&PZaN&Kj*fg2}@opIm+WM1MFVg%S}DI-K3Y~;j0MwLr#R2QijMo<lus7l$TOYHKMwp`OhRu;8uq7qwOk!`Zd0Bc2!1bb+mj=Jsj;H-N(k$*G#YsuAQY3}|1SkWY_c5mq|L8M<`op$@2>u;V;;K$_>5kp`RPmnQc3*aS^Z{3P)Bb=bH?xS*%q7Jwam=5hw0Pz&Q3Qix!Db@m@(iG_{Rw=qzyJtGY8E9i3*a>w_up=p17uY=|)rA5lal?$jgik*T;5(ZRhv9KCFLWzsaO4sJf<un`9eYRqp)CMG%dktDl9q-)x`kXLYuE)-VKB0-;c$|06x3lx%Agco(y(@Un#QSZUAu-2*{g2HJthN?Ovu?cprJqqxoq~&^UqKTfyIUz>0{XdEX$8UT|I+_kLRC|$@m0HKLPFbDcODxT`7GCU4EExc550T^=^uZ1%wD+%6~NtQy#FrDa!L4usH=h0a{Rc!Z0+>5S8g9@gjeM8m_PuCI=b*wgpmqmJ8^TQ-hT@7{?j6hk+=7D#Br5ZpiVZxS0e{(O0+wLE1W@e?v=H;pHYcSnLn5wnI()lzsz;wCVdWqCbG_F+UV4h7fKw8=9qzgDRMu-G;tBVKj_wYeP^08qaGP>dVfRgX_NrO&7(u7#OyM$t_ocMtd<&=@_}`G_qlpO`%zPr5u-rsn&GEACGykBfe<MQ0HrO1SH2@!3UtDIQtvcKE5XZL#5e1-T-8@JC|SY>PxQBU!&?gD1sEEh#taMVD@|hzmz{?gI@vujW&S;Wcu&mAAA5}AwJ63Yi@^u|8f_d1~RT5NXoSqr+YsN0mGR;W*dq?*}HG8zyA8`>+4t8@s(E?dMeKaO`GrtW<X%TNtxf9{{ai;AGzi%6)w=lhuV6{@=_xU!B)_P;P)n5A>v9oU|H5Sc^0r9=m47a5Y*)%N5hs6Mr<(Vel$(qU~wA4E<mdfuKo<bnSf%?7%V@YqG#d4I7+S{L+-`#Sjt#oH!U|IG$*OLO2x%5;$Ssyu!@y)w77D`$R+8+h#-73>4z=CEb5UT(d<N5t2gZZxZMO{tUg|Ax10WOm<LfW8unW2uR`TCh~jk8yU}ZPUhCf3fzs~HTUUFXj`AB{C_D;2Cvh=^QVHsdM9HA*<KJX3@v_d9F<&NFXcmDMDNDYG7{J~^Jk5Jrv$r>Yw)Otan^XmJ=v6y6b~YVd6o`3Uehk_+lZsB3fwhv`Xjgk#_-oGIWUstZFA;>uyNcVyG}2;z0=7O6G<~8`mzYEsVug220_%9NsQQllG=jf%a}9l<$lwid8BpdHTtc+d1sRME(ea>^vTBjj2psSO+mNQ)w@Gexg+srb@4W<!>wF3ZyIpvrra1@fxS?}%ev-uCSS6zq7DwZgH&_t!j5syr<ZK8}72pRgdWh=+MgR*VFBlsq0(wn37$bXjYJHepL{egw^jMV}q)Pz;uFBn5sE>$$`t4nJnj~c0Tofgp?yee&zFVDL8WWVf<^JfWfBon`HSdasx(IHSyA)Wv-*n&T{^+N>4nPbg9R+x82fOcLQ~RgA{_LMxv;Ugiz1sS_qAN4{>g$qDL=kj2r%-Of4oA5sqXj5D0T>}33yV|+DWp+KuB4a3WV+lcTueur1_OVrg;GRJ&w`&rO9YBqGEmeyEe1TZR7~y(C@PA`&F_%~_qotr&qbW!Da8yQQecjP6_3D_BYmc#g2FbW5C&L=YBvcev~bDZUF0>v)bA5Ji3KR{o<Nj5MKvXVSJ9zWo8#V$eRPkd>klRpa6JuJjL<A>`G6mW1Fn#1$VSn<XN1p8)1(~FC>CS(s#BPa2Js}BVgTSIDVyqr3muXv`L}+M_0Vh5wU|~1%Y4Og%C62zDOek7)VO=uMxMuJ1MBM{SX>m$1u_H6>mIAxN?2478GI-*`0meZ*>_Kn4nB-(>@&t@|ABN$<`)p)gZW(%t!@_K>aS_Wk71(cU<A${vyq555B&jm2Qe6je<J_o8Bne?+Mqv$%pZW6_y-d%ihcv=&(X2@Fk;IAvxQ#-Lwu?h_;CIOxkmsLtsDb)Pit(%*~2b_?NotX5uSIG69@Uuh>d?k0BdpNN~GL1JqlI?221HdDr<qqN^3Nc;bUNcWszl@hU(G3(jOc95eEHq+Qg!%zpvs>Kv*I0J?MWJ$;Qg2P;F=&;O9cD4YYx6Q3Pw6$9lY7PF4hBC(|)FyCF`8e7j(u>h&sMCFUhkhtX)51F!`4v#R)p0kOa~X2*5)2n<lF2uF$bJ?>A)wpn1-q6T1iRcF;hKaiGaZvpnQu7F&d3pZ%VWJMM9drj|zil_`6Wn#)wMd6C{fhx^Q(_V}yHWw_xNs`x?*<lpsp+ELS1IxkDEz2}0%4lDOf~v7V>fPV1A*ZsDAgYp9jKTZIYGR7f93zR94crVY%Nz+j6S112bunexxSZh-IB5^VzCfw&FM%m-M8dJNYAO|aE?bqXSm4r@zb?YKAYm|gBnm*!bHpOn%>G2@1P{m|zDNG84BDV7ze_IfBP@C}dpiGO_HC2R{{af03du721|3={g|LkL<1Wm0QLIZXT+H14UdMhY55EQw9@9C-W0ZrMUD0JI6G2o{13dl!IXM3m<mUV?Be1^`5K;p?`U61klHh(I7EoYJFmAs}Y{<Ier&@(B2)Ya14Kab8k=^Rd3@HG}43H)Z$tW;1!ebs35+Y-Ez;iyxp$wH<CagTis=~4$v&9zMa#TFUQDf3T=qS@5B!Xm6PxQeOr!MXz=FU8fM&hZ$Fh=x9iSBAvZN)vka6#b5uqW<-og&;B-Ec55s4RLZR!w)UP&c)n*d0)W%rs)z$VZ=sy{ymiGK+;(V@I5W=<2xZ7ag}Iuv5m9{4w?g$vHT{2pZz8*rNp;>rqRw3^$3Bib8RIXdIi=_I4Gz9vHTGpyKa^c+S&Xb1!5309(7NP36<m+DnC<@(j=3dP<(6kjikoj74;-cA=fQ<W8aT6h8|A)~%SiQ65H9Zm1m$#PsbWS00HTxpXLc<YJwWlSicWLHheSpa`QO)DPB&BrX+zv#Zpu=6~XHTp#?*D6pkFC5~QunOh#g_A<9Pi0zpRXbKQ}^lwu;Pwna8_=o%IL`wnX7_Op#1f0c}SnL1%A48Xnj9no$A1Y~HIRl>mmV8rjB*wjL#M8w8K0!nBLe28sBHA$f0)w4K;zpN=Ia+ZP9fPJip^P5hlGH<|a;?j58}!Hr{I)np2Mm+0`jX7;`^t~J&o*}6FJp`%sR2Oe4ZR?mPLdP!UZO-V7EpKyh0$C~b7{ykuzm5}#C#V|`FMIdj68i6Uz9bXP}Vef(kTzg5lnG9UJdG{d*WRD$Y7x(G;E^52(X27IP6C~)<I&XiVO^_qcF%vqGG*9W>$_(gcn1u0br8?;uylE6M@bZhRFl-k97$JGmN>1$HB08nsk`@6OILTwHb12l(?9BvNs)q4*;Btt|s-!Y_S&k0p=hJ$fboIV2gIHI4;O<D6nw|Ja4?bj;R}$*MEHFHMcD`MY^u?ba16(OYI{sOAcyU195mVSp%E5NlvI^NtN$_)@eyC?)GqqQd!dG+vQ>MhRBYnN_DF1Eg#{w){H_1)p5wSlYDZ{adu>LeLUfNA-NSKty}kmCP0UZ7|6d`T%i0Z62CB^KnF*{v8gIIk3n$_@;F@ppkO4}{F*tnnFix2D)Z`8*MLMeimEz<;jprE))U*0nuvb9$=br^X?4u?7uf(kanP-k%BrjZrxr_-F!BP-pujFb0&Vy5vdZBQYG2hIBdInEB6JV^aTpM{bypsUVmJdNyok6J;kj?Ycz-ne3hZVOr1RfVu+9*~q%EF_j`MpIEg*aU8}JT3)9vqvX!<`8k*w^)4>hznmSUXqa*SOpuUND$Xh4)@fvc6QT=~$Ne=1Itg_>ZeTF)~!`{Vp~O@_XN%%7S)gBHf{XX=o+Vn~$$gBepI%|R2MmEvR3cw9zzLusFv^mbZqbV>4VQGX^;I|jN(Q>fM16_BFx29shR+GRFo(RESA!N_qAo(ldZEgeQ$$UPb4QWRnbkwO6i7E?T^Ta$Gh<5UJaT)G6!a7Pe?etWkP*%O6mw5ql%&SrFkD&PT^!P*+|6Aa)~PY0CL*Zq>h4uw6G=Sj9yKcIcVT1QL0r-lc28MM2%cjA#rM{x;ziDz;yCsiB^6E^{i3AVW_V&Gqr(W5{(55P;H6N?4}kokLRQKcm_b?j7Fr)V>PWvUg!7Zysww1^6@wKS&A$X>=H9SM@K<H2~vj72i#h=kxD+|bjrmA*PM(^FdgC$Q|NGSg5b+kOrrgVH+i^K(Gb6P1wI#c=F%kVucQD_AmgRzRU%WuHRjgZb}8q(PjUKbU_eQx<Un<RTJsw0v4zgP!Y^_X{-af-MH-7B!LNy=)l07hqs$-QL-}`tIf}@05D?^Zv`S{$((BMQYV*Di^6JYk`s$Ht0C~q=_vZGVz<rP4|F`<WZ6`*OgW9!x`-VM)4nzq7=|UNl!%n2;(YXb=z9<DJb^A=%NC_rL#>L6v7iC*lEM?cgjP<_<%=%*E0KAXxQu5ygS?PZf=Qi-9qjA@4Rzk>z!*?H#Su><5Up`U9B0__!##f-O6)0hDgIVSE91<r4!z$#<*1lnYrL6b1-(`Gq5c+&?ULqElo#)YlCNu(+u-7@{vbi_vl~8bg$J^rh{OR#DYl3>qSDoC=x&&of#6Ec%jL>CL@)lWCP`(p&56O*(V_%2j1A<11pXK%DW~x{xDRCG84e92?^^Km~4dsG@+3(=T^r5brdb-6a^i{Yl}I1tk^wEsOlx2anW5JzDv}4h;EW5wM%S@L~>P2+XIDpTW%Hn?9^srB5(e&lD_>-6R&LCLzY8F|2aiHAB$+G3hJ7NT}1{G6=3xA57PO=&}n&8`#>DPfjIByZG>sJ>Spf&dku2I6r&K&PN={Yf4ngt${<RH-Nlyd@eCG-|9bJEJcdF0xm^h3kO<F@_PGs%wpgc0RtcEtjJ{uMJD38j-=M&Oz?QaiXhVqahr4~Eek3$u)U@>~!7;mrfdiwwsQ@z#n<~uOIHg{R50xashDEOA_lR~sCxkyzr-pdg33`*1;+Ldczd+UcCGGHE=s559<&NU57ovctLcMA}2C@;XAJZo~=tQqK^o1$Z;hLK4fS>fn{$wxkS>6Rp6>}^Kbg`fGXgK(jOZ3*oN{MA~On)!4wcai440|VwslP0A91WL7RxGeTLaA8H&$4hoD%^Ej#T&b3CWPGUdj4CMIDzbi=OK9TfyDoa{-rq6Lcq*rvwu}rj~>#A@jYSTs51soj>vUr6@5(ni2Fzz^cNaZawF{)^!}_k!={)P)QWvv2-eYtS99trri;Rz#EoG=$~5EJ?anKVA$S+fPN_o5`ij{kt;cCz*@sGm7;|(>xE8|0P~nP17lW*@SZ+9sw;*JdIBklCB3O$*QQsK@0emXP3-!+Gh%>1;9*CGT41NS+>IjwN^7*kD${K2#0l$G*dlhI~#HNceBo4$<OAbn>1;OG!0(Yy$Mqk3xWPLGMIa(18m+LT53JAyPC=ic7(3d3Ft;de~mn(jq0*)Gi7LX`BG7*SeU*Au4=;P1`>aHeuD-ypWOkeDVk{hIao!3Q&d-o}L`9Pgfc9~4=ct#9|9@%$)My*HD;s;pt-4k||y#@c<lJD-J1chC?0%JNt(mo@1<4bkmD7n{I*HPwSLfBO3fX;3ev$z0g<Di^eCluqS#2zdPKiY_HXhD+~yFltrZG<ejC`y)WNhn%Zx|hPAr~9z?RjM+upCv@CxCPTFTc8s$1i>hNYP6Cii(qMufL7=-0?<l!9%2z)3vxlg5N7Ocs%pfrXiRsiI^7qk*XpIWZ<xH+`mNe^MJ7+cM@1JFjUez_p}3UHcohA(koPNOl*B>X*o*Hify~X3TWN+WMQ)-cGY5|P>$@f6A7y5ugq~q*WM9?*XC8qaWnwAf4D3h=0(lOG|1_0P+shKuJ%K@$>Q0jJNg+KW3j8ls-z&U^@(K!#QOWu+#urZH>6xy9C^ffM3uOuFM^UUcb3sKVFF2^gb~rUb1ISoVW%}rNM1qZh)Jr;9<c*2QKOIiT;|V6_*l7`rus;kgV(ux-w7|HFJG?mk&@y5$rx+!gxcg~5P3(??IU*gpDfPn~M`G~i0dgJ@gt*EG1d>eiY~fZ?lPx6<-3P>s@M%`&IhWLd7Xe^}+NBmO5rh*T;pv^cfbYVm?YLnU1Bpyftz*7Y!UsJ|-Z7IAf=Qrm{ODJlF=h4?hdy&BfiTN3neGKm#ieC}GtFPn7Ft*`CXMMuD8fr2VZFpeGcERPX}^b7i`|Z=DW1Ci{b}Wj&)MHsT5hBqumT$66p(UOsnmj5&|q;FmVscs^b)&MT>q|Vw0m9#Rb*QwWXubDf9u_??GLuf^bJCml4wKg!iD~+e&bP&K(UguT|lB3>#Td>0({776mDnQ5vVbyWzvOyH`n?wl0un!)Ly@p7xYi?nlr{&OSELPUsktzBTK{FKx`DWfsNA2wOz5gHJqX~RS1T5{nLXkJER>rXu^*$lCN0UphRF%6PeR?fWd#6RB^VL^&xYQ&rBv*a%Wkt{C{z8xnP@u9ZCWUn>r2gXey7V6^PPW@9FV_?@3q1%*wh!1!ac-DspV)Uadi8AVl9}OPZj!a#nYKR7U5ll18f(+5}!wUYnFB_2gIpUys>_JWIlZ331VMQ7$jLsDSazKo=318;a@khm=BuL!xBC(u$}C%CZ+^Uqx_}bajebLCbCj+&&1CMBZ`S;{zXnV&&5l%pc?7GT!;eVV2!_EbW)Nqd<9)QB1OI2<>|4((AYK=t<sCQ_btI?v=5|rOA01nJSaSjA6@ElrmMfSJ^LP>FJ5bBY#ggzzb=`ORn*2DIkM56~6PaTc$#lxvT}qlqajTkWqOgjnX2*tSK51IdnR)#poEyLPtP-;kmJxmI6>Jq-Y%Jqs6musQ-e81`N-`L=EM!i8=9S3FlABDeG@P6v>J=<D-_gevMRZEm@4x^qe=u^hkJ=KU5}*ckp^&G5x~jHUL>Xt3e`Nk%Hd6NmnRQRDvk(0q&Z5Ub*(7gE{KCNUs3keAK6nj*H2bQ&9zmbJ0>cI-pC^lRlfGDzmKEc?pt89C`iq*B7EH#n5k-`>|+<n*!w)b^@Lli&RY;HyirXo?Fdw%%xjgkpd=O&f$2Q;M@?2&^j%`h;*){VCxmY6%c7~n$ew=CY|n;NN-lV!l>6cT2g-1s6ih%2s2_zOJ~=rN;2a(OZ<=0^T4aJpqBwPl?$UL!ahjjoP*Zn<8TsEg1&~jJw8N<pxb5UScWWLqSVlQK(-Hz<K%RO{xN2dvES+uovBln5Yw`Vy9}`}_Fd)YFQ2h~Q{w~c1*kC&*uyByMnI+KL(L2C_^yUcT<;aP9q4=(FY^}Hkc`_Pn0HLsjMT&<q<G%0Qw<Lp_u~{;l{M0==UCx+sC#i?>f(FkkH;EWF3_kVA@j1bhSh5T=2o0v!<>gou7B|^ng0BPVFZDbQ5+*L@QT@X5rCz)ri*(Vra@XRQauAeuajM>qISg<^@=>Bw+9vj3_uz~O6sxJez7)L3tDT}*WO#ZT@?ovC~7R>)~T4{%%~AX*77}*ue#v!?S&^uv<v^MMBRJPIl!wAM0~PCb?<k0Itep;f~IEY7c8KScsdq$=@2p)_zh6N{vkbjNLoXGT&{-TrO$$oKYDl#LcC0--h*_vPyi*EbT0jEC`4DUXmB;%pCUi(P>m!c(aiOO0LP?y+iJDc8($+nPI}fhnDr?b8&aq-l_Bo#yDXak2Z8fLuYEOH@u=78;r-(lJwk-I#dK)O!IF7Qy|$WHIv~tPlw~>CnqcZo@F_FVdF32Ytf!(NLg`vr&&qPpQ(g{+{OSP?I8R#Q3B53C72C3G6d4DWgX!BOcMjhRvCRZUtjFvZy|KKte&7M~2V>(YJ%iHCHgQ%a*cUGZ0=Yx^wzqL>^XeV;8}YIE^NpM8_XoGOw{HHz(Vu7}acXOW3zmr~(3^yT?SOAeuh-ZXMKaW59-2JdBymyUi6q6C>(IIi954dP)Se~80~xep5x0jNeEwnuXX42Z-orOO#giHf`I766A}BHhKZH}VpG}WSHT6hilO#=(;lqo~;z0ngizh%ONKIYMoWpV4$pPN$CgJDB>gk`lo!D1CEj{XpvaDQP>vWlTeAy6>FFR*0jASkN`+I&C4(hVL=`oX@YIbAm+IF*=<uvj0p0#GfM&XQ3#@1}=MG^(SKxSnAKK!mkWW?U5S+B3g$Bn%%N^P~`n$Svl3FLO3g5#ySIJ?zL_vNi?K%DX7Vo@z0>8nYPsy^Sh=Z{HOT26KFzILOSQatJ12dm32>)pESRs9jbF6*?<XeK#PldZa^+-W<e`%IVM#A6MO6}QZVc$O_o>I=oKk|i&;)lB3cix$E=H;dk6Z4-uac=+4zR@(1YPlBj))#Ec;vCvg=;Nl@N(wxMGwU5xqG-v#;;=R;GVoXt9xtmTah+=&V?U@SQ2&%pJZnRi3Iw}KCDQKai4d<`a*0}T<oYi_iO9GH(6sv-nYLIcYo!>o=&3#SS*<k6&QLE;5O@4Z<=`7wgDO8dclrZ5aUZv7npTkisRKiL__yyK@`BHEL-z=8?31vch9_nY$lTYf1l-k=TXorG2%Wa{(oyPwFX+_At', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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

    # Whisper: ищем по обязательным файлам, имя каталога не имеет значения.
    whisper_dirs = []
    for base in import_dirs:
        for candidate in _find_faster_whisper_model_dirs(base):
            whisper_dirs.append(candidate)

    # Импортируем модель под именем, которое ожидает текущая настройка приложения.
    cfg = read_config(root)
    model_name = str(cfg.get("model", "large-v3")).strip()
    dest = target_models / f"faster-whisper-{model_name}"
    for src in whisper_dirs:
        valid, missing = _is_faster_whisper_model_dir(src)
        if not valid:
            log(f"Папка похожа на модель, но не хватает файлов: {src}: {', '.join(missing)}")
            continue
        try:
            same_location = src.resolve() == dest.resolve()
        except OSError:
            same_location = False
        if same_location:
            skipped.append(dest.name)
            log(f"Модель уже находится в рабочей папке: {dest}")
            continue
        # Не копируем повторно многогигабайтную модель при каждом запуске.
        marker = dest / ".audio_transcriber_source.txt"
        try:
            source_stat = (src / "model.bin").stat()
            if (dest / "model.bin").is_file() and marker.is_file():
                previous = marker.read_text(encoding="utf-8").splitlines()
                dest_stat = (dest / "model.bin").stat()
                if (previous and previous[0] == str(src.resolve())
                        and dest_stat.st_size == source_stat.st_size
                        and len(previous) > 1 and previous[1] == str(source_stat.st_size)
                        and len(previous) > 2 and previous[2] == str(source_stat.st_mtime_ns)):
                    skipped.append(dest.name)
                    log(f"Модель уже импортирована из выбранной папки, повторное копирование пропущено: {dest}")
                    continue
        except OSError:
            pass
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        log(f"Копирую модель {src.name}; файл model.bin может занимать несколько гигабайт.")
        shutil.copytree(src, dest)
        try:
            source_stat = (src / "model.bin").stat()
            (dest / ".audio_transcriber_source.txt").write_text(
                str(src.resolve()) + "\\n" + str(source_stat.st_size) + "\\n" + str(source_stat.st_mtime_ns),
                encoding="utf-8")
        except OSError:
            pass
        copied.append(dest.name)
        log(f"Модель обнаружена по файлам и скопирована: {src} -> {dest}")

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
    """Находит Whisper-модель по набору файлов, не по имени папки."""
    root = root or project_dir()
    if name is None:
        name = str(read_config(root).get("model", "large-v3")).strip()
    expected = root / "models" / f"faster-whisper-{name}"
    valid, _ = _is_faster_whisper_model_dir(expected)
    if valid:
        return expected

    candidates = [root / "models"]
    candidates.extend(list(_iter_model_sources(root)))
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
            # В случае каталога с model.bin показываем полезную диагностику в логах через status.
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
