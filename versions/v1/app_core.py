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
        return json.loads(p.read_text(encoding="utf-8-sig"))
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


EMBEDDED_PAYLOAD = {
    'transcribe_new_audio.py': (
        b'c-qxG?{6DNcHj9|OxIAoYm;kAPTYhogF1>78%ZR?cIrDY!rqEIl=ejK?(Hl^>2v}TyLY)FMuPNO^iy%@=lfziaq8GU8^~Wk{tNv}'
        b'`rezF-I*n+C}_S^fXLnX@#f8&_j_hI$kP!Eg2A{L=R62lJj&9%U}2J^MOegXA{q@{mhWX@F1UXGwMY~FJWTiY;$%<1rb0jEWplAV'
        b'F5+SNHr~zhw9iG^QXH3$1s`RDc*q+A#4ZYpus;li;G#rNL~*}pR#jz7Uc@7=o9TC1n}x;xFy7Ubx8PM)6vr9huFJ0{$BoAA?d`j)'
        b'OKn`B4&V|5o}Y7(4iCBO`9KJs6b-=HN3edJ2%Z;iyU9e6yV%?F*uuXHZ1(x={`A%K@$3sW{p<A6?Dz2U?ey97#q6`$S1gLdJQ$@B'
        b'9|GuO=1!k5KHB9`#G}@&<6=Ke*!1c2o9Qd;{B(AoL4)b**#m(2%xe_+afki1zYA>o-vH>->GSEM=?j2+V@zwwHp4z|!eFz{p!gZK'
        b'dIWerf?;3bp#3x%#Ctw+0buzp7CxK4oW7pEntck$JYs`T6g&?m`?1J)?lo|*fQR|;7$}R~{9zhK!X<LCE6gz<I!Np=3JQKyxIF2n'
        b'5n$AH#>JrZR!hWtjwj*80|nCG<Av+&4+5S<SsEvW<8>N(imC8<av0}n(sOQX1{+)N-P*pnb=TPeL~y+%h@RDb$7}GTKF<oaL0=#W'
        b'9VAwg{wD0OcR$={w^wO^4B1aIl09S1Q16CCf1gJ;lK}^&>GNB0#)okNw7n-AeuS%C!QObIz1C>l+<JHW7l5B8PB@O@G>DVk^vG%4'
        b'y?uS_&id_}x9;9CniP4Mh<+Ytg>V}0ZEtPNb&t}7JB<&w-#5E~>_YqX?XAt5?+3T8-@RefnM(rw)<4h<NHVmXBJuG#igOqEUJuvO'
        b'2<`G5*1CV-G#ZV6tYnrx*&V(&0$Gx)C5kXFI&1)(QBVP_hxv;9(7`p6tur1T@SF<R@7Na14p74{s-C2IBsy#ui^8ronZM`Km`xn1'
        b'N$|ZL_CKHg8;IBJ!Sp-$1Tp;<g!3zgVmtdB`JdzuMCK6)#baRmr%?C|S|Il`teid}G5BisFDMi+?T8N;vU?yY>Uym84nrl@1KgXa'
        b'bao^KCULRPjK%QNj3=&>JBZ-|IRIVA1{JI4929v{iI+R@)aa-PVXC9d6&#R2$`D-%6F@>OfUE;Tjlv_;XVgY_QBt=L)gU9flwG;P'
        b'u3l@mW#vd!mbELg5?ftUZA1;gN?D`uA2=ubo%ULE+Bq4iZ$aOVnvKYd;Qz;rMxx%mWwr!)xx`l6?Q_n*c`|~Bs}&&zaS{bmx=|E`'
        b'D;ca)V=kfzN<t4MSMeG!J5K}}c|h?5-hgE$9Auac(j036QKjd5N`q8goSjn>V*#p;M{Y)4Gwetj%#T4Ml3qYvo%yjKG~qQ&B6t_$'
        b'!5}^=$Axay2%2*NgF}w%od%Qe(3Oaw+3k=TqN(9SN1FucYWSds`}?jl7>qKGk`fD&{z_Ps*W&X$PjlDV+{A|LO@GxtBI`=_dHOww'
        b'KM1(brvEzo0wo;GA&UEb)d0-)eb5E3pyBh`1G2|2p!5N#j?c-kKJ^{163{RfoZTKL$h{kKV2L5(m-F9@<D5rqcU*uuD1e${pc9Y<'
        b'bpe1OI0MvFqbx|m5vsIO4UY~4KD&~rUB?G<siDCH_J^t9?jVu{P(?H>b-98kYx|=JDtelBP3E+Y=`(hui&HIvhs9wZYgegBnA0;z'
        b'NSodd6Z!&T5BVV<;tLVnX*LWu1c7Rtyq$)*JaIBeU1wc#0eU7Yf)y!Sy>@Wpw``OqDNY8!Ryg_9Owc1L$EmzdKOZM9%(BVAHun#@'
        b'ck{98psc>pbUhpnd2~y@(UPIkHTVcvj{8y$Ktpr(x2%1%ss32E3vcT{jP~l)w>##PYy8)!duEy;B`c!)^$pmR2k@kwMHiela2|~T'
        b'JYduR1n27>sD*SQ*jxT81LyEF^vK9^JyD$N%n$c*5(9-rIArUZLD>iIuD$*C+iPpr*wM8&7`lP4B~RP<NMS%^zyq8;oPCJ}vrm0{'
        b'l$sQn>O(KRHddwQP%?!S_9k1b-<kj+DFS8kchhtT{JR+r1+O%p@-&q4BOg1+VKC_gYCT8g=>EwS>W4$aACiu_1CIkodV4M9?X^xy'
        b'fTxajtihd@ZuRUTX^O8Tjb2M<;Uzi#PszI`kK-Ar45FKM?WGPPKLj+8R&Rt9YEsgx^Xg2>%f|vmMNU9DnsUw^kROm1s;O3_P7b5m'
        b'hWjCS6$qI+peTa>PXJ2@&C+H>{4nlwO-xG^W%sV-1KT1{!Ly1b%x--MyHP(KW#fVe5ZYBu&BD13**GZnG3F3mw9d-$rKrNFgK56u'
        b'c~w_SWt4#esfVNf;&?$VA}aS~3wa*h08;)GB%2~KU^9^LhpaA>SX43@yl6J~;V&!VhZo2PpCk+P0AthtLOvxi2L^ls5g>(}%`)cv'
        b'mPWh}1HA@iGkwnXWzaZ)n9=X2poIQRcJdW)u2K%rpW@ypppL$@@uCnGP=AdE^pk`wN6eM>7eIWjC-`*sHJM>Rie`@9_sa#kX!^9n'
        b'U^#VkCSz;}u|1SKE5QAp5H^CrTDa@mmP;|5r9GOs{&O-`X}wIvfFJ<N!b6upb?H;t{b2}l*JUPeV$nF<<4ze5#~}CM6$2y}E6H3-'
        b'Zwp_2c#AXFGd(WXL7N<oi_{F7)nH{bH5w1Wsfuwplv`A>mXw(F0FMl+9G6%fpb?mZNto}6y7~rySm0Wt<Gi|r23TCgqayn*4@ZHB'
        b'f6M2DwX6Xg-ZVw^5P~o8l0ap5=Wws;O3aP1aDkQ#R#rj3x6Dpxh^hcZ$RR5eg)=e%)tUn|X}c6exwznuj6ltp=1TUClemb(VIUiT'
        b'rwh;>$J1-AIYU-=eo|@(#qC>=|K}9zK1VS#%vOh?$blxH1{flPn9V*1v7CLz$l>?~n}I}O156J+W0X!pKjaa<mIRZ0(W}n|IYU0`'
        b'S(tp*nd@$GA$G>qTx7)*f030@7Lh~%>{xunqmlsyb0c2xJ_I)mb*GR{gy+<8nNtZ2JOvKIC81*4LBk|K=&=(J;&2t4$Ua!&EplJw'
        b'*doB7s>yIBNFJpye8Xw7yy+&pbV<_3GFNxO43al%IkGkdNp?X+D5<sPSZOnpywEU#Z`ZjCdY0Kf659vE2=4ktbBv2Dl}6J|I0wmC'
        b'_17+g7dx;1E4LW@ar8iT!~OvV0!X)Vjpk@<248X-ewJo6edYb!G`6|zy*hSX@SA|Gcf(ykp*ZfY_*Vyx9L?8lYOjIOUfF}33z!53'
        b'YBFHL&|BbgS(E70-40jynCBwhEFZO|sQDnEV<6rdb4#mXuAt{me3dqv_>?%C_*f?s2NN<Xpqat~NF+e8s2|J^S)8;}Z^zrwTHVN9'
        b';dJ~k%K)USymgtL>k7Y0({+VkChNNP1ey}XE`54dN<~74_~HU<{h$9Bdhz5RNli!zK;`9_xxd-(DV)KiJ{XBW?DISe&l%EGfs0+P'
        b';uptpre9+mW+m)9Opeh?ljMlG*)i?p@Rs5T+R|xV_1o++yT|Xy{3%e4a+#0GLwlq{k4J3%*2g{!BQ>u~W&`THVHPCgQFe?DZ<3kC'
        b'5{m$_u$mj&8x577+mr82+~){%SYU30@I>I|lzgMz0!^}}C1+lhKt(iV=CmfIPQEL1rV~pnCTK{L{ytC($MD$SblEC0C{+ls$&)xL'
        b'_GQJ|0zFvE=t#$xyh)%Y#p?I2|C3BstX^Z7G@jizwGNCh<Ut-5=n~SPgFGB@EO6`1Py&<8$1R85@c`ULkVcG7sE2UnT+|DA5G<l7'
        b'2zr3~vU<()K_^3jiy$x+dUXv`_E*>b?%G>^TP})<c2wf>%vgxpCxOTg7PJQD2vm|Do3}~!b;eZZ!qK6rxW(Td3{cZ5-h7WFhuC&q'
        b'X3p!Hn(DgCA>1*VQIuJSL#~yQlXJqkrJ9@Yq`QvnR<g9|5E7Yy96HEU-$p1|J<1I~%=DY+C_FZF<;D>hqkfU*a|o1z1dG35Ok<?}'
        b'aEu1JKGY_#$a-0|h+qg-brxN@{AgY1;T_hNeoSlCo<EK+_S0e1l{t8mRibL4gR&j+jBk1I#^WeXf@qw}F2Dk9|LU^J!2oLCG<|7h'
        b'3QH#R55r*`k+gNr%++E93>sc0Y08YwUuXXe;{FZz!k|cJf1v!1rHIK|ypkOuCdB{~x?pno1#U1^KK0Y-_ZV(UW%tP^23b5u3(k2Z'
        b'#x18;PTEv7pvpw#8zpDXeBeOLP04O)CfJG5^OQ~hH2Xu7VSJ$W&8DxQg$4dp=dWwdQH3zLCKb^<bjw+#KIR?5WqdbKK6k}$C)Gk%'
        b'Ebo`~r;4;g;Cpm$TB|z}Q#9V-ckMwt;o|OT2X!1kP78=W@R_W1toJWTm-Gvz3bBLS-2nxQyHC`u$yPnjG(Onj$`xpaD}pHW+B>ym'
        b'kSs(;RJUE2ESe{%MjmJxt*n4N0RXSQTd1|Z8EcfjC9I)JguBZ8fb|6r9KG+Z1`n|&SodJ}I3PETLRoi7v~jM$Q)aA5nn1*)*nB3_'
        b'rjN<#(I}h;;U(C~Ndp1Mr9E+|(ovg;ZZ17e^cle0G>YL33l(EJ#0A(|Ia8<P1Lx=iOO&K<4h|{qRFf-5ECe68peLti#@{GRFKPA<'
        b'VA?O$4zoOD@fD~H+Hu0yuYgD|^hR_CGkC8-BR$8i;K@*WnX-f0KZVLCvp-^Nu2cF?W?xKSmT?4yeMB7N90kt77rX$m2w`S!(JRTY'
        b'1HKrzThv6c_cAbMFQCA{xpQmd`Ue}ggA?lAD|#1I{Y7wg<*x79TrPLXRwAt}T(EKYN&`D4X7ZWJ?eKt#)b4|J*R@yh^EvGQL0L}F'
        b'qO=!-nx2^a8RkmB>voMp2VmIy`<FEeK5cH{1`H)ppW{kfj=xuW>P33M6QFB#>P1@E8=Jx1?GHA#WPWI__T%^8zq$4P=JoXr-OMzU'
        b'1oUjnsNrKSgKR4=6byO%%AScng{1=PMm;U6E6B}-*q4K|1Fw<mXh2ugVz&$%384*cLXHIwzy$0Egm#xcJv(I9L)ig>#S(KWp;)XE'
        b'ig}d)=IGSY&?E~@7Bm@|EUg=8dmP=k1K}RWd>948a2LEd%0cef?D+F=A?i#(cR?1>^uSarOo~a1?099$*d)<XNzvHRwtqQhmzAsM'
        b'NK?HeGA_F-66h!*Kys5dSvbX}JV2ytX?dWqXse}y$JK?0L{K*WR6DlweG`xBJw%biK>symGM~!~<}<aWXYY@co1;{K8PP9Q@Q3Np'
        b'YIpC6+_M37-YeRO(@s6i-UadM7g8wpV@$VGfiJ&;As?v3h`{c0Np`t_3F2pv9;(be`p@lB8OOwUVY0_v0NP@!P4Y^>O=tA}RvWmu'
        b'wQ8Q6LqOn5y9Kl%!uR5x9&tZ1nsjQ~W|fqf9m~N1DDP;*Y{#aKvjL~FE9s%uMA)!A#_<y}*sqD;&-6wU?vH`pB%}D4jO*8ES|8I2'
        b'e@8n&f2>v%PdgF^yp-nEh%r!%VE*hfE&}*?YYlT^nshj)COhEA-C;P|jY3v*z*B|k6eYRXKXeHkd=-kki}If&G6*x=6|T{{g`HvT'
        b'R5A5eg`Q{7(mJpM;*VHr5etQg_mVPPcXbZ2V{e|TwO%ZL%l6t)y#9=K4g>?4{~3K!o@p*&=CkR)>m#R6X_N7x^l<dP0T@S=I`oR}'
        b'lRV-&(gJ-)AeA)IYC-QW%56`|X+f=A$GK!3EqEn}%I?{&i>95TjpaeA6Hp76yQm3<lwEW?l?kcpYi^VB9>+y(9co!$JU&$6HJ9>*'
        b'3SXX$u-FQV)q(@OIVG#rX;U_o30QnYduIUx{B+(H>b<kG$YkPpB=g7sd;)4}g2r+A_}C0}4K)=YZ=lxR1m2eU<`RaYft+e3LHW33'
        b'Sp1N*J6mn^6fRBHlfWuyWr|zP!zL*Z9EYRiIzC`5NugVpO?p>rah*nv8i5s1B%Ig;M5$lgPj~1cXhe0#P`ovbzbai{?1q{fwEUu|'
        b'i#F^YQS$N$ZQwn_eRFjh;1vlRMr1$y1+5-si=SZ84=>nt_AdOpO70$_28C6+1~5ITX<t#e@mOynD(SW6H4y=<4N)XUg48LC6M!}z'
        b'>d7@CF}^D5!KCn|jpT+FG<dlRWbX7rsFKUFWXY1mvURO{rTlrm2WwyFDvSCeBW}ed7$;(mPb3J!Q9c^HBC>h3j7GpKbWRd@MVyCO'
        b'WY>~i5HZ9Vd)uZODJ&a%h{kH?$INT}u=Dp!U1#{KUUkhTFCa$65Eh*vh+Cn!(#*KM{JhlnXXq$JgSNF6KUo9Wi=&p(PF3Ot8Mv#C'
        b'|LYX&?WDK1Qwjb=*n8^+{pf)D9Qh68>}{=ykW-QSS`)1Z)ZP|;G<8hd6`38L08nkZvut==YR`lc|4YsH8Bs%ZI+kG6j+$8TWe|CC'
        b'YFZ#1V6hbv8QMo#tQT|6L}fp+`H1asXu<}FF=xt5=(t6Kje*rGKAD#dJldT@j5!_-M|hUQ&C6tj`$=@!!_%(W+#-+WS9pH-fn()h'
        b'PB2R}^7ry|oVlxDxj_5SA?}}NI}(#OPf+rRAtpJ*l>snFHZH{6f$1h&${c142pn3BMMs_=vbY0J8N&>X^R`$b87H0K?wz`L<-@D%'
        b'`LRfWMMh}W@rX;t`&~yJe^(iTQKSzen^#-#l;sJ6KJ`bDbj$Gk)sHllmsJSQy!er}(85tU={O;d?^Q~|xxi#IBlqkW&jY8$?xf=!'
        b'cU^yVQagQo`m0*Y^_&A$z+#*LQBG@>MluT;%&)>S6r2ke*xmBl&w@rf=M_-Rwsl6vqeLHXeXzBCZ>u_zLB!G;ZQxwG)H^XRV<-re'
        b'D>>Z(B1%}NolBSCMOCA6J2kdIEtrnY7rta@x(()hk|?E2J-oSlF?yFF3y<*z4CYuXvItr)r&B*HZcwf-7Yf?ILK)@8syLkml43N~'
        b'1cr9KlY<UBq!l=5!b6;>+lww35t!6S$g2?tnEY1<B~Is0a;W2~r?wE7bfJ@p(Rh>zSIrzLLp$f8=*MxFPLyHZIRb#)wdI6Eu_?u&'
        b'VxYKb@(@qPYI|CvsJ!*AnLqf6d{vIDy&E)8ZVafR#MZ9-SX>55^c}XO2}UcYi}sJI?3`2aXq`iwAWJ%GQ~G2vJC?{Vrffs)CE><|'
        b'yaO|@mzSMw$9!gFst7zzh$pTO=~xhgM9qSwHB}9q<<9B8n&Kwy>H*2Y7Kr5s%I_S+S*EUE?DBpHNU`e5Aq$7NxqQqdm}S>7D*t8C'
        b'R-n3LAqQCo!nnDz^k&c*hvzWMG=ICGI#E&`((KmAUd>=$_|aF4ViE2_K<Jn*OMU6=cxQ>7t}HZgA1Xwkh~u5H<##Vn3l7}Hhw&&*'
        b'!u;4=nOzRz%T1(fuq-+)S$q^TT$jk&cFE6JCu;<iBdMpdt32-#hYC9_%S@?M)O_Ew{Nd#zE?(61!1)o<SQ}As5{rEZ>dr@+Wfup|'
        b'iQ6EIG5^3Ea3*OV1NxSc32543T#!O?<(WG=^+QbpB1#bKc=a&Kx_Y3|s?Cu`J;w~s!`<@}Q(H#B#lxY&mUBF+S;!wJFv$ZW6jM~)'
        b'1T?qOViWfUYv)|6d)wNhw>4=sY6zhr27+{*`bvGSrl8BF3$&=bc!oFf<~?Irs{!psJ1f6j8LdREl^ZJ`t=y^0XAO%5D!g?fhd8xr'
        b'WRbI+i0Y;!PT!ro)`tahXzwiD^AU88@Ek62gX&OUj9WY(#R9K&E?A1Wv%~A@cqs1;AZ7sg@7a)thx98A<b9a8;TLeAGPd|@6#<^f'
        b'mDjEH4_NqHs1Y(eEvXzuC`2EnY;Zl_8zY0>q8i0ovY8)75yGT;*J-unjgKbV=fkY)Y=b?@<A^IQ!}QTcf6r%P1S}0!n@90@)MP`X'
        b'RO|4nb2j+!s6`ihk+yh_j}8y04ft+bkE<*v3z1}^U<IDO9)-y<lbz2TBT3CYR3vDh4%IoL0K*X!`Iw&#;DGb2CGY&lNvm9zWl&TC'
        b'Ljg0FNv+%{1b@mtS%dYsZEH4GH}npI{V<7!*4=-L)9p5?s7{8KKWPB$4&~dy`t6PDciHdc%f>I(Kh)3nZf|dW_)E|HO$pL(t^r(%'
        b'OiCGwERI|coGQ8z>N@0t>tC%f6x0T(i<(SiIVKAR&UKK0ec(*vcN8#_h&y0N+e3&uPs$mfr;2Oc#UCXRMFe~}chG08QF`-(bQp0u'
        b'rQ*^>?WP$bH%Zep8U9j4v%LH$#-kB%335}%NTnehe{_I%*hu*WslHCTXeIWv??%5ufx4`kUF&3-dc0_<$BW*n50IQWM|C$8aevWq'
        b'MY?(1)y-~hZEiQ~+w-Ha=sGJdEEJCD3AW-=FVZOZ20BB8d+=NfCFI)YqTAE(aba)BQdiG-K}=AcUcOU+?>y37yq)?5!|H|^5YGA;'
        b'3DW}6-3EEZvvJ1VG^yxR%W55Cd9ZlN?+GjzC_IuaD1luodWW@b94hee-Rsoa@6?llRN6Vi=xn7@>np(JHF>f@#L%|MvQN6<U(GRJ'
        b'bfwK!inSYUG=n5HVHlTNO?P79Z8@vO66mN_18wT0wX;&#mEFUsFQC~%$9_o+T17xL%GBe`vt8KEdECiO=|Y0fprF=0$puFg7kY*A'
        b'Hgu`n)yX6KS01dNKQLOKBL*s!>%5bBen+!%HXHbJMauQ2!!SXBmM#b!*+ZVHx^s*k9T<kfm3Gi;{4d@Uo8J'
    ),
    'diar_models.py': (
        b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKh'
        b'q9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)'
        b'z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJ'
        b'RFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;M'
        b'kV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlX'
        b'jqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{'
        b't(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uy'
        b'D_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~'
        b'$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jg'
        b'q3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##Q'
        b'FZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG'
        b'1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6'
        b'$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAaz'
        b'OGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3'
        b'vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A'
        b'%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R'
        b'*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#p'
        b'n|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<'
        b'nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL'
        b'30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx'
        b'9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nz'
        b'Vdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*I'
        b'W~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<Zd'
        b'cOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6'
        b'!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ci'
        b'K0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw='
        b'757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAv'
        b'e3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@'
        b'1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>'
    ),
    'requirements.txt': (
        b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE'
        b'4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx'
    ),
    'config.example.json': (
        b'c-m!B!EO^V5WV*+tUX6jP>Y1hi9=6Z5F8P*ob_a5vR+%ZcT-wbO3HylCHf0|LR1trrA@!V{v*cTc6ST6=lAA~?U{FeKuA`ys;F53'
        b'*)hpXosA+V6^Aks61b>kOLAyLp2~9lRF^BMYX{VQ(@7AOd($dYV3JyK7U|cCX&9$7Q93Y4Ia5R1R4^mXm=mfR(o!`*wNW`(3w)@s'
        b'nhQnY)Inv@WKsK!JSt<U57XrdAF&QES<_)v6dj(GEbk6%fS0m2D_z^Zt3K-SqVKwdsq8y7qAyZ|BH0YCZU#>sU|kF_^as~J;;_&e'
        b'!Y^qYRs&mrp%s%5XK~&Zefn_n?)}L}I+?_^JX<^VRbr96NKI7jaE)}PjASlKT;-=vNvKOFN)aOx12JQzZTIjT8yd6nB0JF$H{DAX'
        b'G&9UW_V3E+l;sPkcq*EM(e2!`s>blNKZ~E5{O5CX19q;;=$wq(fGw5b)Crt}V^Z4}ubs~*UZWKTv>OPfRXD-Qm@}yp?|=D?zxBWU'
        b'qrdTwVMYAjZ%9~$?_nL*{txmGBwYL3aD|8MTjFm}xC|@54L|%Q{6xGC*95!lvCF;R`Mc!X`7J?kpBit7-;r>Mo|S(<X&<hRi3D&s'
        b'<`Kcye1+VN2nWV-@-WU0F8%^OLo#g'
    ),
}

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


def _iter_model_sources(root: Path):
    """Ищет папки/файлы моделей в новой папке и в известных местах старых версий."""
    candidates = [
        model_drop_dir(),
        BASE / "models",
        BASE / "app" / "models",
        BASE / "AudioTranscriber" / "app" / "models",
        DEFAULT_DIR / "models",
        root / "models_to_install",
    ]
    selected = selected_models_source_dir()
    if selected:
        candidates.insert(0, selected)
    legacy = selected_files_dir()
    if legacy:
        candidates.insert(0, legacy)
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
    target_models.mkdir(parents=True, exist_ok=True)
    copied = []
    skipped = []

    # Whisper: модель хранится отдельной папкой faster-whisper-<размер>.
    whisper_dirs = []
    for base in import_dirs:
        try:
            for current, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d.lower() not in {".venv", "__pycache__", "site-packages"}]
                for d in dirs:
                    if d.lower().startswith("faster-whisper-"):
                        whisper_dirs.append(Path(current) / d)
        except OSError:
            continue

    for src in whisper_dirs:
        dest = target_models / src.name
        # Не принимаем пустые/незавершённые папки за готовую модель.
        valid_src = (src / "model.bin").is_file()
        if not valid_src:
            log(f"Пропускаю неполную папку модели Whisper: {src}")
            continue
        if dest.is_dir() and (dest / "model.bin").is_file():
            skipped.append(dest.name)
            continue
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(src, dest)
        copied.append(dest.name)
        log(f"Найдена и скопирована локальная модель Whisper: {src} -> {dest}")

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
        log(f"Готовые модели для импорта не найдены. Папка для предварительной загрузки: {model_drop_dir()}")
    return {"copied": copied, "skipped": skipped}


def whisper_model_path(root: Path | None = None, name: str | None = None) -> Path | None:
    """Находит локальную модель Whisper без зависимости от регистра и вложенности источника."""
    root = root or project_dir()
    if name is None:
        name = str(read_config(root).get("model", "medium")).strip()
    expected_name = f"faster-whisper-{name}".lower()
    target = root / "models" / f"faster-whisper-{name}"
    if (target / "model.bin").is_file():
        return target

    # Windows не чувствителен к регистру, но поиск также должен работать
    # с архивами/папками, распакованными с другим регистром.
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
        try:
            for current, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d.lower() not in {".venv", "__pycache__", "site-packages"}]
                for dirname in dirs:
                    if dirname.lower() == expected_name:
                        found = Path(current) / dirname
                        if (found / "model.bin").is_file():
                            return found
        except OSError:
            continue
    return None


def models_status() -> dict:
    root = project_dir()
    cfg = read_config(root)
    name = str(cfg.get("model", "medium")).strip()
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
