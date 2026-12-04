# -*- coding: utf-8 -*-
"""Общие элементы интерфейса: окно с журналом для длительных задач и фоновый запуск."""
import queue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import app_core as core


def run_bg(widget, fn, cb):
    """Выполняет fn() в потоке, затем вызывает cb(ok, результат_или_ошибка) в главном потоке."""
    q: queue.Queue = queue.Queue()

    def work():
        try:
            q.put((True, fn()))
        except Exception as e:  # noqa: BLE001
            q.put((False, e))

    threading.Thread(target=work, daemon=True).start()

    def poll():
        try:
            ok, val = q.get_nowait()
        except queue.Empty:
            if widget.winfo_exists():
                widget.after(100, poll)
            return
        if widget.winfo_exists():
            cb(ok, val)

    widget.after(100, poll)


class _Logger:
    """Вызывается как log(текст); log.ask(шаг) показывает кнопки «Повторить / Пропустить / Остановить»."""

    def __init__(self, win):
        self.win = win
        self.skipped: list = []

    def __call__(self, msg):
        self.win.q.put(("log", str(msg)))

    def ask(self, step: str) -> str:
        self.win.answer = "abort"
        self.win.answer_evt.clear()
        self.win.q.put(("ask", step))
        self.win.answer_evt.wait()
        return self.win.answer


class TaskWindow(tk.Frame):
    """Встроенная страница выполнения задачи внутри главного окна приложения."""

    BG = "#f4f0e7"
    SURFACE = "#fffdf8"
    EDGE = "#ddd5c8"
    TEXT = "#302f29"
    MUTED = "#827d72"
    GREEN = "#39845d"
    RED = "#b85c50"

    def __init__(self, master, title, worker, on_done=None, skip_shortcut=False):
        super().__init__(master, bg=self.BG)
        self.master_app = master
        self.worker, self.on_done = worker, on_done
        self.running = True
        self.q: queue.Queue = queue.Queue()
        self.answer = "abort"
        self.answer_evt = threading.Event()
        self.logger = _Logger(self)
        self.skip_shortcut = skip_shortcut
        self.skipped = self.logger.skipped
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.lift()

        shell = tk.Frame(self, bg=self.BG, padx=28, pady=22)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)

        head = tk.Frame(shell, bg=self.BG)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 18))
        head.columnconfigure(0, weight=1)
        tk.Label(head, text=title, bg=self.BG, fg=self.TEXT,
                 font=("Segoe UI", 20, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(head, text="ВЫПОЛНЕНИЕ ЗАДАЧИ  /  AUDIO TRANSCRIBER",
                 bg=self.BG, fg=self.MUTED,
                 font=("Segoe UI", 8, "bold")).grid(row=1, column=0, sticky="w", pady=(5, 0))
        self.state_label = tk.Label(head, text="●  ВЫПОЛНЯЕТСЯ",
                                    bg=self.BG, fg=self.GREEN,
                                    font=("Segoe UI", 9, "bold"))
        self.state_label.grid(row=0, column=1, rowspan=2, sticky="e")

        card = tk.Frame(shell, bg=self.EDGE, padx=1, pady=1)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        status = tk.Frame(card, bg=self.SURFACE, padx=16, pady=13)
        status.pack(fill="x")
        tk.Label(status, text="ЖУРНАЛ ВЫПОЛНЕНИЯ", bg=self.SURFACE,
                 fg=self.MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.bar = ttk.Progressbar(status, mode="indeterminate",
                                   style="Milk.Horizontal.TProgressbar")
        self.bar.pack(fill="x", pady=(10, 0))
        self.bar.start(12)

        log_card = tk.Frame(shell, bg=self.EDGE, padx=1, pady=1)
        log_card.grid(row=2, column=0, sticky="nsew")
        log_inner = tk.Frame(log_card, bg="#fbfaf6")
        log_inner.pack(fill="both", expand=True)
        self.text = tk.Text(log_inner, state="disabled", font=("Consolas", 9),
                            wrap="word", bg="#fbfaf6", fg="#45463f",
                            insertbackground=self.TEXT, relief="flat",
                            borderwidth=0, padx=18, pady=16,
                            highlightthickness=0)
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("error", foreground=self.RED)
        self.text.tag_configure("ok", foreground=self.GREEN)

        self.ask_frame = tk.Frame(shell, bg="#f7eee0", padx=14, pady=12,
                                  highlightthickness=1, highlightbackground="#e2cda8")
        self.ask_label = tk.Label(self.ask_frame, bg="#f7eee0", fg="#795a2d",
                                  font=("Segoe UI", 9), wraplength=760, justify="left")
        self.ask_label.pack(anchor="w")
        ask_buttons = tk.Frame(self.ask_frame, bg="#f7eee0")
        ask_buttons.pack(anchor="e", pady=(9, 0))
        self._btn(ask_buttons, "Повторить", lambda: self._answer("retry")).pack(side="left", padx=3)
        self._btn(ask_buttons, "Пропустить", lambda: self._answer("skip")).pack(side="left", padx=3)
        self._btn(ask_buttons, "Остановить", lambda: self._answer("abort")).pack(side="left", padx=3)

        footer = tk.Frame(shell, bg=self.BG)
        footer.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        self.cancel_btn = self._btn(footer, "Прервать", self._cancel, secondary=True)
        self.cancel_btn.pack(side="left")
        self.close_btn = self._btn(footer, "Вернуться на главную", self._close)
        self.close_btn.pack(side="right")
        self.close_btn.configure(state="disabled")

        self.bind("<Control-Shift-s>", self._skip_shortcut)
        threading.Thread(target=self._run, daemon=True).start()
        self.after(100, self._poll)

    def _btn(self, parent, label, command, secondary=False):
        bg = "#fffdf8" if secondary else "#dce9df"
        fg = self.TEXT
        b = tk.Button(parent, text=label, command=command, bg=bg, fg=fg,
                      activebackground="#e8e2d7", activeforeground=fg,
                      relief="flat", bd=0, padx=16, pady=9,
                      font=("Segoe UI", 9, "bold"), cursor="hand2")
        return b

    def _close(self):
        if not self.running:
            self.destroy()
            try:
                self.master_app.refresh()
            except Exception:
                pass

    def log(self, msg):
        self.logger(msg)

    def _answer(self, value):
        self.answer = value
        self.ask_frame.pack_forget()
        self.bar.start(12)
        self.answer_evt.set()

    def _skip_shortcut(self, _event=None):
        if self.ask_frame.winfo_ismapped():
            self._answer("skip")
            return "break"

    def _run(self):
        try:
            ok = self.worker(self.logger)
            ok = True if ok is None else bool(ok)
        except Exception as e:
            self.log(f"ОШИБКА: {e!r}")
            ok = False
        self.q.put(("done", ok))

    def _append(self, s, tag=None):
        self.text.configure(state="normal")
        self.text.insert("end", s + "\n", tag)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self._append(val)
                elif kind == "ask":
                    self.bar.stop()
                    hint = " (Ctrl+Shift+S — пропустить шаг)" if self.skip_shortcut else ""
                    self.ask_label.config(text=f"Шаг «{val}» завершился с ошибкой. Выберите действие.{hint}")
                    self.ask_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0))
                else:
                    self._finish(val)
                    return
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _finish(self, ok):
        self.running = False
        self.bar.stop()
        self.state_label.configure(
            text="●  ГОТОВО" if ok else "●  ЗАВЕРШЕНО С ОШИБКОЙ",
            fg=self.GREEN if ok else self.RED)
        self.cancel_btn.configure(state="disabled")
        self.close_btn.configure(state="normal")
        if self.logger.skipped:
            self._append("Пропущенные шаги: " + ", ".join(self.logger.skipped))
        self._append("Задача успешно завершена." if ok else "Задача завершена с ошибкой.",
                     "ok" if ok else "error")
        if self.on_done:
            self.on_done(ok)

    def _cancel(self):
        core.kill_current()
        self._append("Запрошено прерывание пользователем.", "error")


# -*- coding: utf-8 -*-
"""Кнопка «Установка»: развернуть встроенные файлы проекта, создать .venv, подготовить config.json."""
import shutil
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import app_core as core


def show_file_search(master, on_continue):
    """Даёт выбрать папку со старыми моделями, FFmpeg и файлами wheel."""
    if hasattr(master, "show_file_search_page"):
        return master.show_file_search_page(on_continue)
    dlg = tk.Toplevel(master)
    dlg.title("Поиск файлов")
    dlg.transient(master)
    dlg.resizable(False, False)
    saved = core.selected_files_dir()
    selected = {"path": saved}
    info = tk.StringVar(value=(f"Папка поиска: {saved}" if saved else
                               "Укажите папку со старыми файлами зависимостей (поиск по вложенным папкам)."))
    ttk.Label(dlg, text="Можно использовать уже имеющиеся файлы: колёса Python, модели и FFmpeg версии не ниже 5.1.0 (ветка 5.1.x).",
              wraplength=460, padding=(16, 14, 16, 6)).pack(anchor="w")
    ttk.Label(dlg, textvariable=info, wraplength=460, padding=(16, 4, 16, 8)).pack(anchor="w")

    def search_files():
        path = filedialog.askdirectory(title="Выберите папку со старыми файлами зависимостей",
                                       initialdir=str(selected["path"]) if selected["path"] else None,
                                       parent=dlg)
        if not path:
            return
        selected["path"] = Path(path)
        current_settings = core.load_settings()
        # Папка, выбранная при первоначальной настройке, становится источником моделей тоже.
        core.save_settings({
            **current_settings,
            "search_dir": str(path),
            "models_source_dir": str(path),
        })
        info.set(f"Папка поиска: {path}\nПрограмма проверит её при настройке.")

    def proceed():
        dlg.destroy()
        on_continue()

    buttons = ttk.Frame(dlg, padding=(12, 6, 12, 12))
    buttons.pack(fill="x")
    ttk.Button(buttons, text="Поиск файлов", command=search_files).pack(side="left")
    ttk.Button(buttons, text="Продолжить", command=proceed).pack(side="right")
    dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
    dlg.grab_set()
    dlg.wait_window()


def start(master, on_done, auto=False):
    root = core.project_dir()
    if core.is_installed():
        if not auto and not messagebox.askyesno(
                "Установка",
                f"Проект уже установлен:\n{root}\n\nОбновить файлы проекта?\n"
                "(.venv, config.json и ваши расшифровки не удаляются)", parent=master):
            return
    else:
        if not auto:
            ans = messagebox.askyesnocancel(
                "Установка",
                f"Установить в папку:\n{core.DEFAULT_DIR}\n\n"
                "Да — установить сюда\nНет — выбрать другую папку\nОтмена — выйти", parent=master)
            if ans is None:
                return
            if ans:
                root = core.DEFAULT_DIR
            else:
                d = filedialog.askdirectory(title="Выберите папку для установки", parent=master)
                if not d:
                    return
                root = Path(d) / "AudioTranscriber"

    venv_py = core.venv_python(root)
    found = core.find_python()
    if venv_py.exists():
        try:
            import subprocess
            check = subprocess.run([str(venv_py), "-c", "import sys;print(sys.version_info[0],sys.version_info[1])"],
                                   capture_output=True, text=True, timeout=15)
            existing_version = tuple(map(int, check.stdout.strip().split())) if check.returncode == 0 else ()
        except Exception:
            existing_version = ()
        if existing_version != (3, 11):
            if not auto and not messagebox.askyesno(
                    "Обновить окружение Python",
                    "В папке установки найдено окружение не на Python 3.11.\n"
                    "Для Windows 8.1 его нужно пересоздать. Существующие файлы проекта и расшифровки не удаляются.\n\n"
                    "Пересоздать .venv сейчас?", parent=master):
                return
            shutil.rmtree(root / ".venv", ignore_errors=True)
            venv_py = core.venv_python(root)
    if found is None and not venv_py.exists():
        messagebox.showinfo(
            "Нужен Python 3.11 x64",
            "Для совместимости с Windows 8.1 установите Python 3.11 (64-bit) с python.org.\n\n"
            "При установке оставьте включённым Tcl/Tk и отметьте Add Python to PATH.\n"
            "После установки снова запустите AudioTranscriberLauncher.", parent=master)
        return

    def step_files(log):
        log(f"Папка установки: {root}")
        if not core.deploy_payload(root, log):
            return False
        drop = core.model_drop_dir()
        drop.mkdir(parents=True, exist_ok=True)
        log(f"Проверяю заранее скачанные модели в папке: {drop}")
        core.import_local_models(root, log)
        return True

    def step_venv(log):
        if venv_py.exists():
            log("Окружение .venv уже существует — пропускаю.")
            return True
        py = found
        if py is None:
            log("Не найден Python 3.11 x64. Установите его с python.org и повторите.")
            return False
        exe, ver = py
        log(f"Используется Python {ver[0]}.{ver[1]}: {exe}")
        rc = core.run_stream([exe, "-m", "venv", str(root / ".venv")], log, cwd=root)
        return rc == 0 and venv_py.exists()

    def step_config(log):
        cfg, example = root / "config.json", root / "config.example.json"
        if not cfg.exists() and example.exists():
            shutil.copy(example, cfg)
            log("Создан config.json из config.example.json")
        core.save_settings({**core.load_settings(), "install_dir": str(root)})
        return True

    def worker(log):
        for name, fn in (("Копирование файлов проекта", step_files),
                         ("Создание виртуального окружения .venv", step_venv),
                         ("config.json и настройки", step_config)):
            log(f"\n[{name}]")
            if not core.run_step(log, name, lambda fn=fn: fn(log)):
                return False
        log("\nУстановка завершена. Теперь нажмите «Настройка».")
        return True

    TaskWindow(master, "Установка", worker, on_done, skip_shortcut=True)

# -*- coding: utf-8 -*-
"""Кнопка «Настройка» (обычная версия): FFmpeg + PATH, pip install, откат av, модели определения говорящих.
В портативной версии — «Проверка / загрузка моделей». Hugging Face не нужен."""
import os
import subprocess
import tempfile
from tkinter import messagebox

import app_core as core


def models_step(root, log) -> bool:
    """Скачивает модели определения говорящих (GitHub) и сообщает о модели Whisper."""
    cfg = core.read_config(root)
    ok = True
    try:
        # Повторно проверяем папку импорта: пользователь мог добавить модели уже после установки.
        core.import_local_models(root, log)
        core.diar_models_module(root).ensure_models(root, cfg, log)
        log("Модели определения говорящих: готовы.")
    except Exception as e:  # noqa: BLE001
        log(str(e))
        ok = False
    name = str(cfg.get("model", "large-v3")).strip()
    local = core.whisper_model_path(root, name)
    if local is not None:
        log(f"Модель Whisper «{name}»: найдена локальная копия — интернет не нужен.")
        log(f"Путь к модели: {local}")
        expected = root / "models" / f"faster-whisper-{name}"
        if local.resolve() != expected.resolve():
            log("Модель найдена во внешней папке; импортирую её в папку проекта.")
            core.import_local_models(root, log)
    else:
        log(f"\nМодель Whisper «{name}» локально не найдена: при первой расшифровке она скачается с huggingface.co.\n"
            f"Если сайт недоступен, скачайте папку модели faster-whisper-{name} на другом компьютере и положите её в:\n"
            f"    {core.model_drop_dir()}\n"
            f"Затем снова нажмите «Настройка».")
    return ok


def install_cpp_build_tools(log) -> bool:
    """Install the official MSVC workload after pip reports a missing compiler."""
    if core.windows_version_info()["profile"] != "modern":
        log("MSVC Build Tools не поддерживается на Windows 8.1; для av используется готовый wheel.")
        return False

    program_files = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    vswhere = program_files / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"

    def installed_path():
        if not vswhere.is_file():
            return None
        result = subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-requires",
             "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            capture_output=True, text=True, timeout=30, creationflags=core.NO_WINDOW)
        return Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None

    install_path = installed_path()
    default_path = program_files / "Microsoft Visual Studio" / "2022" / "BuildTools"
    with tempfile.TemporaryDirectory(prefix="AudioTranscriberBuildTools-") as temp_dir:
        bootstrapper = Path(temp_dir) / "vs_BuildTools.exe"
        try:
            core.download("https://aka.ms/vs/17/release/vs_BuildTools.exe", bootstrapper,
                          log, "Загрузка Microsoft C++ Build Tools")
        except Exception as exc:
            log(f"Не удалось загрузить официальный установщик Build Tools: {exc}")
            return False
        ps_path = str(bootstrapper).replace("'", "''")
        verify = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             f"$s=Get-AuthenticodeSignature -LiteralPath '{ps_path}'; "
             "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Microsoft Corporation') { exit 1 }"],
            capture_output=True, text=True, timeout=30, creationflags=core.NO_WINDOW)
        if verify.returncode != 0:
            log("Загруженный установщик не прошёл проверку подписи Microsoft; запуск отменён.")
            return False
        command = [str(bootstrapper)]
        if install_path:
            command.extend(("modify", "--installPath", str(install_path)))
        else:
            command.extend(("--installPath", str(default_path)))
        command.extend(("--add", "Microsoft.VisualStudio.Workload.VCTools",
                        "--includeRecommended", "--passive", "--wait", "--norestart"))
        log("Запускаю Microsoft C++ Build Tools. Windows может запросить подтверждение UAC; установке нужны права администратора.")
        if core.run_stream(command, log) not in (0, 3010):
            log("Установка Build Tools отменена или завершилась ошибкой.")
            return False

    install_path = installed_path()
    if not install_path:
        log("После установки не найден компонент MSVC C++ x86/x64.")
        return False
    log(f"Компилятор проверен: {install_path}")
    return True


def setup_start(master, on_done, auto=False):
    if not core.is_installed():
        messagebox.showwarning("Настройка", "Сначала выполните «Установку».", parent=master)
        return
    root = core.project_dir()

    if core.is_windows_81() and not core.has_universal_crt():
        messagebox.showerror(
            "Требуется обновление Windows",
            "FFmpeg не запускается без Universal C Runtime. Установите KB2999226 для Windows 8.1 x64, "
            "перезагрузите компьютер и повторите настройку.\n\n"
            "Страница Microsoft: https://support.microsoft.com/help/2999226",
            parent=master)
        return

    if core.is_portable():                      # в портативной версии всё уже установлено
        TaskWindow(master, "Проверка моделей", lambda log: models_step(root, log), lambda ok: on_done())
        return

    def auto(log):
        py = core.venv_python(root)
        pip = [py, "-u", "-m", "pip"]

        def step_files():
            return core.deploy_payload(root, log)       # свежие requirements.txt, скрипт и diar_models.py

        def step_ffmpeg():
            return core.install_ffmpeg(root, log)

        def step_pip():
            os_info = core.windows_version_info()
            profile = os_info["profile"]
            requirements = core.requirements_text()
            (root / "requirements.txt").write_text(requirements, encoding="utf-8")
            log(f"Обнаружена система: {os_info['name']} (сборка {os_info['build']}).")
            if profile == "windows81":
                log("Профиль совместимости Windows 8.1: устанавливаю прежние точные версии библиотек.")
            elif profile == "modern":
                log("Современный профиль: Windows 10/11. Разрешены более новые совместимые версии библиотек.")
            else:
                log("Неизвестная/устаревшая версия Windows: использую консервативный набор зависимостей.")
            log("Скачиваются библиотеки — это может занять несколько минут.")
            log("(.venv используется напрямую через его python.exe — это то же самое, что activate.)")
            wheel_dirs = core.find_local_wheel_dirs()
            if wheel_dirs:
                log(f"Найдены локальные файлы библиотек: {sum(1 for d in wheel_dirs for _ in d.glob('*.whl'))} wheel-пакетов.")
            args = pip + ["install", "-r", "requirements.txt", "--progress-bar", "off"]
            # На Windows 10/11 обновляем до последних версий внутри разрешённых диапазонов.
            # На Windows 8.1 точные версии не обновляются.
            if profile == "modern":
                args.append("--upgrade")
            for folder in wheel_dirs:
                args.extend(("--find-links", str(folder)))
            args.append("--only-binary=av")
            pip_log = []

            def log_pip(line):
                pip_log.append(str(line))
                log(line)

            if core.run_stream(args, log_pip, cwd=root) != 0:
                output = "\n".join(pip_log)
                needs_msvc = "Microsoft Visual C++" in output or "Microsoft C++ Build Tools" in output
                if not needs_msvc or not install_cpp_build_tools(log):
                    return False
                log("Повторяю установку Python-библиотек после установки MSVC...")
                if core.run_stream(args, log, cwd=root) != 0:
                    return False

            # В текущей конфигурации приложения ONNX Runtime Python не используется:
            # распознавание выполняет CTranslate2, диаризацию — нативный sherpa-onnx.
            # Удаляем остатки ORT из старых установок Win8.1, чтобы не получать
            # ложное предупреждение о поддержке Windows 10+ при запуске.
            if profile == "windows81":
                log("Проверяю лишние ONNX Runtime Python-пакеты для Windows 8.1...")
                cleanup = pip + ["uninstall", "-y", "onnxruntime", "onnxruntime-gpu"]
                if core.run_stream(cleanup, log, cwd=root) != 0:
                    log("Предупреждение: не удалось удалить необязательный ONNX Runtime; основная установка завершена.")
            return True

        for name, fn in (("Обновление файлов проекта", step_files),
                         ("FFmpeg и PATH", step_ffmpeg),
                         ("Установка совместимых библиотек", step_pip),
                         ("Модели определения говорящих", lambda: models_step(root, log))):
            log(f"\n[{name}]")
            if not core.run_step(log, name, fn):
                return False
        return True

    def after_auto(ok):
        on_done()
        if not ok:
            messagebox.showerror("Настройка", "Автоматический этап завершился с ошибкой.\n"
                                              "Прочитайте журнал, исправьте проблему и нажмите «Настройка» снова.",
                                 parent=master)
            return
        if not auto:
            # Проверка выполняется скрыто; вывод остаётся внутри GUI-журнала.
            TaskWindow(master, "Проверочный запуск", lambda log: (
                log("Проверка окружения Python и библиотек…") or
                core.run_stream([str(core.venv_python(root)), "-u", "transcribe_new_audio.py"], log, cwd=root) == 0
            ))

    TaskWindow(master, "Настройка: FFmpeg 5.1.x, библиотеки и модели", auto, after_auto)


