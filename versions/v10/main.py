# -*- coding: utf-8 -*-
"""Audio Transcriber — Bento / Dark Glass dashboard, совместимый с Windows 8.1."""
import ctypes
import os
import subprocess
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import app_core as core
import step_install
import step_run


# Палитра Dark Glass. Только стандартный Tkinter: без зависимостей от новых API Windows.
BG = "#f3efe6"
SURFACE = "#fffdf8"
SURFACE_2 = "#ebe5d9"
SURFACE_3 = "#e4dccf"
EDGE = "#d8d0c3"
EDGE_HOVER = "#b9ad9c"
TEXT = "#282923"
MUTED = "#827d72"
SOFT = "#514f47"
ACCENT = "#d8e8dc"
GREEN = "#39845d"
AMBER = "#ad7932"
BLUE = "#6688a5"
FONT = "Segoe UI"
MONO = "Consolas"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        portable = core.is_portable()
        core.ensure_portable_ready()
        self.title("Audio Transcriber" + (" — портативная версия" if portable else ""))
        self.geometry("1080x760")
        self.minsize(900, 650)
        self.configure(bg=BG)

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Milk.Horizontal.TProgressbar",
            troughcolor=SURFACE_3, background=GREEN, bordercolor=SURFACE_3,
            lightcolor=GREEN, darkcolor=GREEN
        )
        style.configure(
            "Milk.Vertical.TScrollbar", background=SURFACE_2,
            troughcolor=SURFACE, bordercolor=SURFACE,
            arrowcolor=MUTED
        )

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_shell()
        self.refresh()
        self.log("Система готова. Выберите действие.")

    # ---------- небольшие строительные блоки ----------
    def _card(self, parent, *, bg=SURFACE, padx=18, pady=16):
        border = tk.Frame(parent, bg=EDGE, padx=1, pady=1)
        body = tk.Frame(border, bg=bg, padx=padx, pady=pady)
        body.pack(fill="both", expand=True)
        return border, body

    def _eyebrow(self, parent, text, *, bg=SURFACE):
        return tk.Label(parent, text=text.upper(), bg=bg, fg=MUTED,
                        font=(FONT, 8, "bold"))

    def _build_shell(self):
        shell = tk.Frame(self, bg=BG, padx=22, pady=18)
        shell.grid(row=0, column=0, sticky="nsew")
        shell.columnconfigure(1, weight=1)
        shell.rowconfigure(0, weight=1)

        self._build_sidebar(shell)
        self._build_dashboard(shell)

    def _build_sidebar(self, parent):
        side = tk.Frame(parent, bg=SURFACE, highlightthickness=1,
                        highlightbackground=EDGE, width=218)
        side.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(5, weight=1)

        brand = tk.Frame(side, bg=SURFACE, padx=17, pady=20)
        brand.grid(row=0, column=0, sticky="ew")
        mark = tk.Canvas(brand, width=38, height=38, bg=SURFACE,
                         highlightthickness=0)
        mark.pack(side="left", padx=(0, 10))
        mark.create_oval(2, 2, 36, 36, fill=SURFACE_3, outline="#c7bdad", width=1)
        mark.create_line(10, 20, 15, 20, 19, 11, 23, 27, 28, 17, 31, 17,
                         fill=ACCENT, width=2, capstyle="round", joinstyle="round")
        brand_text = tk.Frame(brand, bg=SURFACE)
        brand_text.pack(side="left", fill="y")
        tk.Label(brand_text, text="AUDIO", bg=SURFACE, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w", pady=(2, 0))
        tk.Label(brand_text, text="TRANSCRIBER", bg=SURFACE, fg=MUTED,
                 font=(FONT, 7, "bold")).pack(anchor="w")

        self._eyebrow(side, "Рабочая область", bg=SURFACE).grid(
            row=1, column=0, sticky="w", padx=18, pady=(18, 9))
        self._nav_item(side, "▦", "Обзор", active=True).grid(
            row=2, column=0, sticky="ew", padx=10, pady=2)
        self._nav_item(side, "◉", "Транскрибация").grid(
            row=3, column=0, sticky="ew", padx=10, pady=2,
            )
        self._nav_item(side, "⚙", "Настройка компонентов").grid(
            row=4, column=0, sticky="ew", padx=10, pady=2)
        self._nav_item(side, "▤", "Профиль системы").grid(
            row=5, column=0, sticky="ew", padx=10, pady=2)

        # Информационная карточка внизу боковой панели.
        foot = tk.Frame(side, bg=SURFACE, padx=16, pady=17)
        foot.grid(row=6, column=0, sticky="ew")
        tk.Frame(foot, bg=EDGE, height=1).pack(fill="x", pady=(0, 14))
        self._eyebrow(foot, "Папка проекта", bg=SURFACE).pack(anchor="w")
        self.path_text = tk.Label(
            foot, text="", bg=SURFACE, fg=SOFT, font=(FONT, 8),
            justify="left", anchor="nw", wraplength=175
        )
        self.path_text.pack(fill="x", anchor="w", pady=(8, 0))

    def _nav_item(self, parent, glyph, label, active=False):
        bg = SURFACE_3 if active else SURFACE
        fg = TEXT if active else MUTED
        item = tk.Frame(parent, bg=bg, padx=10, pady=10,
                        highlightthickness=1,
                        highlightbackground=(EDGE if active else SURFACE),
                        cursor="hand2")
        icon = tk.Label(item, text=glyph, bg=bg, fg=(ACCENT if active else MUTED),
                        font=(FONT, 12, "bold"), width=2)
        icon.pack(side="left")
        name = tk.Label(item, text=label, bg=bg, fg=fg,
                        font=(FONT, 9, "bold" if active else "normal"))
        name.pack(side="left", padx=(7, 0))
        if label == "Транскрибация":
            command = self.do_run
        elif label == "Настройка компонентов":
            command = self.do_setup
        elif label == "Профиль системы":
            command = self.show_system_profile
        else:
            command = lambda: None
        for widget in (item, icon, name):
            widget.bind("<Button-1>", lambda _e, fn=command: fn())
        return item

    def _build_dashboard(self, parent):
        main = tk.Frame(parent, bg=BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(5, weight=1)

        # Шапка
        header = tk.Frame(main, bg=BG)
        header.grid(row=0, column=0, sticky="ew", pady=(2, 18))
        header.columnconfigure(0, weight=1)
        tk.Label(header, text="Панель управления", bg=BG, fg=TEXT,
                 font=(FONT, 22, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(header, text="Аудио и видео → текст · локальная обработка",
                 bg=BG, fg=MUTED, font=(FONT, 9)).grid(
                     row=1, column=0, sticky="w", pady=(4, 0))
        self.header_status = tk.Frame(
            header, bg="#e4f0e6", padx=12, pady=8,
            highlightthickness=1, highlightbackground="#b9d2bf"
        )
        self.header_status.grid(row=0, column=1, rowspan=2, sticky="e")
        self.status_dot = tk.Canvas(self.header_status, width=9, height=9,
                                    bg="#e4f0e6", highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 8))
        self.dot = self.status_dot.create_oval(1, 1, 8, 8, fill=GREEN, outline="")
        self.header_status_text = tk.Label(
            self.header_status, text="ГОТОВО", bg="#e4f0e6", fg="#34734f",
            font=(FONT, 8, "bold")
        )
        self.header_status_text.pack(side="left")

        # Bento: состояние + быстрые действия.
        top = tk.Frame(main, bg=BG)
        top.grid(row=1, column=0, sticky="ew")
        top.columnconfigure(0, weight=5)
        top.columnconfigure(1, weight=6)

        outer, info = self._card(top, padx=18, pady=16)
        outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._eyebrow(info, "Состояние системы", bg=SURFACE).pack(anchor="w")
        state_row = tk.Frame(info, bg=SURFACE)
        state_row.pack(fill="x", pady=(9, 10))
        self.ready_title = tk.Label(state_row, text="Проверка…", bg=SURFACE,
                                    fg=TEXT, font=(FONT, 17, "bold"))
        self.ready_title.pack(side="left")
        tk.Label(state_row, text="● LIVE", bg=SURFACE, fg=GREEN,
                 font=(FONT, 8, "bold")).pack(side="right", pady=(5, 0))
        self.ready_hint = tk.Label(info, text="Проверка компонентов приложения",
                                   bg=SURFACE, fg=MUTED, font=(FONT, 8))
        self.ready_hint.pack(anchor="w", pady=(0, 10))
        self.status_items = {}
        components = tk.Frame(info, bg=SURFACE)
        components.pack(fill="x")
        for key, label in (
            ("installed", "Зависимости"),
            ("ffmpeg", "FFmpeg 5.1.x"),
            ("diar", "Модели спикеров"),
            ("whisper", "Whisper"),
        ):
            line = tk.Frame(components, bg=SURFACE)
            line.pack(fill="x", pady=3)
            tk.Label(line, text=label, bg=SURFACE, fg=SOFT,
                     font=(FONT, 8)).pack(side="left")
            value = tk.Label(line, text="Проверка", bg=SURFACE, fg=MUTED,
                             font=(FONT, 8, "bold"))
            value.pack(side="right")
            self.status_items[key] = value

        outer, actions = self._card(top, bg=SURFACE_2, padx=18, pady=16)
        outer.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self._eyebrow(actions, "Быстрые действия", bg=SURFACE_2).pack(anchor="w")
        tk.Label(actions, text="Что будем делать?", bg=SURFACE_2, fg=TEXT,
                 font=(FONT, 15, "bold")).pack(anchor="w", pady=(8, 3))
        tk.Label(actions, text="Настройте среду или добавьте файлы для обработки.",
                 bg=SURFACE_2, fg=MUTED, font=(FONT, 8),
                 wraplength=340, justify="left").pack(anchor="w", pady=(0, 13))
        buttons = tk.Frame(actions, bg=SURFACE_2)
        buttons.pack(fill="x")
        buttons.columnconfigure(0, weight=1)
        buttons.columnconfigure(1, weight=1)
        self.setup_button = self._action_button(
            buttons, "Настроить", "Компоненты и модели", self.do_setup, primary=False
        )
        self.setup_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.run_button = self._action_button(
            buttons, "Начать", "Выбрать аудио / видео", self.do_run, primary=True
        )
        self.run_button.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        self.results_button = self._action_button(
            buttons, "Результаты", "Открыть папку с готовыми текстами", self.open_results, primary=False
        )
        self.results_button.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(9, 0))
        results_path_row = tk.Frame(actions, bg=SURFACE_2)
        results_path_row.pack(fill="x", pady=(10, 0))
        self.results_path_text = tk.Label(
            results_path_row, text="", bg=SURFACE_2, fg=MUTED,
            font=(FONT, 7), anchor="w", justify="left", wraplength=270
        )
        self.results_path_text.pack(side="left", fill="x", expand=True)
        tk.Button(
            results_path_row, text="Изменить", command=self.choose_results_dir,
            bg="#f7f3eb", fg=TEXT, activebackground="#ffffff", relief="flat",
            padx=10, pady=6, font=(FONT, 8, "bold"), cursor="hand2"
        ).pack(side="right", padx=(8, 0))
        self._refresh_results_path()

        # Небольшая панель-инструкция/метрики.
        middle = tk.Frame(main, bg=BG)
        middle.grid(row=2, column=0, sticky="ew", pady=(14, 14))
        for col in range(3):
            middle.columnconfigure(col, weight=1)
        self._metric(middle, 0, "01", "Добавьте файл", "MP3 · WAV · M4A · MP4")
        self._metric(middle, 1, "02", "Запустите обработку", "Выберите параметры")
        self._metric(middle, 2, "03", "Получите текст", "Результат в папке проекта")

        # Консоль занимает оставшуюся высоту.
        outer, console = self._card(main, bg="#f8f5ee", padx=0, pady=0)
        outer.grid(row=5, column=0, sticky="nsew")
        console.rowconfigure(1, weight=1)
        console.columnconfigure(0, weight=1)
        head = tk.Frame(console, bg="#f8f5ee", padx=16, pady=12)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="ЖУРНАЛ ВЫПОЛНЕНИЯ", bg="#f8f5ee", fg=SOFT,
                 font=(FONT, 8, "bold")).pack(side="left")
        tk.Label(head, text="●  LIVE OUTPUT", bg="#f8f5ee", fg=GREEN,
                 font=(FONT, 8, "bold")).pack(side="right")
        separator = tk.Frame(console, bg=EDGE, height=1)
        separator.grid(row=0, column=0, sticky="sew")
        self.console = tk.Text(
            console, height=8, wrap="word", state="disabled",
            bg="#f8f5ee", fg="#45463f", insertbackground=TEXT,
            relief="flat", borderwidth=0, padx=16, pady=12,
            font=(MONO, 9), spacing1=2, spacing3=3,
            selectbackground="#d8e1d7"
        )
        self.console.grid(row=1, column=0, sticky="nsew")
        self.console.tag_configure("time", foreground="#928b7e")
        self.console.tag_configure("ok", foreground=GREEN)
        self.console.tag_configure("error", foreground="#b34d45")

        footer = tk.Frame(main, bg=BG)
        footer.grid(row=6, column=0, sticky="ew", pady=(9, 0))
        tk.Label(footer, text="AUDIO TRANSCRIBER  /  WINDOWS 8.1+",
                 bg=BG, fg="#9a9387", font=(FONT, 7, "bold")).pack(side="left")
        tk.Label(footer, text="Локальные модели · FFmpeg 5.1.x · Python 3.11",
                 bg=BG, fg="#9a9387", font=(FONT, 7)).pack(side="right")

    def _metric(self, parent, column, number, title, subtitle):
        card, body = self._card(parent, bg=SURFACE, padx=13, pady=11)
        card.grid(row=0, column=column, sticky="ew",
                  padx=(0 if column == 0 else 5, 0 if column == 2 else 5))
        tk.Label(body, text=number, bg=SURFACE, fg=BLUE,
                 font=(MONO, 9, "bold")).pack(anchor="w")
        tk.Label(body, text=title, bg=SURFACE, fg=TEXT,
                 font=(FONT, 9, "bold")).pack(anchor="w", pady=(4, 1))
        tk.Label(body, text=subtitle, bg=SURFACE, fg=MUTED,
                 font=(FONT, 7)).pack(anchor="w")

    def _action_button(self, parent, title, caption, command, *, primary):
        normal = ACCENT if primary else SURFACE_3
        hover = "#ffffff" if primary else "#ddd5c8"
        fg = "#282923" if primary else TEXT
        sub_fg = "#777267" if primary else MUTED
        border = ACCENT if primary else "#c9c0b2"
        button = tk.Frame(parent, bg=normal, padx=12, pady=11,
                          highlightthickness=1, highlightbackground=border,
                          cursor="hand2")
        title_label = tk.Label(button, text=title, bg=normal, fg=fg,
                               font=(FONT, 10, "bold"), cursor="hand2")
        caption_label = tk.Label(button, text=caption, bg=normal, fg=sub_fg,
                                 font=(FONT, 7), cursor="hand2")
        title_label.pack(anchor="w")
        caption_label.pack(anchor="w", pady=(3, 0))
        for widget in (button, title_label, caption_label):
            widget.bind("<Button-1>", lambda _event: command())
            widget.bind("<Enter>", lambda _event, b=button, t=title_label,
                        c=caption_label, color=hover: self._paint_button(b, t, c, color))
            widget.bind("<Leave>", lambda _event, b=button, t=title_label,
                        c=caption_label, color=normal: self._paint_button(b, t, c, color))
        return button

    @staticmethod
    def _paint_button(button, title, caption, color):
        button.configure(bg=color)
        title.configure(bg=color)
        caption.configure(bg=color)

    def log(self, message, *, success=False, error=False):
        from datetime import datetime
        self.console.configure(state="normal")
        self.console.insert("end", datetime.now().strftime("%H:%M:%S  "), "time")
        tag = "error" if error else ("ok" if success else None)
        if tag:
            self.console.insert("end", str(message) + "\n", tag)
        else:
            self.console.insert("end", str(message) + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    # ---------- исходная логика приложения сохранена ----------
    def refresh(self):
        ready = core.is_installed()
        portable = core.is_portable()
        ffmpeg = portable or core.ffmpeg_found()
        try:
            models = core.models_status()
            diar = bool(models["diar"])
            whisper = bool(models["whisper_local"])
        except Exception as exc:
            self.log("Не удалось проверить локальные модели: " + str(exc), error=True)
            models = {"whisper_name": "large-v3", "whisper_path": ""}
            diar = whisper = False

        self.status_items["installed"].configure(
            text="Готово" if ready else "Нужно",
            fg=GREEN if ready else AMBER
        )
        self.status_items["ffmpeg"].configure(
            text="Готово" if ffmpeg else "Нужно",
            fg=GREEN if ffmpeg else AMBER
        )
        self.status_items["diar"].configure(
            text="Готово" if diar else "Нужно",
            fg=GREEN if diar else AMBER
        )
        self.status_items["whisper"].configure(
            text="Локально" if whisper else f"Скачает {models['whisper_name']}",
            fg=GREEN if whisper else BLUE
        )
        self.path_text.configure(text=str(core.project_dir()))

        complete = ready and ffmpeg and diar
        if complete:
            self.ready_title.configure(text="Всё готово", fg=GREEN)
            self.ready_hint.configure(text="Можно запускать расшифровку")
            self.header_status.configure(bg="#e4f0e6", highlightbackground="#b9d2bf")
            self.status_dot.configure(bg="#e4f0e6")
            self.status_dot.itemconfigure(self.dot, fill=GREEN)
            self.header_status_text.configure(text="СИСТЕМА ГОТОВА",
                                              bg="#e4f0e6", fg="#34734f")
        else:
            self.ready_title.configure(text="Нужна настройка", fg=AMBER)
            self.ready_hint.configure(text="Подготовьте компоненты для запуска")
            self.header_status.configure(bg="#f4ead7", highlightbackground="#ddc99f")
            self.status_dot.configure(bg="#f4ead7")
            self.status_dot.itemconfigure(self.dot, fill=AMBER)
            self.header_status_text.configure(text="ТРЕБУЕТСЯ НАСТРОЙКА",
                                              bg="#f4ead7", fg="#936b2e")

    def show_file_search_page(self, on_continue):
        """Встроенная страница с независимым выбором папок компонентов."""
        page = tk.Frame(self, bg=BG)
        page.place(x=0, y=0, relwidth=1, relheight=1)
        page.lift()
        shell = tk.Frame(page, bg=BG, padx=30, pady=24)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)

        tk.Label(shell, text="Расположение компонентов", bg=BG, fg=TEXT,
                 font=(FONT, 21, "bold")).grid(row=0, column=0, sticky="w")
        os_info = core.windows_version_info()
        if os_info["profile"] == "windows81":
            os_policy = "Windows 8.1 обнаружена: будут установлены прежние фиксированные версии библиотек."
        elif os_info["profile"] == "modern":
            os_policy = "Обнаружена современная Windows: разрешены более новые совместимые версии библиотек."
        else:
            os_policy = "Версия Windows не распознана как 8.1/10/11: будет выбран консервативный набор библиотек."
        tk.Label(shell,
                 text=(f"Система: {os_info['name']} · сборка {os_info['build']}\n{os_policy}\n\n"
                       "Укажите отдельные папки, в которых находятся заранее скачанные установочные файлы. "
                       "Поиск выполняется также во вложенных папках. Если компонента нет — оставьте поле пустым."),
                 bg=BG, fg=MUTED, font=(FONT, 9), wraplength=820,
                 justify="left").grid(row=1, column=0, sticky="w", pady=(7, 17))

        settings = core.load_settings()
        legacy = settings.get("search_dir", "")
        fields = [
            ("wheels_dir", "PYTHON-БИБЛИОТЕКИ", "Папка с пакетами .whl для установки без интернета",
             settings.get("wheels_dir") or legacy),
            ("ffmpeg_exe_path", "FFMPEG 5.1.x", "При первой настройке выберите ffmpeg.exe версии не ниже 5.1.0 в ветке 5.1.x; если файла пока нет, оставьте пустым для загрузки",
             settings.get("ffmpeg_exe_path", "")),
            ("models_source_dir", "МОДЕЛИ ИИ", "Папка с faster-whisper-* и моделями segmentation / wespeaker",
             settings.get("models_source_dir") or legacy),
        ]
        vars_by_key = {}
        ffmpeg_skip_var = tk.BooleanVar(value=bool(settings.get("ffmpeg_skip_validation", False)))
        cards = tk.Frame(shell, bg=BG)
        cards.grid(row=2, column=0, sticky="new")
        cards.columnconfigure(0, weight=1)

        for index, (key, title, hint, initial) in enumerate(fields):
            card = tk.Frame(cards, bg=EDGE, padx=1, pady=1)
            card.grid(row=index, column=0, sticky="ew", pady=(0, 10))
            body = tk.Frame(card, bg=SURFACE, padx=16, pady=13)
            body.pack(fill="x")
            top = tk.Frame(body, bg=SURFACE)
            top.pack(fill="x")
            tk.Label(top, text=title, bg=SURFACE, fg=TEXT,
                     font=(FONT, 9, "bold")).pack(side="left")
            tk.Label(body, text=hint, bg=SURFACE, fg=MUTED,
                     font=(FONT, 8)).pack(anchor="w", pady=(4, 8))
            value = tk.StringVar(value=str(initial or ""))
            vars_by_key[key] = value
            row = tk.Frame(body, bg=SURFACE)
            row.pack(fill="x")
            entry = tk.Entry(row, textvariable=value, bg="#fbfaf6", fg=TEXT,
                             relief="flat", highlightthickness=1,
                             highlightbackground=EDGE, font=(FONT, 9))
            entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 9))

            def browse(target=value, label=title, setting_key=key):
                current = target.get().strip()
                if setting_key == "ffmpeg_exe_path":
                    start = str(Path(current).parent) if current and Path(current).is_file() else str(Path.home())
                    path = filedialog.askopenfilename(
                        title="Укажите расположение ffmpeg.exe",
                        initialdir=start,
                        filetypes=[("FFmpeg executable", "ffmpeg.exe"), ("Исполняемые файлы", "*.exe"), ("Все файлы", "*.*")],
                        parent=self)
                else:
                    path = filedialog.askdirectory(
                        title="Выберите папку: " + label,
                        initialdir=current if current and Path(current).is_dir() else str(Path.home()),
                        parent=self)
                if path:
                    target.set(path)

            button_text = "Выбрать ffmpeg.exe…" if key == "ffmpeg_exe_path" else "Выбрать папку…"
            tk.Button(row, text=button_text, command=browse,
                      bg=SURFACE_2, fg=TEXT, relief="flat", padx=14, pady=8,
                      font=(FONT, 8, "bold"), cursor="hand2").pack(side="right")

        skip_row = tk.Frame(shell, bg=BG)
        skip_row.grid(row=3, column=0, sticky="w", pady=(0, 5))
        tk.Checkbutton(
            skip_row,
            text="Пропустить проверку FFmpeg (если он уже добавлен в PATH и запускается в системе)",
            variable=ffmpeg_skip_var,
            bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT,
            selectcolor="#e8e4da", font=(FONT, 8), anchor="w"
        ).pack(anchor="w")

        note = tk.Label(shell,
                        text="Совет: можно указать одну и ту же папку для нескольких типов компонентов, "
                             "если они хранятся вместе.",
                        bg=BG, fg=MUTED, font=(FONT, 8), wraplength=800, justify="left")
        note.grid(row=4, column=0, sticky="w", pady=(3, 0))

        footer = tk.Frame(shell, bg=BG)
        footer.grid(row=5, column=0, sticky="ew", pady=(18, 0))

        def proceed():
            updated = dict(core.load_settings())
            for key, variable in vars_by_key.items():
                value = variable.get().strip()
                if value:
                    candidate = Path(value).expanduser()
                    valid = candidate.is_file() if key == "ffmpeg_exe_path" else candidate.is_dir()
                    if not valid:
                        messagebox.showwarning("Путь не найден",
                                               "Проверьте путь:\n" + value, parent=self)
                        return
                    if key == "ffmpeg_exe_path":
                        if candidate.name.lower() != "ffmpeg.exe":
                            messagebox.showwarning("Выбран неверный файл",
                                                   "Нужно выбрать именно ffmpeg.exe.", parent=self)
                            return
                        detected = core.ffmpeg_version(candidate)
                        if not core.ffmpeg_version_supported(detected) and not ffmpeg_skip_var.get():
                            messagebox.showwarning(
                                "Несовместимый FFmpeg",
                                "Выберите рабочий ffmpeg.exe версии не ниже 5.1.0 (ветка 5.1.x).\n\n"
                                f"Обнаруженная версия: {detected or 'не удалось запустить файл'}",
                                parent=self)
                            return
                updated[key] = value
            # Пустое поле моделей сбрасывает старый путь, а не оставляет скрытую ссылку.
            updated["models_source_dir"] = vars_by_key["models_source_dir"].get().strip()
            updated["ffmpeg_skip_validation"] = bool(ffmpeg_skip_var.get())
            # Не удаляем search_dir: он нужен для совместимости со старыми установками.
            core.save_settings(updated)
            page.destroy()
            on_continue()

        tk.Button(footer, text="Продолжить настройку", command=proceed,
                  bg="#dce9df", fg=TEXT, relief="flat", padx=20, pady=11,
                  font=(FONT, 9, "bold"), cursor="hand2").pack(side="right")
        tk.Button(footer, text="Назад", command=page.destroy,
                  bg=SURFACE, fg=TEXT, relief="flat", padx=18, pady=11,
                  font=(FONT, 9), cursor="hand2").pack(side="right", padx=8)

    def show_system_profile(self):
        profile = core.refresh_system_profile()
        message = (
            f"Windows: {profile['system']} {profile['release']}\n"
            f"Версия: {profile['version']}\n"
            f"Архитектура: {profile['machine']} ({profile['python_bits']} bit)\n"
            f"Python: {profile['python']}\n"
            f"Режим: {'EXE' if profile['frozen'] else 'исходный проект'}\n\n"
            "Если Windows или архитектура изменились, запустите «Настройка компонентов» "
            "для повторной проверки зависимостей и FFmpeg."
        )
        messagebox.showinfo("Профиль системы", message, parent=self)

    def do_setup(self):
        self.log("Открыта настройка компонентов.")

        def continue_setup():
            def completed(_ok=None):
                self.refresh()
                self.after(700, self.refresh)
                self.log("Настройка завершена. Состояние компонентов обновлено.", success=True)

            if not core.is_portable() and not core.is_installed():
                def after_install(ok):
                    self.refresh()
                    if ok:
                        self.log("Установка базовых файлов завершена. Перехожу к настройке FFmpeg и библиотек.", success=True)
                        step_install.setup_start(self, completed)
                    else:
                        self.log("Установка не завершена. Проверьте журнал.", error=True)
                step_install.start(self, after_install)
            else:
                step_install.setup_start(self, completed)

        step_install.show_file_search(self, continue_setup)

    def auto_setup(self):
        # Первый запуск также показывает встроенную страницу выбора расположения
        # FFmpeg, Python wheels и моделей до начала установки/настройки.
        self.log("Первоначальная настройка: укажите расположение компонентов.")
        step_install.show_file_search(
            self,
            lambda: step_install.start(self, self._auto_install_finished, auto=True)
        )

    def _auto_install_finished(self, ok):
        self.refresh()
        if ok:
            self.after(300, lambda: step_install.setup_start(self, self.refresh, auto=True))
        else:
            self.log("Автоматическая настройка остановилась с ошибкой.", error=True)

    def get_results_dir(self):
        settings = core.load_settings()
        configured = settings.get("results_dir")
        return Path(configured) if configured else (Path.home() / "Documents" / "AudioTranscriber Results")

    def _refresh_results_path(self):
        path = self.get_results_dir()
        path.mkdir(parents=True, exist_ok=True)
        if hasattr(self, "results_path_text"):
            self.results_path_text.configure(text="Сохранение: " + str(path))

    def choose_results_dir(self):
        current = self.get_results_dir()
        current.mkdir(parents=True, exist_ok=True)
        selected = filedialog.askdirectory(
            parent=self, title="Выберите папку для сохранения результатов",
            initialdir=str(current), mustexist=False
        )
        if not selected:
            return
        try:
            path = Path(selected)
            path.mkdir(parents=True, exist_ok=True)
            core.save_settings({**core.load_settings(), "results_dir": str(path)})
            self._refresh_results_path()
            self.log("Папка сохранения изменена: " + str(path), success=True)
        except OSError as exc:
            self.log("Не удалось выбрать папку сохранения: " + str(exc), error=True)

    def open_results(self):
        path = self.get_results_dir()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(path))
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            self.log("Не удалось открыть папку результатов: " + str(exc), error=True)

    def do_run(self):
        """Проверка и импорт больших моделей выполняются в фоне, не блокируя Tk."""
        import threading

        self.log("Проверяю локальные модели. Большая модель может копироваться несколько минут.")
        try:
            self.run_button.configure(state="disabled")
        except Exception:
            pass

        def worker():
            def safe_log(message, **kwargs):
                self.after(0, lambda msg=message, kw=kwargs: self.log(msg, **kw))
            try:
                core.import_local_models(core.project_dir(), safe_log)
                status = core.models_status()
                if not status.get("whisper_local"):
                    self.after(0, lambda: self.log(
                        "Локальная Whisper-модель не найдена. Проверьте файлы модели в выбранной папке.", error=True))
                    return
            except Exception as exc:
                self.after(0, lambda err=exc: self.log("Ошибка проверки/импорта моделей: " + str(err), error=True))
                return

            def open_picker():
                try:
                    self.log("Модель готова. Открыт выбор аудио- и видеофайлов.")
                    step_run.start(self, self._run_finished, self.get_results_dir())
                finally:
                    try:
                        self.run_button.configure(state="normal")
                    except Exception:
                        pass
            self.after(0, open_picker)

        def finished():
            try:
                self.run_button.configure(state="normal")
            except Exception:
                pass

        threading.Thread(target=worker, name="ModelImportWorker", daemon=True).start()

    def _run_finished(self):
        self.refresh()
        self.log("Обработка завершена.", success=True)


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = App()
    if "--auto-setup" in sys.argv:
        app.after(300, app.auto_setup)
    app.mainloop()
