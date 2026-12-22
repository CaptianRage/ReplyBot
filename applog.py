"""
Логи ReplyBot в файл ReplyBot_log.txt рядом с программой.

Всё, что бот печатает (print), и все ошибки (в том числе в фоновых потоках) пишутся
в файл со временем. Если консоль есть — туда тоже. Файл больше 5 МБ переименовывается
в ReplyBot_log.old.txt, и начинается новый — папка не разрастается.

Консоль: при запуске двойным кликом (не из cmd/PowerShell) окно консоли прячется.
Запуск без консоли совсем — ReplyBot.pyw. Оставить консоль — флаг --console.
"""
import datetime
import os
import sys
import threading
import traceback

LOG_NAME = "ReplyBot_log.txt"
OLD_NAME = "ReplyBot_log.old.txt"
MAX_BYTES = 5 * 1024 * 1024
_lock = threading.Lock()
_file = None
LOG_PATH = ""


class _Tee:
    """Подменяет sys.stdout / sys.stderr: пишет и в файл (со временем), и в консоль, если она есть."""

    def __init__(self, console, tag=""):
        self.console = console
        self.tag = tag
        self._bol = True          # начало строки — ставим время
        self.encoding = "utf-8"
        self.errors = "replace"

    def write(self, s):
        if not s:
            return 0
        if self.console is not None:
            try:
                self.console.write(s)
            except Exception:
                self.console = None   # консоль закрыли/спрятали — дальше только файл
        if _file is not None:
            out = []
            for part in s.splitlines(keepends=True):
                if self._bol:
                    out.append(datetime.datetime.now().strftime("%H:%M:%S ") + self.tag)
                out.append(part)
                self._bol = part.endswith("\n")
            with _lock:
                try:
                    _file.write("".join(out))
                    _file.flush()
                except Exception:
                    pass
        return len(s)

    def flush(self):
        try:
            if self.console is not None:
                self.console.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    def reconfigure(self, **kw):
        if self.console is not None and hasattr(self.console, "reconfigure"):
            try:
                self.console.reconfigure(**kw)
            except Exception:
                pass

    def fileno(self):
        raise OSError("log stream has no fileno")


def _rotate(path):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            old = os.path.join(os.path.dirname(path), OLD_NAME)
            if os.path.exists(old):
                os.remove(old)
            os.replace(path, old)
    except OSError:
        pass


def setup(base, tag="", rotate=True, header=""):
    """Включить запись логов. base — папка программы. Можно вызывать в каждом процессе."""
    global _file, LOG_PATH
    if _file is not None:
        return LOG_PATH
    LOG_PATH = os.path.join(base, LOG_NAME)
    if rotate:
        _rotate(LOG_PATH)
    try:
        _file = open(LOG_PATH, "a", encoding="utf-8", errors="replace")
    except OSError:
        _file = None
        return ""
    for name in ("stdout", "stderr"):
        cur = getattr(sys, name)
        try:
            if cur is not None and hasattr(cur, "reconfigure"):
                cur.reconfigure(errors="replace")   # эмодзи в консоли не роняют бота
        except Exception:
            pass
        setattr(sys, name, _Tee(cur, tag))
    if header:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _lock:
            _file.write(f"\n===== {header} · {stamp} =====\n")
            _file.flush()

    def hook(exc_type, exc, tb):
        print("[ошибка] " + "".join(traceback.format_exception(exc_type, exc, tb)).rstrip(), file=sys.stderr)

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", "?")
        print(f"[ошибка в потоке {name}] " + "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).rstrip(), file=sys.stderr)

    sys.excepthook = hook
    threading.excepthook = thread_hook
    return LOG_PATH


# ---------------- консоль Windows ----------------
_SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "bash.exe",
           "code.exe", "pycharm64.exe", "idea64.exe", "conemu64.exe", "mintty.exe", "far.exe"}


def _ancestors(depth=4):
    """Имена родительских процессов (Windows). Пусто, если не получилось."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if snap in (0, -1, ctypes.c_void_p(-1).value):
        return []
    procs = {}
    try:
        pe = PE()
        pe.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            procs[pe.th32ProcessID] = (pe.th32ParentProcessID, pe.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)
    out, pid = [], os.getpid()
    for _ in range(depth):
        ppid = procs.get(pid, (0, ""))[0]
        if not ppid or ppid not in procs:
            break
        out.append(procs[ppid][1])
        pid = ppid
    return out


def hide_console():
    """Спрятать чёрное окно консоли, если бот запущен двойным кликом.
    Из cmd/PowerShell/терминала не прячем — там консоль нужна тому, кто её открыл."""
    if os.name != "nt" or "--console" in sys.argv:
        return False
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if not hwnd:
            return False                    # pythonw / .pyw — консоли и так нет
        if any(p in _SHELLS for p in _ancestors()):
            return False
        ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
        return True
    except Exception:
        return False


def open_log():
    """Открыть файл логов в Блокноте (пункт меню «📄 Открыть лог»)."""
    path = LOG_PATH or os.path.join(os.path.dirname(os.path.abspath(__file__)), LOG_NAME)
    try:
        if os.name == "nt":
            os.startfile(path)
        else:
            import subprocess
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        print(f"[лог] не открылся: {e}")
