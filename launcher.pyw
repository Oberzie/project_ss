"""Gesture Control launcher — starts the app without a console window.

The desktop shortcut runs this file with .venv\\Scripts\\pythonw.exe:
1. quietly downloads the newest version from GitHub (git pull), if online;
2. if requirements.txt changed, opens run.bat once to install the libraries
   (run.bat then starts the app by itself);
3. starts main.py. Output goes to logs\\last_run.log, and if something goes
   wrong a message box shows the reason, so nothing fails silently.
"""

import os
import runpy
import shutil
import subprocess
import sys
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(APP_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "last_run.log")
TITLE = "Gesture Control"
CREATE_NO_WINDOW = 0x08000000  # run git without flashing a console window


def message_box(text, error=True):
    """Show a Windows message box (prints elsewhere)."""
    if sys.platform == "win32":
        import ctypes
        icon = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, icon)
    else:
        print(f"{TITLE}: {text}", file=sys.__stdout__)


def find_git():
    """git.exe from PATH or the usual Git for Windows / GitHub Desktop places."""
    git = shutil.which("git")
    if git:
        return git
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\Git\cmd\git.exe"),
        os.path.expandvars(r"%LocalAppData%\Programs\Git\cmd\git.exe"),
    ]
    desktop = os.path.expandvars(r"%LocalAppData%\GitHubDesktop")
    if os.path.isdir(desktop):  # GitHub Desktop bundles its own git
        for name in sorted(os.listdir(desktop), reverse=True):
            candidates.append(os.path.join(desktop, name, "resources", "app", "git", "cmd", "git.exe"))
    return next((c for c in candidates if os.path.isfile(c)), None)


def update_from_github(log):
    """git pull --ff-only; never blocks the start for long or fails it."""
    git = find_git()
    if not git or not os.path.isdir(os.path.join(APP_DIR, ".git")):
        log.write("update: skipped (git or .git not found)\n")
        return False
    try:
        result = subprocess.run(
            [git, "pull", "--ff-only", "--quiet"], cwd=APP_DIR, capture_output=True,
            text=True, timeout=20,
            creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        log.write(f"update: git pull exit {result.returncode} {result.stdout}{result.stderr}\n")
        return result.returncode == 0
    except Exception as exc:  # offline, timeout, ...
        log.write(f"update: failed: {exc!r}\n")
        return False


def requirements_changed():
    """True if requirements.txt differs from what run.bat last installed."""
    marker = os.path.join(APP_DIR, ".venv", "requirements.installed")
    try:
        with open(os.path.join(APP_DIR, "requirements.txt"), "rb") as a, open(marker, "rb") as b:
            return a.read() != b.read()
    except OSError:
        return True


def log_tail(lines=8):
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:]).strip()
    except OSError:
        return ""


def main():
    os.makedirs(LOG_DIR, exist_ok=True)
    os.chdir(APP_DIR)
    with open(LOG_FILE, "w", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log  # pythonw.exe has no console
        update_from_github(log)

        if requirements_changed():
            log.write("libraries changed: starting run.bat to install them\n")
            os.startfile(os.path.join(APP_DIR, "run.bat"))  # visible, it also starts the app
            return 0

        sys.path.insert(0, APP_DIR)
        sys.argv = [os.path.join(APP_DIR, "main.py")] + sys.argv[1:]
        try:
            runpy.run_path(os.path.join(APP_DIR, "main.py"), run_name="__main__")
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            if code:
                return code
        except Exception:
            traceback.print_exc()
            return 1
    return 0


if __name__ == "__main__":
    status = main()
    sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
    if status:
        message_box(
            "Программа остановилась с ошибкой:\n\n"
            f"{log_tail()}\n\nПодробности: {LOG_FILE}"
        )
    sys.exit(status)
