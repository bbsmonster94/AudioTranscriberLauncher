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


EMBEDDED_PAYLOAD = {'transcribe_new_audio.py': b'c-qxHU6b3^b?^KYH_&ViSR_QQY(=I+r|b2~(pcWzk>ofj%|WmPxQi?azyP@1&1Pr((Zuaojhm*OK6E;ny!53Hm1HZHWJ{XKFChOyeo4<c_g>&$0HoHbU#b}|0o<>1&pqGw-0M*iO_<}1rr9*{9ft*zI7%|+hGCSsSrCP3qanW~`>~s(zI^{h8in$C9PRH1;l6y0Qu&nR)zgD%7L4<^>0X>fLqE-HrYHGh=1<~LFwUE1!NhNj5K_<0+~L?wQ$Ni?O}${4HH)IWrjPApHTlj<V>de(2Ya$`7hZWmb`rxp<oAv6q|vywvvY^_sE!Gk0=OK<vJ*dz#z($s*?<&3%o+f{josQonEFX(wwo-?5))fn7OVYtfh|5;d@_GFzrXmL&7aQiEq)CzU(FxQznMQ;e7v~J=HKFn#i#gz&7Utmg4c)hC(!6#BTG)Y?7RKDz~*1iA3`rr=J%k>XYBfv){R|rhklbm(Z_tGuc7=a`0pvynLl8|C>#a*Hm*1`p#VNU0??k%pDjK@SlGx-Ge2==2SFP9iPgZt9N$gGCxAI@W{)G+OHD!tyTlBoM+1@RdQRpaXQm$xBM%_z8Pjaky4p&EeZ%7Y1tZa=z3*qHaWHcH(2JuW%nYmBkW-9O+YgU|Bntb+^=r=7_FKC<H@5E>0{{fqgLl!_nh&goe?0W#jBU{mkbM`C6-FPrUH0b9t#-RZ1H?#PoKW-`OM-dR&4vfQcOxA6KomoNH;Dal5CU%B=M~?LJbzsDz4c0az0tU_{pQY30X~Twcj^U^6NG!wvC+75Yh(NN=B*pMcWx_HvcwJ3VG_hyYBb*3+1{!&_oC1@8aH>|R+|BzLjBF1?Q1vQc6K-JTvy7}C4qLE@5l;7`I09Q`S|Pwi3xNqhigfI_WT6adU$9w8qT{rZ*ARlHa9k}Z*>`RX+N9B;}SA(VNTB)jmF;=987=NZGV3PoW<8R&D<pGvJucxMjv4H)K{dQF0L@I9sBN~pU?;PE4B@|fMM{5if2*crCl}-(o8Q^S*35%m`xn1N&Q;`_Lq<T6*v_b@=x#=nD(prH;XSAGV$Uw<d*rDz#PC}_ke}&1Cu<2kB^`R@(RPk`2%8_FBboZEJV-{;yol6F`*K~jfUrs7&4H<*T}S3>kW=jm|qjc)PQ4Y7GwuZSzbGe{m?WL17}ggSs*>xs9>JqXkX=5bHq9C0(&psPh8JuV}IWro-lyNosKj1uI~j?5SkIo4t#bH>>v1P)^dl#X@b?nGBaR_;UTe_E&6-M_hV2pC(J*N$H6ejfFHuvgm*U~9vL1)!O&+D9Cq)72AG0iwWTaTW(Ih<FrX$dNrQI*BEyFAAO`U~j%GfPD(m&~Qf<P0(HQB_7=x1YTSu3TyoQR*SrTMEms5lzZ#s!n1Ol;}q5^f(VG#7Lx#JY5JP2V?v);N@LB7H9ir}YyCa`H5A5PtIkexUP5Ke|8GV_;I=X~ym2QH8fatgGeq3f$BK4=VQ3U!mr4MM1VCz-CS3(^9V^q!L)fVMk`#vZh3b?kP18(bX+i4w%8o18%1{-D057r06AOENFCzT5Vzya5b9O+suZh#xgKaN{I4Qy+K$nU^?)7y(vV$Ov8r3psI*Q2|pO*+i(311JVclwaAUOYHKMwwTjI6y~LCybx<$5p~j12WxqW0DEMd9(3F5-dXo_B7Rf)HN<SvBy;|M%xIF9o43@Opa5QGop$@2^KYI`;NfzCh!L=e!^s$R3-A)jw{A(c5l&E8_fZuIQ3qTIOotXKDiC<fIeio*SPFm&!=*1-C2wL3&Qyp~(A~ag#?&;%hNO~hVE2R+9SWS-4pIUWUfs}x_jEcM1;_cg(5x825>o^Sj(lA2$eFoECI<xV#4hPoni@WIbGb%#vJHmC@W3=iqe<+epbk<}28HMnCb#V;NtBqzwQE?By=r&tW3(k7l0i9t3>pe_kj>`*viKa85ZHI9kv<U>z{>oDtjfn=Rep-L9#pso`t2#`Gqe;R+Cusey4)c3*{x}a)Vsw8<`5!$iT~j=NPLg&O;Mg_fXyl33DAPl6S|>(MyO0Du@kxz)Nr|7F*!`}+2ly=88)Cx3=KBja2%z+Ir8`iC?Xu@#);@ph?|KA1$~J-5TvaW`WqPBCNCDj!q4syOFLA>P3Rdoq)qQfA^iZd$NmvlF@$iV*--3i>{P;J4I1k51mP$$jZIDkXlk#es4qKL4zK?bG+h|sWT4vuCcBskn)vxRh0A0o)6j%jHo0c)6>?mdu}alVcRcpJUH(Q(hB{xNBOp27=6nD;%4dJW+Q-+#KUA9S<4r(DyL0)qt~%us{WZ$2h9pQ%is(;#31-iy@C4osP~8{cNIXI3Mj5~YGW}2RCf*0J5Y19{)$Xvxr%0mQ6#?6cQ?5}R?!7Po45#jxZAt=V@4UJG+H0?^uU}!uS6*S{L2;Va;o;1Hz<^7$xV!i*epq~D>!XyoKouWy=>^LRjm!mGP8Xctn{0)ME98J-7(3*Lz<i(qXx1Z8mq$Jtw*K&d4adG4PUF{ElmxH}Q0x7Tp8z-$Q0ys#=|@xaLu}|r$`xeDy(k(B8O!aa<tBvUQk7>Zx%fpKEc^9Vv2unMS0)*`Absc&gl{UmwkpiL9QhH=PISzAquvkOO%TTN<!Za#bVsAi3wz<H*IIuS3a4HeC6nHbUaNDpduJEEc5mL==yf{M%Y32m$oZVa#R$F%P+ufUhFuqb<Ke_fJ6Fd3GQmQlaI^?n@*Ttgw)UcF)>Epzwe^$j_io;#A{aw0+P$&6WvQZok8AtKplws3=)^a$Rx%UqY9|eT>9aT3E3ec`1TOM6aG97wTFi~X*7rR{pD5JD2T_Gs?u(PaIv!S4-^@)y_^lgj<N`%{uY=2gGB@WEqMa_tV04I%hlP}tlbnX&t{<A3G~KyPa<j|b|K)t|#9&-!Q!v=g+#A)+Ibg?4m7BAZI0DBiJ~&}fI6irud6AzIrzSo*8{AU`_(6*v;k<wmz{1FK#>RnwUK1aTkv%gpK1eSjDKSHMtkMlqr2qj}=5G9`_J}|I_Q0OTF&Q@(`Ik<2AiJXXR%bwcf|57vAN=?)AN`l&T~SvT!L72F0&Di0_Uqjr{CHpi#PFpf0k3Uf_HC?c{<znl|8r~pKl6__T7Q=}Wm;QxUc!mULlox}%1v0|Fmpt-0EH(2!^LB6k%}ONFiOdlbP^a$m0P)sX$jL{=#JHJgmi+XO`}RXs_gK7vDnC$QfsBSw7{|fMmwcUML4v&;2gs{R6~!=)Yw07jJ7Vfd{F|JMW>e-pNzd1VB{`0iOZsZPcd(om->J`y>6XRIsb!D)I13J6l~YW82|hftkt`qtI<k*#-o^vyJQ+XmeGb5kC{SSiex^eP9Dx5lNlil2q*%hxC?x8kuQ@3vj{cv83ddg>n(3C=iVa;BN0440iSK`55b)fUC1B^k7}4;@C~E*1hi+wLO%oAI<$m9qWZ;hlxayR){$6)Kn=mh{6AD=Rd6XG<fhtvDF3FglxP9UP61d-cF71c=6}Q?pu!`-GA`O9>`hyXNAs`o&r@z+;cyf@o<D=1Cji`Uv3nkK7IC$IqVV|RvK9Db{z$RTtQv#+X5?bLMPMClZcrnH<Q%Kb+&T38qhRPu?!3U>3f%oLO0!_t1t~HF?x*OJi?SWe%R4AW#y~9V;OGQn4~RT=_kwYd1wM_F0Y2I8rd`$DB1$~W@-7s$9>?T`BG(k<C<L6m%o#?Lc#1KolNh{ZRl?+xu$IuN3in$2x-y{Xlu@S~QJf+hwVMb4k(=Sj1(cw190$#BjOaM1fTrPL7|lRJRMEVoTWn?jA__uNc;h*MmZiz4+F5I1zF|ByNN%ZBRn$QPskQP^bfGi?w`tEE9%4{12(zmOjx3*)R>X=7ykLyWTwdqZikC`Flq9<S0}bS0-3n$Zmd>WKR!G(XTKn!1SUc|C*oRe}1=;WbDIc87<!h+?tH)0>2g+)kuLWRAHd$)LdB9oDYEy1AngUDV;(R#ulM{{IR7MjrQ}!r=3qu!7Vdv1tZ6{(6(ttV7E8BKfv!0M@5VnGfniLIF^)=8Q#WY<H!Fxs0E|)_+rtXPQgB;>q^YE&bcn_Zh?E=ug1W5{%_%_Jy5l9A*|C&12B##P%y8BXf+zSC&DdI@#y_lg@EcKQUShZ1sx!w!0+FatB*HImx5t3c)rd}nWA={dUuDgQ}D9;^>$hB}WO5RK<D#us*#`cXn&epA4JGZ*IY$XmhbI>f?p$L}aGz)mGs-2X7Q3<J^6A^MDHD96x^a&v``4pgAvpXXUHX~eBl47kI>Z`Lv^uccV-1~CJxNs+OI2{JsOr7|X2%RupL-P@0v4sjVTeiE((b%KELJ*AIaKCIx!>6gc?-v$y0N}xFpeGXxo7`bT#euJt9VEb$Y0$pRG>g<dXE9iA&rhb~48#-;hx}HFx~S!H8-|aIau0i>ZVo{x?x$s^1UkeIrZzgxt4CmftB7zE{ITb|6Y|(AOqG`a46mvzbp)%-gBraG>_u4)xiS_m(2~LOB4~G2ZG`Ssu^p1~Aq&R~XQXyis$K-Fc#nc;fU4rGCU_)x*x?ln3wt*V-Ayj`uu2qE-r=Iw{Xq>m6_q$q6||yt-anQD)6T;&l2}o}PQj<hkib*E1CiIxhb$@=BOHOBu!nX_VNd}Qj;&QgNxQ13Rmh$km!^2S2>mj$bi@a;YygW`GXDeZem|fvFL%wvR>X76X(>E|NAqtNzned8vc=!S$8UMk3wkDxnD7tq8`=BZQKNauiSv=W-zoLwIpxxPOrFr!_*ZjJx(wsN;AT(-bUwiSS$qaA(&A%AV1LOWqzah+0)T!@e&_=}fgEF;ar<RrL)PVwxvEzLLATOe6BF1N*{#mk5dwfDrx2nfqd=Ah$G(?Kh?JS0pK<3DC2-1P7nV_mrD_8SGne;@xe2mQ>Ig#s)Cq|oVY=`(_{FN*&ER9F4(_p`88wO!Jwl?}O01?7bba|{jvp;VcL$Uy57Mcgf{sCH@e8rKLbq0o(mUwU@r<9A%=kHQF*d+nQpb3SMcnEzL*EC{)v?zvT6WELMX^f)CNt_t@-@I@N4({0RKc;j7ssbz$5C8TDAxClW1ZUGDnr);Hw4oJxM_aUTeB}?R2*yDvQFvMQR)kY4Td>pl=P%LMIn`v1Eo$vTV7mGGqov5NZuYj<^oJ#VGNuG;ndgE4sI{>&6zC{eP%YL`pj%B<8pFFT3@=n7~`jQFhBC-xB{>SQtc{HRh*9P#xZnhiXb6RDC(tlkyzAA?L57xr%#~CLG01rrjjMpQ^9eM_GO-i1j^C^pd6A$qj7<?{?GpyNW14EE+nF8T$-0Mn-;&Oh$~O@@SXI)Ph$7GY=u#5RsTN7W9akW;TE2jyx3)Yj8+te$DpZBD1+5+3F;w>y>;1cgC2R`zs<A50K=rK?o$Bj9!8@`Q?bq6_llh}9<l+@{f7D>oKE5s^e)0!{mh|o5DKk2VuD9;(}u|G*yry+29rHU`esT!TjUh+H_DupC~ImwX%(qo2qw?@DsNRKdpz4~rm@fr4V!Ry0NBDYEcSyQ>mV^xK?(-eEbzdCrh@fz#BHC={{#f_6~`uR^Ww%N?Q?goFieSCe4<Jy7-8%?2@hA(prZubApBsKt0A|Bv5g+X-gE>$0B|mP7Stj&`CP;c`u85WpU?tq(asgi2KkLX7k0q|G?>14dHsi1uG($BD8j`QIWH?6P^up~X?$2y8;HXZDTr9TO>#me+sG_Fv`!0Zv3Euzl*)oO-zrk1HhIopS*lZ6Z+Q>5m1^Ybm-`{xPVmV&``H!M)&98eh2)l#blE*ebV$!${1z3Iy1)p&M`>~@I0B9>S-5o!iffofNd<tMkzny_##BZcj;E;1%R^lQ64}g)>JWzAipFV=FF$G`dU%7ixy{q+==0BW+<H8HOC^<6xo}o3mL@^yc$gQ6O@IX2_T^=TqY;$8syaqOZRSL1AGu@N`A~OoYB?J>QXYu7J(|aqF!2<O_eb+D!EOdYy7&#Hx@v-0<g8P}#a+s@AbbBYcn6=W_V+_H{U31WKmFhX1ud2#8RxtlW9HM#C#?z^5M`-nD_>U5d}J&><9SkCO|Vm?<r$m*e({?oLtjE<1<#*B4Xyh#nfg>RqzZt+j46;t+d-@lA64UV8QqP9eO}PpX|d1+$=iAPnLzCr=pId>R%gH=Mdb}9#Xi(aP0S?kqKt!{qYOM1d?qa&gvv&8Jj{eB#0ESu5CkkHE>g25>*#@eY;frkRKpcP5c=&wX&aG$M59&KU6FC1B2)qoxb)W6fS;fPtGwqerM~Ky<aQ{mp~#Xjh57;QD+1g-**&<+pxvFl6CM?#xP-aHGdY)&%D1_Qn}EeQ+kDJ3$nTTUGgM>jF93K6bbQi)05X414JtH5{;8R8>lAGUuuPTD@P;1+VH!jQSX&rVXJjv9qJjX4+wow$Vje!3azsM#ho}6n^wp7>zNOiJ3e)~p<j?a1CtrZbpkzgS{Q{8mjZCxeviTn|&H%Crnt~-m>H3uHCGAt(o?QF`k2LT-&IgOnMIt^<fLugEj&i01=b&aVXZ;)v1F*%w+@dOiyq9&Ow!+;K<M!^>#yeZLoKtGu&-yQk@|VEa<q5;9shlTRu6a^gn4shEl?FCc$oMmT*WCm9BoZW~xh}1O@6TZWcZ&aj6cu~*7&4)?xQDyJpeBkV6`<IM2Nxv>Hf8LHpb&0i!%Az0zg48dM2CI|cr8u<aSeO@nsaC8ovm#iuB(*3_x9U2w%@+CvAHFyX}L1k>1xd=`<KZAKqsOPe$-5#i9B&8obX0D#w`oT%mqK$2V)0bJ=2gKT@s7kQgkG^HkdgxO)={*J8%f>9{sg+_gW66I|v#{R765nFA}n<NC0(orthO7FEp9cWTdjBY@p0)G~*6a^Ca-co-=m$z>1@Q@<1oY?}rLeW&*f1Az{@56SXja#x*jYBoXm{6-7%qMM6jM+I-9&%U93fs(OiMoHv&#WdgMhqMM{i?G&5*c$6%q<$;e`TPzhkc52TTAaDM@bSUX@6OSd{MV3QH|2aiHpYUj>4C+2apZ@`Tct{7HWVQ%>!0733h4Y7@(<0&H0Y7yJ;=G@=5vD=e&E5m{8fKg+4g%aep$|6yamM~g1W{6K&X;7*Pho=i*NKkAHVoR&?OYfKM0jqv@0-wRi*=f0m4KPf=>2Nj!h<d9DMIWBY-uxtI)wOsFz6HY4`@3KjhePv#5rc58930(8xk<xuqnf=^i$}S=txQ;teEcze}`!Ib3*tdO6z}489ZNu-Xx`XpOowGP_^Et75)=i<)9h!6~&XEL;>G&^{V(7$VM=KObYCv6TRM0Cniycb850f|D-o|CwrdDvMyMvm^qlEi~Xoa-N8>L&|4QPC6>WH-M!RQTDPz<teyBw?ZrpSQgErA^#JxqC?$)zX&UT@xw~%4cw<-3?-OfX&wtC(0g=6MKLj^Ekob9O6vde;0W+J;|4kmheMrYL?s5x9?lEBE7G+dDq;#oAw2rhuf1)l0H_~cB>(AA^u6tO@*Rc|;qXjQ#ikD0mi93NC&4Lu^I<?E4l^BEbE}ES}g%sr_vq@Nw)2y@(r3f*eJSpI+gomNP=INUnS>b1~;Fyz97P3;DHhD!Jti?yvcUngPpN#QBxwSgtOe&7jHu~laI-h}<nxS%BK0a1MSwmG*;5QI!uL5oJ*mT~9zyY6X!9mG1Cs_Q$akpA*^aU(U*5{oSz2)I>F^_IJjR}XNKs-L6FG;RjkInj*2i4T3yb@>ufx?-Nz-p?fY$qG^v1<f%pa|ZQ#P4v^7n`Bv1}R_Xb<yVDJqljt*^6C@abWy{7!EzMKmRvsJ&G1%7UI1>f5SG|oA940`0g%BP*|la(5J;E?K5&W?#m5F!M)nNW~qZ|&Qq=fI)gH1aRN}sLOHq4GjicoU=JpRFKt9O)S$uhRUmaI7eaiw$iFOEl7QDPH7|s}pX|fhm#Ip_ei{?C;u1{5v_dDm3xbh9DzuWuRj`ywKr3{_4rnDk53%s3Ik_NU2s5_URW)LmSEdxgPWMIXwS1KOF%wreJe8|1$>baGQPG8^#N#LUxsc4b75yZa_bX(Sz(HGEi|;If^u-ZNsfQ|g#=Rjj2WI{CLBaU5R8N#p&y8qj3TlAUx4>p8p9<dtn@K?+_QCK^Q~I>MG}he{=v1oiI3Azm(leyM|5Ek6!fPlJ?Wm7Z)`!+VcOp;ER1HK2PHMGK8l!&XpXFj!R8;(ejY_PCLlZQBjEX8#d&eyjtPG?+Sdnu-;ioD_)A4wMi8*GH2P4c6yo-3E0!FGZZgqvL!;cIt26Kv0qKUnqMAO*pSePTyq4U4r&vqmRZyq4$5kc?+`amG@G)pUIZJTT<ai~5Zo^zU}#p#`bI`DWK%uqS1iC;M3L^IsI6PL``@M_}WhzLkzf@&S}m12L`GsMYh5h0j(^2~>N&BrA?LXBOY*%ObOWq9Af3##&qI|$AsdqG{OVThPCrWc_IFNB0~f$?fe?AcJBM@Ea?j;0Cjy8isMba3_T=cSsPiSJ^1H9G~QoRtcdU=~!UuEH`9j0+doo%{-vno5K7GN>fmG9hDL*n8XWZ123kU8HXivZO>C885%wKUL51iykOeay9@Y^1jZxFTV^gq8NqSnX(0{^=asIq24%Qd=LtuOf70Jl@OQIoM5IU##jrqq_kc}w|vf6!Q7B96x4x*QobvzVsvXbMX4$g4E6e_hh26=D{$C^haeO;HJPA9U{Vv2({_l#f00yiR?YeldBSHp6D+xjL(KfIxQ!!co17gA0t%Wc4f)|zY)?xNg|*&O;|Jf7uJVzkb%P4Z3;<N**wSqg8kK<%eS<Bjg5Jv6$`b(CyQI-Fg*Jhgq}L|oNj*8{z}I88A@-7RV}hR*tIFkN$L}zn>8T<Db3-vh_=r-7uuGII__ZXefwIhs>?;XwlCD;M)^%AL^X<bRj>XCSJ%8u|P^`FqDbH@^-7GuFU)V1VnV^c$L$~M1=GWob&71O6zuNJX8xoe@Kq2<2#35~2z5eui5tv+>$%hjtGRm}Wi@cR0ueVoPTn$gjiQ|WOqQ$GrpI&m4jgl`ij1ul>AKOLVRFU|agG@=aN)6?_UtvCBiWT*U>^z;AymyRyq1PbaaFdx2OVKJBf7JH>(LAbT0KDL?9nDSAQA0^@d`x^S;QUcBWc?BCJhSm;G;1mISLoVQGRr8Z&w8B?kAz3bMnz_M2T!=?!&lCC1IYYlDU$z^6x8NTx<vrxD#+~~;I64Ap(~df>Ajwd^l|{sM}11~IGJ=g6_sE(7cCXN1G)q~siR4%(!b>^FF@j1Ca=BrS|tRNcl}1O9?OrF$#WXes5rK2;$lO4T63dW^tp72OHx3`%Q?Js9h@6HYg(m6=#e(TBy7DLxEvw{PCXQ~(*9Fj7~%RVr})(pOUd9bTR`YAdqGM}X{hX4)?a$iXNj{?xG8vB1SoMp&5~0_;!sZ#Wj<&We;iB#%H~&4x95*gBB(~3-dE+ASd9im4TWs)X?xGf3jL#vAOgkZ{XAW#EFq?4;dv2{ueMzk6j(lD{h~&P#tTrR?ZyXTkRAY)o)0xIyyjvxZ2b5cKN=y<_z#O)@3f;Mn50apkJ>@AfmMzrEjb0J&5=eu#|+Oy-PMUH2l>WsoG!D9SgXc>T7K|R&EeHJ@SG{Lqw1RQ2^H6~%|=@GDcYN)==pagrxh2YQ_?mW9`TnG<{493|FoOg?yQmlicy%8p>nQ|FPMDcnFt_D*GI=7Hr+9z*jnW&2;iEm1Q&q5{Oo1-uZI_}XW>K2+kirMJXV&qvc_`Z^c!3hu&x2&Zb#WQOqnSi70Iu5Rqw>o%wq6S^DKml^wjHC0a$vKOmX5@^Jj`l%Da*1g4auBW?OM@Pf5ekg-q4>6cGG~a>9(YpRG;Syw=+FwRhKUmlZ?_iW*0%b;^f0(@OX!WBHnitL||6X60Ts<rbt>g#Ruy_T*uA0c&OLcl~4%q<A|)&C0Jhf{u{UWeH>7J)(P|$&OI(=dBTe!sW%gvK>4{!>?<V*Js<?C?aA!vmnAX@DU>gd4-K+e~J=vmr4X7@oKi~dDthFn?|c8FFrl+$8pct0Y@(Z^HZofCJz|c`!-7_z(L?U(-o*qmfv*x;_h2??~EK{V=s-ycm)A51|Z%Ib064?W}!Ic%P&7sPw#V3R}beNx9B2BaXz|78G|D0uGf|z2;sq8T%k1M7j8`OI$7R$<rrb4CQjk{(ILp5k!D~hIT?78t2;RK{kX+1Jr2TFP6f+)5xW+mGnFa?q2Qfurk+lV<(R9bRu<Rl96BItys>tjvBp?>ohU7ITYjfAa2I^vaW-#lZQNnM;xAi2-MlHE-@mo9ee-9QdZ{+)b5rS@b7(}{5^>;}c&iZIAZQvCcas;YDdKmFq*I9n;{<mIM#cs(+yO9xa*;G{AEFzDxIOZ_>@=Uj8NYVT@8PZM{93b0cJF#458;i#5%wuH)uf9(n`&IVNrJ7(@T%-)ej7G8W)q+iq^7RoPhdax<Pfh$B3bK1^7_TPmDra-6}pBSMQ1U)*6A{7{E{Y(U$V|@=*g%=r}o@57}lLppbO=Cvf7R9Ydg(yPTs`Ldd8Xw3q`6wWost2A_0bPAfi%tAD&BA0blzh?e%5<xUkpxS5wZoCJ<O0S-PEpu$agumU0tBv4r^v8SU2VyjWb6T$9XKzCwA=9g}J{ta9gl<@`G(BpZ0Z)9A8wwON<Fs$Rt0Wu5jJjU)!DUI0=$Rlnrw8j*U)Z_sG+D{HLkEjE>{!TO6=_{B8pNOU%oByN2d#huqh&HDB=Mvv^IayOaYUvXQcxX_V;DNFABwW_1L$Gip)Zt0)iVC~X{J$d)=+wYd@56Zi)^mUbix*Z8KnRlFDWlLrT36a`s48@TG{8w`R>jIg&A}ZYjK{E&=wGZVo7}a8|y<<YFv7~oYWsbCFxIv@EP72cor(T1z+Tg*GV1E$=E@7q|&|mE)chBRpUgK^mSSO;_vbS1u7NpkC;5WhL3bpn=IPG3jrS>`EEV)8k={3B-bt(SO6b<};WC-`3WQgOSb>TQdknr^N+b3wWgEG!cZhKgb{{_T<>H+', 'diar_models.py': b'c-oy<-EP~+6~5O~oH8gt?n;!DEQ*CTO5vnVT-4bX`Pp8$20=+fi7`cLNh-FZ8i;MAL9uR96fJtwMbSQi<8?OPB(`6He1$$qzcWKhq9pG+As~n|oH_sJJ7?w!RX(XuJLtH6w?V_$seH~eB~8<ke<f$haq>EOmz)q@&(o(EsEOCfX>yXjq~tq%I7-gar|HY|&zO2fdejr)z^(+ozty0@w(a{tEGm)c_JtqYu^af6Yi5l;rQeJD17UB7&@d_aF9^L$50baZ8Kt}FUUCQ)$H^fm@8Ru`nY~I*@PjyDxCa^DCWmIJRFE^><=ON()*RvgMY;!KFELGb+<0Z!B7Ng(#fj|dl$1u9R)*a!EI_yIwxHzO<R6rrru)hFtf*N^{t0Q$(|smRp!|kd%;bG0<0;;MkV3;kXZUo|ASfR90-rjr9a{aMBfQ8QY}57RoJp~amNe)YtHIjdV3U`eFzAzIIm37u3d<t5KM2B@qz$F%qEacFdlUtJ{vJg6TeLlXjqT8JJux1N{$P4M3_Z_nnW6Z4D56+#9@udYlR4YpVOT2NS)nFry*M63jcT>)#=T+7YzO`7yd|rl@Pr+SsM-lOeJ`*(TIv4s9c$^{t(9MYwG29rHoCL2Q;n44i&3G>G)=E^LHJZ^CbTnKPp&HZx0hB|Z!X>X&9tCB<x&S8g|yXnG~5{47(cok1E>-O-eXbi+pb@gqM5uyD_!AWJtPheLJVZFmmX017Ytv?963gmoT}s~Q~DeZK11Lje$KNne}m|Ho$ihEgRYr%(#IJ=Uj<vYV9OTW6VaC<zV=yV^{zqxd-``~$pHu2=}VCL2C<%{$2l`$p6~E&H{CZ&%Xe>DzgoV%^l<e7n`TpFcDICYJr1_o%)x@9K69{E?`9f4T*B&+_Ar8nmb$Qt)*x+Z*l~jgq3uWQ&~1rO+bNYw9pR92o7HhcJq&`_pvnyyIgJwG2?avgmlN6NDrstq#;=?p?h|QtEhETL7|F$DAd~O7K&Fn{j_Hr|W#9|Q#(##QFZwM^=xQAWA&qtnvnyhKnzDseqQe-c8N6o7E|N$GBxco^mcGN1&V`^fR#|=o{Y-c(*w6<Jsjsv|D+s)TB?hM0a-%rX4WxAk!w4jG1AkWJJ`r?->b06xtJN}s{CRi@b1*ZWR?Hx5IkU~YISaat3W~wgtO2HgirU0%Y8qoBcRSnE0*FMqZ}&w5a)wd{56Tr3UYp7JP(TX6$W+RYn8XfjIeD&-o*XgQzE{PDB;tR^iHA~z+<A_m-(w(^Ss@Dsz!|BKykY21PD$1)t`={U!ujJ|1|u?I#}>#%Ex<x1_j+!U9QAazOGBCh@d0>M0Z}F|fLlDfCA^8j*n3$lhhY##aM{|r3QO!X2X+YOnEefoOf`s_55l2<e>srg7dccqI*4vCC)Xz_!&vdSKLBA#aT5@3vE;fO@*AqL#++hpVyZaYZWQbW;dMt#{!^^5G?M!4G-w2lJ6h4!%xk99m>32F;p;Qg_tZa6m#HW0jtHaX!zILF?Dj=4jGMoxA!i~A%Ov+hCB*1vOOvxsQCO(~ilzsxT|d@CGb5?M;a1?suw-Rb_}#dtP@!hbQRs5gcy<(nO07(l`rL}m9%?GF1Lpbj)9wxZ4eSn~Cjz5R*RNCkb7SFJ*CEsbwPi6iep(>3vGA*7Zia3wbV*<_3n)aNHpzqeeq<E{QMO}*;w_)hXH>0blRs-plUyueX0X|f7q6FrMN^TawgL#pn|FRb6Inq7iw-=bt_lQ><>Cs3KjSHZdN+t^S^fchIB0-dKpH>z+HTOz)#X~P=wOwQraeHobs(aQaL(D0m<{x~Y{`<&9QvN?Z|KF<nJmA(zswxwHxBG5QW$Exk)V4+pL0Mi*0nE?tB(TL*OhpNk-?AfBkmd%Q2k`VkYLmtgh-C8lycAiZ`qR`0bkM4bB9tbcGR+InRGqL30n8RVFb*@&O@95)Dm6x%X{g8HC<iGG@c#<tHB^Ij~K6*H`pl((>j~n8(*@lVaW$#X2Eq?4(3I$=o$s0vX{x*X=cLjx^bC!STxCx9kxN3$*V?V(%vpwJ*hKmQ{DA?naN}|Mk{uvyRvr5Qp%Mw{S$0{qAgB-3EA1<!IVHN$!cMP1(H}BI~ON^pFJBw8((b2dS6zgKG&nzVdzz#x%+{o`?C0$VKneufN~WbK;2lY)Yqxm%(_I?Wf>Q;Q_?zUs^ZXY$1Jq2ct}Yj7F{YKLuXtqIzNVAvi5SJlxPYP3cHPYDLw*IW~%95k!a62x43uVqr;gzNbYlwgC0f)(imS*c2<0a<at3zHa<fh!mH}&iQzFfJL#@znitq=CT8*z6M{w>=3|4#aedqK7DRP^9_<ZdcOLoGv>Eo}P-OV+cKrb8r7&$OJ7<!TThJo6iDr|Q6fZKg42c#C)tj7@81OQ+KG2^F(77O*mVAptBAj^)7pYU(!Q_hKkb$rOrXO<6!r{VLJRLD;j^Ab%9ltcpKls{=G<oZGnEb%)G%;u+q@MF-2M5+EQ+SuYz$x}Dd7s~MoTmqTk-{~B_neSA#p3rpL{W4ozt~9kXW7ciK0)Q3Mc?ZNji#V%;Tk;Z?&UB~8J6~liw_Re?=w**ppi)`rOwY0uu`tMl1Vo3i@05dL<{0+t+sxVa2!bKGp>TtYm&=bc`6y@+ZSw=757AzS6IKHIt!AwF=F}@l~+F0dSrto`*+KdIB8jY7_lrZJ9eQY=2a@%M)wkSAFtKdCE#-3m(Lk|)FiYDLantd22aZ}%<PPVL#cAve3fiFU9jLQD3dcU(q$p$;-yNl$)7Ys;-(dIArQX0WNd2klCcuGIEyb%x{LEou^sKq3$(EJak>)-k&TZ2v6q_ix@C{2({CE6QnQx@1x2RuKmo{%6jR8?&Ol2N>vf~_f7>nnB>', 'requirements.txt': b'c-l?O%L>9U5QX7=-X(`74RtloBGWQW0y>6Vyu7{Dg}6I>2mYN~muep=w<49u!NZxYSJrmnE}keLU^09^PLKJRX~dW{?!3u4jg@GE4>%be*Yf%%76j9h)WY_r`uv!ivHY7|v;O=I6^1Cx', 'config.example.json': b'c-m!C%Wm5+5WM><2%TNSL0q6nPd((+OVJ*Sf>=vynYAdg5+&z>0CsxlAwcsB{RAV05vPgs4dfqnNhOlf-i9-~tL1QXK42`$AWthuF*;&VQAI<~NtIyci42MqU)6^VonS5EP#Ei{%2-KV8RX_v2SMcKO`}W^BrnC8rw_(~sv+Sskr^zAGew2XQ~`xJ10z)4r=_Zq>q5m?mYDPvs1l(#o*2waYAQ+lOgt$gshd>;o<NJ2P`6m6X^UqW#O(okcqzMPrK_@=swW*@bW@i&mEELTbVaIHB<tR%>)xt8tkWLG?qIql4pSWw{1WUaHNpZ5o`Xd1#d%Zo>BI56_s1Xkc<kThxwT~v0!!pY7@{ge@5pDWkYK!&sQBb53{_@CCVWbKCT5V8%{x3Nhx@p^h>!2^FWpHcYAC>9^zW1NDZ~rRlTb9rLN~rgc}3}IZsspF{;$u>3oPd<^PS_->!2@Hk#Hl(2Ln=<FSeb}IDJMdN@!~c#Z?#qna`Qjfw#Zx#@^cB_R-$hN4H{jZ#T@X+;_KjYx{@z2j;Hrt-GSb_ARqFBwV_c-MSxk<9-reyK6>M_B7?*?(ALY+u1E6a32P5nB6gVNj)q3K+@h_9WjY$$mSuVZN6e`hAcry$ax$!+kT@L5azTs72>$+Or?J^m;#Bv_+)S~_zM{iLW%'}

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
