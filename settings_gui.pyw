"""Gesture Control — окно настроек (tkinter, без кода).

Открывается ярлыком «Gesture Control — настройки» или клавишей S в окне камеры.
Сохраняет settings.json; запущенная программа подхватывает изменения сама.
"""

import os
import sys
import tkinter as tk
from tkinter import messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings as config  # noqa: E402

TITLE = "Gesture Control — настройки"
FPS = 30  # the camera runs at about 30 frames per second
NAME_TO_ACTION = {name: action for action, name in config.ACTION_NAMES.items()}


def fix_url(url: str) -> str:
    """Add https:// to links like youtube.com/watch?v=... or youtu.be/..."""
    url = url.strip()
    if url and "://" not in url and "." in url.split("/")[0]:
        url = "https://" + url
    return url


def system_uses_dark_theme() -> bool:
    """Windows apps theme from the registry; dark everywhere else."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return light == 0
    except OSError:
        return False


def apply_theme(root, dark: bool) -> bool:
    """Sun Valley (Windows 11 look) if installed, else the default ttk theme."""
    try:
        import sv_ttk
        sv_ttk.set_theme("dark" if dark else "light")
        return True
    except Exception:
        return False


def dark_title_bar(root):
    """Dark window title bar on Windows 10/11 (best effort)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                break
    except Exception:
        pass


class SettingsWindow:
    def __init__(self, root: tk.Tk, path: str = config.SETTINGS_PATH, dark: bool | None = None):
        self.root, self.path = root, path
        dark = system_uses_dark_theme() if dark is None else dark
        themed = apply_theme(root, dark)
        if dark and themed:
            dark_title_bar(root)
        root.title(TITLE)
        root.resizable(False, False)
        icon = os.path.join(config.APP_DIR, "assets", "icon.ico")
        if sys.platform == "win32" and os.path.exists(icon):
            try:
                root.iconbitmap(icon)
            except tk.TclError:
                pass

        switch = "Switch.TCheckbutton" if themed else "TCheckbutton"
        muted = "#9a9ca5" if dark else "#6b6e76"
        accent = "#2dd4bf" if dark else "#0f9488"
        family = "Segoe UI Variable Display" if sys.platform == "win32" else "TkDefaultFont"
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=(family, 20, "bold"))
        style.configure("Section.TLabel", font=(family, 12, "bold"))
        # per-widget colours: the Sun Valley theme overrides colours set on styles
        self.colors = {"Hint.TLabel": muted, "Ok.TLabel": accent,
                       "Err.TLabel": "#f87171" if dark else "#cf222e"}

        page = ttk.Frame(root, padding=(28, 22, 28, 22))
        page.grid(sticky="nsew")
        page.columnconfigure(0, weight=1)
        ttk.Label(page, text="Gesture Control", style="Title.TLabel").grid(sticky="w")
        ttk.Label(page, text="Выбери, что делает каждый жест. Сохранённые настройки применяются сразу.",
                  foreground=muted).grid(sticky="w", pady=(2, 18))

        # ---- gestures -> actions ----
        self._section(page, "Жесты")
        box = ttk.Frame(page)
        box.grid(sticky="ew")
        box.columnconfigure(2, weight=1)
        self.rows = {}
        names = list(config.ACTION_NAMES.values())
        for i, gesture in enumerate(config.GESTURE_ORDER):
            ttk.Label(box, text=config.GESTURE_NAMES[gesture]).grid(
                row=i, column=0, sticky="w", padx=(0, 18), pady=4)
            action_var, url_var = tk.StringVar(), tk.StringVar()
            combo = ttk.Combobox(box, textvariable=action_var, values=names, state="readonly", width=25)
            combo.grid(row=i, column=1, sticky="w", padx=(0, 10), pady=4)
            entry = ttk.Entry(box, textvariable=url_var, width=40)
            entry.grid(row=i, column=2, sticky="ew", pady=4)
            combo.bind("<<ComboboxSelected>>", lambda _e, g=gesture: self.sync_row(g))
            self.rows[gesture] = (action_var, url_var, entry)
        ttk.Label(box, text="Поле справа — ссылка на YouTube для действия «Открыть видео YouTube».",
                  foreground=muted).grid(row=len(config.GESTURE_ORDER), column=0, columnspan=3,
                                            sticky="w", pady=(6, 0))
        self.pinch_var = tk.BooleanVar()
        ttk.Checkbutton(page, text="Щипок (большой + указательный) плавно меняет громкость",
                        variable=self.pinch_var, style=switch).grid(sticky="w", pady=(12, 0))

        # ---- camera ----
        self._section(page, "Камера")
        cam = ttk.Frame(page)
        cam.grid(sticky="ew")
        ttk.Label(cam, text="Номер камеры").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.camera_var = tk.IntVar()
        lo, hi = config.LIMITS["camera"]
        ttk.Spinbox(cam, from_=lo, to=hi, textvariable=self.camera_var, width=4,
                    state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(cam, text="0 — встроенная, 1 — вторая", foreground=muted).grid(
            row=0, column=2, sticky="w", padx=(12, 0))
        self.mirror_var = tk.BooleanVar()
        ttk.Checkbutton(page, text="Отражать картинку как в зеркале", variable=self.mirror_var,
                        style=switch).grid(sticky="w", pady=(10, 0))

        # ---- sensitivity ----
        self._section(page, "Чувствительность")
        sens = ttk.Frame(page)
        sens.grid(sticky="ew")
        sens.columnconfigure(1, weight=1)
        self.hold_var = tk.DoubleVar()
        self.cool_var = tk.DoubleVar()
        self.hold_text, self.cool_text = tk.StringVar(), tk.StringVar()
        self._slider(sens, 0, "Держать жест", self.hold_var, *config.LIMITS["hold_frames"], self.hold_text)
        self._slider(sens, 1, "Пауза между жестами", self.cool_var, *config.LIMITS["cooldown_s"], self.cool_text)
        ttk.Label(sens, text="Меньше — быстрее срабатывает, больше — меньше случайных нажатий.",
                  foreground=muted).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # ---- buttons ----
        ttk.Separator(page).grid(sticky="ew", pady=(22, 14))
        bar = ttk.Frame(page)
        bar.grid(sticky="ew")
        bar.columnconfigure(0, weight=1)
        self.status = ttk.Label(bar, text="", foreground=muted)
        self.status.grid(row=0, column=0, sticky="w")
        ttk.Button(bar, text="По умолчанию", command=self.reset).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(bar, text="Закрыть", command=root.destroy).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(bar, text="Сохранить", command=self.save,
                   style="Accent.TButton" if themed else "TButton").grid(row=0, column=3, padx=(8, 0))
        root.bind("<Control-s>", lambda _e: self.save())
        root.bind("<Escape>", lambda _e: root.destroy())

        self.fill(config.load_settings(self.path))

    @staticmethod
    def _section(parent, text):
        ttk.Label(parent, text=text, style="Section.TLabel").grid(sticky="w", pady=(18, 8))

    def _slider(self, parent, row, text, var, lo, hi, text_var):
        ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=5)
        scale = ttk.Scale(parent, from_=lo, to=hi, variable=var, length=340,
                          command=lambda _v: self.update_texts())
        scale.grid(row=row, column=1, sticky="ew", pady=5)
        ttk.Label(parent, textvariable=text_var, width=7).grid(row=row, column=2, sticky="e", padx=(14, 0))

    # ---- state <-> widgets ----
    def fill(self, conf):
        for gesture, (action_var, url_var, _entry) in self.rows.items():
            entry = conf["gestures"][gesture]
            action_var.set(config.ACTION_NAMES[entry["action"]])
            url_var.set(entry["url"])
            self.sync_row(gesture)
        self.pinch_var.set(conf["pinch_volume"])
        self.camera_var.set(conf["camera"])
        self.mirror_var.set(conf["mirror"])
        self.hold_var.set(conf["hold_frames"])
        self.cool_var.set(conf["cooldown_s"])
        self.update_texts()

    def collect(self):
        gestures = {}
        for gesture, (action_var, url_var, _entry) in self.rows.items():
            gestures[gesture] = {"action": NAME_TO_ACTION[action_var.get()],
                                 "url": fix_url(url_var.get())}
        return {
            "gestures": gestures,
            "pinch_volume": bool(self.pinch_var.get()),
            "camera": int(self.camera_var.get()),
            "mirror": bool(self.mirror_var.get()),
            "hold_frames": int(round(self.hold_var.get())),
            "cooldown_s": round(self.cool_var.get(), 1),
        }

    def sync_row(self, gesture):
        """The link box is only editable for "Открыть видео YouTube"."""
        action_var, _url_var, entry = self.rows[gesture]
        is_link = NAME_TO_ACTION[action_var.get()] == "open_url"
        entry.configure(state="normal" if is_link else "disabled")
        self.set_status("")

    def update_texts(self):
        frames = int(round(self.hold_var.get()))
        self.hold_text.set(f"{frames / FPS:.1f} с".replace(".", ","))
        self.cool_text.set(f"{self.cool_var.get():.1f} с".replace(".", ","))

    def set_status(self, text, style="Hint.TLabel"):
        self.status.configure(text=text, foreground=self.colors[style])

    # ---- buttons ----
    def reset(self):
        self.fill(config.normalize({}))
        self.set_status("Значения по умолчанию. Нажми «Сохранить», чтобы применить.")

    def save(self):
        conf = config.normalize(self.collect())
        bad = config.bad_urls(conf)
        if bad:
            names = ", ".join(f"«{config.GESTURE_NAMES[g]}»" for g in bad)
            messagebox.showerror(TITLE, "Нужна ссылка на YouTube (youtube.com или youtu.be) "
                                        f"для: {names}")
            self.set_status("Не сохранено: проверь ссылки.", "Err.TLabel")
            return False
        try:
            saved = config.save_settings(conf, self.path)
        except OSError as exc:
            messagebox.showerror(TITLE, f"Не удалось сохранить настройки:\n{exc}")
            return False
        self.fill(saved)
        self.set_status("✓ Сохранено и применено", "Ok.TLabel")
        return True


def main():
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    SettingsWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
