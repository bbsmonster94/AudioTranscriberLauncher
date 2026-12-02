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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxH+mhSHmGAtD4pg%SY!V_RTe0cTS$RCNRhDN|k{l;Xvk(l?93n#k2msC{lc}<-O`I*O;&qa(eb`EE?aRL8VI|peWZ9Og`~~DM<V*IP)7?Nf2vXx+@58z(8ltbKPoI0A?u^oS$~<p0%V#O~JQhxqIL(<KMRD%uVH{<RhAK<<5<ktj`u;^0N9y+^-rEbKJ@px9>Q`Dc&&IPnoD^TP-6V~NJS$pe$HmW_Pm@tN;f)bO7x=k9ocLMBvjV&<2#0yItSVaaJe+dXOnr;m#Lvf*a934chfh(FA1462D!&{ZHySr~c5bmAwXp#^0E_22ZpyQGa=>lJ1w`;DZvf0L4(o<d#?#zxH(8daHuiQLR{P&Mw)klA;rz+`{^Dac|7Lz~@f-N~eEw+u)%?-o_Tny^e~kr;J6OQxPZuA+=fnA9=yb1<r^j9P-Tphr=6{_(gi#*P@4=8y*jqE&D|W>n@+O0-+hV4_LjC9Pzi*(;`~e%r(J0(=ahI756;SvHKzllWviJaDVIx1wdFmaG!z|&c)4<6*?x&Muz#MjSC$S%7Hlc%^XO=dig~;>+FXu<O&7)x)07N}&mXBI5x3X~0a>RJyNDk@l@!Yn?BacTx5{FT4Io*a@Vw|}=ItbG^>RWGJ@wT?#xW03B`<68TKyW|A5PhTjz-jQKAy0C)MSp<QyNIkP{-xh#uV340w>vaJg5)I##ayu>nAiP$IOf6CXvBdihWvV%@JSc}Zr>9P--!c0DaYP=v3;S@xVruN&QAe8g&cntgs~S!yYZ3LxOL<5_RY;3SFhi?sWr({Kgxz_nB<w&cw=XKYpHt>N8D;$+j&#(2D}OFH+QzLTz%8Ke)-m0TAjWn&~Ni?)qp5p@gX7~e+OY|16`}>S_+_Dp2A)a_pL^w@%JT9(!cB`-<txjh~3I^Kh3*r1eB3e0qlqViS*FLJrk`H?(g%I3fQmNHmnXn!#`Ag7^gwjWs@+=&03xK`!>zl#F?5jzB6Ed``}N&d%$8}z`wwTpU=Nqe8P||7at-0&p!il2bQ@9OmQE`{vi}Tf)+^q3@hgkhz&kj{1Y+-K|`nvkO1U@DiAjs0Ut4B2~S|%c3A5*hJvgQ>uaLm83-&LhWVIj8|KCdk8CToa1}MY0`icJN_H5I_H+)kM}n8mv3HZb)DJkD@I8Nc%m5yLHp$sLJP2nX24j|wIU9$2W1i(Le>j|_*i2F}10o;p6Z5!oytg?|Kvf(wew0kYVVDDjN3E$CZc0=?9LM31vnfuydrT9|KvcSlyOBKsUcuhf1r}+EAwUSYP#-2Ba3}F02jXMBUQuf-xGy^+%UcsrRlId@(JET#$UIELoD0cAI0|OdBtsw&yBVrMKO2T&?}|UkfQiEhHZ|{EaF&p73A`fs8P6p)ZR?jae-h@$9s-1m5s1wBispiIc{KKcbdXb^4^3U)JmsJRycx7jb3crr@vU^Wwk_~KsM=jGAA|lH$CCj1v^s9Pz7Ot>heQbi(NB+|ZGTYTG6?-N{1q7q#@KE5CD8$<pQRD@lf;j@7`Sno*ck^NK;|V*Ax40mmNG)r!A4H~BUGu>Ms<;jVGPwkiK>*HKhG{+YRffEWo1#jAu6%eCD|sc46squNU%rN$++9T5S(^Trt)t_e=WJ1EX}?DA1j(>)$T35C5ZIrS*P7T<NBK?Q}}VQM8pVK#1mwU+5&iq<Xg8Q+XyEptox{3q^JWf1g1kf6F@wHuY%J@af-D7s5C|TidBj(*5Fi!I0J3W13RIv33enU>jJx{q`FYxByN}ynDFUG0eok((I`AB=7nzM431nPKybiuzhm#vKd=QLX!&(XQ_|A#N4Jn`WbL|ODh$WAH5yG5j)FSONEwu(OB&8DPt!QHtt(fsA$!T~xJPImJ|q)y{v~KA&_OPn|6%blDj~4gP$PXP8-U&TA=!yvf}MB=tv6_J5A@qNpwH0ud+18(L+J9ujI$fF2&s2VOe`Qo_)`AMS(x&G?aol1=YY)_;0e%z(i4WEaYm?2r->K&Q`B&Ur7+#k@V70H+Ou3hmz)}`wBaPqxIGF)0aOtV3v)w`C&kS)fQr7t9SG9aG5s4_!pbf;!NFpGh_xMR;-~Z*IHXPA2NC@NWKZ~kP%(sXtJ%;jWgJw&<O~}6_Jq+WwyjM;1!z2PWT-DYm-gTK6==FB#>K#}B}{I)5;WS2c}mB}O=pn}t85C*+AHO_G)%RooBm|NgX`jpwhVQ?Mn^z$+!cHPI*PNuW9_3W@;_9X?W0XVM!R$Im9D<z3jH;z&VwRIL5k=hd<JIE9ry+Q3Q*lA;2JzecSW1P0W$qF_y_NSScnfZ_Ojbyi#tf7!npw3Nl>n}Jl(rd2pG=%3ENZz%HDqc!Yi-5a^b=yc68}QMm~|CX%im73<wN3DT}*{-($hz1J|6T!UekcP+KoqUTS0^*b2H3{N7}1L|iEcEX&#<&jQv19YC`lfVw>3XxQ@Mm<=b~k7miMEKWn%1!(o&<(~jJQ&8*~gXPCF^ekK$N68gr$lW-eNEs{arqw2d<|I{Dskr!A9IVC-*0FMq7FVtqxg>oU5rl6h{jg=2MLqH(nw{us^+vrPwwoY~)yK>2cGDk?@*wI(qh9O6OHerrqBx!QuJ&4;m%F#FLuvQgjmy1GNBND<6dnbileic`sRZ>|qGZ_h@ozGmdRgbvgs&1TG>brslqKIm3}Ejdp5;BQ*&ACw*?#xhHL8L+^s4JuuWvcJC=m0y{0OvdCKa7518XI>(XRHg@K>C@#$J4}ULpvQcNw>dX{5#c1Z;gCX!=B>E-{HN#0u}41lG}TS@j+IX#{`k<{J4xk-@9rGN8;YxP)k@3o;lTqN8CcWz`~Q5jf!cwjoV-Zj#*W3Wt6*-+Kud*ZB+#cDwLKO>+*|aZ~5!{5Xlhu}a3rERH6}ud*QK8F6aL$=MK|D!>m~^Z?fdi~tr!UNAOJ1oWD6Fh+Lm)OtUA0ZEBj(qmO_kS+xXxGHyJp*|x1>9+^&EJ?_?c|nwPx&t*7eYZLT8WWVf<^JHufBWD+HSdasdI8)jcO|fPzv;f({lSk14nPbg9R+x82fOcLQ~Srg{`{X?^Z%OPzTEnUqAN4{>g$qDL=kj2qfl<b4oA5sqXj5D0T>}33yV|+DWp+KuB4a3WV+lcTueur219?Mha)oXr^B(A#&M1UuV2IUDtwtF-Y`zN#tLFARpH7IlP4g-HBuC<S%OxwANXWwl4N>+3Nxq*yKIY=@jgGsjh60q=4J6L1w98AGSZw}1%5fEU^wt6Gt?AnSd!x~m?;Q=q^MzcNxAFzaRE{u1vaS*YVUxwN<dDb|7kn=>a<>Dm<M*>7+b}%#(p-26{t_Sx*UUQAoM1ar8?94qe>artqiA?){JTlf(vrT@f6()X#NJz_VYNg@HdIKTV=@Xnh%0z4BD@ptr%+HtdyZL2%UPQXx4~RMGP_$qxyke;U9op^>-&+%20DiY2lw^^FM(xWjGsP^W7zX;}aE_exO3jUGO@<H@Qzyvu}z<@bMI@MO6C>X#F9>&^P!iciG}LRAc#<WlQ>?2slnRf7DdK!0-8e49ndXl`zp4FbR$WAD@yRM0P4Pz+n*7$JqXk1Qe=p?9ZU)4vYk_h$s~D#I6q>5io^LZJGqsd02HB&Qc_bCP*8!8p!j-A;2~|^e6i^3Jx6Bah6#DyY#yltLg_d82MLNiu@B4zNnPRCzcCp<AB%`)JZGxhx`5>$E~wGFF79iKu4a3pYC3mTc?Ai8POyo7kgwl*drXCKtEmT0+5^tdUtmz&}2l5;WLl-c?3p8DoRelvjzbV;(-jnOqd<^iFE+dZFe^D)8nEm70GVktBCf?c+zDfi3*8yr?%y8%KiPSFcRHEp^r`9yS|@kE+EHcLqDo=TP??J(y<w}mrOT`Ct$1rmq|`Tf@o?3N?xmjldwmn7_p%E#WJ%CBkf%>k1{^t!<@@bMc7sV0{x+Ka?EV-RflnM>_~{Haf#2W>eH(E1mhaD3_^w`z)&hbEeK=iMHPXe^$ZO6)fmIXbWOx!*>{}(p(27n%KYYh;dg!x!U7Mjs92Ls_)!hCpd?X(@5$n~R3s(ZS5QnRX@w+|h;EfqYjGD`;D6WT<3pUaTjTJ)z^qq+X@3!i5ebaMDe-0^#Hs6xo_2AHQLt)LKf42C%3xD;peqcy-bG%6c5D7`XTnB3f*({hhM@-@R?)Q%RXT||jsI&TIW?i7YhZ986AEtI0AoKA{8cbivj}4b{2&~1Wk(vyMRe~OCx<4^%khk2F=nqih1qBrPm>v*eH<rcQ@wDhLo%b#z8_>g3>fPUyjBOxe9>{56$Gtv0BcWKjaZcGVOypU3!^X({fRtuklvwXc)o=gB@qhrf#P(P6g^7-Z2o5;T_B&&#p$^?p|1p<ibH!z?h5K}|FV&N`xOe>_oJF%7i07PKof-o#6#qU+wkMF`IDxwV?M-#$tM)sy@Pzg=8xG}9Nv%oA$Nx{iWw49Xj;h#81$$7f(Kyu{N98MSx)lT;?DaKTMd{k#2*atky>DBV|`95$5YU+YXWY_xj-PE;lj9}aG1z(C=(67B!IO;`AXV>Td}Q+Q`XWIBmaL%iIt(fM4rV1ORYMlw`r&z{VUb+#E<X<Ri}0=nt{z_6+U>Fkp}=H*;v^WaRO4>@VRtwNgfv+2hQ?Xcdg`Pg&R4YP4W-`gXvHbECu`YdUg6I<|R^x(P)@`uuAr_sxJ%!Vu5YUj_c|X7{D(GM~U`b?oTODw8Z{J4Z!e{&in`9d5TzCZwdCYu7F&d3pZ%RWJMM9ds**<UVV8Amx(D$e;-$*4^(Mh#!1D9Vsn!eL}FeOvy}436Adf}N4G39I#V8<Rw$@?uu8rAgBo%w8wsK+X~h`4f21ZRMR+7!2-U#Nl1Z2&foJ02t7u(JSvD?bAgzaI=uKVM9y#l#Qs?+(tCAH9T-x#%DP)W6Kv4khG)F9A4H-@M@PI&C6i<}h@D!7y$WC~KMUUoRFFu`r(`1W(Bo~q-3z`p)n3O_TMu!bxN5IguF12tmbN4&tP(7ujtlMPm{I&FGrI*@eC=)?cQv=K;0Xew%h<sc|V1Fhcqz0Hr^@vg46<Ub2fC6KJar;$bL)H~P)hcvB&|T_ohzabB>{e&ENC7}9R{8`aqrh|tk9bf>h>Y0*&xMD9$}JNiGsmjJvh17D7Ta=E)XQp28VKD_8iYiUQr*-COPsnxG%<JP;n6OpXpCY+kCf=H79y;~`k#MZ;K#5~Zh_^qWx96&jfp|!ic7J&?47KR!`uQzC{xE;Ds^n^qoc>3)8}}O#llXqBhEo|b=(UtIBt#8P#(_t6YL9;bGVPkk%+fqkCt$(9|4PHxJjH;6pHhG<JhFOH>%L}z*NTU6n{6wq?z7^dl3&~u(hk&R6aeey;RsK&oGgx2)d$>%7kN}EyCDd+)q1mDK?GDQ~WFhShr$0g9{YRxS@8)&$SO-nO}D3Qij=~i*-Uy9+K7v>F?)&B0O56ey~0yaj5{Dfl|9#FdvtrVx%%QE%MlUnOo+w^)k1}YU`N`XbKQ}^lwv3PV4F5_y>C`JxBrN7;$$2Nu$v?$6EjE{}_f7$=DTA^P!UFm4v#*Zz#|&@{72ajd_~*-{l0BLi%R;pg6jje~Kr^Miy+Bi8)$v6di%4I;J=dZ%OJQZ=-e5ZG#?pkKYtYiGX3!Rrkr<z9-CeG><p0zgr&Iig-VO&Kr6`G@B;J=nqASUM!&S5DKF?VnW!_SwkK*?1^t6gXylPyhg2^D^uCTmpnWWC~F!#>696V2&PCite%jjyCTW(&|slMG;E^b7_fzNIP3>K)<I&XiVO^_!!XFlqT<3cBRZDwV#qZBY*Kaso`+L<MduR3Ow7fHx`cumCfvi^I#@hSI!gU1#{#?B47oK*T+HL$osGZ;0M13{m3m~hSd07sbC3n(Bts9dMLU-q7vwh-*f<0xZ(Y2A@%@Vzet79+w=FhBI>R#6YOSkG?ISNs_G?-Lad<NG6`Qw7PN*C&l{|{pX-O^a&S->ES<>bkWoF){NHwiWb*k&F9^t0ejDir=amcold~(KduFK~7c*6HWaw|w$x9$l|fDRRdkbkvEL-`XJfd`bGse>co*iw~SN1(Wdd7Lf*P%si~e$AZPOvA|xm3eilD?lQfMO7Wba9G(n>xu10O+-IlV{Kvcv^wVci`2@V$Qsm1WnBuUQ;Vf(7<mDvqhc2zfwp^bRpn>|wJ+(8kyM)n5xNKdBn*h#x@)t`=<G#=LS+~g!v^1g@&0K386D8vTl|(XtPMe|pD``&QnY~V{V%~g_*l2U>0sx9h!SP*zptUiu@vK+m1FE;dBvi2K?9;J3tX*a?aD{i;v<osC)5Nx(R!Y;`5za*Z8AEy5)sPz6KG)!f2uO>Duz@EFqknV(kQIYO7XF5Jg%a<k+jcCdOImMx+HnGs6UmcodDgVDb(r=1f;0E!KB!OcA1S=61phkFvgmLr-HvpONWt`zmN=bDGITJ$VUYMi}|wDt;sr$5$MAX=g&hk+z|w!-yT#Vd!i7HR@HV*qKl4D1w7y~*w_Gmf&rXrs)dsJx?fV*p|FQCImedj2edC(>u9O>)bQXggLe0Jk3BN!C@x{I@J!C+q>8f+;wE4*!8W(W#fAH1^e7O{0`Lmx#G(NKWd5F5RB6eyXFC<vDcTHRnQF!Gg@uwZEusQ!Esd#DvX?PGMuH^lcrae^`UjbEL_+WnZs^JBT3;QR>1$g39a#3)^4f;Dx%3H$49bzk&rbkJU#Z(2T@1%Q1&Q<+yMiS{w?rt^tL#&#e6aYPh%|^KL_ERxy6`#3MI_{Cmy>V}dg6TEFVHXmTMW!CY9h&d)i8Q5z`)45d422h+gmrh6YAa1`_IYx=fKz%dFtz_T;%m`1WH=ipyTk9Cbo3Q#BVA$-2*C;c{$2lS60FIXR!Y(#eYDGsxzVoMC6Y!t^!uKt=;4S#XcOrpg?dbQA`Gf@SqBI+A#c`G6M_Ge*mxLRWhMr-@4-6+If3xTZHSDYTteH&8ypQUb(!vrJ5NjS~%!>&8Ws#C%-@^atv{2(OikTx+tCSMm5H*D#*+QKbeEE1D}Cyse#VR&2DKr5?mWh*qUXS?3#}~0=q~5I;MNArZOD_gCv$jLS8Qt@@0_#>gaSS%>tO-Ycf(<N;XhJKbmp-nSC7cN#ITVU9jRPpgb_i@%y1dl$ii-O-NX`z+@{*(;$tE7no%HUq{hOPEpWNytbIL$BNyvgsNWQ85iAECZj~Hhv+70QoF>axRs}BX?vhBZ_BNMpPkxkEy$aHtlWkBvWfRw?;^{gqyLnmo{vSeQw4R+!>%Hon+h;``g`g8Vd(S`vbd16;s6fBc|UI>OoOVMy$kF$%mq`7Lp(d70$2R;CVV7=C>eGaTe8bDSRnrE#Ru{j2JPo|A&f&JJU`mwHVoQgohDf&V5T$re!1=7eJcGrDh>p;w4Fm6LVQ0Q^ojbB(1cOb)~f`^3=9JYMtMyEW*RnCn6+_Ay%HZNNrVlHiznY9+WnLe{z#n~;$bJ~O;U>YNx6QCs`WnY@E3HP_q%dO@d`0fz}G^(YCZ<C5v(6`Q9I~FUuftHQ>eo=H8EGQH}R*tfzR?TSgM$?TA+*ls7J%WpIoB1E>=n`gJb%;nXUD1VQ1JoSxo(9q2p+{G_Dw7QWrp}Sj^9|a4#y{bz8+7yJlLc-0OP&Ta|^1?1kqcc<_P5|A_vjIMY(V%w_X`QTMnX(uwh1Vd1DV22hU3b!ZiRNc@QVNE;+_@+3FXZb9#li!*GBX+f>n$E9E$ZFu#9LdA4ZxRbasEJ%50t9HBd3S$V~MYB_?kg~pFHc9JomRI(n5+TM5PbFMS;bEw7Mb>b`%wyeCb}NjxBxIF1ZHk5>Sc^YV-x&h|d@9BZ_0IZ;GpRTph?p}Beh6af5S8QV`LP+w8fuyWzkyhL320lyri(Eo4#ZMR4oYVQ!Qwvxck9JQU&7L4eKFX;NIa%+xLilKnx}`;Q6L_Fpf5?TTaO*~FAkPd_KHTJ1tba&O#~v>*Y{H$`ZzR#IvAJ<(wfBY2-6q4q2vZBU*~nv;odz8UOrG~lwBrMJDw23p-1-ZUr_5&wD<uQeft%=%wC88*^=+>q6CFqx&&i7Lef4VcjLY~aFpC@tm`oIFuQ&xbU<gYlmQ6~fHn@w$qOPU6Fw#OU{UzdMs!09n!MNrQg>=2WXTJnWW|<*qIIQvDg1f52YX+oDg*mjLez>|FpIJ!IuSz<jN+$8D_OD(mevSpMJA9RW@jN5(X}8K1Po!u-lnQX42#BeLA}#`mU^weAn+xVZ-9KGc3qLlSKy<f3rpG8kFmIv%y<<2xRCd2WR%1~+t`cmEP>3;ky~koD#b+)OJ)un_Ad-d#y`x=L<#-6l5v%#1~~Hw>@X8c5ochBN)X6%F#M;feA-@?nC=M-s#JH9OpXibNg2qi)%O~&q0A{(Io7&=V2m%E$dglD1JOOFS}l|%blHN6)n+cKsN@+3mDmoaCTIW|OR7vC9gj$`F_3ymC(FDs6_<HNv&m$Ni8*#!1S9PCgBS2356ra0xOF!|s?(1wBL;JVQKG54m&UWi?l_nu(xGeT-_LO*25%l9=Mh1OcOig4l3AWDUGZ+RmBgX@fOx%bmX(*rO6tH{m3T#`ydjJwf^gzPJiU{z6}j+fJ8qc8Kq6CA>zJ>U@L|uA7xra@U>d0F)B1Zc=kew~4t?rQ17Vh7GTk$piWguA&NP2UTWDd)m^7vrp$IR9gmsRIW?Jmo(teMu7Q0C|j=JpUCzbosr$4W>+)O!O1vJJ9Amy}DsRgs3!SXJw0>L_Wj@>HW(y3`QI4grHvaJ#_=7qhx{r2|Gd)sCD1|dsHw2}4v^ZgV3`3N}z#Y#>GfJ8CYY4`c(;X_uVa68qGK#egilP>g!POSGMDU_*4?OP`DwWDLaJBBgV5-s9}nANRbZ`Uw46dMI?V578hZC9*r4X0>L6@sB%|75?*4#aJ>Cj1B^`Q(=kN(2@)l{szu82pz>6{pKtA2OTy)MSDc55UNk{|_F4DcGi9hmwH8rcOgVn#tp71){XpdwTrfJJMA#b8$Tmz0?puMUJgJQesdU2+`NriYDl-oYtKmmC-q?q|qvcHi4Iv*CypjJvkP@*JHLJ&yw(9LcH3sESFc^`owr<po<914aJ1~14<#nAyKkmX+=~6W!X!zuOhffx;n)b>s42CZtjOkA|H&{<wGBUV&ywt%%9-l^0Bz<k*#__qO@P?jsoSY5Mq*5LuhYptbEHv9zDtH{;GNXI|ya0ab<EIMyARnF=N;=6{Sqo?N#>6SbBQw@d$4$26ZXXE8axXQb6z?WFT^8%T%Z`m$d+y@?^CZ+I_6jBEqaG8WA~kHnqj*7|KFNKz-r4v6z+uP%5No9O<LQvvjEcj8~fs&%;Cw<*|u5@n;F=kIE^ZafR(#eAv>~uaT;)C5us-p7W}h9tn@~hstE}4!)I8OuzI}0DvssC?k=sNI~!3r1vOLRDvk(0q&Z5Ub*%>mO1K~NUs3kY}BWXj*H1wQ&9zmGtp8xI-pC^lRlfGDzmKEc?pt89C_uHSC*nG#n7*n`>||@n*!wqb}FwE+PK-!pZ45pmSe8m;))b7@p1;o+XUyTNQBmD5k{nQEd^Vz0Iq;YgVT)etTpL$uS9yY+ItXsjiV*ySB)C<frBt3rnGc+t*Rt5j<dr5C_N8+cLek@pr-QrhKaEE(m3a!HTfi*hLoVMp>CItP$KAdnK{<dW#<~DhUNpZePA3Xr)%_&F@uc#R*&dRow9<MRz=)ph<&;5IzNB)jP;uu?_1A6jd8#pMqxJQ!5LBW%m-7}!zOOSiQ5izK8r7-6xWc9+aQ>COxcXo#3Q75-oUAbhgMw5GuBA6o?(S&q3-2{saJ#|e=<2<b0J@mkooe9hSe(o=60N4!JLP!<*VGqn=tA!vS9>)lTjQaFY$`mb{T+`PtX+iI81}IT%>waiJp2rUq$Vj_kJq!j2?1Y4ln>|j3}wc+W6VVbR%eOytVPp#?7iYs6bI;3Aawf6sJawD6&@XnS3G-mv1k<=cc`$v`*B$1DylB`ar}dJ5=}nI!~uzhVS`po#hgLJe!ESbO;#?{3<A5|A1bICas~r)LTRF(r3Y!vOT;8A)a|vk7v8vD1Z`7I+y-76r!tFG`O7Z&5$3iQ;j4f(aiOO0LP?y+iJDcgQ;UaNqW`}nDr?b8&aq-l_Bo#xh$Ik2Z8fLPp39n@j~kQ;r*i)Jr04m#dK)O!IF7Qy|$WHIv~tPlw~>CnqcZo@m*NadF>ogtf!(NLg`vr&&qPpQ(g{+{Q3d*IZs;RJ>oEG72C3E6d4DWgX!BOcMcz4v&{rWtjFvZy|H|nV&4Pi4<^RD#0I6CZQ`s<urHol26Bh;9dGl-*5zC5*WzRAr<>Q*@Aq!(Y+w7CqrZ1e;?&j#7c3J~pf?Ev+X3H{o&vNjie#vl(KLCuMdG5u6G@6O*O7G@IA9EvslD-x2Qp~IB5n^j`258RPR09ayoV2>i}%Tv@+B`cilB&m6$3BF&<mYSJ<`}DNz-Kbigo#757@<1pc15}u4c~RIPP>G?{$;#^J4XmV%<*cDW8^J$VORKuC8^mN<2Pih{xxgQx`_Emi+x)KMRL-S>N<BTu(K-x_xD*S<P~q`gzaVuwkQcMkiw%HuWNjf?psrGJg+#S0XZE@6)W;SL5Txz9mX+wc?u4N_h$7W}brMrMftS>NWoI)-@o`c)q%*mM<RHq(@cXLf-W!q$@3_I(T2ZQA{bG7G9aNy6mFft;=50UsUe0PWzN*k`p!Ax_io<wqv@_bP0~c<kB&Ue#=~lXW6o(zEIpMS@HaB%|!l@Xd%3Fv*<O}uDmf+3=e<%-AemG^(2T&*S+Mo9SdD02QFT9CCy1}So@-%OmoKnD&9+7B*qlwmAmP*f+*I<&>p_fjiB0l??#IiqoXqLl!6vI+Hn3#ZCyNk)P1)1vmyXlMzJcGsRkL>+xgwI*xXlyoeh?b9JOk0*W{<yn$F^lj6x-?d>E;C;!|sV21l__32P1EXISIq|LsBp{|_Lfe?pm%o`?F`^W^)4BBl1`G1{S^&T?C5Z>RC!(4QJh', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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
    """Находит локальную CTranslate2-модель по файлам, возвращает исходный путь без копирования."""
    root = (root or project_dir()).resolve()
    if name is None:
        name = str(read_config(root).get("model", "large-v3")).strip()

    # Сначала выбранный пользователем источник. Затем каталоги рядом с приложением.
    settings = load_settings()
    configured = []
    for key in ("models_source_dir", "search_dir"):
        value = settings.get(key)
        if value:
            configured.append(Path(value).expanduser())

    candidates = configured + [
        root / "hash",
        root / "models_to_install",
        root / "models",
        BASE / "hash",
        BASE / "models_to_install",
        BASE / "models",
        BASE.parent / "hash",
        BASE.parent / "models_to_install",
        DEFAULT_DIR / "hash",
        DEFAULT_DIR / "models_to_install",
    ]
    # De-duplicate while retaining priority.
    seen = set()
    for base in candidates:
        try:
            base = base.resolve()
        except OSError:
            continue
        if base in seen or not base.is_dir():
            continue
        seen.add(base)

        # The selected path may itself be the model folder.
        valid, _ = _is_faster_whisper_model_dir(base)
        if valid:
            return base

        for found in _find_faster_whisper_model_dirs(base):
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
