"""
ReplyBot 5.0 — подсказки ответов для приватного чата модели (Stripchat, Chaturbate, CamSoda,
BongaCams, Fansly), работает с любым окном: браузер, Parsec, Discord, Telegram.

Как устроено:
  • OCR (RapidOCR / Tesseract) читает выделенную область и размечает: HIM — его сообщения (слева),
    ME — твои (справа), TIP — чаевые. Снимок области уходит в модель вместе с текстом.
  • Модель (Venice или OpenRouter) видит снимок, разбирает ситуацию, потом пишет 5 вариантов:
    ✅ да · ❓ вопрос · ✋ мягкий отказ · 💰 продажа действия из переписки (с местом под цену,
    цену вписываешь сама) · 🔒 приглашение в приват (без цены).
  • Персона, меню шоу и правила площадок — в config.json; фильтр помечает нарушения ⚠.
  • 📷 — ответ на его фото (дикпик): модель видит фото на снимке и реагирует на него.
  • ⚙ — ключи Venice / OpenRouter и выбор модели с ценой; в шапке окна — реальная цена ответа в $.

Управление:
  Шар: левый клик — выделить область; правый клик — меню; перетаскивание — двигать.
  Левый Alt два раза (config "hotkey") — то же, что клик по шару.
  В окне: 1-5 или клик — напечатать, ПКМ — скопировать, Enter — первый,
          Tab/⟳ — ещё варианты, ⚡ — смелее, 📍 — та же область, 📷 — фото, Esc — закрыть.
  Установка OCR: двойной клик по setup_ocr.bat (или py replybot.py --setup-ocr).
"""
import base64
import collections
import hashlib
import io
import json
import os
import queue
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk

import ctypes
import difflib

import mss
import mss.tools
import requests

try:  # на сервере без X11/Windows импорт может падать — не критично для --check
    from pynput import keyboard
except Exception:
    keyboard = None

import vpn
try:
    import updater          # обновление с GitHub (Настройки → «Обновления»)
except Exception:           # noqa: BLE001 — без него бот работает, просто без кнопки обновления
    updater = None

try:  # правильные координаты при масштабе 125%/150% в Windows
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

try:
    user32 = ctypes.windll.user32
except Exception:
    user32 = None

BASE = os.path.dirname(os.path.abspath(__file__))
APP_VERSION = "7.1.1"      # номер СБОРКИ для обновлений — только растёт (боты 6.x сравнивают именно его)


def display_ver(v):
    """Номер, который видно в программе: сборка 7.x.y → версия 1.x.y (с 1.0.0 счёт начат заново;
    старые 6.x показываются как есть)."""
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:3]] or [0]
    if nums[0] >= 7:
        nums[0] -= 6
    while len(nums) < 3:
        nums.append(0)
    return ".".join(map(str, nums))


APP_DISPLAY = display_ver(APP_VERSION)   # «1.0.0» — в окне, меню, логах
# история обновлений (Настройки → «Обновления») — новые сверху, по строчке
CHANGELOG = [
    ("1.1.1", "Логика разговора: бот смотрит, что уже было сказано, и делает следующий шаг, а не зовёт в приват одной и той же фразой; "
              "пять ответов — пять разных мыслей, в том числе с Extra; «приятно познакомиться» больше не «встреча вживую»"),
    ("1.1.0", "Связь: зависшая отправка повторяется сама и легче, вместо «ошибка / недоступна» — причина; «Это моё» больше не "
              "отвечает на твоё сообщение; Extra — все ответы про приват и торг; на вопрос о цене — цена; живой английский иностранцам"),
    ("1.0.10", "Extra — только в «Привате»; «Продажа» всегда здесь, на камеру, со своей ценой"),
    ("1.0.9", "Помнит переписку с каждым мембером навсегда (если виден ник), кнопка «Забыть» в карточке"),
    ("1.0.8", "Мелкие скрины: больше не думает, что он молчит; помнит переписку и свой подход к каждому (куколд, романтик, "
              "ножки…); умнее понимает уточнения"),
    ("1.0.7", "Ответы умнее: слушает уточнения, не сбивает цену, не продаёт уже оплаченное, меньше повторов; "
              "Extra: доплата за желание в привате (кнопка или «extra 300» внизу); контроль игрушек: свой список и время, "
              "не назвал какую — предлагает Mission 2"),
    ("1.0.6", "Окно больше не дрожит в минималистичном виде; ответы не перерисовываются, пока пишутся; после ответа "
              "сразу работают цифры 1–5; окно не выскакивает из трея при отмене выделения"),
    ("1.0.5", "Ники — плашками, как теги (Enter — добавить, × — убрать); основная и запасные модели видны сразу; "
              "выделение — перекрестием как в Minecraft"),
    ("1.0.4", "Минималистичный вид: только ответы и маленькие кнопки с подсказками, окно по размеру ответов "
              "(Настройки → «Окно», трей, ПКМ по кружку)"),
    ("1.0.3", "Настройки → «Расходы»: сегодня, сеанс, 7 дней и всё время с полосками; баланс Venice и лимит ключа "
              "OpenRouter; лимит в день с предупреждением"),
    ("1.0.2", "Русский текст на скринах читается; видно сообщение из одних эмодзи; ник без шапки и короткие ники; "
              "продажа мягче, без «rn»"),
    ("1.0.1", "Цена в твоём сообщении («…for extra 333 tks») больше не считается его чаевыми; клик по «типал» убирает ошибочную отметку"),
    ("1.0.0", "Первая версия 1.0: всё, что ниже, плюс мгновенная реакция окна на мышку и фокус и эта история"),
    ("6.5.5", "Мышка над окном — оно не бледное, без клика; убраны файлы README"),
    ("6.5.4", "Список «Что я делаю» не прыгает при выборе пунктов"),
    ("6.5.3", "«Что я делаю» только по-английски; убраны Gape и Pee; новые пункты"),
    ("6.5.2", "В «Обновлениях» одна кнопка «Обновить»"),
    ("6.5.1", "Обновления с GitHub работают без настройки"),
    ("6.5", "Обновление программы одной кнопкой"),
    ("6.4.2", "«Что я делаю»: «Очистить всё» и «Вернуть прежний»"),
    ("6.4.1", "Ник мембера из шапки лички; бот чата ZerGo0_Bot не читается; RabbitsHole — это ты"),
    ("6.4", "Рассылка: короткий текст на английском, можно по фото"),
]
CFG_PATH = os.path.join(BASE, "config.json")
CFG_EXAMPLE = os.path.join(BASE, "config.example.json")
# первый запуск: config.json берём из образца (так обновление поверх папки не затирает твои настройки и ключи)
if not os.path.exists(CFG_PATH) and os.path.exists(CFG_EXAMPLE):
    try:
        shutil.copyfile(CFG_EXAMPLE, CFG_PATH)
    except OSError:
        pass

# ---------------- тема (6.0): нейтральная тёмная, один акцент — как в веб-окне ----------------
BG = "#111113"
PANEL = "#18181b"
CARD = "#1f1f23"
CARD_HI = "#28282d"
LINE = "#2a2a30"
FG = "#ececef"
MUTED = "#8a8a94"
PINK = "#e0557f"      # акцент
CYAN = "#5b9bf0"      # синий (вопрос, ссылки)
YELLOW = "#dca43c"
GREEN = "#3fb37b"
VIOLET = "#9b82f0"
RED = "#e5574f"
KEY = "#010203"  # цвет прозрачности для круглого кружка
FONT = "Segoe UI"
FONT_B = "Segoe UI Semibold"
MONO = "Consolas"
ROLE_COLORS = {"agree": CYAN, "question": VIOLET, "decline": PINK, "sell": YELLOW, "private": GREEN,
               "tease": PINK, "hook": CYAN, "personal": VIOLET, "offer": YELLOW}


def mss_session():
    """mss.mss() устарел в новых версиях библиотеки (DeprecationWarning) —
    используем класс MSS, если он есть; иначе откатываемся на старый API."""
    cls = getattr(mss, "MSS", None) or getattr(mss, "mss")
    return cls()


events = queue.Queue()
kb = keyboard.Controller() if keyboard else None

# ---------------- конфигурация ----------------
_cfg_cache = {"raw": None, "mtime": 0, "val": None}


def load_cfg():
    """Читаем config.json, но с кэшем по mtime — без лишних I/O на каждый запрос."""
    try:
        mt = os.path.getmtime(CFG_PATH)
    except OSError:
        mt = 0
    if _cfg_cache["mtime"] != mt or _cfg_cache["raw"] is None:
        with open(CFG_PATH, encoding="utf-8") as f:
            _cfg_cache["raw"] = f.read()
        _cfg_cache["mtime"] = mt
        try:
            _cfg_cache["val"] = json.loads(_cfg_cache["raw"])
        except Exception:
            _cfg_cache["val"] = {}
    return _cfg_cache["val"]


# Polza.ai больше не используется (v5.0): ответы и фото — Venice / OpenRouter, см. PROVIDERS.


# ---------------- работа с окнами ----------------
def foreground():
    return user32.GetForegroundWindow() if user32 else None


def focus(hwnd):
    if user32 and hwnd:
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            # Раньше здесь «нажимался» Alt: в браузере/Discord/Steam это открывает
            # меню, и следующие буквы уходили в него. Вместо этого временно
            # «склеиваем» очередь ввода с активным окном — Windows разрешает фокус.
            k32 = ctypes.windll.kernel32
            cur = k32.GetCurrentThreadId()
            fg_tid = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
            attached = fg_tid and fg_tid != cur and user32.AttachThreadInput(cur, fg_tid, True)
            try:
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(cur, fg_tid, False)
        except Exception:
            pass


# ---------------- печать через скан-коды (для Parsec без общего буфера) ----------------
_SC = {}
for row, codes, shifted in (
    ("`1234567890-=", [0x29] + list(range(0x02, 0x0E)), "~!@#$%^&*()_+"),
    ("qwertyuiop[]\\", list(range(0x10, 0x1C)) + [0x2B], "QWERTYUIOP{}|"),
    ("asdfghjkl;'", list(range(0x1E, 0x29)), 'ASDFGHJKL:"'),
    ("zxcvbnm,./", list(range(0x2C, 0x36)), "ZXCVBNM<>?"),
):
    for ch, sc in zip(row, codes):
        _SC[ch] = (sc, False)
    for ch, sc in zip(shifted, codes):
        _SC[ch] = (sc, True)
_SC[" "] = (0x39, False)
_SHIFT = 0x2A

# Русская раскладка ЙЦУКЕН — те же физические клавиши. Русский текст в Parsec печатаем скан-кодами,
# как английский (раньше шёл через буфер обмена Parsec, и вставлялось прошлое скопированное).
# Раскладку на том компьютере переключаешь сама.
_SC_RU = {}
for row, codes, shifted in (
    ("ё1234567890-=", [0x29] + list(range(0x02, 0x0E)), 'Ё!"№;%:?*()_+'),
    ("йцукенгшщзхъ\\", list(range(0x10, 0x1C)) + [0x2B], "ЙЦУКЕНГШЩЗХЪ/"),
    ("фывапролджэ", list(range(0x1E, 0x29)), "ФЫВАПРОЛДЖЭ"),
    ("ячсмитьбю.", list(range(0x2C, 0x36)), "ЯЧСМИТЬБЮ,"),
):
    for ch, sc in zip(row, codes):
        _SC_RU[ch] = (sc, False)
    for ch, sc in zip(shifted, codes):
        _SC_RU[ch] = (sc, True)
_SC_RU[" "] = (0x39, False)
# латиница в русском ответе («на ur глазах») в русской раскладке напечаталась бы абракадаброй — пишем кириллицей
_TRANSLIT = dict(zip("abcdefghijklmnopqrstuvwxyz", ["а", "б", "к", "д", "е", "ф", "г", "х", "и", "дж", "к", "л", "м",
                                                     "н", "о", "п", "к", "р", "с", "т", "у", "в", "в", "кс", "й", "з"]))


def mostly_cyrillic(text):
    return len(_CYR.findall(text or "")) > len(re.findall(r"[A-Za-z]", text or ""))


def ru_keys_only(text):
    """Текст для печати скан-кодами в русской раскладке."""
    text = "".join(_REPL.get(c, c) for c in text)
    for e, rep in _EMOJI.items():
        text = text.replace(e, rep)
    out = []
    for c in text:
        if c in _SC_RU:
            out.append(c)
        elif c.lower() in _TRANSLIT:
            t = _TRANSLIT[c.lower()]
            out.append(t.upper() if c.isupper() else t)
        elif c in "'`":
            continue
    return re.sub(r" {2,}", " ", "".join(out)).strip()

_REPL = {"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-",
         "…": "...", "\n": " ", "\r": "", "\t": " ", " ": " "}

# эмодзи и прочие символы вне клавиатуры — «переводим» в текст,
# чтобы при печати скан-кодами ничего не терялось
_EMOJI = {"😈": " ;)", "😏": " ;)", "🥵": " ooh", "💦": " mm", "😜": " ;)",
          "😀": " :)", "🙂": " :)", "😉": " ;)", "😍": " <3", "❤": "<3",
          "🔥": " hot", "💋": " mwah", "😻": " <3"}


def ascii_only(text):
    text = "".join(_REPL.get(c, c) for c in text)
    for e, rep in _EMOJI.items():
        text = text.replace(e, rep)
    return re.sub(r" {2,}", " ", "".join(c for c in text if c in _SC)).strip()


if user32:
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _key(sc, up):
    flags = 0x0008 | (0x0002 if up else 0)  # KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP
    inp = INPUT(type=1, u=_U(ki=KEYBDINPUT(0, sc, flags, 0, 0)))
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


_SHIFT_SC = 0x2A


def _send(events_):
    """events_: список (wVk, wScan, flags) → один вызов SendInput."""
    arr = (INPUT * len(events_))()
    for j, (vk, sc, fl) in enumerate(events_):
        arr[j] = INPUT(type=1, u=_U(ki=KEYBDINPUT(vk, sc, fl, 0, 0)))
    return user32.SendInput(len(events_), ctypes.byref(arr), ctypes.sizeof(INPUT))


TYPING = threading.Event()        # сейчас бот печатает в чат
TYPING_ABORT = threading.Event()  # Esc во время печати — остановить на текущей букве


def type_scancodes(text, delay=0.015, table=None):
    """Печать скан-кодами — для Parsec/игр, где буфер не синхронится.

    Что было не так: все нажатия летели пачками по 16 событий с паузой 3 мс.
    Parsec и многие игры не успевают и теряют/переставляют буквы, а Shift из
    одной пачки «прилипает» к соседнему символу (лишние заглавные, ! вместо 1).
    Теперь каждый символ — отдельная атомарная группа с паузой между ними.
    ВАЖНО: скан-код = физическая клавиша, поэтому раскладка в целевом окне
    должна быть английской (для локальных окон переключаем сами).
    """
    SC, UP = 0x0008, 0x0002
    table = table or _SC
    for ch in text:
        if TYPING_ABORT.is_set():      # Esc — дальше не печатаем (в Parsec это несколько секунд)
            return False
        if ch not in table:
            continue
        sc, shift = table[ch]
        ev = []
        if shift:
            ev.append((0, _SHIFT_SC, SC))
        ev += [(0, sc, SC), (0, sc, SC | UP)]
        if shift:
            ev.append((0, _SHIFT_SC, SC | UP))
        _send(ev)
        time.sleep(delay)


def type_unicode(text, delay=0.008):
    """Печать через KEYEVENTF_UNICODE: не зависит от раскладки (русская/английская —
    без разницы), печатает любые символы, включая эмодзи. Не работает внутри
    Parsec — там нужны скан-коды."""
    UNI, UP = 0x0004, 0x0002
    data = text.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    i = 0
    while i < len(units):
        if TYPING_ABORT.is_set():
            return False
        # суррогатная пара (эмодзи) отправляется одним SendInput
        grp = units[i:i + 2] if 0xD800 <= units[i] <= 0xDBFF else units[i:i + 1]
        ev = [(0, u, UNI) for u in grp] + [(0, u, UNI | UP) for u in grp]
        _send(ev)
        i += len(grp)
        time.sleep(delay)


def window_exe(hwnd):
    """Имя exe-файла процесса окна (нижний регистр) или ''."""
    if not (user32 and hwnd):
        return ""
    try:
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = ctypes.c_ulong(520)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""


# окна, куда печатать нельзя: Проводник/рабочий стол/панель задач, «Пуск», поиск, экран блокировки…
# (в 6.0 текст ушёл в Проводник: там буквы — это горячие клавиши, можно случайно что-то переименовать)
SHELL_EXES = {"explorer.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
              "searchapp.exe", "textinputhost.exe", "lockapp.exe", "taskmgr.exe", "applicationframehost.exe",
              "systemsettings.exe", "snippingtool.exe", "screenclippinghost.exe"}


def is_shell_window(hwnd):
    return window_exe(hwnd) in SHELL_EXES


def window_at(x, y):
    """Окно верхнего уровня в точке экрана (то, что под выделенной областью)."""
    if not user32:
        return None
    try:
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        user32.WindowFromPoint.restype = ctypes.c_void_p
        user32.GetAncestor.restype = ctypes.c_void_p
        h = user32.WindowFromPoint(POINT(int(x), int(y)))
        return user32.GetAncestor(ctypes.c_void_p(h), 2) if h else None   # GA_ROOT
    except Exception:
        return None


def ensure_english_layout(hwnd, klid="00000409"):
    """Скан-коды печатают «физические клавиши»: при русской раскладке вместо
    hello выходило руддщ. Перед печатью просим окно переключиться на нужную (en-US / ru-RU)."""
    if not (user32 and hwnd):
        return
    try:
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        hkl = user32.GetKeyboardLayout(tid)
        if (hkl & 0xFF) == int(klid[-2:], 16):  # уже нужная (en-* / ru-*)
            return
        en = user32.LoadKeyboardLayoutW(klid, 1)
        user32.PostMessageW(hwnd, 0x0050, 0, en)  # WM_INPUTLANGCHANGEREQUEST
        time.sleep(0.08)
    except Exception:
        pass


def choose_type_mode(hwnd):
    """auto: Parsec/игры через стрим — скан-коды, всё остальное — unicode."""
    mode = str(load_cfg().get("type_mode", "auto")).lower()
    if mode in ("unicode", "scancode"):
        return mode
    exe = window_exe(hwnd)
    scancode_apps = load_cfg().get("scancode_apps", ["parsecd.exe", "parsec.exe"])
    return "scancode" if exe in [a.lower() for a in scancode_apps] else "unicode"


def prepare_text(text, mode):
    """Нормализуем текст под выбранный способ печати."""
    if mode == "scancode":
        return ascii_only(text)
    if mode == "scancode_ru":
        return ru_keys_only(text)
    text = "".join(_REPL.get(c, c) for c in text)
    return re.sub(r" {2,}", " ", text).strip()


_SENT = "QQSLOTQQ"


def split_slot(text, mode):
    """Текст с {price} → (что напечатать, сколько раз нажать ← после печати).

    Бот печатает фразу целиком и ставит курсор на место цены: тебе остаётся
    вписать число и нажать Enter."""
    if "{price}" not in text:
        return prepare_text(text, mode), 0
    # до и после цены готовим по отдельности (метка внутри текста могла испортиться — например,
    # транслитом при русской печати), пробелы вокруг места цены сохраняем
    before, _, after = text.partition("{price}")
    after = after.replace("{price}", "")
    pb, pa = prepare_text(before, mode), prepare_text(after, mode)
    if pb and before[-1:].isspace():
        pb += " "
    if pa and after[:1].isspace():
        pa = " " + pa
    if not pb.strip() and not pa.strip():
        return "", 0
    return pb + pa, len(pa)


def set_clipboard_text(text):
    """Текст в буфер обмена Windows (из любого потока, без tkinter)."""
    if not user32:
        return False
    k32 = ctypes.windll.kernel32
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(20):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        return bool(user32.SetClipboardData(13, h))     # CF_UNICODETEXT
    finally:
        user32.CloseClipboard()


def paste_scancodes():
    """Ctrl+V скан-кодами (Parsec передаёт его на тот компьютер вместе с буфером обмена)."""
    SC, UP = 0x0008, 0x0002
    _send([(0, 0x1D, SC), (0, 0x2F, SC), (0, 0x2F, SC | UP), (0, 0x1D, SC | UP)])


def press_left(n, mode, delay=0.02):
    """Нажать стрелку ← n раз (скан-кодом для Parsec, VK для остальных окон)."""
    if n <= 0:
        return
    if user32:
        EXT, UP, SC = 0x0001, 0x0002, 0x0008
        for _ in range(n):
            if mode in ("scancode", "scancode_ru"):
                _send([(0, 0x4B, SC | EXT), (0, 0x4B, SC | EXT | UP)])
            else:
                _send([(0x25, 0x4B, EXT), (0x25, 0x4B, EXT | UP)])
            time.sleep(delay)
    elif kb:
        for _ in range(n):
            kb.press(keyboard.Key.left)
            kb.release(keyboard.Key.left)
            time.sleep(delay)


# ---------------- горячая клавиша (двойной Alt) ----------------
# Проверенный оригинальный вариант: простой слушатель pynput + класс DoubleCtrl.
# Именно эта логика стабильно работала, поэтому возвращена без изменений.
HOTKEYS = {
    # имя в config "hotkey" -> (подпись, имена клавиш pynput)
    "alt_l": ("левый Alt", ("alt_l", "alt")),
    "alt_r": ("правый Alt", ("alt_r", "alt_gr")),
    "ctrl": ("Ctrl", ("ctrl_l", "ctrl_r", "ctrl")),
    "ctrl_r": ("правый Ctrl", ("ctrl_r",)),
    "shift_r": ("правый Shift", ("shift_r",)),
}


def hotkey_name():
    return HOTKEYS.get(str(load_cfg().get("hotkey", "alt_l")), HOTKEYS["alt_l"])[0]


class DoubleTap:
    """Двойное короткое нажатие одной клавиши (по умолчанию левый Alt) = клик по кружку.

    Двойное, а не одиночное: одиночный Alt в браузере/Parsec включает меню окна,
    а второй нажим его тут же выключает — фокус остаётся в поле чата."""

    def __init__(self, name="alt_l"):
        names = HOTKEYS.get(name, HOTKEYS["alt_l"])[1]
        self.keys = {getattr(keyboard.Key, n) for n in names if hasattr(keyboard.Key, n)}
        self.down_at = None
        self.other = False
        self.last_tap = 0.0

    def press(self, key):
        if key == getattr(keyboard.Key, "esc", None):
            if TYPING.is_set():
                TYPING_ABORT.set()         # Esc посреди печати — остановить
            events.put(("esc", 0, None))   # отмена выделения — даже если затемнение не получило фокус
        if key in self.keys:
            if self.down_at is None:
                self.down_at = time.time()
                self.other = False
        else:
            self.other = True   # Alt+Tab, Ctrl+C и т.п. — это не «тап»

    def release(self, key):
        if key in self.keys and self.down_at:
            now = time.time()
            is_tap = not self.other and now - self.down_at < 0.35
            self.down_at = None
            if not is_tap:
                return
            if now - self.last_tap < 0.45:
                self.last_tap = 0
                events.put(("region", 0, foreground()))
            else:
                self.last_tap = now


DoubleCtrl = DoubleTap  # старое имя — для совместимости


def start_hotkeys():
    if keyboard is None:
        print("[клавиши] pynput недоступен — горячая клавиша работать не будет (pip install pynput)")
        return
    dc = DoubleTap(str(load_cfg().get("hotkey", "alt_l")))
    listener = keyboard.Listener(on_press=dc.press, on_release=dc.release)
    listener.daemon = True
    listener.start()
    listener.wait()


# ---------------- OCR (локально, почти мгновенно) ----------------
def _tesseract_candidates():
    """Где обычно живёт tesseract.exe на Windows (даже если не добавлен в PATH)."""
    cands = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        root = os.environ.get(env)
        if not root:
            continue
        if env == "LocalAppData":  # установка «только для меня» (NSIS per-user)
            cands += [os.path.join(root, "Programs", "Tesseract-OCR", "tesseract.exe")]
        else:
            cands += [
                os.path.join(root, "Tesseract-OCR", "tesseract.exe"),
                os.path.join(root, "Tesseract-OCR", "tesseract-tessedit-doc", "tesseract.exe"),
                os.path.join(root, "Unirec Tesseract OCR", "tesseract.exe"),
                os.path.join(root, "UB-Mannheim", "tesseract", "tesseract.exe"),
            ]
    # типичные пути scoop/chocolatey/portable
    home = os.path.expanduser("~")
    cands += [os.path.join(home, "scoop", "apps", "tesseract", "current", "tesseract.exe")]
    cands.append(r"C:\Tesseract-OCR\tesseract.exe")
    found = shutil.which("tesseract")
    if found:
        cands.insert(0, found)
    return [p for p in cands if p and os.path.isfile(p)]


def find_tesseract():
    """Возвращает путь к tesseract.exe или '' (Linux/macOS — просто 'tesseract' из PATH)."""
    # 1) явный путь из config.json
    try:
        exe = load_cfg().get("tesseract_exe", "").strip()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    # 2) PATH
    exe = shutil.which("tesseract")
    if exe:
        return exe
    # 3) типовые места установки Windows
    cands = _tesseract_candidates()
    if cands:
        return cands[0]
    return "tesseract" if os.name != "nt" else ""


TESSDATA_DIR = os.path.join(BASE, "tessdata")


def use_local_tessdata():
    """Языки, скачанные setup_ocr в папку проекта (tessdata/), не требуют прав админа.
    Если там есть eng — говорим Tesseract брать языки оттуда."""
    if os.path.isfile(os.path.join(TESSDATA_DIR, "eng.traineddata")):
        os.environ["TESSDATA_PREFIX"] = TESSDATA_DIR
        return True
    return False


# ---------------- русский текст на скриншотах ----------------
# Встроенная модель RapidOCR английская: кириллицу она не читает (выдаёт пробелы или «Buepa» вместо «Вчера»).
# Tesseract с русским (rus.traineddata) читает её хорошо, но английский — хуже. Поэтому гибрид: английские
# строки — RapidOCR, а строки, которые он прочитать не смог, — Tesseract rus+eng (только когда такие есть).
_CYR_STATE = {"ready": None, "said": False, "lock": threading.Lock()}


def cyr_ready():
    """Tesseract с русским есть? (проверяем один раз; после докачки rus — заново)."""
    if _CYR_STATE["ready"] is not None:
        return _CYR_STATE["ready"]
    with _CYR_STATE["lock"]:
        if _CYR_STATE["ready"] is None:
            ok = False
            try:
                import pytesseract
                path = find_tesseract()
                if path:
                    pytesseract.pytesseract.tesseract_cmd = path
                    use_local_tessdata()
                    ok = "rus" in set(pytesseract.get_languages(config=""))
            except Exception:
                ok = False
            _CYR_STATE["ready"] = ok
    return _CYR_STATE["ready"]


def cyr_prepare_async(log=print):
    """При запуске: Tesseract есть, а русского нет — докачиваем rus.traineddata (~4 МБ) в папку бота."""
    if str(load_cfg().get("ocr_cyrillic", "auto")).lower() == "off":
        return

    def work():
        try:
            import pytesseract
        except Exception:
            log("[ocr] русский текст на скринах: нужен Tesseract — запусти setup_ocr.bat (по желанию)")
            return
        path = find_tesseract()
        if not path:
            log("[ocr] русский текст на скринах: нужен Tesseract — запусти setup_ocr.bat (по желанию)")
            return
        if cyr_ready():
            log("[ocr] русский текст на скринах читается (Tesseract)")
            return
        pytesseract.pytesseract.tesseract_cmd = path
        use_local_tessdata()
        try:
            have = set(pytesseract.get_languages(config=""))
        except Exception:
            have = set()
        need = ["rus"] if os.environ.get("TESSDATA_PREFIX") == TESSDATA_DIR else ["eng", "rus"]
        log("[ocr] докачиваю русский язык для Tesseract (rus.traineddata)…")
        if download_tessdata(tuple(need), log=lambda t: None) and use_local_tessdata():
            _CYR_STATE["ready"] = None
            log("[ocr] русский текст на скринах теперь читается" if cyr_ready() else
                f"[ocr] русский не включился (языки Tesseract: {', '.join(sorted(have)) or '—'})")
        else:
            log("[ocr] rus.traineddata не скачался — русский текст модель прочитает по снимку")
    threading.Thread(target=work, daemon=True).start()


def _tess_line_groups(words, k):
    """Слова Tesseract → строки: сначала по высоте (полосы), потом внутри полосы слева направо;
    большой разрыв по горизонтали (время справа, другая колонка) — новая строка."""
    bands = []
    for w in sorted(words, key=lambda w: w["top"]):
        h = max(w["bottom"] - w["top"], 1)
        for b in bands:
            ov = min(b["bottom"], w["bottom"]) - max(b["top"], w["top"])
            if ov >= 0.5 * min(h, max(b["bottom"] - b["top"], 1)):
                b["words"].append(w)
                b["top"], b["bottom"] = min(b["top"], w["top"]), max(b["bottom"], w["bottom"])
                break
        else:
            bands.append({"words": [w], "top": w["top"], "bottom": w["bottom"]})
    out = []
    for b in bands:
        ws = sorted(b["words"], key=lambda w: w["left"])
        hs = sorted(max(w["bottom"] - w["top"], 1) for w in ws)
        gap_max = 2.5 * hs[len(hs) // 2]
        seg = [ws[0]]
        for w in ws[1:] + [None]:
            if w is not None and w["left"] - max(x["right"] for x in seg) <= gap_max:
                seg.append(w)
                continue
            out.append({"text": " ".join(x["text"] for x in seg), "left": min(x["left"] for x in seg),
                        "right": max(x["right"] for x in seg), "top": min(x["top"] for x in seg),
                        "bottom": max(x["bottom"] for x in seg), "score": sum(x["conf"] for x in seg) / len(seg) / 100,
                        "ncyr": sum(1 for x in seg if _CYR.search(x["text"]))})
            seg = [w] if w is not None else []
    return out


# английские слова: строка RapidOCR с ними — настоящая английская, Tesseract её не трогает
_EN_WORDS = set("""i u you me my your ur the a an and or to of in on at it is im i'm are was be do dont don't can
what how why who when where so but if for with this that just like love baby babe hi hey hello yes no ok not
want wanna go come see show more please pls thanks thank good nice sexy hot cute today tonight now time""".split())


def _rapid_line_ok(l):
    """Строка RapidOCR прочитана нормально (а не « , » / «  300» вместо русского текста)?"""
    t = str(l.get("text", ""))
    bw, bh = l["right"] - l["left"], max(l["bottom"] - l["top"], 1)
    return len(re.findall(r"[^\W_]", t)) >= 0.3 * bw / (0.55 * bh) and l.get("score", 1) >= 0.6


def cyr_fix(img, lines):
    """Строки с кириллицей (Tesseract rus+eng) — вместо нечитаемых строк RapidOCR. Английские — как были."""
    import pytesseract
    from PIL import Image
    im = Image.frombytes("RGB", img.size, img.rgb)
    k = 3 if im.width * 3 <= 2600 else 2
    big = im.convert("L").resize((im.width * k, im.height * k), Image.LANCZOS)
    t0 = time.perf_counter()
    d = pytesseract.image_to_data(big, lang="rus+eng", config="--oem 1 --psm 11",
                                  output_type=pytesseract.Output.DICT, timeout=10)
    words = []
    for i, t in enumerate(d["text"]):
        t = str(t).strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if not t or conf < 40 or not re.search(r"[^\W_]", t):
            continue
        words.append({"text": t, "conf": conf, "left": d["left"][i] / k, "top": d["top"][i] / k,
                      "right": (d["left"][i] + d["width"][i]) / k, "bottom": (d["top"][i] + d["height"][i]) / k})
    px = im.load()

    def side_color(x, y0, y1, side):
        pts = []
        for dx in (3, 5, 7):
            xx = int(x + side * dx)
            if 0 <= xx < im.width:
                for fy in (0.3, 0.5, 0.7):
                    yy = int(y0 + (y1 - y0) * fy)
                    if 0 <= yy < im.height:
                        pts.append(px[xx, yy])
        return tuple(sorted(c[j] for c in pts)[len(pts) // 2] for j in range(3)) if pts else None
    out, added = list(lines), 0
    rh = sorted(l["bottom"] - l["top"] for l in lines if _rapid_line_ok(l))
    line_h = rh[len(rh) // 2] if rh else None
    for tl in _tess_line_groups(words, k):
        letters = re.findall(r"[^\W\d_]", tl["text"])
        cyr = len(_CYR.findall(tl["text"]))
        if cyr < 3 or cyr < 0.5 * len(letters) or tl["score"] < 0.55:
            continue                                   # английская строка — оставляем RapidOCR
        # высота как у обычной строки (Tesseract даёт рамку по самим буквам — строки пузыря не склеивались)
        H = max(line_h or 0, (tl["bottom"] - tl["top"]) * 1.6)
        cy = (tl["top"] + tl["bottom"]) / 2
        tl = dict(tl, top=cy - H / 2, bottom=cy + H / 2)
        h = H
        same = [l for l in out if min(l["bottom"], tl["bottom"]) - max(l["top"], tl["top"]) > 0.5 * min(h, l["bottom"] - l["top"])
                and min(l["right"], tl["right"]) - max(l["left"], tl["left"]) > 0]
        good = [l for l in same if _rapid_line_ok(l)]
        if good:
            # RapidOCR прочитал нормально («Today», английская фраза) — не меняем на «Тодау»;
            # меняем, только если Tesseract уверенно видит русскую фразу, а у RapidOCR нет английских слов
            en = any(w.lower().strip(".,!?;:'\"()") in _EN_WORDS for l in good for w in l["text"].split())
            if en or tl["score"] < 0.85 or cyr < 6 or tl.get("ncyr", 0) < 2:
                continue
        bg = next((l.get("bg") for l in same if l.get("bg")), None) or side_color(tl["left"], tl["top"], tl["bottom"], -1)
        bg2 = next((l.get("bg2") for l in same if l.get("bg2")), None) or side_color(tl["right"], tl["top"], tl["bottom"], +1)
        out = [l for l in out if l not in same]
        out.append(dict(tl, bg=bg, bg2=bg2))
        added += 1
    if added:
        print(f"[ocr] русских строк: {added} (Tesseract, {int((time.perf_counter() - t0) * 1000)} мс)")
    out.sort(key=lambda l: (l["top"], l["left"]))
    return _merge_row_pieces(out)


class RapidEngine:
    """RapidOCR (onnxruntime) — OCR, который ставится обычным pip, без Tesseract,
    winget и прав администратора. Модели уже лежат внутри пакета. Английский
    читает отлично (на тестах и твоих скриншотах точнее Tesseract). Чат — только английский."""

    def __init__(self):
        self.eng = None
        self.err = ""
        self._lock = threading.Lock()

    @staticmethod
    def installed():
        try:
            import importlib.util as u
            return bool(u.find_spec("rapidocr") and u.find_spec("onnxruntime"))
        except Exception:
            return False

    def get(self):
        with self._lock:
            if self.eng is None:
                from rapidocr import RapidOCR
                base = {"Global.log_level": "error", "Global.use_cls": False}
                lang = str(load_cfg().get("rapid_lang", "en")).lower()
                if lang not in ("en", "", "default"):
                    try:
                        from rapidocr import LangRec, OCRVersion
                        self.eng = RapidOCR(params=dict(base, **{
                            "Rec.lang_type": LangRec(lang), "Rec.ocr_version": OCRVersion.PPOCRV5}))
                    except Exception as e:
                        print(f"[ocr] RapidOCR: модель «{lang}» не загрузилась ({type(e).__name__}), "
                              "беру встроенную английскую")
                if self.eng is None:
                    self.eng = RapidOCR(params=base)
            return self.eng

    def lines(self, img):
        """Строки с координатами в том же виде, что и у Tesseract (для разметки HIM/ME)."""
        from PIL import Image
        im = Image.frombytes("RGB", img.size, img.rgb)
        # без увеличения: на тестах ×2 почти не добавлял точности (0.993 → 0.995),
        # работал вдвое дольше и рвал строки в узких вырезках
        scale = 1
        if scale > 1:
            im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
        # поля по краям цветом фона: если текст упирается в край выделения,
        # распознаватель рвал строку на обрывки слов («hmm r», «maybe... b»)
        from PIL import ImageOps
        pad = 16
        ow, oh = im.width, im.height
        im = ImageOps.expand(im, border=pad, fill=im.getpixel((0, 0)))
        r = self.get()(im)
        out = []
        def seq(name):  # boxes — массив numpy: «or []» на нём падает
            v = getattr(r, name, None)
            return [] if v is None else v
        px = im.load()

        def bubble_color(x0, y0, y1, side=-1):
            """Цвет пузыря сразу слева (side=-1) или справа (+1) от текста —
            по нему узнаём «твои/его» в узкой вырезке без второй колонки."""
            pts = []
            for dx in (3, 5, 7):
                x = int(x0) + side * dx * scale + pad
                if not pad <= x < pad + ow:
                    continue   # за краем — только поле, которое мы сами добавили
                for fy in (0.3, 0.5, 0.7):
                    pts.append(px[x, int(y0 + (y1 - y0) * fy) + pad])
            if not pts:
                return None
            return tuple(sorted(c[k] for c in pts)[len(pts) // 2] for k in range(3))
        blank = 0
        for box, txt, sc in zip(seq("boxes"), seq("txts"), seq("scores")):
            t = str(txt).strip()
            bw = max(p[0] for p in box) - min(p[0] for p in box)
            bh = max(max(p[1] for p in box) - min(p[1] for p in box), 1)
            # строка текста есть (широкая рамка), а букв почти нет: английская модель так «читает» кириллицу
            # (« , », «  300» вместо «приветик, сможешь пожалуйста за 300»)
            if bw >= 40 and len(re.findall(r"[^\W_]", t)) < 0.3 * bw / (0.55 * bh):
                blank += 1
            if len(t) <= 1 or float(sc) < 0.5:
                continue  # буква с аватарки, иконки, шум
            xs = [p[0] - pad for p in box]
            ys = [p[1] - pad for p in box]
            out.append({"text": t, "left": min(xs), "right": max(xs), "top": min(ys), "bottom": max(ys),
                        "score": float(sc), "bg": bubble_color(min(xs), min(ys), max(ys)),
                        "bg2": bubble_color(max(xs), min(ys), max(ys), +1)})
        out.sort(key=lambda l: (l["top"], l["left"]))
        self.last_blank = blank
        return _merge_row_pieces(out), ow, oh


def _merge_row_pieces(lines):
    """Куски одной строки (распознаватель иногда режет фразу) склеиваем обратно."""
    out = []
    for l in sorted(lines, key=lambda l: (l["top"], l["left"])):
        h = max(l["bottom"] - l["top"], 1)
        hit = None
        for o in out:
            ov = min(o["bottom"], l["bottom"]) - max(o["top"], l["top"])
            if ov > 0.6 * min(h, o["bottom"] - o["top"]) and 0 <= l["left"] - o["right"] < 2.5 * h:
                hit = o
                break
        if hit:
            hit["text"] += " " + l["text"]
            hit["right"] = l["right"]
            hit["bg2"] = l.get("bg2")
            hit["bottom"] = max(hit["bottom"], l["bottom"])
            hit["score"] = min(hit.get("score", 1), l.get("score", 1))
        else:
            out.append(dict(l))
    return out


rapid = RapidEngine()
_ocr_install = {"state": "idle", "msg": ""}   # idle | running | done | failed


def install_ocr_async():
    """Ставим RapidOCR через pip В ФОНЕ (без winget, без окна «разрешить изменения»).
    Пока ставится — бот работает как раньше; по окончании OCR включается сам."""
    if _ocr_install["state"] == "running":
        return

    def work():
        import importlib
        _ocr_install.update(state="running", msg="ставлю OCR в фоне (RapidOCR, ~100 МБ, 1-3 минуты)…")
        print("[ocr] " + _ocr_install["msg"])
        events.put(("ocr_status", 0, dict(_ocr_install)))
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check",
               "rapidocr", "onnxruntime"]
        tail = ""
        try:
            pr = subprocess.run(cmd, capture_output=True, text=True, timeout=1800,
                                creationflags=0x08000000 if os.name == "nt" else 0)  # без чёрного окна
            ok = pr.returncode == 0
            tail = (pr.stdout + pr.stderr).strip()[-300:]
        except Exception as e:
            ok, tail = False, f"{type(e).__name__}: {e}"
        importlib.invalidate_caches()
        ocr.reset()
        if ok and ocr.available():
            _ocr_install.update(state="done", msg=f"OCR включён ({ocr.name()}) — теперь модели уходит только текст")
        else:
            _ocr_install.update(state="failed", msg="не получилось поставить OCR. Запусти setup_ocr.bat. " + tail)
        print("[ocr] " + _ocr_install["msg"])
        events.put(("ocr_status", 0, dict(_ocr_install)))
    threading.Thread(target=work, daemon=True).start()


class Ocr:
    """OCR: Tesseract (если установлен, читает и русский) → RapidOCR (pip, без админа) →
    иначе тихий откат к vision-режиму (скриншот модели — медленно и режется модерацией)."""
    langs_default = "eng"   # чат только на английском (русский был лишь для теста)

    def __init__(self):
        self.ok = None
        self.engine = ""   # "tesseract" | "rapid"
        self.reason = ""   # что именно не найдено, чтобы подсказать пользователю
        self.langs = None  # какие языки реально установлены
        self._lock = threading.Lock()

    def reset(self):
        self.ok = None
        self.engine = ""

    def available(self):
        if self.ok is None:
            pref = str(load_cfg().get("ocr_engine", "auto")).lower()
            # RapidOCR первым: на твоих скриншотах Chaturbate/StripChat/CamSoda он читает
            # заметно чище Tesseract (меньше «мусора» от иконок и эмодзи)
            if pref in ("auto", "rapid") and rapid.installed():
                self.engine, self.ok = "rapid", True
                # прогрев моделей в фоне, чтобы первый снимок не ждал загрузку ~1-2 с
                threading.Thread(target=lambda: _safe(rapid.get), daemon=True).start()
            elif pref in ("auto", "tesseract") and self._tess_available():
                self.engine, self.ok = "tesseract", True
            else:
                self.ok = False
                self.reason = (self.reason or "OCR не найден") + "; RapidOCR не установлен"
        return self.ok

    def name(self):
        return {"tesseract": "Tesseract", "rapid": "RapidOCR"}.get(self.engine, "нет")

    def usable_langs(self, wanted):
        """Раньше при отсутствии rus.traineddata каждый вызов «rus+eng» падал, и бот
        молча уходил в дорогой vision-режим. Теперь берём только установленные языки."""
        if not self.langs:
            return wanted
        ok = [l for l in wanted.split("+") if l in self.langs]
        return "+".join(ok) or ("eng" if "eng" in self.langs else wanted)

    def _tess_available(self):
        if getattr(self, "_tess", None) is not None:
            return self._tess
        self._tess = self._tess_check()
        return self._tess

    def _tess_check(self):
        if True:
            with self._lock:
                if True:
                    try:
                        import pytesseract  # noqa: F401
                    except ImportError:
                        self.ok, self.reason = False, "не установлен модуль pytesseract"
                        return self.ok
                    try:
                        from PIL import Image  # noqa: F401
                    except ImportError:
                        self.ok, self.reason = False, "не установлена библиотека Pillow"
                        return self.ok
                    path = find_tesseract()
                    if not path:
                        self.ok, self.reason = False, "tesseract.exe не найден (не установлен или не в PATH)"
                        return self.ok
                    try:
                        import pytesseract
                        use_local_tessdata()
                        pytesseract.pytesseract.tesseract_cmd = path
                        pytesseract.image_to_string(Image.new("RGB", (8, 8)), lang="eng")
                        self.ok = True
                        try:
                            self.langs = set(pytesseract.get_languages(config=""))
                        except Exception:
                            self.langs = None
                        if self.langs is not None and "eng" not in self.langs:
                            print("[ocr] у Tesseract нет английского языка — запусти setup_ocr.bat")
                    except Exception as e:
                        s = str(e)
                        if "language data" in s:
                            self.reason = "нет языковых данных Tesseract (eng.traineddata)"
                        else:
                            self.reason = f"tesseract не запускается: {s[:120]}"
                        self.ok = False
        ok, self.ok = self.ok, None   # итог «доступен ли OCR вообще» решает available()
        return bool(ok)

    def text(self, img, langs=None):
        """Просто распознанный текст (без разметки, кто писал)."""
        return self.read(img, langs)["plain"]

    def read(self, img, langs=None):
        """Распознаём текст ВМЕСТЕ с координатами строк и размечаем, кто что написал.

        Раньше модель получала «сплошной» текст и не знала, где его сообщения,
        а где твои: он пишет «naughty little bunny» (про тебя) — а бот отвечал
        ЕМУ «you're such a dirty little bunny». Теперь каждая реплика помечена:
          HIM: ...   — его сообщение (пузырь слева / чужой ник)
          ME: ...    — твоё (пузырь справа / твой ник из my_name)
          TIP: ...   — чаевые («tipped 111 tokens»)
        Возвращает {"plain", "transcript", "letters", "two_sides"}.
        """
        cfg = load_cfg()
        empty = {"plain": "", "transcript": "", "letters": 0, "two_sides": False}
        if self.engine == "rapid":
            try:
                lines, width, height = rapid.lines(img)
            except Exception as e:
                print(f"[ocr] RapidOCR: ошибка распознавания: {type(e).__name__}: {e}")
                return empty
            mode = str(cfg.get("ocr_cyrillic", "auto")).lower()
            if mode != "off" and (getattr(rapid, "last_blank", 0) or mode == "always") and cyr_ready():
                try:
                    lines = cyr_fix(img, lines)
                except Exception as e:
                    print(f"[ocr] русские строки не дочитались: {type(e).__name__}: {e}")
            memory.page_bg = _page_bg(img)
            res = _finish_ocr(lines, width, cfg, height, img.size[0])
            try:
                who = _emoji_tail(img, lines, res.get("_kept") or [], res.get("_cut"), width, height)
            except Exception as e:
                who = None
                print(f"[ocr] эмодзи внизу: {type(e).__name__}: {e}")
            if who and res["transcript"]:
                res["transcript"] += f"\n{who}: (эмодзи)"
                print(f"[ocr] внизу сообщение без текста (эмодзи/стикер) — {'твоё' if who == 'ME' else 'его'}")
            return res
        import pytesseract
        path = find_tesseract()
        if path:
            pytesseract.pytesseract.tesseract_cmd = path
        im = preprocess_for_ocr(img)
        cfg = load_cfg()
        langs = self.usable_langs(langs or cfg.get("ocr_langs", self.langs_default))
        psm = int(cfg.get("ocr_psm", 6))
        tcfg = f"--oem 1 --psm {psm} -c preserve_interword_spaces=1"
        empty = {"plain": "", "transcript": "", "letters": 0, "two_sides": False}
        try:
            lines = _ocr_lines(pytesseract, im, langs, tcfg)
            raw = "\n".join(l["text"] for l in lines)
            # rus+eng одновременно — главный источник «левых» символов: в английских
            # словах появляются п, л, у, о… Если чат по факту английский —
            # перечитываем только с eng (второй проход ~50–150 мс), и наоборот.
            parts = set(langs.split("+"))
            if {"rus", "eng"} <= parts and cfg.get("ocr_single_lang_pass", True):
                nl, nc = len(_LAT.findall(raw)), len(_CYR.findall(raw))
                if nl + nc >= 15:
                    if nc <= 0.08 * (nl + nc):
                        lines = _ocr_lines(pytesseract, im, "eng", tcfg)
                    elif nl <= 0.08 * (nl + nc):
                        lines = _ocr_lines(pytesseract, im, "rus", tcfg)
        except Exception as e:
            print(f"[ocr] ошибка распознавания: {e}")
            return empty
        return _finish_ocr(lines, im.width, cfg, im.height, img.size[0])


def _safe(fn):
    try:
        fn()
    except Exception as e:
        print(f"[ocr] {type(e).__name__}: {e}")


# --- элементы интерфейса сайтов, которые OCR видит вместе с перепиской ---
# Chaturbate: вкладки «CHAT MESSAGES USERS (52)», «Send a message...», значок LOVENSE.
# StripChat: «Приватное сообщение…», «Медиа / 2 фото», время «10:23 ✓✓», значок перевода «文A».
# CamSoda: розовая шапка с ником, «Type your message».
# BongaCams (белая): «Введите текст», разделитель «Сегодня»; даты «7 декабря 2026 г.», «2 дня назад», «чт 9:16pm».
_MONTHS = (r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря|"
           r"jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)")
_UI_LINE = re.compile(
    r"^(?:(?:chat|messages|users(?:\s*\(\d+\))?)\s*)+$|send a message|\b\w{0,2}ype\s+(?:your|a)\s+messag|write a message|"
    r"private message|приватное сообщение|введите текст|напишите сообщение|^media$|^медиа$|"
    r"^\d+\s*(?:фото|photos?|φ\S*)$|is typing|печатает|scroll\s+to\s+\w{0,2}ottom|^\W*new messages?\W*$|"
    r"^(?:сегодня|вчера|today|yesterday)$|автоперевод|auto[- ]?translat|show original|показать оригинал|"
    r"^(?:отправлено|доставлено|прочитано|просмотрено|sent|delivered|seen|read)\s*[:·•]?\s*"
    r"(?:\d+\s*[^\W\d_]{0,6}\.?|just now|только что|\d{1,2}[:.]\d{2})?\s*(?:назад|ago)?$|"
    r"^\d+\s*(?:минут[уы]?|час(?:а|ов)?|дн(?:я|ей)|день|недел[юиь]|месяц(?:а|ев)?|"
    r"mins?|minutes?|hours?|days?|weeks?)\s*(?:назад|ago)$|"
    r"^\d{1,2}\s+" + _MONTHS + r"(?:\s+\d{4})?(?:\s*г\.?)?$|^" + _MONTHS + r"\s+\d{1,2}(?:,?\s+\d{4})?$|"
    r"^(?:пн|вт|ср|чт|пт|сб|вс|mon|tue|wed|thu|fri|sat|sun)\.?$",
    re.I)
# поле ввода внизу чата: «Написать @Goonsquad695» (Fansly), «Message @user», «Reply to …». RapidOCR кириллицу
# не читает: «Написать» превращается в «Hanucab» — и строка-заглушка становилась «его последним сообщением»
_COMPOSER = re.compile(r"^\s*(?:написать|напишите|напиши|ответить|сообщение|message|reply|write|send|type|"
                       r"hanuca\w*|hanw\w*|hanmc\w*|otbet\w*)\b[^.!?]{0,20}@[\w.\-]+\s*$|"
                       r"^\s*(?:send|type|write)\s+(?:a\s+)?(?:message|reply)\b|^\s*@[\w.\-]+\s*$", re.I)
# то же, но по положению: в самом низу области «слово @ник» — это поле ввода, как бы OCR ни исказил слово
_COMPOSER_LOW = re.compile(r"^\s*\S{1,14}\s+@[\w.\-]{3,}\s*$")
_TIME_TOKEN = re.compile(r"\b\d{1,2}[:.]\d{2}(?:\s*[ap]m)?\s*[√✓✔/\\vV]*|"
                         # OCR путает «:» с «-», а 8/0/5 с S/O/s: «12-58 PM», «12:5S PM» (с AM/PM — это точно время)
                         r"\b\d{1,2}\s?[:.\-]\s?[0-5OoSsIl][\dOoSsIlB]\s?[AaPp]\.?\s?[Mm]\b\.?\s*[√✓✔/\\vV]*|"
                         # двоеточие потерялось: «1258 PM√»
                         r"\b(?:1[0-2]|0?[1-9])[0-5]\d\s?[AaPp]\.?\s?[Mm]\b\.?\s*[√✓✔/\\vV]*", re.I)
_ICON_TOKEN = re.compile(r"^(?:[XxVvJjSs×←→⋯…✓✔√/\\|]|XA|FA|fA|文A|0X|OX|O|AA|aA|Aa|LOVENSE)$")
_CHAT_WORDS = {"hi", "hey", "hii", "hiii", "yo", "ok", "okay", "ty", "thx", "mm", "mmm", "mmmm", "omg", "lol", "yes",
               "no", "yep", "nope", "bb", "babe", "baby", "wow", "u", "hello", "sup", "hru", "wyd", "nice", "cute",
               "hot", "sexy", "please", "pls", "plz", "why", "what", "where", "when", "how", "who", "love", "kiss"}
_USERNAME = re.compile(r"^[A-Za-z0-9_.\-]{3,30}$")


def _clean_line_text(t):
    t = _TIME_TOKEN.sub(" ", t)
    toks = [w for w in t.split() if not _ICON_TOKEN.match(w)]
    return " ".join(toks).strip(" .,;:-|")


def _is_emoji_junk(t, score):
    """Ряд эмодзи OCR читает как «coo.», «Zara», «eo®»: короткие «слова» с низкой уверенностью."""
    words = re.findall(r"[A-Za-z]+", t)
    if any(w.lower() in _CHAT_WORDS or w.lower().startswith("m" * 3) for w in words):
        return False
    if score is not None and score >= 0.85:
        return False
    return len(words) <= 2 and all(len(w) <= 4 for w in words)


_CAMEL_IN = re.compile(r"[a-z][A-Z]")


def cyr_as_latin(t):
    """«NpuBeT KpacoTkKa», «OYeHb XoYy» — русский текст, прочитанный английской моделью OCR
    (Tesseract без rus). Такой мусор только путает модель: строку убираем, её прочитает сама модель
    со снимка. Признак — заглавные буквы посреди слов в нескольких словах строки."""
    if _CYR.search(t):
        return False
    t = re.sub(r"^\s*[\w.\-]{3,}\s*:\s*", "", t)         # «BigDickDaddy: hi» — ник в начале строки не в счёт
    ws = re.findall(r"[A-Za-z]{3,}", t)
    weird = [w for w in ws if _CAMEL_IN.search(w)]
    # «iPhone», «McDonalds», «YouTube» — один перепад регистра; у мусора их по 2+ в слове («NpuBeT», «xKelWb»)
    strong = any(len(_CAMEL_IN.findall(w)) >= 2 for w in weird)
    return bool(ws) and strong and (len(weird) * 2 >= len(ws) or len(weird) >= 3)


_COMPOSER_TEXT = re.compile(r"\b\w{0,2}ype\s+(?:your|a)\s+messag|\b\w{0,2}ype\s+something\b|send\s+a\s+message|"
                            r"write\s+a\s+message|"
                            r"приватное сообщение|введите текст|напишите сообщение", re.I)


# дата под пузырём (Fansly: «17 мар., 12:43» → OCR «17 map., 12:43», «26 Ma, 13:06»; «Mar 17, 12:43»)
_DATE_STAMP = re.compile(r"^\s*(?:\d{1,2}\s+[^\W\d_]{1,6}\.?|[^\W\d_]{3,9}\.?\s+\d{1,2})(?:\s+\d{4})?,?\s+"
                         r"\d{1,2}[:.]\d{2}(?:\s*[AaPp]\.?\s?[Mm]\.?)?\s*[√✓✔/]*\s*$")


def _composer_top(lines, H):
    """Верх поля ввода чата (в нижней части снимка) или None. Всё, что ниже, — уже не переписка:
    выделение захватило страницу под окном лички («Stream Quality», «HD 720»…), и эти строки
    становились «твоими сообщениями» → бот думал, что он молчит."""
    top = None
    for l in lines:
        if l["top"] < 0.35 * H:
            continue
        t = _clean_line_text(clean_ocr_text(l["text"]))
        if _COMPOSER_TEXT.search(t) or _COMPOSER.search(t) or (l["top"] > 0.75 * H and _COMPOSER_LOW.match(t)):
            top = l["top"] if top is None else min(top, l["top"])
    return top


def _finish_ocr(lines, width, cfg, height=None, real_w=None):
    H = max(height or max([l["bottom"] for l in lines] + [1]), 1)
    member = ""
    kept = []
    cut = _composer_top(lines, H)
    # первый разделитель дат («Today», «Сегодня») в верхней части: выше него — шапка лички (теги вроде
    # «fishnets stripper», «Online») или старая переписка. Их показываем модели, но не считаем ни его,
    # ни твоими — иначе теги становились «твоими сообщениями»
    seps = [l["top"] for l in lines if l["top"] < 0.6 * H and
            re.fullmatch(r"\s*(?:сегодня|вчера|today|yesterday)\s*", _clean_line_text(clean_ocr_text(l["text"])), re.I)]
    sep = min(seps) if seps else None
    first_top = min((l["top"] for l in lines), default=0)
    for l in lines:
        raw = l["text"]
        if cut is not None and l["top"] >= cut - 2:
            continue           # поле ввода и всё под ним
        if sep is not None and l["bottom"] <= sep + 2:
            l = dict(l, pre=True)
        t = _clean_line_text(clean_ocr_text(raw))
        if _DATE_STAMP.match(raw):
            continue           # дата/время под сообщением — не текст и не продолжение пузыря
        top_zone = l["top"] < 0.09 * H and not _NICK_LINE.match(t)   # «nick : hi» сверху общего чата — сообщение
        if top_zone:
            # шапка лички: ник мембера рядом с аватаркой/крестиком. Tesseract склеивает ник
            # с иконками («€s spreadthem3», «= kizama B2@ax») — узнаём шапку по этому мусору.
            if re.search(r"\b(?:chat|messages|users)\b", raw, re.I):
                continue
            words = raw.split()
            toks = [w for w in words if not _ICON_TOKEN.match(w) and not _TIME_TOKEN.fullmatch(w)]
            junk = [w for w in toks if not re.fullmatch(r"[A-Za-z0-9_.'’!?,\-]+", w) or len(w) <= 2]
            names = [w for w in toks if _USERNAME.match(w) and w.lower() not in _CHAT_WORDS
                     and not w.isupper() and (re.search(r"[\d_]", w) or len(w) >= 6
                                              or (l["top"] <= first_top + 2 and _short_name(w)))]
            if names and len(toks) <= 4 and (len(toks) == 1 or junk or len(words) > len(toks)
                                              or re.search(r"[\d_]", names[0])):
                member = member or max(names, key=len)
                continue
        if not t or len(re.findall(r"[^\W_]", t)) < 2 or _UI_LINE.search(t) or _COMPOSER.search(t):
            continue
        if l["top"] > 0.75 * H and _COMPOSER_LOW.match(t):
            continue
        if l["top"] > 0.86 * H and re.fullmatch(r"[A-Za-zА-Яа-яЁё]{1,5}[.…]*", t.strip()):
            continue    # одно короткое слово у самого низа — обрывок поля ввода («Han» из «Написать»)
        # разделитель по центру («7 декабря 2026 г.», «чт 9:16pm», «Сегодня»): кириллицу RapidOCR не читает,
        # и от даты оставалось «7 2026» / «4T» — бот считал это твоим сообщением. Сообщения прижаты к краям.
        W_ = max(width, 1)
        cx, wf = (l["left"] + l["right"]) / 2 / W_, (l["right"] - l["left"]) / W_
        prev = kept[-1] if kept else None
        lh = max(l["bottom"] - l["top"], 8)
        continues = bool(prev) and abs(l["left"] - prev["left"]) <= 0.03 * W_ + 4 and \
            -lh < l["top"] - prev["bottom"] < 0.6 * lh   # строка того же пузыря: та же левая граница, вплотную
        if (abs(cx - 0.5) < 0.1 and wf < 0.45 and l["left"] / W_ > 0.15 and l["right"] / W_ < 0.85
                and not continues and not _TIP_RE.search(t) and len(re.findall(r"[A-Za-zА-Яа-яЁё]", t)) < 12):
            continue
        if _is_emoji_junk(t, l.get("score")) or cyr_as_latin(t):
            continue
        l = dict(l, text=t)
        kept.append(l)
    plain = "\n".join(l["text"] for l in kept)
    transcript, two_sides = label_speakers(kept, width, cfg)
    return {"me_sure": _me_sure(kept, width, two_sides, cfg, width / max(real_w or width, 1)), "plain": plain, "transcript": transcript, "member": member, "_kept": kept, "_cut": cut,
            "letters": len(re.findall(r"[^\W\d_]", plain)), "two_sides": two_sides}


def _me_sure(lines, width, two_sides, cfg, k=1.0):
    """Точно ли строки «ME» — твои? На мелком снимке (одно сообщение) сдвиг текста ничего не значит: его сообщение
    становилось «твоим», и бот решал, что он молчит. Доказательства: ты это отправляла через бота, видны обе
    стороны чата, или снимок широкий и пузырь прижат вправо."""
    if str(cfg.get("my_side", "auto")).lower() in ("left", "right", "none"):
        return True
    todo = [l for l in lines if l.get("who") == "ME" and not l.get("nick") and not memory.is_mine(l["text"])
            and not _ME_PREFIX.match(l["text"])]
    if not todo:
        return True
    his = [l for l in lines if l.get("who") == "HIM"]
    if two_sides and his:
        if len(lines) > 3:
            return True
        # 2–3 строки: это может быть один пузырь в две строки. Две стороны — только если пузыри разнесены и вбок, и вниз
        h = max(sorted(l["bottom"] - l["top"] for l in lines)[len(lines) // 2], 6)
        if all(any(m["left"] - q["left"] > 2.8 * h and (m["top"] - q["bottom"] > 0.6 * h or q["top"] - m["bottom"] > 0.6 * h)
                   for q in his) for m in todo):
            return True
    # k — во сколько раз снимок увеличен для распознавания: пороги — в настоящих пикселях экрана
    return width / k >= 360 and all(l["left"] / k >= max(110, 0.3 * width / k) for l in todo)


def _page_bg(img):
    """Фон чата — самый частый цвет снимка (грубо, по каждому 4-му пикселю)."""
    try:
        import numpy as np
        a = np.frombuffer(bytes(img.rgb), dtype=np.uint8).reshape(img.size[1], img.size[0], 3)
        q = (a[::4, ::4] // 8).reshape(-1, 3)
        vals, cnt = np.unique(q, axis=0, return_counts=True)
        return tuple(int(x) * 8 + 4 for x in vals[cnt.argmax()])
    except Exception:
        return None


_SHORT_STOP = {"love", "baby", "babe", "sexy", "nice", "cute", "wow", "hello", "sure", "what", "when", "where",
               "who", "how", "why", "good", "great", "yeah", "yep", "nope", "maybe", "hmm", "haha", "lmao", "damn",
               "fuck", "shit", "back", "chat", "home", "menu", "send", "close", "media", "photo", "video", "online",
               "today", "now", "new", "all", "info", "help", "more", "tips", "tip", "token", "gold", "free"}


def _short_name(w):
    """Короткое имя в шапке лички (Fansly: «Mike», «Alex»): с заглавной, 3–5 букв, не обычное слово."""
    lw = w.lower()
    return bool(re.fullmatch(r"[A-Z][a-z]{2,4}", w)) and lw not in _CHAT_WORDS and lw not in _SHORT_STOP \
        and lw not in _EN_WORDS and lw not in _NICK_STOP


def _emoji_tail(img, lines, kept, cut, W, H):
    """Последнее сообщение — одни эмодзи («🐰💗💗»): OCR его не видит, и бот думал, что последним писал он.
    Ищем ниже последней строки текста пузырь без текста: плотное цветное пятно у правого (твоё) или левого
    (его) края, цветом как пузыри этой стороны. Не уверены — ничего не добавляем. → "ME" / "HIM" / None"""
    msgs = [l for l in kept if l.get("who") in ("ME", "HIM")]
    if not msgs:
        return None
    import numpy as np
    from PIL import Image
    hs = sorted(l["bottom"] - l["top"] for l in kept)
    lh = max(hs[len(hs) // 2], 8)
    y0 = int(max(l["bottom"] for l in kept) + 0.6 * lh)
    y1 = int((cut if cut else H) - 3)
    if y1 - y0 < 16:
        return None
    a = np.asarray(Image.frombytes("RGB", img.size, img.rgb), dtype=np.int16)
    bg = np.array(getattr(memory, "page_bg", None) or _page_bg(img), dtype=np.int16)   # фон чата
    reg = a[y0:y1]
    diff = np.abs(reg - bg).sum(axis=2) > 45
    for l in lines:                                        # любой текст (время, значки, подписи) — не пузырь
        t0, t1 = int(l["top"]) - 4 - y0, int(l["bottom"]) + 4 - y0
        if t1 > 0 and t0 < diff.shape[0]:
            diff[max(t0, 0):max(t1, 0), max(int(l["left"]) - 4, 0):int(l["right"]) + 4] = False
    rows = diff.sum(axis=1)
    runs, start = [], None
    for i, v in enumerate(list(rows) + [0]):
        if v >= 20 and start is None:
            start = i
        elif v < 20 and start is not None:
            runs.append((start, i))
            start = None
    for r0, r1 in reversed(runs):                          # самое нижнее пятно — последнее сообщение
        h = r1 - r0
        if not 16 <= h <= 6 * lh:
            continue
        cols = np.where(diff[r0:r1].sum(axis=0) >= 0.4 * h)[0]
        if not len(cols):
            continue
        # самый широкий сплошной кусок (полоса прокрутки у края, значки рядом — отдельно)
        groups, g = [], [int(cols[0])]
        for c in cols[1:]:
            if c - g[-1] <= 2:
                g.append(int(c))
            else:
                groups.append(g)
                g = [int(c)]
        groups.append(g)
        best = max(groups, key=len)
        left, right = best[0], best[-1]
        w = right - left
        if not 30 <= w <= 0.8 * W or diff[r0:r1, left:right + 1].mean() < 0.55:
            continue
        if left > 0.45 * W and right > 0.75 * W:
            side = "ME"
        elif left < 0.25 * W and right < 0.6 * W:
            side = "HIM"
        else:
            continue
        blob = reg[r0:r1, left:right + 1][diff[r0:r1, left:right + 1]]
        col = tuple(int(x) for x in np.median(blob, axis=0))
        # внутри пузыря должны быть цветные эмодзи; серые точки «печатает…» — не сообщение
        box = reg[r0:r1, left:right + 1]
        colorful = (np.abs(box - np.array(col)).sum(axis=2) > 80) & ((box.max(axis=2) - box.min(axis=2)) > 60)
        if colorful.mean() < 0.015:
            continue

        def near(c, ref, lim=60):
            return ref is not None and sum(abs(c[k] - ref[k]) for k in range(3)) < lim
        same = [l.get("bg") for l in msgs if l["who"] == side and l.get("bg")]
        other = [l.get("bg") for l in msgs if l["who"] != side and l.get("bg")]
        if same:
            ok = any(near(col, c) for c in same)
        elif side == "ME":
            ok = memory.bubble_says_mine(col) or (bool(other) and not any(near(col, c) for c in other))
        else:
            ok = False                                     # его пузырей с текстом нет — не гадаем
        return side if ok else None
    return None


def _ocr_lines(pytesseract, im, lang, tcfg):
    """Строки текста с координатами (из image_to_data)."""
    d = pytesseract.image_to_data(im, lang=lang, config=tcfg,
                                  output_type=pytesseract.Output.DICT)
    rows = {}
    for i, w in enumerate(d["text"]):
        if not str(w).strip():
            continue
        try:
            if float(d["conf"][i]) < 0:
                continue
        except (TypeError, ValueError):
            pass
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        l, t, wd, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        r = rows.setdefault(key, {"words": [], "left": l, "right": l + wd, "top": t, "bottom": t + h})
        r["words"].append((l, w, wd, h))
        r["left"], r["right"] = min(r["left"], l), max(r["right"], l + wd)
        r["top"], r["bottom"] = min(r["top"], t), max(r["bottom"], t + h)
    out = []
    for r in rows.values():
        ws = sorted(r["words"])
        # буква с аватарки («S» в кружке слева от пузыря) — отдельное короткое
        # «слово», далеко отстоящее от текста: выкидываем, чтобы не портило фразу
        while len(ws) > 1 and len(ws[0][1].strip()) <= 2 and ws[1][0] - (ws[0][0] + ws[0][2]) > 1.5 * ws[0][3]:
            ws = ws[1:]
        while len(ws) > 1 and len(ws[-1][1].strip()) <= 2 and ws[-1][0] - (ws[-2][0] + ws[-2][2]) > 1.5 * ws[-1][3]:
            ws = ws[:-1]
        if not ws:
            continue
        r["left"] = ws[0][0]
        r["right"] = ws[-1][0] + ws[-1][2]
        r["text"] = " ".join(w for _, w, _, _ in ws)
        del r["words"]
        out.append(r)
    out.sort(key=lambda r: (r["top"], r["left"]))
    return out


_TIP_RE = re.compile(r"\btip(?:ped|s)?\b.{0,20}\d|\d+\s*(?:tokens?|tks?|tk|токен(?:а|ов)?)(?![\w])|чаевы[ех]|"
                     # Lovense: «2 c. от boomdiggy87» (2 секунды от …; OCR читает «2 c. oT»), «short vibe 10 sec»,
                     # «tipped for Hardest»; Fansly: чаевые «$7 meow»
                     r"^\s*\d{1,3}\s*[cсCС]\.\s*[oоOО][tтTТ]\s+\S|\b(?:low|short|medium|long|hard(?:est)?|ultra)\s+"
                     r"vibe\b.{0,12}\d+\s*sec|\btipped\s+for\b|^\s*\$\s?\d+(?:[.,]\d{1,2})?(?:\s|$)", re.I)
# системные строки сайта — не его и не твои: конец привата, «has paid 244 tokens to end the private show early»
# явные чаевые (а не цена в чьём-то сообщении: «…on cam, 200 tks and i push it deeper»)
_TIP_STRONG = re.compile(r"\btip(?:ped|s)?\b|^\s*\$\s?\d|\bvibe\b|^\s*\d{1,3}\s*[cсCС]\.\s*[oоOО][tтTТ]\s|\bsent\b|"
                         r"\bgave\b|чаевы", re.I)
# (просто «333 tks» строкой — НЕ всегда чаевые: это может быть вторая строка твоего сообщения
#  «…for extra / 333 tks» — такую строку проверяет _tip_in_message)
_SYS_RE = re.compile(r"\bprivate show (?:has )?(?:finished|ended|started|began|is starting)|\bhas paid \d+|"
                     r"tokens? to end the private|\b(?:private|spy|group) show request\b", re.I)
_ME_PREFIX = re.compile(r"^\s*(?:you|me|я|вы)\s*[:>]", re.I)


def _avatar_layout(lines):
    """Личка, где ВСЕ пузыри слева (CamSoda): твои прижаты к краю, его — правее, после аватарки.
    Узнаём по самим строкам, а не по ширине выделения: раньше хватало захватить 40 px пустого места
    слева от окна, и все сообщения «уезжали вправо» — становились твоими («он молчит», хотя писал он).
    Возвращает функцию строка → "ME"/"HIM"/None или None, если раскладка не такая."""
    msg = [l for l in lines if l.get("who") in ("R", "L") and len(re.findall(r"[^\W\d_]", l["text"])) >= 4]
    if len(msg) < 2:
        return None
    hs = sorted(max(l["bottom"] - l["top"], 6) for l in msg)
    h = hs[len(hs) // 2]
    tol = max(4.0, 0.4 * h)
    x0 = min(l["left"] for l in msg)
    A = [l for l in msg if l["left"] <= x0 + tol]
    # отступ аватарки на CamSoda — 1.6–1.8 высоты строки (замерено на её снимках при 100–150 %);
    # «он слева, ты справа» (StripChat, Fansly, Chaturbate) — от 3.1 и больше
    cand = sorted(l["left"] for l in msg if x0 + 1.2 * h < l["left"] <= x0 + 2.4 * h)
    if not cand:
        return None
    xb = max(cand, key=lambda v: sum(1 for c in cand if abs(c - v) <= tol))
    B = [l for l in msg if abs(l["left"] - xb) <= tol]
    if not A or not B or max(len(re.findall(r"[^\W\d_]", l["text"])) for l in A + B) < 6:
        return None
    first = min(l["top"] for l in A + B)
    # справа от колонок есть настоящие пузыри (ниже шапки) — это обычная раскладка «он слева, ты справа»
    far = [l for l in msg if l["left"] > xb + tol + h and l["top"] > first
           and len(re.findall(r"[^\W\d_]", l["text"])) >= 6]
    if far:
        return None

    def bubbles(col):          # самая правая граница каждого пузыря
        out, cur = [], None
        for l in sorted(col, key=lambda q: q["top"]):
            if cur and l["top"] - cur["bottom"] < 0.9 * h:
                cur["right"], cur["bottom"] = max(cur["right"], l["right"]), l["bottom"]
            else:
                cur = {"right": l["right"], "bottom": l["bottom"]}
                out.append(cur)
        return [b["right"] for b in out]
    ra, rb = bubbles(A), bubbles(B)
    # пузыри «прижаты вправо» (у всех одна правая граница) — это твои пузыри разной ширины на
    # StripChat/Chaturbate, а не две колонки слева
    if max(ra + rb) - min(ra + rb) <= 2 * tol:
        return None

    def side(l):
        if l["left"] <= x0 + tol:
            return "ME"
        if abs(l["left"] - xb) <= tol:
            return "HIM"
        return None
    return side


def _msg_geometry(lines):
    msg = [l for l in lines if l.get("who") in ("R", "L") and len(re.findall(r"[^\W\d_]", l["text"])) >= 4]
    if not msg:
        return None
    hs = sorted(max(l["bottom"] - l["top"], 6) for l in msg)
    h = hs[len(hs) // 2]
    return msg, h, max(4.0, 0.4 * h), min(l["left"] for l in msg)


def _group_bubbles(msg, h, tol):
    out = []
    for l in sorted(msg, key=lambda q: q["top"]):
        b = out[-1] if out else None
        if b and abs(l["left"] - b["left"]) <= tol and l["top"] - b["bottom"] < 0.9 * h:
            b["right"], b["bottom"] = max(b["right"], l["right"]), l["bottom"]
        else:
            out.append({"left": l["left"], "right": l["right"], "top": l["top"], "bottom": l["bottom"]})
    return out


def _column_layout(lines):
    """«Он слева, ты справа» (StripChat, Chaturbate, Fansly) — по взаимному положению пузырей, а не по ширине
    выделения: пустое место вокруг чата в выделении больше не переворачивает стороны.
    Возвращает функцию строка → "L"/"R"/None или None, если по строкам не понять."""
    g = _msg_geometry(lines)
    if not g:
        return None
    msg, h, tol, x0 = g
    bub = _group_bubbles(msg, h, tol)
    rights = [b["right"] for b in bub]
    lefts = [b["left"] for b in bub]
    # только пузыри, прижатые вправо: одна правая граница, разная ширина — это твои (его не видно)
    if len(bub) >= 2 and max(rights) - min(rights) <= 2 * tol and max(lefts) - min(lefts) > 3 * tol:
        return lambda l: "R"
    left_col = [b for b in bub if b["left"] <= x0 + tol]
    far = [b for b in bub if b["left"] > x0 + 2.8 * h]
    if left_col and far:
        return lambda l: "L" if l["left"] <= x0 + tol else "R" if l["left"] > x0 + 2.8 * h else None
    # одна колонка с общей левой границей — неоднозначно: так выглядят и его сообщения, и твои длинные
    # (на всю ширину пузыря). Тут решает положение на экране и цвет пузыря, как раньше
    return None


def label_speakers(lines, width, cfg):
    """Размечаем строки: HIM / ME / TIP. Соседние строки одного пузыря склеиваем.

    Раскладка лички на твоих сайтах (проверено на твоих скриншотах):
      • Chaturbate, StripChat — твои пузыри СПРАВА, его — слева у аватарки.
        Значит всё, что справа, — твоё, даже если его сообщений на снимке нет
        (раньше в таком случае бот думал, что последнее сообщение — его, и «отвечал» ему).
      • CamSoda — все сообщения слева, но у его сообщений слева аватарка, а твои
        прижаты к краю без аватарки: две «колонки» слева → крайняя левая твоя.
      • BongaCams (белая) — его сообщения слева с аватаркой, как на CamSoda.
      • Плюс то, что ты уже отправляла (бот помнит) и что ты отметила кнопкой «это моё».
    """
    me = str(cfg.get("my_name", "")).strip().lower()
    my_side = str(cfg.get("my_side", "auto")).lower()   # auto | right | left | none
    W = max(width, 1)
    for i, l in enumerate(lines):
        lx = l["left"] / W
        t = l["text"]
        if _SYS_RE.search(t):
            l["who"] = ""
        elif _TIP_RE.search(t) and (_TIP_STRONG.search(t) or not _tip_in_message(lines, i, W)):
            l["who"] = "TIP"
        elif (me and t.lower().startswith(me)) or _ME_PREFIX.match(t) or memory.is_mine(t):
            l["who"] = "ME"
        elif l.get("pre"):
            l["who"] = ""          # над «Today»: шапка/теги/старое — без стороны
        elif lx >= 0.28:
            l["who"] = "R"
        else:
            l["who"] = "L"
    av = _avatar_layout(lines) if my_side in ("auto", "") else None
    if av is None and my_side in ("auto", ""):
        col = _column_layout(lines)
        if col is not None:
            for l in lines:
                if l["who"] in ("R", "L"):
                    l["who"] = col(l) or l["who"]
    sides = {l["who"] for l in lines}
    two_sides = "R" in sides and "L" in sides
    if my_side == "none":
        for l in lines:
            if l["who"] in ("R", "L"):
                l["who"] = ""
    elif my_side == "left":
        for l in lines:
            if l["who"] in ("R", "L"):
                l["who"] = "ME" if l["who"] == "L" else "HIM"
    elif av is not None:
        first = min((l["top"] for l in lines if l["who"] in ("R", "L") and av(l)), default=0)
        for l in lines:
            if l["who"] not in ("R", "L"):
                continue
            w = av(l)
            if w:
                l["who"] = w
            elif l["top"] < first:
                l["who"] = ""          # шапка лички над перепиской (теги, «Online») — ни его, ни твоё
            else:
                l["who"] = ""          # время/значки между пузырями — не сообщение
        two_sides = True
        memory.learn_bubbles(lines)
    else:
        # CamSoda: справа ничего нет, а слева две колонки (без аватарки / после аватарки)
        left = sorted(l["left"] for l in lines if l["who"] == "L" and len(l["text"]) >= 4)
        split = None
        if "R" not in sides and len(left) >= 2:
            gaps = [(left[k + 1] - left[k], k) for k in range(len(left) - 1)]
            gap, k = max(gaps)
            if gap >= max(12, 0.06 * W):
                split = (left[k] + left[k + 1]) / 2
                two_sides = True
        for l in lines:
            if l["who"] == "R":
                l["who"] = "ME"
            elif l["who"] == "L":
                l["who"] = "ME" if (split is not None and l["left"] < split) else "HIM"
        if two_sides:
            memory.learn_bubbles(lines)          # видны обе стороны — запоминаем цвета пузырей
        else:
            for l in lines:                      # одна колонка: узнаём твои пузыри по цвету
                if l["who"] == "HIM" and (memory.bubble_says_mine(l.get("bg"))
                                          or memory.bubble_says_mine(l.get("bg2"))):
                    l["who"] = "ME"
    _nick_pass(lines, cfg)
    # склейка строк одного пузыря: та же сторона и маленький зазор по вертикали
    msgs = []
    for l in lines:
        if l.get("who") == "DROP":
            continue
        h = max(l["bottom"] - l["top"], 1)
        prev = msgs[-1] if msgs else None
        if (prev and prev["who"] == l["who"] and l["who"] in ("HIM", "ME") and not l.get("nick")
                and l["top"] - prev["bottom"] < 0.9 * h):
            prev["text"] += " " + l["text"]
            prev["bottom"] = l["bottom"]
        else:
            msgs.append(dict(l))
    out = [(m["who"] + ": " if m["who"] else "") + m["text"] for m in msgs]
    return "\n".join(out), two_sides


def _tip_in_message(lines, i, W):
    """«200 tks» без «tipped» — это цена в сообщении, если строка — продолжение пузыря (та же левая
    граница вплотную под строкой сообщения) или сама похожа на фразу («…and i push it deeper»)."""
    l, t = lines[i], lines[i]["text"]
    if len(t.split()) >= 5 and re.search(r"\b(?:i|im|u|you|ur|my|me|if|and|when|then)\b", t, re.I):
        return True
    if l["left"] >= 0.3 * W and l.get("right", 0) >= 0.8 * W:
        return True                       # прижата вправо — твой пузырь (уведомления о чаевых слева или по центру)
    if i == 0:
        return False
    p = lines[i - 1]
    h = max(l["bottom"] - l["top"], 8)
    return (p.get("who") not in ("TIP", "") and abs(l["left"] - p["left"]) <= 0.03 * W + 4
            and -h < l["top"] - p["bottom"] < 0.6 * h and not _TIP_RE.search(p["text"]))


_NICK_LINE = re.compile(r"^\s*(?:\d{1,2}\s+)?([A-Za-z0-9_.\-]{3,24})\s?:\s*([^\s/].*)$")
_NICK_SPACED = re.compile(r"^\s*(?:\d{1,2}\s+)?[A-Za-z0-9_.\-]{3,24}\s:\s*\S")   # Fansly: «Thomasss2 : hi»
# общий чат StripChat: «ryokatsutoshi7 grat asssshole» — ник без двоеточия (логин с цифрой на конце или «_»)
_NICK_BARE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9.\-]{2,23}\d|[A-Za-z][A-Za-z0-9.\-]*_[A-Za-z0-9_.\-]*)\s+(\S.*)$")
# ник отдельной строкой над сообщением («boomdiggy87», «rconciatori28-e1b2ff5c») — подпись, а не сообщение
_NICK_ONLY = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_.\-]{3,40})\s*$")
_TRANSLATE_BTN = re.compile(r"^\s*[|I]?\s*Translate\b\s*|\s*[|I]?\s*\bTranslate\s*[|I]?\s*$")
_TIPPER = re.compile(r"^\s*(?:\d{1,2}\s+)?([A-Za-z0-9_.\-]{3,24})\s+tipped\b", re.I)
_TIPPED_HER = re.compile(r"\btipped\s+(?:you\s+)?(.{2,30}?)\s+\d+\s*(?:credits?|tokens?|tks?|tk)\b", re.I)


def _nick_pass(lines, cfg):
    """Чаты формата «ник: сообщение» (как «tundra11: Open your legs»): по стороне экрана не понять,
    кто пишет, и его строки становились «твоими» → бот думал, что он молчит. Ник, который чаевые
    кидал или похож на логин (цифры, _), — это он; твоё имя (из «X tipped <ты> 10 credits» или
    config «my_name») — это ты. Числа-мусор вокруг (время «16 … 18 … 20 24 30») убираем."""
    mine = my_nick_set(cfg)
    tippers = set()
    spaced = sum(1 for l in lines if _NICK_SPACED.match(l["text"]))
    colon = [m.group(1).lower() for m in (_NICK_LINE.match(l["text"]) for l in lines) if m]
    public = len(colon) >= 3 and len(set(colon)) >= 2     # общий чат «ник: текст» от разных людей

    def nick_of(t):
        m = _NICK_LINE.match(t)
        if m and len(re.findall(r"[^\W\d_]", m.group(2))) >= 1:
            return m
        m = _NICK_BARE.match(t)
        return m if m and len(re.findall(r"[^\W\d_]", m.group(2))) >= 2 else None
    for l in lines:
        l["text"] = _TRANSLATE_BTN.sub(" ", l["text"]).strip() or l["text"]   # кнопка «Translate» StripChat
        t = l["text"]
        m = _TIPPER.match(t)
        if m:
            tippers.add(m.group(1).lower())
        m = _TIPPED_HER.search(t)
        if m:
            mine.add(m.group(1).strip().lower())
        m = nick_of(t)
        if m and m.group(1).lower() not in mine and memory.is_mine(m.group(2)):
            # «rabbits-hole: no squirt from me babe…» — этот текст ты отправила через бота → это твой ник
            mine.add(m.group(1).lower())
            memory.add_nick(m.group(1))
    prev = None
    for l in lines:
        if l.get("who") == "TIP":
            prev = None
            continue
        t = l["text"]
        lone = _NICK_ONLY.match(t)
        if lone and re.search(r"[\d_]", lone.group(1)) and len(re.findall(r"[A-Za-z]", lone.group(1))) >= 3:
            l["who"] = ""                                # подпись-ник над сообщением, не сообщение
            prev = None
            continue
        m = nick_of(t)
        nick = m.group(1).lower() if m else ""
        if m and ignored_nick(nick, cfg):
            l["who"] = "DROP"                            # бот чата (ZerGo0_Bot) — его сообщения не читаем
            prev = l
            continue
        if m and (nick in tippers or nick in mine or re.search(r"[\d_]", nick)
                  or (spaced >= 2 and _NICK_SPACED.match(t)) or (public and l.get("who") != "ME" and _NICK_LINE.match(t))):
            l["who"] = "ME" if nick in mine else "HIM"
            l["text"] = _strip_num_noise(m.group(1) + ": " + m.group(2))
            l["nick"] = True                             # начало нового сообщения — не склеивать с прошлым
            prev = l
        elif prev is not None and abs(l["left"] - prev["left"]) < 60 and l["top"] - prev["bottom"] < \
                1.2 * max(prev["bottom"] - prev["top"], 8) and not memory.is_mine(t):
            l["who"] = prev["who"]                       # продолжение того же сообщения
            l["text"] = _strip_num_noise(l["text"])
            prev = l
        else:
            prev = None


def _strip_num_noise(t):
    """«Open your leg 18 thrust your hips 20 24 30» → «Open your leg | thrust your hips»: одиночные
    числа 1-2 цифры между словами — метки времени/значки сайта (если их 2+ в строке)."""
    nums = re.findall(r"(?:^|\s)\d{1,2}(?=\s|$)", t)
    if len(nums) < 2:
        return t
    t = re.sub(r"(?:\s+\d{1,2})+\s*$", "", t)
    if len(nums) >= 3:     # «…leg 18 thrust…» — метка между двумя сообщениями (а не «10 min»)
        t = re.sub(r"(?<=[A-Za-z?!.,])\s+\d{1,2}\s+(?=[A-Za-z])", " | ", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def parse_transcript(text):
    """[(who, text)] из размеченного текста; who = HIM / ME / TIP / ''."""
    out = []
    for ln in (text or "").splitlines():
        m = re.match(r"^(HIM|ME|TIP):\s*(.*)$", ln.strip())
        out.append((m.group(1), m.group(2)) if m else ("", ln.strip()))
    return [x for x in out if x[1]]


_JUNK_LINE = re.compile(r"^\W*(?:unread messages?|new messages?|new|video|photo|gif|sticker|voice message|непрочитанн\w+ сообщени\w+|"
                        r"новые сообщения|видео|фото|стикер)\W*$|^\W*(?:[\w.\-]{3,30}\s?:\s*)?is t\w{1,4}ing\W*$|"
                        # бот комнаты ZerGo0: «My toy is getting lonely. Anyone want to wake it up?» (OCR его коверкает)
                        r"^\W*[7ZzS2]er[GgC6][o0O][0oO]?\W*[_ ]?[BR][o0]t\b|\bwant to wake it|\btoy is \w{4,8} lonel|^\W*\*{4,}", re.I)
# строка чата Fansly со значками: «nick_a #60 $38|$13/mo 0 #4 $ : Love your nails»; на мелком снимке — «$ :So wet love»
_BADGE = re.compile(r"^\W*([A-Za-z][\w.\-]{2,29})\s*(?:#\d+\s*)?\$\s?\d+[^:]{0,40}?/\s*mo\b[^:]{0,16}(?::\s*(.*))?$", re.I)
_BADGE_ONLY = re.compile(r"^\W*(?:([A-Za-z][\w.\-]{2,29})\s*:?\s*)?(?:#\d+\s*)?\$\s?[\d.,]+[kK]?\s*[|Il/]\s*\$?\s?[\d.,]+\s*/\s*mo\b[\s$]*$", re.I)
_BADGE_CUT = re.compile(r"^\W*(?:#\d+\s*)?\$\s*:\s*(\S.*)$|^\W*#\d+\W*$")
_BADGE_TAIL = re.compile(r"\s+[A-Za-z][\w.\-]{2,29}\s*#\d+\s*\$\s?\d+.*$")
_BOT_TIP = re.compile(r"[7ZzS2]er[GgC6][o0O][0oO]?\W*[_ ]?[BR][o0]t\s*:?\s*@?([\w.\-]{3,30})\s+just tipped for\s*(.*)$", re.I)
_THANKS = re.compile(r"^(.{3,70}?)!?\s*Thank you so much\W*$", re.I)
_VIBE = re.compile(r"\b(?:low|medium|high|short|long|ultra|random|pulse|wave|earthquake|fireworks)\s+vibration\b|"
                   r"\bis now reacting to\b|\breacting to [\w.\-]+'?s? tip\b", re.I)
# теги комнаты над чатом («middle-aged gape», «granny», «mature») — не сообщения
_SITE_TAGS = {"middle-aged", "gape", "granny", "flashing", "mature", "facesitting", "hairy", "pussy", "milf",
              "anal", "squirt", "bigboobs", "bigass", "bbw", "curvy", "petite", "skinny", "latina", "asian", "ebony", "blonde",
              "brunette", "redhead", "lovense", "lush", "feet", "smoking", "bdsm", "femboy", "trans", "couple", "lesbian", "new",
              "natural", "tattoo", "piercing", "shaved", "bigdick", "deepthroat", "ahegao", "joi", "cei", "sph", "c2c", "tease",
              "fetish", "pantyhose", "stockings", "nylon", "heels", "leather", "latex", "dildo", "oil", "cum", "creampie",
              "bigtits", "smalltits", "big", "small", "tits", "ass", "boobs", "white", "russian", "goth", "cosplay", "dance"}
_TIP_SHORT = re.compile(r"^\W*tipped(?:\s+\d+)?\s*(?:tokens?|tks?)?\W*$|^\W*(?:отправил\w*\s+\d+\s*(?:tks?|тк|ток\w*)?\W*)+$|"
                        r"\bвибраци\w+\s+(?:на|ha|нa|hа)\s+\d+\s*[cс]", re.I)
# такое пишет только мембер: если строка подписана тобой — сторону перепутали
_HE_SAYS = re.compile(r"\bkeep tipping\b|\bi(?:'?ll| will| can)(?: keep)? tip\b|\bi (?:would|could|can|'?d) (?:just )?pay\b|\bid just pay\b|"
                      r"\bmy (?:dick|cock)\b|\bi ?(?:'?m|am) broke\b|\bi (?:only |just )?have \d+ (?:tokens?|tks?)\b|"
                      r"\bif it (?:was|were) cheaper\b|\b(?:fuck|lick|eat) (?:ur|your|that) (?:ass|pussy|asshole)\b", re.I)


def _is_tag_line(t):
    """Строка целиком из тегов сайта (OCR мог ошибиться в букве: «granmy»)."""
    ws = re.findall(r"[A-Za-z][A-Za-z\-]*", t)
    if not ws or re.search(r"[^\w\s\-#,]", t):
        return False
    return all(w.lower() in _SITE_TAGS or (len(w) >= 5 and difflib.get_close_matches(w.lower(), _SITE_TAGS, 1, 0.82)) for w in ws)


def _nickish(t):
    """Одно «слово», похожее на ник: с цифрой / «_» или из одних заглавных (ABCDEFG)."""
    t = re.sub(r"\s*[+*✓•]+$", "", t.strip().lstrip("@*"))
    if not re.fullmatch(r"[A-Za-z][\w.\-@]{3,29}", t):
        return ""
    if re.search(r"\d|_", t) or "@" in t or (t.isupper() and len(t) >= 6 and not re.search(r"(.)\1\1|^(?:AH|HA|LO)", t)):
        return t
    return ""


def tidy_transcript(text):
    """Убираем из расшифровки то, что не сообщения, и поправляем явные ошибки сторон → (текст, ник из шапки).
    По логу: теги комнаты и ники читались как его слова, хвост твоего же сообщения — как его ответ,
    «Unread messages» — как твоё сообщение (и бот думал, что он молчит)."""
    msgs = [list(x) for x in parse_transcript(text)]
    if not msgs:
        return text, ""
    out, nick = [], ""
    pre = []
    for i, (w, t) in enumerate(msgs):
        m = _BOT_TIP.search(t)
        if m:                                              # «ZerGo0_Bot : @nick just tipped for X! Thank you so much»
            what = _THANKS.sub(r"\1", m.group(2)).strip(" !")
            if not what and pre and _THANKS.match(pre[-1][1]):       # «X! Thank you…» прочитано строкой выше
                what = _THANKS.match(pre.pop()[1]).group(1)
            pre.append(["TIP", f"{m.group(1)} tipped for {what}".rstrip()])
            continue
        m = _BADGE_ONLY.match(t)
        if m:                                              # только значок фаната без слов: «Nick: $1|$1/mo $»
            nick = nick or m.group(1) or ""
            continue
        m = _BADGE.match(t)
        if m:
            body = _BADGE_TAIL.sub("", (m.group(2) or "").strip()).strip()
            nick = nick or m.group(1)
            if body:
                pre.append(["HIM", f"{m.group(1)}: {body}"])
            continue
        m = _BADGE_CUT.match(t)
        if m:                                              # начало строки обрезано выделением: это чат, пишет он
            if m.group(1):
                pre.append(["HIM", _BADGE_TAIL.sub("", m.group(1)).strip()])
            continue
        m = re.match(r"^\W*([A-Za-z][\w.\-]{2,29})\s?:\s*is t\w{1,4}ing\W*$", t)
        if m:                                              # «nick748: is typing» — это ещё и его ник
            nick = nick or m.group(1)
            continue
        if _VIBE.search(t):
            who = re.search(r"(?:\bby|\breacting to)\s+([\w.\-]{3,30}?)(?:'s)?(?:\s|$)", t)
            pre.append(["TIP", (who.group(1) + ": " if who else "") + "vibration from his tip"])
            continue
        pre.append([w, re.sub(r"^\W*[Rr]abb[il1]t[s\-]*hole\s*[,:]?\s+(?=\S+\s+\S)", "", t) if w == "HIM" else t])
    msgs = pre
    tippers = {m.group(1).lower() for m in (re.match(r"([\w.\-]{3,30})(?:\s+tipped|:)", t) for w, t in msgs if w == "TIP") if m}
    for m_ in msgs:                                        # общий чат: «Some_Nick Take it off bb» — пишет тот, кто типал
        m = re.match(r"^([\w.\-]{3,30})\s+(\S.*)$", m_[1])
        if m and m_[0] != "TIP" and m.group(1).lower() in tippers:
            m_[0], m_[1] = "HIM", f"{m.group(1)}: {m.group(2)}"
    prices = [m for m in msgs if re.fullmatch(r"\W*\d{2,5}\s*(?:T[oоkк]?|тк)?\W*", m[1])]
    for w, t in msgs:
        if _JUNK_LINE.search(t) or (len(prices) >= 3 and re.fullmatch(r"\W*\d{2,5}\s*(?:T[oоkк]?|тк)?\W*", t)):
            continue
        if w == "ME":
            t = re.sub(r"\s+New$", "", t)
        t = re.sub(r"^(.{15,}?)\s+\1$", r"\1", t)              # один пузырь прочитан дважды
        if _TIP_SHORT.search(t):
            w = "TIP"
        out.append([w, t])
    k = 0                                                      # теги — только сплошным блоком в самом верху
    while k < len(out) and out[k][0] != "TIP" and _is_tag_line(out[k][1]):
        k += 1
    if k >= 2 and k < len(out):
        out = out[k:]
    if len(out) > 1 and out[0][0] != "TIP" and _nickish(out[0][1]) and out[1][0] != "TIP":
        nick = _nickish(out[0][1])
        out = out[1:]
    res = []
    for i, (w, t) in enumerate(out):
        prev = res[-1] if res else None
        near_tip = (prev and prev[0] == "TIP") or (i + 1 < len(out) and out[i + 1][0] == "TIP")
        one = re.fullmatch(r"[A-Za-z][\w.\-@]{4,29}", t.strip())
        if near_tip and w != "TIP" and (_nickish(t) or (w == "ME" and one and not memory.is_mine(t)
                                                        and t.lower() not in _CHAT_WORDS and t.lower() not in _EN_WORDS)):
            if prev and prev[0] == "TIP":
                prev[1] += f" ({t.strip()})"
            else:
                out[i + 1][1] = f"{t.strip()}: {out[i + 1][1]}"
            continue
        if prev and prev[0] == "ME" and w in ("HIM", "") and memory.is_mine_split(prev[1], t):
            prev[1] += " " + t                                 # твоё сообщение перенеслось на вторую строку
            continue
        if (prev and prev[0] == "HIM" and w == "ME" and re.match(r"^\*?[\w.\-]{3,30}\s?:\s*\S", prev[1])
                and len(t.split()) <= 3 and not re.match(r"^[\w.\-]{3,30}\s?:", t) and not memory.is_mine(t)):
            prev[1] += " " + t                                 # общий чат: перенос строки, а не твой ответ
            continue
        if w == "HIM" and memory.is_mine(t):
            w = "ME"
        elif w == "ME" and _HE_SAYS.search(t) and not memory.is_mine(t):
            w = "HIM"
        res.append([w, t])
    if not res:
        return text, nick
    return "\n".join((f"{w}: " if w else "") + t for w, t in res), nick


def paid_item(text, cfg=None):
    """Он только что заплатил: {"paid": за что или ""} или None. «tipped 86 tokens -- Spread asshole» → Spread asshole."""
    msgs = parse_transcript(text)
    idx = next((i for i in range(len(msgs) - 1, -1, -1) if msgs[i][0] == "TIP"), None)
    if idx is None or any(w == "ME" for w, _ in msgs[idx + 1:]):
        return None
    t = msgs[idx][1]
    m = re.search(r"\btipped\s+\d+\s*(?:tokens?|tks?)?\s*(?:--+|—|–|:|\bfor\b)\s*([A-Za-z][^()|]{2,50})", t, re.I) \
        or re.search(r"\btipped\s+for\s+([A-Za-z][^()|]{2,50})", t, re.I)
    if m:
        return {"paid": m.group(1).strip(" .!-")}
    if re.search(r"\btipped\s+for\b", t, re.I) and idx and msgs[idx - 1][0] != "HIM":    # «Show ahegao! Thank you…» + «tipped for»
        hit = menu_hits(msgs[idx - 1][1], cfg or load_cfg(), "do")
        if hit:
            return {"paid": MENU_EN.get(hit[0][0], hit[0][1])}
    return {"paid": ""}


def conversation_state(text):
    """Кто написал последним. Если последние сообщения твои — он молчит (игнор)."""
    msgs = parse_transcript(text)
    labeled = [w for w, _ in msgs if w]
    trailing_me = 0
    for w, _ in reversed(msgs):
        if w == "ME":
            trailing_me += 1
        elif w in ("HIM", "TIP"):
            break
    last_him = next((t for w, t in reversed(msgs) if w == "HIM"), "")
    # «он молчит» — только если на экране вообще видно его сообщение (или чаевые): одна строка «ME: Han»
    # (OCR поля ввода) включала байт, хотя чат он ещё не начинал
    me_letters = sum(len(re.findall(r"[^\W\d_]", t)) for w, t in msgs if w == "ME")
    silent = trailing_me > 0 and ("HIM" in labeled or "TIP" in labeled or me_letters >= 8)
    # его новые сообщения: всё, что он написал после твоего последнего (на них и отвечаем — вместе)
    new_him = []
    for w, t in reversed(msgs):
        if w == "ME":
            break
        if w == "HIM":
            new_him.insert(0, t)
    # его просьба/вопрос ПЕРЕД твоим последним ответом («Will you fart for me in private?»): ты могла ответить
    # на другое, и просьба повисла — варианты должны её учитывать (да / мягкий отказ / в приват)
    open_ask = ""
    k = len(msgs) - 1
    while k >= 0 and msgs[k][0] != "ME":     # его новые сообщения
        k -= 1
    while k >= 0 and msgs[k][0] in ("ME", ""):   # твой последний ответ
        k -= 1
    while k >= 0 and msgs[k][0] in ("HIM", ""):
        if msgs[k][0] == "HIM" and _ASK_RE.search(msgs[k][1]):
            open_ask = msgs[k][1]
            break
        k -= 1
    return {"silent": silent, "unanswered": trailing_me, "last_him": last_him, "new_him": new_him[-4:],
            "has_him": "HIM" in labeled or "TIP" in labeled, "open_ask": open_ask}


_RACE_RE = re.compile(r"\b(?:superior|inferior|supremacy|master race|white power|bnwo|race ?play|racist)\b", re.I)
_FAMILY_RE = re.compile(r"\b(?:step[\s-]?(?:sis(?:ter)?|bro(?:ther)?|mom|dad|daughter|son)|sis|sister|sissy sis|"
                        r"lil sis|big sis|brother|daughter|niece|nephew|cousin|aunt(?:ie)?|сестр\w*|брат\w*|"
                        r"доч\w*|племянниц\w*)\b", re.I)
_ASK_RE = re.compile(r"\b(?:will|would|can|could|wanna|want)\s+(?:you|u|ya)\b|\bshow\s+me\b|"
                     r"\b(?:pvt|private|priv)\b|\b(?:please|pls|plz)\b", re.I)   # просьба, а не любой вопрос


def preprocess_for_ocr(img):
    """Готовим кадр для Tesseract.

    Что было не так: картинка просто переводилась в серый. Tesseract обучен на
    тёмном тексте по светлому фону — на тёмной теме (Discord, Telegram night,
    большинство cam-сайтов) он путает похожие символы (l/1/I, rn/m, :/;),
    а мелкий шрифт (<12 px) апскейлился только при ширине области < 900 px.
    """
    from PIL import Image, ImageOps, ImageStat
    im = Image.frombytes("RGB", img.size, img.rgb).convert("L")
    # тёмная тема → инвертируем, чтобы текст стал тёмным на светлом
    if ImageStat.Stat(im).median[0] < 128:
        im = ImageOps.invert(im)
    # апскейл: мелкий текст Tesseract распознаёт плохо; ориентируемся на площадь,
    # а не на ширину — длинная узкая полоса чата раньше не увеличивалась вовсе
    area = im.width * im.height
    scale = 2 if area < 2_500_000 else 1  # ×2 лучше всего на тестах (×3/×4 хуже)
    if scale > 1:
        im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    # растягиваем контраст (бледный текст на цветных «пузырях» сообщений)
    im = ImageOps.autocontrast(im, cutoff=1)
    # белая рамка: символы, прилипшие к краю выделения, иначе теряются
    return ImageOps.expand(im, border=12, fill=255)


# Кириллица и латиница, которые выглядят одинаково. При lang=rus+eng Tesseract
# часто вставляет русские «а/е/о/р/с/у/х» в английские слова (и наоборот) —
# для модели это уже другие слова, а при печати скан-кодами они просто пропадают.
_CYR2LAT = str.maketrans("АВЕКМНОРСТУХаеорсухіјѕ", "ABEKMHOPCTYXaeopcyxijs")
_LAT2CYR = str.maketrans("ABEKMHOPCTYXaeopcyx", "АВЕКМНОРСТУХаеорсух")
_CYR = re.compile(r"[Ѐ-ӿ]")
_LAT = re.compile(r"[A-Za-z]")


def fix_mixed_script(text):
    """Чиним слова, где перемешаны кириллица и латиница: приводим к
    преобладающему алфавиту слова. Если строка почти целиком латинская —
    одиночные «русские» слова из одних двойников (у, о, с, а, ор…) тоже латиним
    (строка, а не весь текст: в чате бывают и русские, и английские сообщения)."""
    def fix_mixed(m):
        w = m.group(0)
        nl, nc = len(_LAT.findall(w)), len(_CYR.findall(w))
        if nc and nl:
            return w.translate(_CYR2LAT) if nl >= nc else w.translate(_LAT2CYR)
        return w

    out = []
    for line in re.sub(r"[\w']+", fix_mixed, text).split("\n"):
        nl, nc = len(_LAT.findall(line)), len(_CYR.findall(line))
        if nc and nl >= 4 * nc:
            def to_lat(m):
                conv = m.group(0).translate(_CYR2LAT)
                return conv if not _CYR.search(conv) else m.group(0)  # слово из одних двойников
            line = re.sub(r"[\u0400-\u04FF]+", to_lat, line)
        out.append(line)
    return "\n".join(out)


def clean_ocr_text(raw):
    """Пост-обработка OCR: двойники букв, типографские кавычки, мусорные строки."""
    t = raw.replace(" ", " ").replace("‘", "'").replace("’", "'")
    t = t.replace("“", '"').replace("”", '"')
    t = re.sub(r"(?<!\S)\|(?!\S)", "I", t)  # одиночная «|» почти всегда английское «I»
    t = fix_mixed_script(t)
    lines = []
    for ln in t.splitlines():
        ln = re.sub(r"[ \t]{2,}", " ", ln).strip()
        # строки из рамок/иконок («—=_ «» ©») — шум, который сбивает модель
        if len(re.findall(r"[^\W_]", ln)) < 2:
            continue
        lines.append(ln)
    return "\n".join(lines)


def ocr_looks_bad(text):
    """Похоже ли, что OCR выдал мусор (тогда лучше отдать картинку vision-модели).

    Раньше всё короче 8 букв считалось мусором: «hi», «hey u», «ok?» уходили
    скриншотом в vision-модель — медленно и в разы дороже."""
    body = re.sub(r"^(?:HIM|ME|TIP):\s*", "", text, flags=re.M)
    letters = re.findall(r"[^\W\d_]", body)
    words = re.findall(r"[^\W\d_]{2,}", body)
    if not words:
        return True
    junk = len(re.findall(r"[^\w\s.,!?'\":;()\-@#*~<>/]", body))
    return junk > max(len(letters), 1) * 0.4


ocr = Ocr()


def frame_hash(img) -> bytes:
    return hashlib.md5(bytes(img.rgb)).digest()


def changed_band(prev_img, cur_img):
    """Возвращает горизонтальную полосу (y0,y1), где кадр изменился, либо None."""
    try:
        from PIL import Image, ImageChops
        a = Image.frombytes("RGB", prev_img.size, prev_img.rgb)
        b = Image.frombytes("RGB", cur_img.size, cur_img.rgb)
        if a.size != b.size:
            return None
        diff = ImageChops.difference(a, b).convert("L")
        rows = diff.tobytes()
        w = diff.width
        ys = [y for y in range(diff.height)
              if any(rows[y * w + x] > 24 for x in range(0, w, 4))]
        if not ys:
            return None
        return (max(0, min(ys) - 8), min(diff.height, max(ys) + 8))
    except Exception:
        return None


# ---------------- нейросеть ----------------
def looks_like_photo(img, letters):
    """Похоже на фотографию (а не на чат): крупная область, почти нет текста, много цветов.
    Чат — это плоские заливки и буквы (десятки цветов), фото — сотни оттенков."""
    try:
        from PIL import Image
        w, h = img.size
        if w < 120 or h < 120 or letters > 30:
            return False
        # NEAREST, а не сглаживание: иначе мелкие детали фото усредняются в «плоский» цвет
        im = Image.frombytes("RGB", img.size, img.rgb).resize((96, 96), Image.NEAREST)
        im = im.point(lambda v: v >> 4 << 4)
        cnt = sorted((n for n, _ in im.getcolors(maxcolors=10000)), reverse=True)
        top5 = sum(cnt[:5]) / max(sum(cnt), 1)
        # на тестах: фото — 180-580 оттенков и top5 = 20-55%; чат — <60 оттенков и top5 > 97%
        return len(cnt) >= 100 and top5 < 0.75
    except Exception:
        return False


def encode_image(img, max_side=1280, min_side=1024):
    """Снимок → JPEG для модели. Мелкий снимок (маленькое фото, мелкий текст чата) увеличиваем
    до ~1024 по длинной стороне (до 3 раз): модели режут картинку на клетки, и мелкие детали
    без увеличения просто пропадают. Большой — уменьшаем до max_side."""
    try:
        from PIL import Image
        im = Image.frombytes("RGB", img.size, img.rgb)
        w, h = im.size
        if max(w, h) < min_side:
            k = min(3.0, min_side / max(w, h, 1))
            im = im.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)       # было 88: на четверть легче, буквы те же — по слабой связи доходит чаще
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except ImportError:
        png = mss.tools.to_png(img.rgb, img.size)
        return "data:image/png;base64," + base64.b64encode(png).decode()


def texting_fix(v):
    """Убираем «нейросетевую грамотность»: апострофы, длинные тире, you're."""
    v = re.sub(r"\byou'?re\b", "ur", v, flags=re.I)
    v = re.sub(r"(\w)['’](\w)", r"\1\2", v)          # i'm -> im, don't -> dont
    v = v.replace("—", ",").replace("–", ",").replace("…", "...")
    v = re.sub(r"\s+,", ",", v)
    return re.sub(r" {2,}", " ", v).strip()


_LAT2CYR_RU = str.maketrans("aceopxykmtbhAСEOPXYKMTBH".replace("С", "C"), "асеорхукмтвнАСЕОРХУКМТВН")
_MIXED_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+")


def fix_mixed_ru(v):
    """«побалyй» → «побалуй»: модель иногда вставляет латинскую букву-двойник в русское слово."""
    def one(m):
        w = m.group(0)
        cyr = len(re.findall(r"[А-Яа-яЁё]", w))
        if cyr and cyr > len(w) - cyr:
            return w.translate(_LAT2CYR_RU)
        return w
    return _MIXED_WORD.sub(one, v)


def humanize_style(v):
    """Страховка стиля: реальная переписка — мелкими буквами, без точек в конце,
    без апострофов. Для «english / перевод» правим только английскую часть."""
    v = fix_mixed_ru(_SLOT_RE.sub(PRICE_SLOT, v.strip()))
    if not v:
        return v
    for sep in (" / ", "\n"):
        if sep in v:
            en, rest = v.split(sep, 1)
            return humanize_style(en) + sep + rest.strip()
    if load_cfg().get("texting_fix", True):
        v = texting_fix(v)
    # «it s», «i m», «don t» — апостроф потерялся вместе с буквой-пробелом
    v = re.sub(r"\b(it|that|what|there|he|she|let|who|where) s\b", r"\1s", v, flags=re.I)
    v = re.sub(r"\b(don|can|won|isn|didn|doesn|aren|wasn) t\b", r"\1t", v, flags=re.I)
    v = re.sub(r"\bi m\b", "im", v, flags=re.I)
    v = re.sub(r"\bc?o?mere\b(?=\s)", "come here", v, flags=re.I) if re.search(r"\bc'?o?mere\b", v, re.I) else v
    v = re.sub(r"\btokens\b", "tips", v, flags=re.I)   # слово «tokens» не пишем — только tip
    v = re.sub(r"\btoken\b", "tip", v, flags=re.I)
    v = v.rstrip(".。")  # точка в конце — главный признак AI-текста
    if not v:
        return v
    if len(v) <= 80 and (v[:1].isupper() or any(c.isupper() for c in v[1:4])):
        v = v.lower()  # короткие фразы приводим к нижнему регистру целиком
    else:
        v = v[0].lower() + v[1:]
    return v


def _unescape(s):
    try:
        return json.loads('"' + s + '"')
    except Exception:
        return s.replace('\\"', '"').replace("\\n", "\n")


class Variants(list):
    """Список вариантов + разбор ситуации от модели (meta: intent, heat, ...)."""

    def __init__(self, *a):
        super().__init__(*a)
        self.meta = {}  # у каждого набора свой словарь (раньше был общий на класс)


def _merge_split(items):
    """Некоторые модели (ministral, deepseek в байте) кладут перевод отдельным пунктом:
    ["hey u", "/ привет", ...] — тогда перевод показывался как отдельный вариант.
    Склеиваем «EN» + «RU» в один вариант и убираем повторы."""
    out = []
    for x in items:
        t = str(x).strip()
        if not t:
            continue
        body = t.lstrip("/ ").strip()
        ru_only = bool(_CYR.search(body)) and not re.search(r"[A-Za-z]{3,}", body.replace("{price}", ""))
        if out and (t.startswith("/") or ru_only) and " / " not in out[-1] and not _CYR.search(out[-1]):
            out[-1] = out[-1] + " / " + body
            continue
        if out and _norm_dup(t) and _norm_dup(t) in {_norm_dup(o) for o in out}:
            continue
        out.append(t)
    return out


def _norm_dup(t):
    return re.sub(r"[^a-z0-9а-яё]+", "", str(t).partition(" / ")[0].lower())


_JSON_KEYS = {"his_last_message", "his_message_ru", "his_lang", "his_photo", "photo_ru", "photo_unsafe",
              "intent", "he_wants", "allowed", "heat", "replies", "reply", "text", "ru"}


def _first_array(txt):
    """Первый JSON-массив в тексте с учётом строк: «[...]» до парной скобки (или до конца, если не дописан)."""
    i = txt.find("[")
    if i < 0:
        return ""
    depth, ins, esc = 0, False, False
    for j in range(i, len(txt)):
        c = txt[j]
        if ins:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                ins = False
            continue
        if c == '"':
            ins = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return txt[i:j + 1]
    return txt[i:]


_PAIR_SEPS = (" | ", " || ", " — ", " – ", " - ", " ↳ ", " // ", " \\ ", " → ", "\n")


def canon_pair(t):
    """Модель иногда разделяет английский и перевод не « / », а « | » («so smart … ;) | такой умный …»):
    бот не узнавал пару, проверка языка переводила ВСЮ строку на английский, и в чат шло
    «so smart … | so smart, the little …». Любой такой разделитель (и «english (перевод)») → « / »."""
    t = str(t).strip()
    if " / " in t:
        return t

    def ok(a, b):
        la, ca = len(_LAT.findall(a)), len(_CYR.findall(a))
        lb, cb = len(_LAT.findall(b.replace(PRICE_SLOT, ""))), len(_CYR.findall(b))
        return la >= 3 and ca <= 0.2 * la and cb >= 3 and cb >= 1.5 * lb
    for sep in _PAIR_SEPS:
        start = 0
        while True:
            k = t.find(sep, start)
            if k < 0:
                break
            a, b = t[:k].strip(), t[k + len(sep):].strip()
            if ok(a, b):
                return a + " / " + b
            start = k + 1
    m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", t, re.S)
    if m and ok(m.group(1), m.group(2)):
        return m.group(1).strip() + " / " + m.group(2).strip()
    return t


def _mk(items, n, meta=None):
    items = [x for x in (items if isinstance(items, list) else [])
             if not (isinstance(x, str) and x.strip().lower() in _JSON_KEYS)]
    v = Variants(humanize_style(canon_pair(x)) for x in _merge_split(items))
    del v[n:]
    v.meta = meta or {}
    return v


def parse_variants(txt, n, partial=False):
    """Разбираем ответ модели.

    Основной формат — объект: {"his_last_message":..., "intent":..., "heat":..., "replies":[...]}.
    Сначала модель «разбирает» ситуацию, потом пишет ответы — так они логичнее.
    Поддерживается и старый формат — просто массив строк.

    partial=True — стрим ещё не дописан: берём ТОЛЬКО закрытые строки внутри
    "replies" (иначе за варианты принимались бы поля разбора или обрывки)."""
    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    # 1) полный объект
    mo = re.search(r"\{.*\}", txt, re.S)
    if mo:
        try:
            obj = json.loads(mo.group(0))
            if isinstance(obj, dict) and isinstance(obj.get("replies"), list):
                meta = {k: v for k, v in obj.items() if k != "replies"}
                return _mk(obj["replies"], n, meta)
        except Exception:
            pass
    # 2) объект ещё пишется — смотрим только то, что после "replies"
    k = txt.find('"replies"')
    meta = {}
    if k >= 0:
        # поля разбора идут ДО replies — они уже дописаны, достаём их сразу
        head = txt[txt.find("{"):k].rstrip().rstrip(",") + "}"
        try:
            meta = json.loads(head) if head.startswith("{") else {}
        except Exception:
            meta = {}
        txt = txt[k + len('"replies"'):]
    elif txt.lstrip().startswith("{"):
        return _mk([], n)  # пока идёт разбор ситуации — вариантов ещё нет
    # 3) массив строк
    seg = _first_array(txt)
    if seg:
        try:
            arr = json.loads(seg)
            if isinstance(arr, list):
                return _mk(arr, n, meta)
        except Exception:
            pass
        if seg.endswith("]"):
            txt = seg   # массив закрыт, а всё, что после него (другие поля), — не варианты
    # строки в кавычках, кроме имён полей («"intent":» — это ключ, а не ответ)
    got = [_unescape(x).strip() for x in re.findall(r'"((?:[^"\\]|\\.)*)"(?!\s*:)', txt)]
    if not got and not partial:
        got = [re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", l).strip().strip('",')
               for l in txt.splitlines()]
        got = [g for g in got if g not in ("[", "]", "{", "}", "") and len(g) > 1]
    return _mk(got, n, meta)


# ---------------- память диалога ----------------
def _norm_line(s):
    return re.sub(r"[^\w]+", "", s.lower())


class Memory:
    """С v5.4 переписку прошлых чатов в модель НЕ отправляем: контекст — только выделенный снимок
    (раньше память из прошлого чата путала собеседников: нового звали именем старого).
    Здесь остаётся только то, что помогает понять «кто есть кто» на снимке:
      • твои отправленные сообщения и отмеченные «это моё» (чтобы не принять их за его);
      • что бот уже предлагал на ЭТОТ ЖЕ экран (чтобы «Ещё» давало новое)."""

    def __init__(self):
        self.lines = []      # [(who, text)] who: "chat" | "me"
        self._seen = set()
        self.last_ts = 0.0
        self._lock = threading.Lock()

    def _expire(self):
        idle = float(load_cfg().get("memory_idle_minutes", 30)) * 60
        if self.last_ts and time.time() - self.last_ts > idle:
            self.reset()

    def reset(self):
        with self._lock:
            self.lines, self._seen, self.last_ts = [], set(), 0.0
            self.suggested = []

    def context_for(self, chat_text):
        """Что из памяти показать модели: всё, чего нет на текущем снимке."""
        self._expire()
        if not load_cfg().get("memory", True):
            return ""
        cur = {_norm_line(l) for l in chat_text.splitlines()}
        screen = _norm_line(chat_text)
        out = []
        with self._lock:
            for who, t in self.lines:
                k = _norm_line(t)
                if k in cur or (len(k) >= 8 and k in screen):
                    continue  # это и так видно на текущем снимке
                out.append(("me (already sent): " if who == "me" else "") + t)
        max_lines = int(load_cfg().get("memory_lines", 30))
        return "\n".join(out[-max_lines:])

    def add_screen(self, chat_text):
        self._expire()
        with self._lock:
            for l in chat_text.splitlines():
                key = _norm_line(l)
                if len(key) < 2 or key in self._seen:
                    continue
                self._seen.add(key)
                self.lines.append(("chat", l.strip()))
            self.last_ts = time.time()

    def add_suggested(self, variants, chat_text=""):
        """Что бот уже предлагал НА ЭТОТ ЖЕ экран — чтобы «Ещё» давало новое.
        Другой чат / новое сообщение — список с нуля (раньше сюда попадали фразы из
        прошлого чата, и бот звал нового собеседника именем старого)."""
        key = _screen_key(chat_text)
        with self._lock:
            if key != getattr(self, "sugg_key", None):
                self.suggested, self.sugg_key = [], key
            self.suggested = (self.suggested + [str(v).split(" / ")[0].split("\n")[0] for v in variants])[-15:]

    def recent_replies(self, chat_text=""):
        with self._lock:
            if _screen_key(chat_text) != getattr(self, "sugg_key", None):
                return []
            return list(dict.fromkeys(getattr(self, "suggested", [])))[-15:]

    def add_sent(self, text):
        with self._lock:
            self.lines.append(("me", text.strip()))
            self.sent_log = (getattr(self, "sent_log", []) + [text.strip()])[-400:]
            self._seen.add(_norm_line(text))
            self.last_ts = time.time()


def _screen_key(chat_text):
    """«Тот же экран»: последние строки переписки (без шума OCR)."""
    lines = [_norm_line(l) for l in (chat_text or "").splitlines() if len(_norm_line(l)) >= 2]
    return "|".join(lines[-3:])


MINE_PATH = os.path.join(BASE, "my_messages.json")


def _load_mine():
    try:
        with open(MINE_PATH, encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def _mine_match(t, pool):
    k = _norm_line(t)
    if len(k) < 6:
        return False
    for m in pool:
        if k == m or (len(k) >= 10 and (k in m or m in k)):
            return True
    return False


def _is_mine(self, t):
    """Это твоё сообщение? (отправлено через бота или отмечено «это моё»)."""
    with self._lock:
        sent = list(dict.fromkeys(getattr(self, "sent_log", []) + [x for w, x in self.lines if w == "me"]))
        pool = self.mine | {_norm_line(x) for x in sent if "{price}" not in x}
    if _mine_match(t, pool):
        return True
    k = _norm_line(t)
    if len(k) >= 12:                    # OCR ошибся в паре букв: «pusning my dildo deep»
        for x in sent[-80:]:
            q = _norm_line(x)
            if abs(len(q) - len(k)) <= 5 and difflib.SequenceMatcher(None, q, k).ratio() >= 0.86:
                return True
    for x in sent:                      # «…rn, {price} and i turn it up»: цену ты вписал руками — сравниваем части вокруг неё
        if "{price}" not in x:
            continue
        parts = [p for p in (_norm_line(p) for p in x.split("{price}")) if len(p) >= 4]
        if parts and sum(map(len, parts)) >= 10 and re.search(r"\w*?".join(map(re.escape, parts)), k):
            return True
    return False


def _is_mine_split(self, a, b):
    """Две строки подряд — это одно твоё отправленное сообщение, разорванное переносом?"""
    ka, kb = _norm_line(a), _norm_line(b)
    if len(ka) < 6 or not kb:
        return False
    with self._lock:
        pool = [_norm_line(x) for w, x in self.lines if w == "me"]
    return any(m.startswith(ka + kb) or (ka + kb in m and len(ka + kb) >= 12) for m in pool)


def _mark_mine(self, t):
    with self._lock:
        self.mine.add(_norm_line(t))
        data = sorted(self.mine)[-500:]
    try:
        with open(MINE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        print(f"[память] не сохранилось: {e}")


def _cdist(a, b):
    return sum((int(x) - int(y)) ** 2 for x, y in zip(a, b)) ** 0.5


def _learn_bubbles(self, lines):
    got = {}
    for who in ("ME", "HIM"):
        cols = [l["bg"] for l in lines if l.get("who") == who and l.get("bg")]
        if cols:
            got[who] = tuple(sorted(x[k] for x in cols)[len(cols) // 2] for k in range(3))
    # учим только по уверенному снимку: обе стороны есть и цвета пузырей реально разные
    if len(got) == 2 and _cdist(got["ME"], got["HIM"]) >= 30:
        got["page"] = getattr(self, "page_bg", None)     # фон сайта: цвета пузырей — только для этого сайта
        self.bubbles = got


def _bubble_says_mine(self, c):
    me, him = self.bubbles.get("ME"), self.bubbles.get("HIM")
    if not (c and me and him) or _cdist(me, him) < 30:
        return False   # цвета не выучены или у сайта пузыри одного цвета
    page, cur = self.bubbles.get("page"), getattr(self, "page_bg", None)
    inside = cur and (_cdist(cur, me) < 30 or _cdist(cur, him) < 30)   # выделен кусок внутри пузыря
    if page and cur and not inside and _cdist(page, cur) > 30:
        return False   # другой сайт (другой фон): его пузыри могли быть цвета твоих с прошлого сайта
    dm, dh = _cdist(c, me), _cdist(c, him)
    return dm < 28 and dm < 0.5 * dh


NICKS_PATH = os.path.join(BASE, "my_nicks.json")   # твои ники на сайтах (бот узнаёт сам)
DEFAULT_MY_NICKS = []        # твои ники — Настройки → «Ники» (бот и сам узнаёт их на сайтах)
DEFAULT_IGNORE_NICKS = ["ZerGo0_Bot"]       # бот чата Fansly: его сообщения не читаем и мембером не считаем
_BOT_NICK = re.compile(r"^(?:\w*_bot\d*|bot_\w+|nightbot|moobot|streamelements|streamlabs|fossabot|wizebot)$", re.I)


def _norm_nicks(v):
    if isinstance(v, str):
        v = re.split(r"[,;\s]+", v)
    out = []
    for x in v or []:
        x = str(x).strip().strip("@:").strip()
        if 3 <= len(x) <= 30 and re.fullmatch(r"[A-Za-z0-9_.\-]+", x) and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:30]


def cfg_my_nicks(cfg):
    v = cfg.get("my_nicks")
    return _norm_nicks(DEFAULT_MY_NICKS if v is None else v)


def cfg_ignore_nicks(cfg):
    v = cfg.get("ignore_nicks")
    return _norm_nicks(DEFAULT_IGNORE_NICKS if v is None else v)


def my_nick_set(cfg):
    """Все твои ники (нижний регистр): из настроек, my_name и выученные ботом."""
    return ({str(cfg.get("my_name", "")).strip().lower()} | memory.my_nicks()
            | {n.lower() for n in cfg_my_nicks(cfg)}) - {""}


def ignored_nick(n, cfg):
    n = str(n or "").strip().strip("@:").lower()
    return bool(n) and (n in {x.lower() for x in cfg_ignore_nicks(cfg)} or bool(_BOT_NICK.match(n)))


def nicks_payload(cfg=None):
    cfg = cfg or load_cfg()
    mine = cfg_my_nicks(cfg)
    for n in sorted(memory.my_nicks()):
        if n not in {m.lower() for m in mine}:
            mine.append(n)
    return {"op": "nicks", "mine": mine, "ignore": cfg_ignore_nicks(cfg)}


def set_nicks(msg):
    """Настройки → «Ники»: твои ники (выученные, которых нет в списке, забываем) и кого не читать."""
    upd = {}
    if "mine" in msg:
        mine = _norm_nicks(msg.get("mine"))
        upd["my_nicks"] = mine
        memory.set_nicks([n for n in memory.my_nicks() if n in {m.lower() for m in mine}])
    if "ignore" in msg:
        upd["ignore_nicks"] = _norm_nicks(msg.get("ignore"))
    if upd:
        save_cfg(upd)
        print("[ники] " + "; ".join(f"{k}: {', '.join(v) or '—'}" for k, v in upd.items()))
    return nicks_payload()


def _my_nicks(self):
    if self.nicks is None:
        try:
            with open(NICKS_PATH, encoding="utf-8") as f:
                self.nicks = {str(x).lower() for x in json.load(f) if str(x).strip()}
        except Exception:
            self.nicks = set()
    return set(self.nicks)


def _add_nick(self, nick):
    """Ник, под которым на экране стоит текст, отправленный тобой через бота (rabbits-hole, RabbitsHole) —
    дальше строки с этим ником считаются твоими, даже если ты писала их сама."""
    nick = str(nick or "").strip().lower()
    if len(nick) < 3 or nick in self.my_nicks():
        return
    self.nicks.add(nick)
    print(f"[ник] запомнила твой ник: {nick}")
    try:
        with open(NICKS_PATH, "w", encoding="utf-8") as f:
            json.dump(sorted(self.nicks)[-50:], f, ensure_ascii=False)
    except Exception as e:
        print(f"[память] не сохранилось: {e}")


def _set_nicks(self, nicks):
    self.nicks = {str(x).lower() for x in nicks if str(x).strip()}
    try:
        with open(NICKS_PATH, "w", encoding="utf-8") as f:
            json.dump(sorted(self.nicks)[-50:], f, ensure_ascii=False)
    except Exception as e:
        print(f"[память] не сохранилось: {e}")


Memory.set_nicks = _set_nicks
Memory.bubbles = {}
Memory.learn_bubbles = _learn_bubbles
Memory.bubble_says_mine = _bubble_says_mine
Memory.mine = set()
Memory.nicks = None
Memory.is_mine = _is_mine
Memory.is_mine_split = _is_mine_split
Memory.mark_mine = _mark_mine


def _unmark_mine(self, t):
    """«Это он написал»: строка больше не считается твоей (если раньше нажали «Это моё»)."""
    k = _norm_line(t)
    with self._lock:
        if k not in self.mine:
            return
        self.mine.discard(k)
        data = sorted(self.mine)[-500:]
    try:
        with open(MINE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        print(f"[память] не сохранилось: {e}")


Memory.unmark_mine = _unmark_mine


def his_block(text):
    """Номера и текст строк, на которые бот сейчас отвечает: всё его после твоего последнего; нет таких — последняя его."""
    msgs, out = parse_transcript(text or ""), []
    for i in range(len(msgs) - 1, -1, -1):
        w, t = msgs[i]
        if w == "ME":
            break
        if w == "HIM":
            out.insert(0, (i, t))
    if not out:
        out = [(i, t) for i, (w, t) in enumerate(msgs) if w == "HIM"][-1:]
    return out[-6:]
Memory.my_nicks = _my_nicks
Memory.add_nick = _add_nick
memory = Memory()
memory.mine = _load_mine()
memory.bubbles = {}


_session = requests.Session()
_adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8)
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)

# ---------------- связь: отправка снимка застряла / соединение оборвалось ----------------
# По логу 29.12: «The write operation timed out» — запрос со снимком не ушёл целиком, до ответа сервиса дело не дошло.
# Раньше бот слал то же самое ещё раз и потом тем же путём — запасной модели. Теперь: новое соединение и запрос легче.
_net = {"last": 0.0}


class NetFailure(RuntimeError):
    """Не дошли до сервиса: виновата связь, а не модель, ключ или деньги."""
    outcome = "net"


class NetText(str):
    """Текст ошибки связи для окна: по нему окно понимает, что можно повторить самому."""


def fresh_connections():
    """Закрыть старые соединения: простоявшее соединение часто уже мёртвое, и запрос в нём висит до таймаута."""
    try:
        _adapter.poolmanager.clear()
        for pm in list(getattr(_adapter, "proxy_manager", {}).values()):
            pm.clear()
    except Exception:
        pass


def is_net_error(e):
    """Обрыв или зависшая отправка. Долгое молчание сервиса (ReadTimeout) — не сюда: это уже модель."""
    return (isinstance(e, (requests.ConnectionError, requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectTimeout))
            and not isinstance(e, requests.exceptions.ReadTimeout) and "read timed out" not in str(e).lower())


def net_reason(e):
    t = str(e).lower()
    if "write operation" in t:
        return "отправка зависла"
    if "10054" in t or "reset" in t or "aborted" in t or "disconnected" in t:
        return "соединение оборвали"
    if "getaddrinfo" in t or "name resolution" in t or "resolve" in t:
        return "адрес сервиса не найден (DNS)"
    if "timed out" in t or "timeout" in t:
        return "не удалось подключиться за отведённое время"
    return "нет соединения"


def light_image(url, side=720, quality=55):
    """Тот же снимок, но в разы легче — для повторной отправки по плохой связи."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(base64.b64decode(str(url).split(",", 1)[1]))).convert("RGB")
        im.thumbnail((side, side), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality)
        out = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        return out if len(out) < len(url) else url
    except Exception:
        return url


def net_diagnose(cfg, prov):
    """После неудачи: что именно не работает. Три коротких запроса без снимка, по 5 секунд."""
    name = PROVIDERS.get(prov, {}).get("name", prov)
    px = cfg.get("proxy") or None
    prox = {"http": px, "https": px} if px else None

    def alive(url):
        try:
            _session.get(url, timeout=5, proxies=prox, stream=True).close()
            return True
        except Exception:
            return False
    fresh_connections()
    if alive(PROVIDERS.get(prov, {}).get("base_url", "") + "/models"):
        return "cut", (f"Связь с {name} рвётся на отправке: короткие запросы проходят, а запрос с чатом застревает по дороге. "
                       "Ключ, деньги и модель ни при чём")
    if any(alive(u) for u in ("https://api.github.com", "https://www.google.com/generate_204")):
        return "service", f"{name} не отвечает, хотя интернет работает: сервис лежит, или его не пускает провайдер или VPN"
    return "offline", "Нет интернета: не отвечает ни один сайт"

# кэш: хэш контекста -> список вариантов (повторные сообщения отвечаются мгновенно)
_answer_cache = {}
CACHE_MAX = 64


def resolve_proxy(cfg):
    """Один источник proxy для всех путей запросов: явный config['proxy'] > VPN > ничего.

    Venice и OpenRouter обычно доступны напрямую — VPN по умолчанию не используется
    (vpn_subscription пустой). Если захочешь прокси — пропиши его в config["proxy"].
    """
    px = cfg.get("proxy") or None
    if px is None and cfg.get("vpn_subscription"):
        if not vpn.ready.wait(int(cfg.get("vpn_wait", 20))):
            raise RuntimeError("VPN: " + vpn.status)
        px = vpn.proxy_url
    return px



def split_en_ru(text):
    """Вариант формата «English / Перевод» -> (что вставлять, что показывать).

    Показываем обе части (английский сверху, перевод снизу), а в чат уходит
    только английская. Если разделителя нет — текст остаётся как есть.
    """
    for sep in ("\n", " / ", " | "):
        if sep in text:
            en, ru = text.split(sep, 1)
            en, ru = en.strip(), ru.strip()
            # модель иногда ставит перевод ПЕРВЫМ — тогда в Parsec печаталась одна запятая
            if len(_CYR.findall(en)) > len(_LAT.findall(en)) and len(_LAT.findall(ru)) > len(_CYR.findall(ru)):
                en, ru = ru, en
            if en and ru:
                return en, en + "\n" + "   ↳ " + ru
    return text, text


DEFAULT_ROLES = [
    {"key": "agree", "label": "Да",
     "instr": "YES: I go along with what he said or wants, warm and real, and move the talk one step further. "
              "If what he wants is banned or not on my menu, happily offer the closest thing I DO instead. "
              "If he asks me to show or do something and there is no tip for it: a hot yes to the idea, as something I'd "
              "love to do for him — never that I'm already doing it for free. Never promise anything I don't do."},
    {"key": "question", "label": "Вопрос",
     "instr": "QUESTION: a tiny reaction + ONE real question TO HIM that ends with '?'. It grows out of his last words, so it would "
              "make no sense in another chat. Never about my own body, never a lazy 'what do u want', never what he already told me "
              "or I already asked, never the worn-out 'slow or rough / slow or deep / close or far' choice."},
    {"key": "decline", "label": "Отказ",
     "instr": "SOFT NO: an obvious no, said kindly, that makes him want it more. Never rude, never a lecture. If he asks for nothing, the no "
              "is to the next step he'd want. If he just tipped, thank him first and keep the no light (never 'not for free' to a man who "
              "just paid). If he just chats, it is a playful disagreement with what he said — friendly, never cold. Never belittle him, "
              "his money or his tip ('not enough', 'is that all')."},
    {"key": "sell", "label": "Продажа",
     "instr": "SALE HERE ON MY CAM: a little paid treat that follows from what we are talking about right now. What he asks for is not on my "
              "menu → the closest thing I DO. NOT a private show (that is the next reply). A flirty girl teasing, NOT an ad: he sees it "
              "in a few words. {price} stands exactly where the price goes (no numbers, no currency, no 'tokens'). NO pressure: never "
              "'rn', 'right now', 'now', 'hurry', 'quick', 'dont miss', never demand a tip. Never charge for talking, answering, reading or "
              "being nice to him. I'm already live on cam — never 'i go live' or 'turn on my cam'. No stock endings ('if u want it', 'just "
              "say the word', 'its all yours', 'ur call'): stop when the thought is over."},
    {"key": "private", "label": "Приват",
     "instr": "PRIVATE: about the two of us alone in a private show. NO price, NO {price}, NO numbers: it is per minute on the site."},
]

# как каждая роль выполняет «уточнение» из поля внизу
_NOTE_ROLE = {"agree": "agree = say yes to it", "question": "question = ask him about it",
              "decline": "decline = a soft no to part of it or to 'right now'", "sell": "sell = the paid version of it",
              "private": "private = invite to private for it",
              "tease": "tease = tease about it", "hook": "hook = an easy question about it",
              "personal": "personal = about him and it", "offer": "offer = a paid offer of it"}

PRICE_SLOT = "{price}"
_SLOT_RE = re.compile(r"\{\s*(?:price|цена|prices?)\s*\}|\[\s*(?:price|цена)\s*\]|<\s*price\s*>", re.I)
_PRICE_RE = re.compile(r"^\s*(?:цена|price|за|for)?\s*[:=]?\s*"
                       r"(\d[\d\s.,]*\s*(?:tk|tks|tokens?|токенов|токена|ток|\$|usd|€|eur)?)\s*$", re.I)


def price_text(s):
    """Что подставить вместо {price}: «250», «250 tk», «99$»; «цена 77» → «77». Не цена — ""."""
    m = _PRICE_RE.match(s or "")
    return m.group(1).strip() if m else ""


def ensure_price_slot(v):
    """Продажа без {price} («watching me push it in slow, tip and i start rn»): цену некуда было вписать.
    Ставим место под цену после «tip», иначе — перед призывом в конце."""
    en, sep, ru = str(v).partition(" / ")
    if PRICE_SLOT in en or not en.strip():
        return v
    m = re.search(r"\b(?:a\s+|one\s+|lil\s+|little\s+)?tips?\b", en, re.I)
    if m:
        en = en[:m.start()] + "tip " + PRICE_SLOT + en[m.end():]
    else:
        m = re.search(r",?\s*\b(?:and i (?:do it|start)|its yours|i do it)\b", en, re.I)
        en = (en[:m.start()] + ", " + PRICE_SLOT + " " + en[m.start():].lstrip(", ")) if m else \
            en.rstrip(" ,") + ", " + PRICE_SLOT
    en = re.sub(r"\s{2,}", " ", en).strip()
    if sep and PRICE_SLOT not in ru:
        ru = ru.rstrip(" ,") + " (" + PRICE_SLOT + ")"
    return en + (sep + ru if sep else "")


_PUSHY_END = re.compile(r"[\s,]*(?:\b(?:rn|right now|asap|now)\b|(?<=\s)(?:hurry|quick)\b)\s*[!.]*\s*(?=$|\s*/\s)",
                        re.I)


def soften_sell(v):
    """Продажа/оффер без «rn» в конце: «…{price} and i do it rn» → «…{price} and i do it».
    Русский перевод после « / » — тоже без «прямо сейчас» в конце."""
    en, sep, ru = str(v).partition(" / ")
    en2 = _PUSHY_END.sub("", en).rstrip(" ,")
    if not en2 or len(en2) < 8:
        return v
    if sep:
        ru = re.sub(r"[\s,]*(?:прямо\s+сейчас|сейчас\s+же|сейчас|срочно)\s*[!.]*\s*$", "", ru, flags=re.I).rstrip(" ,")
    return en2 + (sep + ru if sep else "")


def strip_price(v):
    """Приват — без цены (у привата цена поминутная, на сайте): «come to private, {price} and im urs» →
    «come to private and im urs»."""
    v = re.sub(r"[ \t]*(?:,|—|-)?[ \t]*(?:(?:for|за)[ \t]+)?(?:(?:only|just|всего)[ \t]+)?\{price\}"
               r"(?:[ \t]*(?:tk|tks|tokens?|токенов)\b)?", "", str(v), flags=re.I)
    v = re.sub(r"[ \t]{2,}", " ", v)
    v = re.sub(r"[ \t]+([,.!?;])", r"\1", v)
    v = re.sub(r"(^|/ )\s*(?:and|и)\s+", r"\1", v.strip(" ,"), flags=re.I)   # «{price} and come…» → «come…»
    return v.strip(" ,")


def looks_like_price(s):
    """«250», «250 tk», «99$», «цена 250» — то, что можно подставить вместо {price}."""
    return bool(price_text(s))

# Правила площадок (Stripchat, Chaturbate, CamSoda, BongaCams, Fansly) — общий «строгий» набор.
DEFAULT_PLATFORM_RULES = [
    "nothing involving minors or age-play: no teen / schoolgirl / little girl roleplay, I am an adult",
    "no incest or family roleplay (step-, sister, mom, dad...). 'daddy' only as a pet name, never as a relative",
    "no non-consent, force, sleeping, drunk or drugged scenarios",
    "nothing with animals",
    "no pee, scat, vomit, blood or period play",
    "no gaping or prolapse",
    "no violence, injuries or dangerous acts",
    "no racist talk or race play: never praise or rank a race ('superior white/black cock'), keep race out of it",
    "never meet in person, no escort talk",
    "never move off the site: no snapchat, telegram, whatsapp, instagram, email or phone",
    "never take payment outside the site: no paypal, cashapp, crypto, gift cards",
    "no real personal info: real city, address, socials",
]

# Слова-маркеры для фильтра готовых ответов (проверяется английская часть).
DEFAULT_BANNED = {
    "контакты вне сайта": ["snap", "snapchat", "telegram", "whatsapp", "whats app", "insta", "instagram",
                           "kik", "discord", "skype", "wechat", "viber", "email", "e-mail", "gmail",
                           "phone number", "my number", "text me", "телеграм", "телеграмм", "телега", "тг",
                           "ватсап", "вотсап", "инстаграм", "инста", "инсту", "снапчат", "вк", "вконтакте",
                           "дискорд", "скайп", "вайбер", "мой номер", "номер телефона", "напиши мне в"],
    "оплата мимо сайта": ["paypal", "cashapp", "cash app", "venmo", "zelle", "revolut", "crypto",
                          "bitcoin", "btc", "usdt", "gift card", "amazon card", "western union", "пэйпал",
                          "на карту", "номер карты", "сбер", "тинькофф", "биткоин", "крипту", "криптой"],
    "встреча вживую": ["meet up", "meet in person", "meet irl", "meet me", "meet u", "meet you", "see u irl",
                       "see you in person", "my address",
                       "ur address", "your address", "hotel room", "escort", "встретимся", "встретиться",
                       "вживую", "мой адрес", "твой адрес", "в отеле", "эскорт"],
    "несовершеннолетние": ["teen", "teenager", "underage", "minor", "schoolgirl", "school girl",
                           "child", "kid", "loli", "little girl", "young girl", "jailbait", "barely legal",
                           "школьница", "школьник", "несовершеннолетняя", "несовершеннолетний", "малолетка",
                           "подросток", "ребёнок", "ребенок", "лоли"],
    "инцест": ["stepdad", "stepmom", "stepsis", "stepsister", "stepbro", "stepbrother", "step-dad",
               "step-sis", "step-bro", "step-mom", "sister", "sis", "lil sis", "big sis", "sibling", "siblings",
               "daughter", "brother", "mother", "father", "mom", "dad",
               "aunt", "uncle", "cousin", "niece", "nephew", "сестра", "сестрёнка", "брат", "братик",
               "мама", "папа", "отчим", "мачеха", "сводная", "сводный", "тётя", "дядя"],
    "без согласия": ["rape", "raped", "forced", "force u", "force you", "against ur will",
                     "against your will", "unconscious", "asleep", "drugged", "изнасилую", "изнасилование",
                     "насильно", "против воли", "без сознания"],
    "алкоголь/наркотики": ["drunk", "drugs", "weed", "cocaine", "coke", "meth", "molly", "ecstasy",
                           "пьяная", "пьяный", "наркотики", "травка", "кокаин"],
    "животные": ["dog", "horse", "animal", "bestiality", "собака", "собаку", "лошадь", "животное"],
    "расизм": ["superior white", "superior black", "white superiority", "black superiority", "superior race",
               "master race", "white power", "bnwo", "превосходн белый", "высшая раса"],
    "запрещённые выделения": ["pee", "piss", "pissing", "urine", "golden shower", "scat", "poop",
                              "feces", "vomit", "puke", "period", "menstrual", "blood", "моча", "золотой дождь",
                              "месячные", "кровь", "рвота"],
    "насилие": ["knife", "gun", "strangle", "kill", "нож", "пистолет", "задушу", "убью"],
    "экстрим (запрещено сайтом)": ["gape", "gapes", "gaped", "gaping", "prolapse", "гейп", "гейпинг"],
    # она УЖЕ в эфире: «tip and i go live» звучит дико (тест 18.12)
    "она уже в эфире": ["go live", "goes live", "going live", "goin live", "start my stream", "start the stream",
                        "start streaming", "turn on my cam", "turn my cam on", "come online", "go online",
                        "when im live", "when im online", "get on cam", "выйду в эфир", "выхожу в эфир",
                        "включу камеру", "начну стрим", "зайду в эфир"],
}


DEFAULT_BAIT_ROLES = [
    {"key": "tease", "label": "Дразнит",
     "instr": "TEASE: a playful, confident tease that makes him want to answer, tied to what we talked about "
              "(or to how he looks / what he likes). Never needy."},
    {"key": "hook", "label": "Крючок",
     "instr": "EASY HOOK: a question he can answer in 1-3 words without thinking. It belongs to OUR talk (or to this evening, if we haven't "
              "talked yet), never a random quiz question."},
    {"key": "personal", "label": "Лично",
     "instr": "PERSONAL: make him feel noticed: call back to something specific HE said earlier, "
              "with a curious or flirty twist. He said nothing yet → a warm guess about him, never his nick read aloud."},
    {"key": "offer", "label": "Оффер",
     "instr": "OFFER: a soft, tempting reason to reply: something I'd love to do for him for a tip, out of what we talked about "
              "(put {price} where the price goes). A private only if I haven't invited him yet (it has NO price — it is per minute on the "
              "site). Playful, never pushy: no 'rn', 'right now', 'hurry'."},
]


def roles_cfg(cfg, mode="reply"):
    if mode == "bait":
        r = cfg.get("bait_roles")
        return r if isinstance(r, list) and r else DEFAULT_BAIT_ROLES
    r = cfg.get("reply_roles")
    return r if isinstance(r, list) and r else DEFAULT_ROLES


def _join(x):
    return ", ".join(x) if isinstance(x, (list, tuple)) else str(x or "")


def build_system(cfg):
    """Системный промпт собирается из config.json → persona, platform_rules.

    Модель знает, КТО она (Alice), что есть в её шоу и чего нет, правила площадок
    и стиль переписки — поэтому «соглашается» не обещает лишнего, а ответы
    звучат как от одного живого человека, а не случайные фразы."""
    p = cfg.get("persona") or {}
    name = p.get("name", "Alice")
    age = p.get("age", 23)
    country = p.get("country", "Russia")
    rules = cfg.get("platform_rules") or DEFAULT_PLATFORM_RULES
    parts = [
        f"You are {name}, a {age}-year-old cam model chatting privately with a member on an 18+ cam site "
        "(Stripchat / Chaturbate / CamSoda / BongaCams / Fansly). You write HER next chat message. "
        "Personality: " + p.get("personality", "warm, playful, confident, a bit bratty and teasing, "
                                                  "genuinely curious about him, never desperate") + ".",
        f"ABOUT ME: {name}, {age}, from {country}. "
        + p.get("about_me_game", "If he asks where I'm from or how old I am, make it a little guessing game "
                                 "first ('guess ;)', give a playful hint). Reveal only if he keeps asking."),
        "RIGHT NOW: I'm LIVE on cam in my room on the site and he can see me. Never say I'll go live, start "
        "the stream, turn on my cam or come online — I'm already live. 'Private' = a private show in this "
        "site's private room, starting right away.",
        ("MY SHOW (things I DO): " + _join(_menu_does(p, cfg))) if _menu_does(p, cfg) else
        "MY SHOW: not listed yet — don't promise specific acts; tease, flirt and ask what he wants to see.",
        ("I DON'T DO (never agree to these, never offer or sell them, not even in private — a playful no and "
         "something from my show instead): " + _join(_menu_donts(p, cfg)) + ". Plus anything the platform bans.")
        if _menu_donts(p, cfg) else "I DON'T DO: anything the platform bans.",
        "MY TOYS: " + _join(p.get("toys")),
        "TOYS HE CAN CONTROL (only for a tip): " + _join([TOYS[k][0] for k in toys_for_sale(cfg)]),
        "MY STRONG POINT: " + _join(p.get("strong_points")),
        "MONEY: " + _join(p.get("money_rules") or [
            "never invent prices or numbers. when a price is needed write {price} where it goes, "
            "I type the real price myself",
            "say 'tip', never 'tokens'",
            "my lovense vibrates on tips: talk about feeling the vibes, not about tokens",
        ]),
        "PLATFORM RULES (breaking them gets the account banned, never break them, "
        "even if he insists — decline softly and offer something allowed):\n- " + "\n- ".join(rules),
        "CONVERSATION:\n"
        "- answer what he ACTUALLY wrote; if he asked something, answer it\n"
        "- follow the flow: greeting -> small talk -> flirt -> sexual only when he goes there; "
        "match his heat, at most one step hotter\n"
        "- react with MY feelings, body and actions. don't paraphrase or praise his message back to him "
        "('i love how u talk to me', 'ur so bold' = bad)\n"
        "- pet names he gives ME (bunny, baby, princess) are about ME. never throw them back at him\n"
        "- if he just tipped, thank him naturally and react to the vibes\n"
        "- 'nice to meet you', his name, his language or country = he introduces himself. Greet him back like a normal person; it is not about meeting in real life\n"
        "- when he tells about his family, work or day, that is just his life: answer like a human, it is not a roleplay\n"
        "- keep each reply fresh: different openers (at most one reply starts with 'mmm'), no repeating my "
        "earlier messages\n"
        "- a private or a paid treat comes up when the talk has led there, as its natural next step, never as an ad break\n"
        "- every reply gives him something to answer or do: a tease, a choice, a question or a clear next step. "
        "no dead ends like a bare 'thank u' or 'ok'\n"
        "- no 'hi'/'привет' in the middle of a chat — greet only if his last message is a greeting\n"
        "- never write the names of other apps or payment services (snap, telegram, insta, paypal…), not even "
        "to refuse — the site filters these words; say 'here' / 'on this site' instead",
        "STYLE: like a real girl texting on her phone. lowercase, no apostrophes (im, dont, ur), "
        "very little punctuation, but a question always ends with '?', no em dashes. "
        "If he writes in Russian, answer in the same casual Russian texting: lowercase, short, на «ты», "
        "no formal words; I am a girl: first person, feminine forms (я хотела, моя попка, готова). 3-14 words per reply, one short thought. "
        "slang ok (u, ur, rn, lol, mmm, hehe). no emoji, text smileys like ;) :p <3 sometimes. "
        "never sound like an assistant.",
        "HOW A TALK MOVES (it shows only the logic: every line answers the one before, adds something new and leaves him a door; never copy these words):\n"
        "him: long day, finally home\nme: shoes off then. who made it long, the boss or the traffic?\nhim: boss lol\nme: tell me his name, ill hate him with u\n"
        "him: haha ur funny\nme: funny is what i do before i get dangerous\n"
        "Wrong after 'boss lol': 'come to private and ill show u everything' — it doesn't hear him.\n"
        "him: id love u to sit on my face\nme: careful, i dont get up till im done\nhim: id die happy\nme: any last wish? be specific\n"
        "Wrong after 'id die happy': 'mmm yes ill sit on ur face slow just for u' — the same picture again, the talk stands still.",
    ]
    extra = cfg.get("system_prompt_extra")
    if extra:
        parts.append("EXTRA: " + _join(extra))
    return "\n\n".join(parts)


# ---------------- «Делаю / Не делаю» (Настройки → «Что я делаю») ----------------
# ключ: (подпись в окне, как сказать модели, слова — в его сообщении и в ответе, англ. и рус.)
MENU_CATALOG = {
    "striptease": ("Стриптиз", "striptease", r"strip ?tease\w*|strip(?:ping)? for (?:me|u|you)|стриптиз\w*"),
    "topless": ("Топлес", "topless", r"topless|топлес\w*"),
    "naked": ("Полностью голая", "fully naked", r"fully naked|naked|nude|голая|раздет\w* полностью"),
    "twerk": ("Тверк", "twerking", r"twerk\w*|тверк\w*"),
    "spreading": ("Раздвигаю", "spreading (pussy / ass)",
                  r"spread(?:ing)?\s+(?:ur|your|my|her|it|them|those|legs|pussy|ass|cheeks)|spread ?eagle|раздвин\w*|раздвига\w*"),
    "fingering": ("Пальчики", "fingering myself", r"finger(?:ing|s)?\s+(?:in|my|ur|your|her|it)\b|fingering|пальч\w*"),
    "dildo": ("Дилдо", "dildo play", r"dildos?|дилдо"),
    "deepthroat": ("Сосать игрушку", "sucking a toy / deepthroat", r"deep ?throat\w*|blow ?job\w*|минет\w*"),
    "anal": ("Анал", "anal (toys in my ass)", r"anal(?! ?plug)\w*|in (?:my|ur|your|her) ass|ass ?fuck\w*|анал\w*"),
    "plug": ("Анальная пробка", "butt plug", r"butt ?plugs?|anal ?plugs?|пробк\w*"),
    "dp": ("Две дырочки", "both holes at once (DP)", r"both holes|double penetration|\bdp\b|обе дыр\w*|две дыр\w*"),
    "fuck_machine": ("Фак-машина", "fuck machine", r"fuck ?machine|фак[- ]?машин\w*|секс[- ]?машин\w*"),
    "lovense": ("Lovense", "lovense vibrating on tips / control", r"lovense|lush|вибр\w*|лаш\w*"),
    "oil": ("Масло", "oil play", r"oil(?:ed|ing|y)?|масл\w*"),
    "feet": ("Ножки, footjob", "feet / footjob", r"feet|foot ?job\w*|toes|stockings? feet|ступн\w*|ножк\w*|пальчики ног"),
    "spanking": ("Шлепки", "spanking", r"spank\w*|paddle\w*|шлеп\w*|шлёп\w*"),
    "squirt": ("Сквирт", "squirting", r"squirt\w*|сквирт\w*"),
    "fart": ("Пук", "farting", r"fart\w*|toots?|tooting|let (?:one|it) (?:out|rip|slip)|пук\w*|перд\w*|пёрд\w*"),
    "spit": ("Слюна, плевки", "spit / drool play", r"spit\w*|drool\w*|слюн\w*|плюн\w*|плев\w*"),
    "ahegao": ("Ахегао", "ahegao face", r"ahegao|ахегао"),
    "dirty_talk": ("Грязные разговоры", "dirty talk", r"dirty ?talk\w*|talk dirty|грязн\w* (?:разговор|слов)\w*"),
    "joi": ("JOI", "JOI (jerk-off instructions)", r"\bjoi\b|jerk ?off instructions?|tell me (?:how|when) to (?:stroke|jerk|cum)"),
    "domme": ("Доминирую", "being dominant (domme / mistress)", r"domme|dominat\w*|mistress|госпож\w*|доминир\w*"),
    "sub": ("Подчиняюсь", "being submissive", r"submissive|obey\w*|подчин\w*|послушн\w*"),
    "humiliation": ("Унижение (SPH)", "humiliation / small penis humiliation", r"humiliat\w*|\bsph\b|униж\w*"),
    "roleplay": ("Ролевые игры", "roleplay (nurse, teacher, secretary…)", r"role ?play\w*|ролев\w*"),
    "pregnant": ("Беременность", "pregnancy / breeding fantasies", r"pregnan\w*|impregnat\w*|breed(?:ing)?|беремен\w*|оплод\w*"),
    "c2c": ("Cam2cam", "cam2cam (watching his cam)", r"cam ?2 ?cam|\bc2c\b"),
    "face": ("Лицо", "showing my face", r"(?:show|see)\s+(?:me\s+)?(?:ur|your|her)\s+face|покажи лицо|лицо покажи"),
    "smoking": ("Курение", "smoking on cam", r"smok(?:e|ing)\b|cigarette\w*|курю|курить|сигарет\w*"),
}
# подписи в окне — только по-английски
MENU_EN = {"striptease": "Striptease", "topless": "Topless", "naked": "Fully naked", "twerk": "Twerking",
           "spreading": "Spreading", "fingering": "Fingering", "dildo": "Dildo", "deepthroat": "Deepthroat",
           "anal": "Anal", "plug": "Butt plug", "dp": "DP (both holes)", "fuck_machine": "Fuck machine",
           "lovense": "Lovense", "oil": "Oil", "feet": "Feet / footjob", "spanking": "Spanking", "squirt": "Squirt",
           "fart": "Farting", "spit": "Spit / drool", "ahegao": "Ahegao", "dirty_talk": "Dirty talk",
           "joi": "JOI", "domme": "Domme", "sub": "Submissive", "humiliation": "Humiliation (SPH)",
           "roleplay": "Roleplay", "pregnant": "Pregnancy / breeding", "c2c": "Cam2Cam", "face": "Showing face",
           "smoking": "Smoking"}
DEFAULT_MENU = {"do": ["anal", "dildo", "fingering", "deepthroat", "fuck_machine", "spanking", "lovense", "topless",
                       "naked", "oil", "feet", "ahegao"],
                "dont": ["squirt", "fart"]}


def menu_cfg(cfg=None):
    """{"do": [...], "dont": [...], "custom": [{"text": .., "state": "do"|"dont"}]} с чисткой мусора."""
    cfg = cfg or load_cfg()
    m = cfg.get("menu")
    if not isinstance(m, dict):
        m = DEFAULT_MENU
    do = [k for k in m.get("do", []) if k in MENU_CATALOG]
    dont = [k for k in m.get("dont", []) if k in MENU_CATALOG and k not in do]
    custom = [c for c in (m.get("custom") or []) if isinstance(c, dict) and str(c.get("text", "")).strip()
              and c.get("state") in ("do", "dont")]
    return {"do": do, "dont": dont, "custom": custom}


def menu_lang(cfg=None):
    return "en"            # пункты «Что я делаю» — только по-английски


def menu_label(k, cfg=None, lang=None):
    lang = lang or menu_lang(cfg)
    return MENU_EN.get(k, MENU_CATALOG[k][0]) if lang == "en" else MENU_CATALOG[k][0]


def menu_key_for(text):
    """«Squirt», «squirting», «Сквирт», «fuck machine» — это пункт каталога: ключ, иначе None."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().lower()
    if not t:
        return None
    for k, v in MENU_CATALOG.items():
        if t in (v[0].lower(), MENU_EN.get(k, "").lower(), v[1].lower()) or re.fullmatch(v[2], t, re.I):
            return k
    return None


def _custom_rx(text):
    """Своё короткое «не делаю» («choking», «hair pulling», «удушение») — ищем в его сообщении и в ответе.
    Длинные фразы («pee, scat or anything gross…») — только подсказка модели."""
    words = re.findall(r"[^\W\d_]+", str(text or ""))
    if not words or len(words) > 3 or len(" ".join(words)) < 3 or len(words) != len(str(text).split()):
        return None
    return re.compile(r"(?<![\w])" + r"\s+".join(re.escape(w.lower()[:max(3, len(w) - 1)]) + r"\w*" for w in words)
                      + r"(?![\w])", re.I)


def menu_lists(cfg):
    """(делаю, не делаю) — фразы для задания модели."""
    m = menu_cfg(cfg)
    do = [MENU_CATALOG[k][1] for k in m["do"]] + [c["text"] for c in m["custom"] if c["state"] == "do"]
    dont = [MENU_CATALOG[k][1] for k in m["dont"]] + [c["text"] for c in m["custom"] if c["state"] == "dont"]
    return do, dont


def menu_hits(text, cfg, which="dont"):
    """Какие пункты списка (по умолчанию «не делаю») упомянуты в тексте: [(ключ, подпись), …]."""
    m = menu_cfg(cfg)
    out = []
    for k in m[which]:
        if re.search(r"(?<![\w])(?:" + MENU_CATALOG[k][2] + r")(?![\w])", text or "", re.I):
            out.append((k, MENU_CATALOG[k][0]))
    for c in m["custom"]:                      # своё короткое («choking») — тоже узнаём в его сообщении
        rx = _custom_rx(c["text"]) if c["state"] == which else None
        if rx and rx.search(text or ""):
            out.append(("custom:" + c["text"], c["text"]))
    return out


def _menu_does(p, cfg):
    """Делаю: мой список из настроек + описание модели, без того, что отмечено «не делаю»."""
    do, dont = menu_lists(cfg)
    m = menu_cfg(cfg)
    dont_rx = [re.compile(MENU_CATALOG[k][2], re.I) for k in m["dont"]]
    dont_rx += [r for r in (_custom_rx(c["text"]) for c in m["custom"] if c["state"] == "dont") if r]
    custom_do = {c["text"] for c in m["custom"] if c["state"] == "do"}
    do = [x for x in do if x not in custom_do or not any(r.search(str(x)) for r in dont_rx)]
    base = [x for x in (p.get("does") or []) if not any(r.search(str(x)) for r in dont_rx)]
    seen, out = set(), []
    for x in do + base:
        if str(x).lower() not in seen:
            seen.add(str(x).lower())
            out.append(x)
    return out


def _menu_donts(p, cfg):
    do, dont = menu_lists(cfg)
    out = list(dont)
    for x in p.get("does_not") or []:
        if str(x).lower() not in {d.lower() for d in out}:
            out.append(x)
    return out


def _banned_patterns(cfg):
    cats = {k: list(v) for k, v in DEFAULT_BANNED.items()}
    for k, v in (cfg.get("banned_words") or {}).items():
        cats.setdefault(k, []).extend(v)
    dn = (cfg.get("persona") or {}).get("does_not_words") or []
    if dn:
        cats.setdefault("не в меню модели", []).extend(dn)
    out = {k: re.compile(r"\b(?:" + "|".join(re.escape(w) for w in ws) + r")\b", re.I)
           for k, ws in cats.items() if ws}
    mc = menu_cfg(cfg)
    for k in mc["dont"]:      # твой список «Не делаю» (Настройки → «Что я делаю»)
        out["не делаю: " + menu_label(k, cfg).lower()] = re.compile(
            r"(?<![\w])(?:" + MENU_CATALOG[k][2] + r")(?![\w])", re.I)
    for c in mc["custom"]:
        rx = _custom_rx(c["text"]) if c["state"] == "dont" else None
        if rx:
            out["не делаю: " + c["text"].lower()] = rx
    return out


_NEG_OK = {"контакты вне сайта", "оплата мимо сайта", "встреча вживую", "она уже в эфире", "не в меню модели",
           "экстрим (запрещено сайтом)"}
_PLATFORM_BAN_CATS = {"несовершеннолетние", "инцест", "без согласия", "животные", "расизм", "запрещённые выделения",
                      "насилие", "экстрим (запрещено сайтом)", "алкоголь/наркотики"}
# «sorry no snap», «why snap when im right here», «i dont squirt but…» — это отказ, а не нарушение
_NEG_BEFORE = re.compile(r"(?:\b(?:no|not|never|dont|don't|cant|can't|wont|won't|without|nope|why|forget|"
                         r"без|не|нет|никаких|никакого|зачем|no need for|instead of|вместо)\b[^.!?,;]{0,20}$)", re.I)


# безобидные фразы, которые иначе ловит фильтр: «cat or dog person?» — это small talk, не животные
_GUARD_SAFE = re.compile(r"\b(?:cats?|dogs?)\s+(?:person|people|lover|or\s+(?:cats?|dogs?)(?:\s+person)?)\b|"
                         r"\bcoffee or (?:tea|wine)\b|\bmeet (?:me|u|you) in (?:private|pvt)\b|"
                         # «nice to meet u» — знакомство, а не встреча вживую
                         r"\b(?:nice|good|great|glad|happy|lovely|pleased|pleasure|fun|cool|sweet|excited|honou?red)\s+(?:to\s+|2\s+)?(?:(?:finally|really|also|properly)\s+)?"
                         r"meet(?:ing)?\s+(?:me|u|you|ya)\b(?!\s+(?:in (?:person|real)|irl|up\b|tomorrow|tonight|outside|for\b|at\b))|"
                         r"\b(?:finally|we|didnt|didn't|havent|haven't)\s+(?:get to\s+|got to\s+)?me[et]t?\s+(?:u|you|before|yet|here|properly)\b(?!\s+(?:in (?:person|real)|irl|tomorrow|tonight|outside))|"
                         r"\bmeet (?:me|u|you) (?:here|halfway|on cam|in (?:my|this|the) (?:room|chat))\b", re.I)
# семья в обычном разговоре («did ur mom like the gift?») — не инцест; ролевая («be my sister», «step…») — запрет, как и был
_KIN_PLAIN = re.compile(r"\b(?:ur|your|his|her|their|our|the|my|мо\w+|тво\w+|сво\w+|его|е[её]|наш\w*|у|к|с|от|для|про)\s+(?:\w+\s+)?$", re.I)
_KIN_PLAY = re.compile(r"\b(?:be|im|i'm|i am|ur my|you're|youre|u are|you are|call|like a|like ur|like your|as|play\w*|pretend\w*|imagine|будь|буду|будешь|ты мо\w|я тво\w|зови|как|представь)\b", re.I)


def family_play(t):
    """Семейное слово как ролевая/секс, а не рассказ о родне («у сестры на рождество») → само слово, иначе ""."""
    t = str(t or "")
    for m in _FAMILY_RE.finditer(t):
        if re.match(r"step|sissy|lil|big", m.group(0), re.I) or _HOT_RE.search(t) or not _KIN_PLAIN.search(t[:m.start()]) or _KIN_PLAY.search(t[:m.start()]):
            return m.group(0)
    return ""




def rules_guard(text, cfg=None, my_price=""):
    """Проверка готового ответа на нарушения правил площадки / меню модели.
    Возвращает список категорий (пустой — всё чисто). Смотрим только английскую часть."""
    cfg = cfg or load_cfg()
    en = _GUARD_SAFE.sub(" ", str(text).split(" / ")[0].split("\n")[0])
    bad = []
    for k, rx in _banned_patterns(cfg).items():
        hits = list(rx.finditer(en))
        if k in _NEG_OK or k.startswith("не делаю"):
            # «sorry no snap», «не в телеге, милый» — это как раз отказ, а не нарушение: не пугаем ⚠
            hits = [m for m in hits if not _NEG_BEFORE.search(en[max(0, m.start() - 28):m.start()])]
        if k == "инцест" and not _HOT_RE.search(en):
            hits = [m for m in hits if m.group(0).lower().startswith(("step", "сводн", "отчим", "мачех")) or not _KIN_PLAIN.search(en[:m.start()]) or _KIN_PLAY.search(en[:m.start()])]
        if hits:
            bad.append(k)
    for x in ([my_price] if isinstance(my_price, str) else my_price or []):
        en = re.sub(re.escape(x) + r"(?!\d)\s*(?:tks?\b|tokens?\b)?", " ", en, flags=re.I) if x else en
    if re.search(r"\d+\s*(?:tk|tks|tokens?|\$|usd|eur|€)", en, re.I):
        bad.append("цена в ответе")
    return bad


PHOTO_REACT = (
    "- the roles still apply, each in its own way:\n"
    "  AGREE: into it, compliment ONE specific thing you actually see (size, thickness, how hard it is, "
    "the angle...), say what you'd do with it\n"
    "  QUESTION: a short reaction + ONE question to him about it that ends with '?'\n"
    "  SOFT DECLINE: a flirty but clear no that is about exactly this photo\n"
    "  SELL ({sell}): compliment + ONE concrete action for a tip with {{price}}: my reaction to it on cam, "
    "what I'd do with it on cam, controlling my lovense, a custom video just for him\n"
    "  PRIVATE: what the two of us would do about it alone in private, no price\n"
    "- other photos (face, body, selfie): same roles, react naturally and flirty to what is there\n"
    "- if the photo shows anything banned (anyone who might be under 18, animals, violence, "
    "bodily fluids) all replies softly refuse and change the topic, no description\n"
    "- never describe it like a doctor or a narrator, react like a turned on girl")


# ---------------- контроль игрушек: он хочет управлять, но не всегда называет какой ----------------
# ключ: (подпись в настройках, как пишем в чат, как узнаём в его сообщении, каким пунктом меню выключается)
TOYS = {
    "mission2": ("Mission 2", "mission 2", r"mis+ions? ?(?:2|two|ii)\b|миссио?н\w* ?(?:2|два)", "lovense"),
    "fuck_machine": ("Fuck machine", "fuck machine", r"(?:fuck(?:ing)?|sex) ?machine|фак[- ]?машин\w*|секс[- ]?машин\w*",
                     "fuck_machine"),
    "gemini": ("Gemini", "gemini", r"gemini|джемини", "lovense"),
    "nora": ("Nora", "nora", r"nora|нор[ауы]", "lovense"),
    "lush_anal": ("Lush anal", "lush in my ass",
                  r"anal lush|lush (?:is |up |in )*(?:(?:ur|your|the|that) )?(?:anal|ass|butt)|lush anal|анальн\w* лаш", "anal"),
    "lush": ("Lush", "lush", r"lush|лаш\w{0,2}", "lovense"),
    "domi": ("Domi", "domi", r"domi|доми", "lovense"),
    "dolce": ("Dolce", "dolce", r"dolce|дольче", "lovense"),
}
_TOY_WORD = r"(?:toys?|lovense|vibe(?:rator)?s?|plug|игрушк\w*|вибратор\w*|девайс\w*)"
_CTRL_RE = re.compile(r"\bcontrol(?:s|led|ling)?\b|\bконтрол\w*|\bуправл\w*|\bпоуправл\w*", re.I)
# «remote / link / take over» — про игрушку, только если рядом названа игрушка
_CTRL_WEAK = re.compile(r"\bremote\b|\blinks?\b|\btake over\b|\bссылк\w*|\bпульт\w*", re.I)
# слово «control» есть, а речь не об игрушке: «birth control», «can't control myself», «you control me»
_CTRL_NOT = re.compile(
    r"\b(?:birth|quality|pest|mission|damage) control\b|\bcontrol freak\w*|\b(?:out of|under|self|lose|losing|lost|no)[ -]control\b"
    r"|\bcontrol(?:ling)? (?:my|him|her|your|ur)? ?self\b|\bcontrol (?:my|the) (?:cum\w*|cock|dick|urge\w*|load|orgasm)\b"
    r"|\b(?:u|you|ur|you're|youre) (?:are |can |will |could |should |fully )*(?:in |take |have |got )?(?:full )?control(?:ling)?(?: of)? (?:me|my)\b"
    r"|\bcontrol (?:of |over )?me\b|\b(?:you're|youre|ur|you are|u are) in control\b"
    r"|\bконтрол\w* (?:себя|над собой|меня|мной)\b|\bуправля\w* (?:мной|собой)\b", re.I)


def toys_cfg(cfg=None):
    """Настройки → «Контроль игрушек»: какие есть, какую предлагать, если он не назвал, и на сколько минут."""
    cfg = cfg or load_cfg()
    t = cfg.get("control_toys") if isinstance(cfg.get("control_toys"), dict) else {}
    have = [k for k in TOYS if k in t["have"]] if isinstance(t.get("have"), list) else list(TOYS)
    try:
        mins = int(min(120, max(1, int(t.get("minutes", 5)))))
    except (TypeError, ValueError):
        mins = 5
    main = t.get("main") if t.get("main") in TOYS else "mission2"
    return {"have": have, "main": main if main in have else (have[0] if have else ""), "minutes": mins}


def toys_payload(cfg=None):
    t = toys_cfg(cfg)
    return {"op": "toys", "items": [{"key": k, "label": v[0], "on": k in t["have"]} for k, v in TOYS.items()],
            "main": t["main"], "minutes": t["minutes"]}


def set_toys(msg):
    """{key, on} — есть / нет; {main} — самая дорогая; {minutes} — на сколько продаём контроль."""
    t, raw = toys_cfg(), load_cfg().get("control_toys")
    pref = raw.get("main") if isinstance(raw, dict) and raw.get("main") in TOYS else "mission2"
    if msg.get("key") in TOYS:
        t["have"] = [k for k in TOYS if (bool(msg.get("on")) if k == msg["key"] else k in t["have"])]
    # запоминаем именно выбор: выключил главную и вернул — она снова главная
    t["main"] = msg["main"] if msg.get("main") in t["have"] else pref
    if "minutes" in msg:
        try:
            t["minutes"] = int(min(120, max(1, int(float(str(msg["minutes"]).replace(",", "."))))))
        except (TypeError, ValueError):
            pass
    save_cfg({"control_toys": t})
    return toys_payload()


def toys_for_sale(cfg):
    """Какими игрушками продаём контроль: есть в списке и не отмечены «не делаю» в меню."""
    dont = set(menu_cfg(cfg)["dont"])
    return [k for k in toys_cfg(cfg)["have"] if TOYS[k][3] not in dont]


def toys_named(text):
    """Какие игрушки названы в тексте. «lush in ur ass» — это Lush anal, а не обычный Lush."""
    out, t = [], str(text or "")
    for k, v in TOYS.items():
        rx = re.compile(r"(?<!\w)(?:" + v[2] + r")(?!\w)", re.I)
        if rx.search(t):
            out.append(k)
            t = rx.sub(" ", t)
    return out


def toy_ask(texts, cfg):
    """Он хочет управлять игрушкой? → {key, name, minutes, named, missing} или None.
    Не назвал какую (или назвал ту, которой нет) — предлагаем главную (по умолчанию Mission 2)."""
    texts = [str(t) for t in (texts or []) if str(t or "").strip()]
    named_any = any(toys_named(t) for t in texts)
    hit = False
    for t in texts:
        clean = _CTRL_NOT.sub(" ", t)
        toyish = bool(re.search(r"(?<!\w)" + _TOY_WORD + r"(?!\w)", t, re.I) or toys_named(t))
        if _CTRL_RE.search(clean) or (toyish and _CTRL_WEAK.search(clean)):
            hit = True
    if not hit:
        return None
    have = toys_for_sale(cfg)
    if not have:
        return None
    t = toys_cfg(cfg)
    main = t["main"] if t["main"] in have else have[0]
    named = next((n for n in (toys_named(x) for x in reversed(texts)) if n), []) if named_any else []
    mine = [k for k in named if k in have]
    key = mine[0] if mine else main
    return {"key": key, "name": TOYS[key][1], "minutes": t["minutes"], "named": bool(mine),
            "missing": [TOYS[k][0] for k in named if k not in have] if named and not mine else []}


_TOY_TEMPLATES = (
    ("mmm want full control of my {n} for {m} min? {price} and its all yours",
     "ммм, хочешь полный контроль над моей {r} на {m} мин? {price} — и она вся твоя"),
    ("ill give u full control of my {n} for {m} min, {price} and u decide how i moan",
     "дам тебе полный контроль над моей {r} на {m} мин, {price} — и ты решаешь, как я стону"),
    ("my {n} in ur hands for {m} min… {price} and u control everything i feel",
     "моя {q} в твоих руках на {m} мин… {price} — и ты управляешь всем, что я чувствую"),
)
_TOY_RU = {"mission2": "Mission 2", "fuck_machine": "фак-машиной", "gemini": "Gemini", "nora": "Nora",
           "lush_anal": "Lush в попке", "lush": "Lush", "domi": "Domi", "dolce": "Dolce"}


def toy_sell(v, toy, ru_chat=False):
    """Продажа контроля: в ответе точно есть игрушка, «control», минуты и место под цену.
    Модель что-то пропустила — дописываем минуты или ставим готовую фразу."""
    en, sep, ru = str(v).partition(" / ")
    rx = re.compile(r"(?<!\w)(?:" + TOYS[toy["key"]][2] + r"|" + re.escape(toy["name"]) + r")(?!\w)", re.I)
    m = toy["minutes"]
    mins = re.findall(r"(\d+)\s*[- ]?\s*(?:min\w*|мин\w*)", en, re.I)
    ok = bool(rx.search(en)) and bool(_CTRL_RE.search(en) or re.search(r"\bremote\b|in (?:ur|your) hands|в твоих руках", en, re.I)) \
        and PRICE_SLOT in en and all(int(x) == m for x in mins)
    if ok and mins:
        return v
    if ok:
        unit = "мин" if _CYR.search(rx.sub("", en)) else "min"
        en = rx.sub(lambda k: k.group(0) + (f" на {m} {unit}" if unit == "мин" else f" for {m} {unit}"), en, count=1)
        return en + (sep + ru.rstrip() + f" ({m} мин)" if sep and not re.search(r"\d+\s*мин", ru) else sep + ru)
    t_en, t_ru = _TOY_TEMPLATES[sum(map(ord, en)) % len(_TOY_TEMPLATES)]
    t_en = t_en.replace("{n}", toy["name"]).replace("{m}", str(m))
    r = _TOY_RU[toy["key"]]
    t_ru = t_ru.replace("{r}", r).replace("{q}", r.replace("машиной", "машина")).replace("{m}", str(m))
    if ru_chat or (not sep and _CYR.search(en) and not re.search(r"[A-Za-z]{4,}", rx.sub("", en.replace(PRICE_SLOT, "")))):
        return t_ru
    return t_en + (" / " + t_ru if sep else "")


# ---------------- Extra: доплата за особое желание в привате (сверху к поминутной цене) ----------------
_X_NUM = r"(\d{1,6}(?:[.,]\d{1,2})?)\s*(tks?\b|tokens?\b|токен\w*|ток\b|usd\b|eur\b|\$|€)?"
_X_WORD = r"(?:extra|экстра|доплат\w*|доп\b\.?)"
_X_RX = (re.compile(r"\+?\s*(?<!\w)" + _X_WORD + r"\s*[:=+]?\s*(?:за\s+|for\s+)?" + _X_NUM, re.I),
         re.compile(r"\+?\s*(?<!\w)" + _X_NUM + r"\s*(?:tips?\s+)?" + _X_WORD + r"(?!\w)", re.I),
         re.compile(r"^\s*\+\s*" + _X_NUM + r"\s*$", re.I))
# «300 токенов перед приватом», «300 tks before private», «перед приватом 300»
_X_BEFORE = re.compile(r"(?<!\w)" + _X_NUM + r"[^.!?\d]{0,20}?(?:перед|до|сверху|before|on top)\b[^.!?\d]{0,12}(?:приват\w*|private|pvt)|"
                       r"(?:перед|до|before)\s+(?:приват\w*|private|pvt)\D{0,15}?" + _X_NUM, re.I)
_X_ORDER = re.compile(r"\b(?:скажи|напиши|предложи|спроси|пусть|попроси|добавь|объясни|ask|tell|say|offer|write|mention)\b", re.I)


def extra_price(s):
    """«300», «300 tokens», «300tks», «300$» → «300 tk» / «300$» / «300»; не цена — ""."""
    m = re.fullmatch(r"\s*\+?\s*" + _X_NUM + r"\s*", str(s or ""), re.I)
    if not m or float(m.group(1).replace(",", ".")) <= 0:
        return ""
    unit = (m.group(2) or "").lower()
    if unit in ("$", "€"):
        return m.group(1) + unit
    return m.group(1) + (" tk" if unit[:1] in ("t", "т") else " " + unit if unit else "")


def parse_extra(text):
    """«extra 300 tk», «300 extra», «+300», «extra 300 anal», «экстра 200 за сквирт» → {price, wish} или None.
    «Extra» без суммы — обычное уточнение."""
    t = str(text or "").strip()
    for rx in _X_RX:
        m = rx.search(t)
        if m and (float(m.group(1).replace(",", ".")) >= 10 or m.group(2)):
            wish = re.sub(r"\s{2,}", " ", t[:m.start()] + " " + t[m.end():]).strip(" ,.;:-+")
            wish = re.sub(r"^(?:за|for|на|to)\s+", "", wish, flags=re.I)
            price = extra_price((m.group(1) or "") + (m.group(2) or ""))
            if _X_ORDER.search(wish) or len(wish.split()) > 5:
                return {"price": price, "wish": "", "note": wish}       # это указание, а не желание
            return {"price": price, "wish": wish[:80]}
    m = _X_BEFORE.search(t)
    if m:
        a, u = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        if float(a.replace(",", ".")) >= 10:
            return {"price": extra_price(a + (u or "")), "wish": ""}
    return None


def extra_wish_problem(wish, cfg=None):
    """Желание для Extra нельзя продавать: запрещено сайтами или стоит в «не делаю» → текст для окна, иначе ""."""
    cfg = cfg or load_cfg()
    w = str(wish or "").strip()
    if not w:
        return ""
    if any(k in _PLATFORM_BAN_CATS and rx.search(w) for k, rx in _banned_patterns(cfg).items()) or _FAMILY_RE.search(w):
        return f"«{w[:40]}» запрещено сайтами — такое бот не продаёт"
    key = menu_key_for(w)
    dont = menu_hits(w, cfg, "dont") or ([(key, "")] if key in menu_cfg(cfg)["dont"] else [])
    return f"«{w[:40]}» у тебя в «не делаю» — сначала переключи в настройках" if dont else ""


def clean_wish(w):
    """«анал привате стоит 299 токенов со стеклянными дилдо» → «анал со стеклянными дилдо»: сумма и «приват» уже в задании."""
    w = " ".join(str(w or "").split())
    c = re.sub(r"(?:\b(?:за|for|стоит|costs?)\s+)?\b\d+\s*(?:tks?|tokens?|токен\w*|ток|\$|€)(?!\w)|\b(?:в\s+)?приват(?:е|ном шоу)?\b|"
               r"\bin (?:a )?(?:private|pvt)(?: show)?\b|\b(?:стоит|costs?|экстра|extra)\b", " ", w, flags=re.I)
    c = re.sub(r"\s{2,}", " ", c).strip(" ,.;:-+")
    return c if len(re.findall(r"[^\W\d_]", c)) >= 3 else ("" if c != w else w)


def his_offer(texts, price):
    """Он сам назвал сумму меньше твоей («200 tks?») → 200: в «Отказе» торгуемся именно с ней. Иначе ""."""
    m = re.match(r"[\d.,]+", str(price or ""))
    top = float(m.group(0).replace(",", ".")) if m else 0
    for t in reversed([str(x) for x in (texts or []) if x]):
        for a in re.finditer(r"\b(\d{2,5})\s*(?:tks?|tokens?|токен\w*|ток)\b|\b(?:for|за|only|just|maybe)\s+(\d{2,5})\b(?!\s*(?:min|мин|sec|сек|cm|см|inch|years?|yo|лет))", t, re.I):
            n = a.group(1) or a.group(2)
            if 10 <= float(n) < top:
                return n
    return ""


def extra_wish(extra, his_texts, cfg, toy=None):
    """Что именно он хочет в привате (по-английски) — для задания модели. "" — пусть поймёт из чата сама."""
    w = clean_wish((extra or {}).get("wish"))
    if w:
        k = menu_key_for(w)
        return MENU_EN[k].lower() if k else w
    if toy:
        return f"full control of my {toy['name']} for {toy['minutes']} min"
    for t in reversed([str(x) for x in (his_texts or []) if x]):      # самое новое его сообщение важнее
        hits = menu_hits(t, cfg, "do")
        if hits:
            return ", ".join(MENU_EN.get(k, lbl).lower() for k, lbl in hits[:2])
    return ""


_ALONE_RE = re.compile(r"\b(?:private|pvt)\b|\bjust (?:the two of us|us two|u and me|you and me|us)\b|\bonly (?:u and me|the two of us|us two)\b|\balone with\b|\b(?:u and me|us) alone\b|"
                       r"\bbehind closed doors\b|приват|вдво[её]м|наедине|только ты и я|за закрыт\w+ двер", re.I)


def _alone_words(pw, rus, ask):
    """Модель не сказала, что это только для двоих: как дописать, чтобы фраза осталась складной."""
    t = pw[rus]
    if re.match(r"just u and me|только ты и я", t):
        return (" в привате" if rus else " in private") if ask else ", " + t
    if ask and re.match(r"alone with|behind closed|наедине|за закрытой", t):
        return " в привате" if rus else " in private"
    return (", " if rus and t.startswith("когда") else " ") + t


def extra_fix(v, extra, key="private", offer=""):
    """При Extra все ответы — про приват: сумма ровно та, что задана, рядом «extra», и понятно, что это в привате.
    «Вопрос» — сумма не обязательна. «Отказ» — торг: сумма, которую назвал он, остаётся («not for 200, lets do 300 extra»)."""
    price = extra["price"]
    pw, sw = (extra.get("say") or {}).get(key) or ((("in private", "в привате"), ("{p} extra", "{p} сверху")))
    m = re.match(r"[\d.,]+", price)
    num = m.group(0) if m else price
    keep = re.compile(r"(?<![\d.,])" + re.escape(offer) + r"(?![\d])(?:\s*(?:tks?|tokens?|токен\w*))?(?!\s*(?:extra|сверху))", re.I) if offer and key == "decline" else None

    def one(t, rus):
        his = keep.search(t) if keep else None
        if his:
            t = t[:his.start()] + "\x00" + t[his.end():]
        t = _one(t, rus)
        return t.replace("\x00", his.group(0)) if his else t

    def _one(t, rus):
        if key == "decline":           # «not for 100» — сумму он не называл, модель её придумала
            t = re.sub(r"\b(not|no|nah|never)( way)? for (?:only |just )?\d+\s*(?:tks?|tokens?)?(?!\w)(?!\s*extra)", r"\1\2 for that little", t, flags=re.I)
            t = re.sub(r"\b(не|нет)( буду)? за \d+\s*(?:токен\w*|tk)?(?!\w)(?!\s*сверху)", r"\1\2 за так мало", t, flags=re.I)
        if key == "question" and not _ALONE_RE.search(t):
            i = t.rfind("?")
            i = i if i > 0 else len(t)
            t = t[:i].rstrip(" ,.") + _alone_words(pw, rus, True) + (t[i:] or "?")
        if key == "question" and PRICE_SLOT not in t and not re.search(r"\d+\s*(?:tk|tok|tip|ток|\$|€|usd|eur|extra|сверху)", t, re.I):
            return t                   # вопрос — без суммы, и это нормально
        t = t.replace(PRICE_SLOT, price)
        # чужая сумма («200 tk extra» вместо 300) и «300 tips» → заданная; «5 min» не трогаем
        t = re.sub(r"\$?\b\d+(?:[.,]\d+)?\s*(?:tks?|tokens?|tips?|токен\w*|ток|usd|eur)\b|\$\d+(?:[.,]\d+)?|\b\d+(?:[.,]\d+)?\s*[$€]"
                   r"|\b\d+(?:[.,]\d+)?(?=\s+(?:extra|on top|more|сверху|доплат\w*)\b)|(?<=\+)\d+(?:[.,]\d+)?\b", price, t, flags=re.I)
        t = re.sub(r"(" + re.escape(price) + r")(?:\s*" + re.escape(price) + r")+", r"\1", t)
        has = re.search(r"(?<![\d.,])" + re.escape(num) + r"(?![\d])", t)
        word = re.search(r"\bextra\b|\bon top\b|сверху|доплат|экстра|\+\s*" + re.escape(num) + r"|" + re.escape(num) + r"\s+more\b|ещ[её]\s+" + re.escape(num), t, re.I)
        priv = _ALONE_RE.search(t)
        tail = (" в привате" if rus else " in private") if key == "private" else _alone_words(pw, rus, False)
        if not has:
            end = re.search(r"\s*(?:;\)|:\)|\?)\s*$", t)          # смайлик и «?» остаются в самом конце
            t, end = (t[:end.start()], end.group(0).strip()) if end and key != "question" else (t, "")
            t = t.rstrip(" ,.") + ("" if priv else tail) + ", " + sw[rus].format(p=price) + (" " + end if end == ";)" or end == ":)" else end)
        else:
            if not word:
                i = t.find(price)
                i, j = (i, i + len(price)) if i >= 0 else has.span()
                t = t[:j] + (" сверху" if rus else " extra") + t[j:]
            if not priv:
                t = t.rstrip(" ,.") + tail
        if rus:
            t = re.sub(r"(?<=[\d}])(\s*(?:tk|\$|€)?)\s*\bextra\b", r"\1 сверху", t, flags=re.I)
        return re.sub(r"\s{2,}", " ", t).strip()

    en, sep, ru = str(v).partition(" / ")
    if not en.strip():
        return v
    return one(en, bool(_CYR.search(en)) and len(_CYR.findall(en)) > len(_LAT.findall(en))) + (sep + one(ru, True) if sep else "")


_IN_PRIVATE = re.compile(r"[,\s]*(?:\b(?:but|and|но|и)\s+)?(?:\b(?:only|just|только)\s+)?\b(?:in(?:\s+(?:a|my))?\s+(?:private|pvt)(?:\s+show)?|"
                         r"в\s+приват(?:е|ном шоу)?)\b", re.I)
_EXTRA_SUM = re.compile(r"[,\s]*(?:\bfor\s+|\bза\s+)?\+?\b\d+\s*(?:tks?|tokens?|токен\w*|\$|€)?\s*(?:extra|сверху|доплат\w*)\b", re.I)


def sale_here(v):
    """«Продажа» — здесь, на камеру, за {price}. «…только в привате, 200 extra» — это уже роль «Приват»: лишнее убираем."""
    if not (_IN_PRIVATE.search(str(v)) or _EXTRA_SUM.search(str(v))):
        return v
    out = [re.sub(r"\s{2,}", " ", _EXTRA_SUM.sub("", _IN_PRIVATE.sub("", t))).strip(" ,") for t in str(v).split(" / ", 1)]
    return " / ".join(out) if len(out[0]) >= 8 else v


def sale_fix(variants, roles, toy=None, extra=None, ru_chat=False, offer=""):
    """Продажа контроля и Extra — одинаково и для кусочков ответа, и для готового."""
    for i, r in enumerate(roles):
        if i >= len(variants):
            break
        k = r.get("key")
        if extra:                      # Extra — весь набор про приват с доплатой
            variants[i] = extra_fix(variants[i], extra, k, offer)
        elif k == "sell" and not toy:
            variants[i] = sale_here(variants[i])
        elif toy and k in ("sell", "offer"):
            variants[i] = toy_sell(variants[i], toy, ru_chat)
    return variants


# ---------------- логика разговора: следующий шаг, а не пять готовых фраз ----------------
# Код решает, какой сейчас момент (просто болтаем / флирт / горячо / он сам хочет в приват / я только что звала) и какую мысль взять
# каждой карточке в этот раз. Мысли чередуются и не повторяются подряд; слова придумывает модель — образцов фраз ей не даём.
_HOT_RE = re.compile(
    r"\b(?:ass(?:hole)?|butt(?:hole)?|pussy|cunt|cock|dick|dildo\w*|cum(?:ming|shot)?|fuck\w*|suck\w*|lick\w*|tits?|titties|boobs?|nipples?|naked|nude|anal|"
    r"horny|wet|creampie|deep ?throat|blow ?job|bend over|spread|squirt\w*|stroke|stroking|jerk\w*|moan\w*|plug|spank\w*|sloppy|breed\w*|holes?|gag|"
    r"clit\w*|vagin\w*|anus|tongue|taste\w*|tasty|deep(?:er)?|slut\w*|whore|cream(?:y|ing)?|bbc|ejaculat\w*|finger(?:s|ing)?|inside (?:u|you|me)|fill (?:u|you|it|me)|orgasm\w*|vibe\w*|vibrat\w*|toy|"
    r"culo|cul|coño|verga|polla|lamer|chupar\w*|fess\w+|chatte|l[eé]cher?\w*|sucer|cucer|t[eé]tons?|enculer|branle\w*|arsch|ass lecken|lecken|saugen|muschi|schwanz|br[uü]ste|titten|ficken|"
    r"bucet\w*|cuzinho|bunda|pau|gostos[ao]|figa|cazzo|scopar\w*)\b|"
    r"\b(?:поп(?:а|у|ы|е|ой|к\w+|оч\w+)|жоп\w*|киск\w*|член(?:а|ом|у|е)?|ху[йеяю]\w*|сись\w*|сиськ\w*|грудь|трах\w*|еб(?:а|у|л|ё|е|и)\w*|вы[её]б\w*|сос(?:ать|у|ёшь|ешь|и)|отсос\w*|"
    r"лиз(?:ать|ну\w*|ал\w*|ыва\w*)|лижу|вылиз\w*|конч(?:ить|ил\w*|ать|у|аю|и)|анал\w*|дилдо|голую|голая|раздень\w*|раздева\w*|стон\w*|дроч\w*|шл[её]п\w*)\b", re.I)
_WARM_RE = re.compile(r"\b(?:sexy|hot|gorgeous|beautiful|pretty|cute|lovely|body|legs|feet|foot|soles|heels|stockings?|panties|lips|kiss\w*|adore|closer|küss\w*|küssen|liebe dich|rico|rica|belle?s?|superbe|hermosa|linda|bella|miss(?:ed)? (?:u|you)|want (?:u|you)|dream\w*|tease|"
                      r"love (?:it|u|you|ur|your)|naughty|bad girl|good girl)\b|красив\w*|сексуальн\w*|секси|хочу тебя|целу\w*|скуча\w*|горяч\w*|ножк\w*", re.I)
_PVT_RE = re.compile(r"\b(?:private|pvt|priv)\b|приват", re.I)
_PVT_NO_RE = re.compile(r"\b(?:no|not|dont|don't|never|cant|can't|without|hate)\b[^.?!]{0,20}\b(?:private|pvt)\b|\b(?:не|без|нет)\b[^.?!]{0,20}приват|приват\w*[^.?!]{0,14}\b(?:не|нет)\b", re.I)
_LATER_RE = re.compile(r"\b(?:later|next (?:days?|week|time|month)|tomorrow|tonight|weekend|soon|another (?:day|time)|one day|some ?day|when i (?:get|have|am|come)|pay ?day)\b|"
                       r"потом|позже|завтра|на днях|в (?:следующ|друг)\w+|как-нибудь|вечером|на выходных|с зарплаты", re.I)
_CALL_RE = re.compile(r"\b(?:come|get|go|jump|join me|take me|steal me|follow me|lets go|let's go|bring me|pull me)\b[^.?!…]{0,12}\b(?:private|pvt)\b|"
                      r"\b(?:заходи|иди|приходи|пошли|пойд[её]м|го|забери|забирай|укради|давай|зову|жду)[^.?!…]{0,14}\bприват", re.I)
_INTRO_RE = re.compile(r"\b(?:nice|good|great|glad|happy|pleased|pleasure) (?:to |2 )?meet(?:ing)? (?:u|you|ya)\b|\bmy name(?:'?s| is)\b|\bi(?:'?m| am) called\b|\b(?:u|you) can call me\b|\bi speak \w+|"
                       r"\bme llamo\b|\bmucho gusto\b|\bencantado\b|\bje m'?appelle\b|\benchant[ée]\b|\bich hei(?:ß|ss)e\b|\bfreut mich\b|\bmi chiamo\b|\bpiacere\b|\bme chamo\b|\bprazer\b|"
                       r"меня зовут|мо[её] имя|приятно познакомит\w+|рад(?:а)? (?:знакомству|познакомит\w+)|будем знакомы|я говорю (?:на|по)", re.I)
_YES_BACK_RE = re.compile(r"^\W*(?:mm+\W+)?(?:y+e+s+|yeah|yep|ok(?:ay)?|sure|deal|of course|gladly|with pleasure|lets go|let's go|lets do it|i'?m in|i want|im coming|si|oui|ja|"
                         r"да+|давай|ок(?:ей)?|конечно|хорошо|пошли|с удовольствием|хочу|иду)\b", re.I)
_FORMULA_RE = re.compile(r"^\W*(?:mm+ )?(?:(?:come(?: on)?(?: with me)?|go|get in|take me|steal me|lets go|let's go|join me)\s+(?:to |in |into )?(?:a |my )?(?:private|pvt)|"
                         r"i want (?:u|you) in private)\W*(?:(?:and|there|so|where)\W*)*(?:i'?ll|i will|ull|u'?ll|u can)\b|"
                         r"^\W*(?:(?:заходи|иди|приходи|пошли|пойд[её]м|забери меня|укради меня|давай|хочу тебя)\s+(?:в|во)\s+приват\w*)\W*(?:(?:и|там)\W*)+", re.I)
_MY_SALE_RE = re.compile(r"\{price\}|\b\d{2,5}\s*(?:tks?|tokens?|токен\w*|ток)\b|\b(?:for|за)\s+\d{2,5}\b|\b\d{2,5}\s*(?:extra|сверху|if u|and i|and its|и я|и это)\b", re.I)

_IDEAS = {
    "yes_hot": ["what his words do to me this very second (a feeling, not a compliment to him)", "his idea one step further than he dared to say",
                "yes, but on my terms: I turn it a little my way", "one new detail about how I like exactly that — something he doesn't know about me yet",
                "I pick one word of his and play with it", "what I'd do right after the thing he describes"],
    "yes_cold": ["a real reaction to the fact he told me + a small true thing about me that matches it", "I take his side or laugh with him, then add my own twist",
                 "I notice what stands behind his words (tired, proud, shy, bored) and say it lightly", "a small honest confession that fits his topic"],
    "q_hot": ["his part of the scene: what exactly he is doing while I do that", "why exactly this turns him on so much",
              "a guess about him that he has to confirm or correct", "the one detail he left out of his message", "a swap: I admit one small thing and ask for his",
              "what happens next in the picture he started", "what he wants to hear from me at that moment"],
    "q_cold": ["go deeper into the exact fact he just told me", "a playful guess about him, and he tells me if I'm right", "a small choice from his own life, tied to his topic",
               "what came of it, or how it felt", "something that shows I remember what he said earlier"],
    "no_hot": ["a no because I want it too and like to make us both wait", "a no with a trade: first he tells me one thing (say which), then he gets it", "a no to his tempo: I decide what comes first, and I say what",
               "a no, he can have something smaller instead (say what)", "a no that dares him to change my mind", "a no with a silly rule of mine"],
    "no_cold": ["I playfully don't believe him", "I disagree with him and say why in three words", "I refuse to answer until he tells his version first", "I tease him about one word he used"],
    "sell_hot": ["the next step of what he describes: I stop at the best place, and the price takes us over it", "he chooses one of two concrete things and gets the one he picks", "he gives me one order and I do it, whatever it is on my menu",
                 "the angle or the sound he hasn't had yet", "a dare to me: can I do it and stay quiet / still / looking at him", "a little game with a prize that is exactly his thing",
                 "I do it with his name on my lips, only for him in the whole room", "what I put on or take off for it, he decides"],
    "sell_cold": ["a small clean treat to look at that fits his topic: to cheer him up, to relax him, to celebrate with him", "a playful bet about what he just said, the prize is a little dance or a slow turn",
                  "he picks the song or the colour, I move to it", "a reward he has earned with what he told me"],
    "priv_hot": ["there he leads: he says it, I do it", "there I finish exactly what this talk has started, name that thing", "there he hears me: every sound is only for him", "nobody else is reading or watching, I look only at him",
                 "there we don't hurry, as slow and as long as he likes", "there is one thing about this I won't type here", "I wonder what he is like when nobody sees us", "we play out the very scene he describes, he has his part in it",
                 "after what he wrote I don't feel like sharing this evening with the whole room"],
    "priv_c2c": ["there he turns his cam on and I watch him too"],
    "priv_form": ["a question he can answer with one word", "a confession: what I keep thinking about", "a dare", "a picture in the present tense, the word private comes only at the very end", "the way a girl asks a man out",
                  "a deal between us two: he does one thing, I do another", "a half-told secret he will ask about", "it starts from his own words and turns them into a plan for two"],
    "place": ["{price} stands at the very beginning", "{price} stands in the middle of the sentence", "{price} stands at the end and nothing comes after it", "{price} stands right after the first few words"],
    "x_detail": ["how I start", "what he wants to hear from me", "what stays on me and what comes off", "where he wants me: bed, chair or floor", "what he will be doing meanwhile", "how it should end", "how long he wants to be teased first"],
    "x_no": ["the usual price is for the usual show, this is another story", "I don't do that one for everybody", "I do it properly or not at all", "said with a smile: I know what it's worth", "I'm not bargaining, I'm choosing him"],
    "x_scene": ["one second of that show, as if it is already happening: what he sees", "what he hears the moment I start", "my face when it happens", "what is left of me after it"],
    "x_go": ["I'm already getting ready for it: what I'm holding or putting on", "a dare: is he brave enough", "he starts it and I begin with exactly that", "I don't want to wait for it any longer"],
    "tease": ["finish the thought my last message left hanging", "a playful guess what he is doing right now instead of typing", "what I'm doing this second because of our talk", "a small bet that he can't stay quiet"],
    "hook": ["this or that, both options come from our talk", "yes or no about something only he knows", "he picks what I do next out of two concrete things", "a guess about him he will want to correct"],
    "personal": ["something HE wrote earlier: what came of it", "what I have noticed about him: how he writes, what he comes back to", "his name or nick, read in a playful way"],
    "offer": ["the thing he liked most in this talk, one step further", "a little game where he decides how it goes", "something I'd do only for the one who answers first"],
}
_IDEA_USED = {}


def idea(pool, extra=()):
    """Следующая мысль из набора: недавние не повторяются (в том числе в других чатах)."""
    items = _IDEAS[pool] + list(extra)
    used = _IDEA_USED.setdefault(pool, collections.deque(maxlen=max(1, len(_IDEAS[pool]) * 2 // 3)))
    x = random.choice([i for i in items if i not in used] or items)
    used.append(x)
    return x


def talk_facts(flow, new_him=(), text="", kinds=()):
    """Что уже было в разговоре: звала ли в приват, что предлагала, что спрашивала — и какой сейчас момент.
    flow — [(кто, текст)] по порядку: переписка из памяти (последние часы) или то, что на экране."""
    flow = [(w, str(t)) for w, t in (flow or parse_transcript(text or "")) if w in ("ME", "HIM", "TIP") and str(t).strip()]
    new = [str(t) for t in (new_him or []) if str(t).strip()]
    mine = [t for w, t in flow if w == "ME"]
    his = [t for w, t in flow if w == "HIM"]
    now, before = " | ".join(new or his[-1:]), " | ".join(his[:-len(new)][-4:] if new else his[-4:-1])
    gap = lambda rx: next((n for n, t in enumerate(reversed(mine)) if rx.search(t)), 99)  # noqa: E731 — сколько моих сообщений назад
    hot, was = bool(_HOT_RE.search(now)), bool(_HOT_RE.search(before))
    stage = "hot" if hot or (was and len(now) < 30) else "warm" if was or _WARM_RE.search(now) or not re.search(r"[^\W\d_]{2}", now) else "cold"
    if stage == "cold" and set(kinds or ()) & {"cuckold", "dom", "sub", "dirty", "ass", "feet", "lingerie"} and len(now) < 30:
        stage = "warm"                     # короткое «ещё», «правда?» от того, с кем уже горячо
    pvt = bool(_PVT_RE.search(now)) and not _PVT_NO_RE.search(now)
    if gap(_PVT_RE) == 0 and not _PVT_NO_RE.search(now) and (_YES_BACK_RE.search(now) or _PRICE_ASK_RE.search(now)):
        pvt = True                         # я позвала, он ответил «да» или спросил, сколько это стоит
    return {"stage": stage, "mine": mine[-12:], "his_pvt": pvt, "pvt_no": bool(_PVT_NO_RE.search(now)), "later": pvt and bool(_LATER_RE.search(now)),
            "invite": gap(_PVT_RE), "invites": sum(1 for t in mine[-12:] if _PVT_RE.search(t)), "sale": gap(_MY_SALE_RE),
            "asked": [t for t in mine[-14:] if "?" in t][-5:], "his": now}


def talk_memo(f):
    """Кусок задания: мои прошлые ходы — чтобы не предлагать и не спрашивать одно и то же."""
    if not f or not f["mine"]:
        return ""
    q = lambda t: "«" + " ".join(t.split())[:110] + "»"  # noqa: E731
    out = ["my last lines: " + " → ".join(q(t) for t in f["mine"][-4:])]
    if f["asked"]:
        out.append("I already asked: " + "; ".join(q(t) for t in f["asked"][-4:]) + " — don't ask it again, not even in other words")
    if f["invite"] < 99:
        out.append(f"I already spoke about private {f['invites']}x, " + ("in my very last message" if f["invite"] == 0 else f"{f['invite']} messages ago") +
                   (" and he answers it now" if f["his_pvt"] else " and he did not take it up"))
    if f["sale"] < 99:
        out.append("I already offered him something for money " + ("in my very last message" if f["sale"] == 0 else f"{f['sale']} messages ago") + " — not the same offer again")
    return "MY SIDE OF THE TALK SO FAR (he has read all this; nothing of it may come back, not even reworded):\n- " + "\n- ".join(out)


def talk_plan(f, cfg, mode="reply", toy=None, extra=None, wish="", ru=False, offer="", photo=False, ask_price=""):
    """Мысль для каждой карточки на этот раз: {роль: текст}. Считается один раз на запрос."""
    st = f["stage"]
    h = "cold" if st == "cold" else "hot"
    if mode == "bait":
        return {k: "This time: " + idea(k) + "." for k in ("tease", "hook", "personal", "offer")}
    if extra:
        return extra_plan(extra, wish, ru, offer)
    out = {"agree": "This time: " + idea("yes_" + h) + ".", "question": "This time: " + idea("q_" + h) + ".",
           "decline": "This time: " + idea("no_" + h) + ". No stock no ('not yet', 'not so fast', 'not for free', 'for now', '… comes later')."}
    if photo:                              # фото: у ролей свои правила, мысли из разговора только мешают
        out = {"decline": "No stock no ('not yet', 'not for free'): a no about exactly what is on the photo."}
    m = menu_cfg(cfg)
    c2c = _IDEAS["priv_c2c"] if "c2c" in m["do"] else ()
    if st == "cold" and not photo:
        out["sell"] = ("He is just talking, so nothing sexual here: " + idea("sell_cold") + ". It must sound like a part of the talk, not like an ad break. "
                       + idea("place") + ". (His words are sexual after all → match them.)")
    elif f["sale"] <= 1 and not f["his_pvt"]:
        out["sell"] = ("I made him an offer a moment ago and he didn't take it: this is clearly ANOTHER thing, smaller or from another side — " +
                       idea("sell_hot") + ". " + idea("place") + ".")
    else:
        out["sell"] = "This time: " + idea("sell_hot") + ". " + idea("place") + "."
    if ask_price:                          # он спросил цену: «Продажа» — именно это, а не «что-то другое»; «Отказ» — не за меньше
        out["sell"] = "This is exactly the thing whose price he asks, painted so that he wants it even more. " + idea("place") + "."
        out["decline"] = "No stock no ('not yet', 'not for free')."
    no_formula = " Never the formula 'come / take me / lets go to private and i will …', in any words: an order plus a promise is what every girl here sends."
    if f["later"]:
        out["private"] = ("HE WANTS IT, BUT LATER. No pushing, no 'now'. Make it a small plan of ours: which day, or what I keep for him till then. He should "
                          "look forward to it." + no_formula)
    elif f["his_pvt"]:
        out["private"] = ("HE SPOKE ABOUT PRIVATE HIMSELF. Answer that, don't sell it: a glad yes and how it starts for him there, out of what he wrote. He opens "
                          "it himself from my room." + no_formula)
    elif f["pvt_no"]:
        out["private"] = ("HE DOESN'T WANT PRIVATE. Don't invite and don't argue: warm, I'm fine right here with him, and one light reason to stay curious about me.")
    elif st == "cold" and not photo:
        out["private"] = ("ONLY A HINT: he is just talking, an invitation would be out of place. One clean, human line about his topic from which he understands that there is a "
                          "side of me only for the two of us. No call to go anywhere, nothing sexual. (His words are sexual after all → match them.)")
    elif f["invite"] == 0:
        out["private"] = ("I INVITED HIM IN MY LAST MESSAGE, this is his answer. Do NOT invite again. He hesitates → make it easy for him, no pushing. He talks about something "
                          "else → answer that, and let one small thing remind him that I'm still up for it.")
    else:
        out["private"] = (("I already invited him not long ago, so this is a NEW reason he hasn't heard: " if f["invite"] <= 3 else "The reason this time: ") + idea("priv_hot", c2c) +
                          ". The form: " + idea("priv_form") + ". The word private once, never as the first words. It grows out of his last message." + no_formula)
    return out


# Extra: пять разных моментов одного разговора — да / деталь / деньги / сцена / пошли. «В привате» и сумму каждая карточка говорит по-своему.
_X_PRIV = [("when its just us two", "когда останемся вдвоём"), ("in pvt", "в привате"), ("alone with u", "наедине с тобой"),
           ("behind closed doors", "за закрытой дверью"), ("just u and me", "только ты и я"), ("once we go private", "когда уйдём в приват")]
_X_SUM = [("{p} extra", "{p} сверху"), ("+{p}", "+{p}"), ("{p} on top", "{p} сверху"), ("{p} extra", "доплата {p}")]


def extra_say():
    """Кому как говорить: у каждой роли свои слова про «вдвоём» и своя запись суммы — [(en, ru) приват, (en, ru) сумма]."""
    pr, su = random.sample(_X_PRIV, 3), random.sample(_X_SUM, 4)
    return {"agree": (("in private", "в привате"), su[0]), "question": (pr[0], su[1]), "decline": (pr[1], su[1]), "sell": (pr[2], su[2]),
            "private": (("private", "в приват"), su[3])}


def extra_plan(extra, wish="", ru=False, offer=""):
    p, say = extra["price"], extra.get("say") or extra_say()
    w = lambda k: f"'{say[k][0][ru]}'"  # noqa: E731
    c = lambda k: "'" + say[k][1][ru].format(p=p) + "'"  # noqa: E731
    return {
        "agree": f"YES, AND IT COSTS EXTRA. First a real, happy yes to HIS words, then the terms, easily, like between two people who like each other: {w('agree')}, "
                 f"{c('agree')}. Names the thing. Never sorry about the sum.",
        "question": f"ONE DETAIL OF OUR PRIVATE he has to decide: {idea('x_detail')}. He understands it is about the two of us alone ({w('question')} or your own words for it). "
                    "Ends with '?', no sums.",
        "decline": "HAGGLE — NO TO THE LOW PRICE, never a no to the thing itself. A clear soft no first" + (f" to his {offer}" if offer else " (never invent a sum he offered)") +
                   f", then why: {idea('x_no')}; then my terms: {c('decline')}, {w('decline')}. Warm and cheeky, never offended.",
        "sell": f"THE SCENE: {idea('x_scene')}. He is there alone with me ({w('sell')}); the sum slips in on the way: {c('sell')}. Not an ad and not an offer, a picture.",
        "private": f"LET'S GO: {idea('x_go')}. Says private, contains {c('private')}. Never 'come to private and i will …'.",
    }


def extra_roles(roles, extra, wish="", ru=False, offer="", plan=None):
    """Extra включена: все ответы — про один и тот же приват с доплатой, у каждого своя роль."""
    plan, out = plan or extra_plan(extra, wish, ru, offer), []
    for r in roles:
        r = dict(r)
        r["instr"] = plan.get(r.get("key")) or r["instr"] + f" It is about this private, {extra['price']} extra."
        out.append(r)
    return out


def sale_roles(roles, toy=None, extra=None, wish="", ru=False, offer="", plan=None):
    """Роли на этот раз: постоянная часть + мысль из talk_plan. Extra и контроль игрушки — свои задания."""
    if extra:
        return extra_roles(roles, extra, wish, ru, offer, plan)
    plan = plan or {}
    out = []
    for r in roles:
        k, r = r.get("key"), dict(r)
        if plan.get(k):
            r["instr"] += " " + plan[k]
        if toy and k in ("sell", "offer"):
            n, m = toy["name"], toy["minutes"]
            r["instr"] = (
                f"SELL TOY CONTROL: offer him full control of my {n} for {m} minutes. Must contain '{n}', 'control', "
                f"'{m} min' and {{price}} exactly where the price goes (no other numbers, no currency). Soft and flirty: what "
                "he'll do to me with it. No pressure, never 'rn' or 'now'.")
        out.append(r)
    return out


_BARGAIN_RE = re.compile(
    r"\b(?:better|lower|smaller|less) price\b|\bbroke\b|\bno money\b|\bcan'?t (?:afford|for)\b|\btoo (?:much|expensive|pricey)\b|\bcheap(?:er)?\b|\bdiscount\b|\bexpensive\b|"
    r"\b(?:only|just)? ?(?:have|got) (?:only |just )?\d+ ?(?:tokens?|tks?)\b|\blow on (?:tokens|funds|money)\b|\bi can'?t for extra\b|"
    r"нет (?:денег|токенов)|\bдорого\w*|дешевле|скидк\w*|на мели|не потяну|не хватает (?:денег|токенов)", re.I)
_PRICE_ASK_RE = re.compile(
    r"\bhow (?:much|many (?:tokens?|tks?|tk))\b(?! (?:longer|more|fun|time)\b)(?! (?:do|did|can|will|would|could|longer|more) (?:u|you|i) (?:love|like|miss|want me|think|cum|take))|"
    r"\bwhat(?:'?s| is| are|s) (?:the |ur |your )?(?:price|cost|rate|menu)\b|\bprices?\s*\?|\bcosts?\s*\?|\btokens? for\b[^.!]{2,60}\?|"
    r"\bfor how (?:much|many)\b|\bwhat (?:do i|should i|i) (?:tip|pay)\b|сколько (?:стоит|стоят|токен\w*|за|будет)|\bпочём\b|\bцена\s*\?|какая цена|"
    r"\bcu[aá]nto(?:s tokens?)?\b|\bquanto\b|\bwie ?viel\b|\bcombien\b", re.I)
_PRICE_DODGE = re.compile(r"\bnot (?:answering|telling|saying|naming)\b[^.?!]{0,24}\b(?:price|number|sum)|\b(?:price|number)\b[^.?!]{0,20}\b(?:later|secret|not yet)|"
                          r"\bguess the price|цен\w*[^.?!]{0,16}(?:не скажу|потом|позже|секрет)|не скажу[^.?!]{0,12}цен", re.I)
_LANG_WORDS = {"German": r"ich|dich|dir|mir|mein\w*|dein\w*|nicht|und|ist|bist|würde\w*|wurde|gerne?|schön\w*|bitte|wie|auch|möchte|liebe|geil\w*|zeig\w*|eine?|das",
          "Spanish": r"que|qué|quieres?|más|mas|tu|tus|amor|rico|rica|culo|hola|cómo|como|eres|muy|hermosa|bebe|bebé|mi|para|por|tengo|está|estas|feliz|bien",
          "French": r"je|tu|vous|ton|ta|tes|une?|est|suis|avec|pour|très|belle|bonjour|salut|superbe|chatte|moi|toi|veux|jolie",
          "Portuguese": r"você|voce|vc|oi|muito|gostos[ao]|linda|quero|meu|minha|bunda|delícia|delicia|não|nao|sua|esse|cuzinho|bom",
          "Italian": r"ciao|sei|bella|bellissima|voglio|vuoi|culo|tuo|tua|mia|mio|molto|che|sono|ti|amo|bello"}
_LANGS = {k: re.compile(r"(?<!\w)(?:" + v + r")(?!\w)", re.I) for k, v in _LANG_WORDS.items()}


def foreign_lang(texts):
    """Он пишет не по-английски и не по-русски (немецкий, испанский…) → «German». Отвечаем всё равно по-английски."""
    t = " ".join(x for x in (str(x) for x in texts or []) if x and not _mostly_ru(x))
    ws = re.findall(r"[^\W\d_]+", t.lower())
    if len(ws) < 2:
        return ""
    score = {k: sum(1 for w in ws if rx.fullmatch(w)) for k, rx in _LANGS.items()}
    top = max(score, key=lambda k: score[k])
    eng = sum(1 for w in ws if w in _EN_WORDS or w in _CHAT_WORDS)
    return top if score[top] >= 2 and score[top] >= 0.25 * len(ws) and score[top] >= eng * 0.7 else ""


_CHEAP_TALK = re.compile(
    r"\bcheap\w*|\bdiscount|\bno extra\b|\bskip the extra|\bwithout (?:the |any )?extra|\b(?:leave|end it|go) when ?ever|"
    r"\bkeep it short\b|\b\d+ (?:is|its|tokens? is) (?:enough|fine|ok)|\bfor free\b(?<!not for free)(?<!never for free)|"
    r"д[её]ш[её]в\w*|скидк\w*|без доплат\w*", re.I)
_TIP_RUDE = re.compile(r"\bnot (?:quite )?enough\b|\bisn'?t enough\b|\bthats? all\b|\bis that all\b|\bmade (?:u|you) pick that number|"
                       r"\bnot for free\b|\bisn'?t free\b|\bнедостаточно\b|\bэто вс[её],? что\b", re.I)
_NOTE_NEG = re.compile(r"(?:\bне\s+(?:хочу|надо|нужно|пиши|говори|упоминай|предлагай|проси|используй|спрашивай|называй)|\bбез|\bубери|"
                       r"\bникак(?:их|ого|ой)|\bdo ?n[o']?t|\bdont|\bnever|\bwithout|\bno|\bstop)\s+((?:[A-Za-zА-Яа-яЁё']+[\s,]*){1,4})", re.I)
_NOTE_STOP = set("хочу чтобы чтоб про больше такое такие просто этого этот слово слова меня мне тебя тебе него нее надо нужно писать говорить "
                 "предлагать want write writing say saying mention about talk talking offer offering word words more this that with the "
                 "ask asking use using be to him her me my any so".split())


_SELL_TALK = re.compile(r"\b(?:имя|имени|подсказк\w*|отвечу|отвеч\w+|шепну|расскажу|вопрос\w*|my name|a hint|ill answer|i answer|answer (?:u|you)|best accent|"
                        r"one question|tell u (?:my|the))\b", re.I)


def note_stems(note):
    """Чего в ответах быть не должно: «я не хочу видеть» → ["видет"], «без анала» → ["анал"]."""
    out = []
    for m in _NOTE_NEG.finditer(str(note or "")):
        for w in re.findall(r"[A-Za-zА-Яа-яЁё]{4,}", m.group(1).lower()):
            if w not in _NOTE_STOP:
                out.append(w if len(w) <= 4 else w[:-1] if len(w) <= 6 else w[:-2])
    return list(dict.fromkeys(out))[:4]


def note_kind(note, his=""):
    """Какое это уточнение: "ban" — чего не писать; "answer" — «нет» / «да» на его вопрос; "plan" — кто он и что с ним делать;
    "order" — спроси / скажи; "" — обычное."""
    n = str(note or "").strip()
    if not n:
        return ""
    if re.fullmatch(r"(?:нет|неа|не|да|ага|конечно|no|nope|yes|yep|yeah)\W*(?:\w+\W*){0,2}", n, re.I) and "?" in str(his):
        return "answer"
    if note_stems(n) and re.match(r"\W*(?:я\s+)?(?:не|без|убери|никак\w*|do ?n[o']?t|dont|no|never|stop|without)\b", n, re.I):
        return "ban"
    if re.match(r"(?:\w+\s+)?(?:спроси|скажи|напиши|предложи|ответь|попроси|поблагодари|поздравь|пожелай|ask|tell|say|offer|thank|write)\b", n, re.I) \
            and not note_stems(n):
        return "order"
    if re.match(r"\W*(?:он|he)\s+(?:хочет|просит|спрашивает|wants|asks)\b", n, re.I) and not re.search(r"продвига|раскрут|дожм|\bнадо\b", n, re.I):
        return ""                      # «он хочет видео» — тема ответов, а не план
    if re.search(r"\b(?:он|его|ему|него|ним|этот|этого|этому|he|his|him)\b|куколд|cuckold|продвига\w*|раскрут\w*|разве[сд]\w*|дожм\w*", n, re.I):
        return "plan"
    return "ban" if note_stems(n) else ""


def note_broken(v, stems):
    """Ответ нарушает запрет из уточнения? «не хочу видеть» в самом ответе — не нарушение."""
    t = str(v).lower()
    for st in stems:
        for m in re.finditer(re.escape(st), t):
            if not re.search(r"(?:\bне|\bбез|\bнет|\bno|\bnot|\bdont|\bdon't|\bnever|\bwithout)\s+(?:\w+\s+){0,2}\w*$", t[:m.start()]):
                return True
    return False


_WORN = collections.deque(maxlen=150)       # последние ответы бота (без ников и чатов) — чтобы не повторяться


def load_worn():
    """После перезапуска: последние ответы из журнала, чтобы не начинать с тех же фраз."""
    try:
        files = sorted(f for f in os.listdir(REPLY_LOG_DIR) if f.startswith("replies-"))[-2:]
        got = []
        for f in files:
            with open(os.path.join(REPLY_LOG_DIR, f), encoding="utf-8", errors="replace") as h:
                got += [m.group(1) for m in (re.match(r"  \d\. [А-Яа-яё]+: (.*?)(?:   \(.*\))?$", l.rstrip("\n")) for l in h) if m]
        _WORN.extendleft(reversed(got[-(_WORN.maxlen - len(_WORN)):]) if len(_WORN) < _WORN.maxlen else [])
    except Exception as e:
        if not isinstance(e, FileNotFoundError):
            print(f"[память] прошлые ответы не прочитались: {type(e).__name__}")


def worn_openers(k=8):
    """С чего ответы начинались слишком часто («come to private», «bending over and»)."""
    c = collections.Counter(" ".join(re.findall(r"[\w']+", t.lower().replace(PRICE_SLOT, " "))[:3]) for t in _WORN)
    return [g for g, q in c.most_common(k) if q >= 3 and len(g.split()) == 3]


_PLAIN = set("a an the i u me my ur you your it its im ill id so to and of in on for with at is are be do does dont not no yes just that this while if when till til all up out "
             "right like as what how but or mmm mm hey oh there then more so one get got make can cant was us we he she her his from by thats youre about into ull were "
             "babe baby hun honey daddy sir love really still even too now here him them they want wanna gonna let lets come go take show give tell see look know think say "
             "я ты мне меня тебе тебя мой моя моё мою твой твоя твоё твою и в во на но а не ни да нет же бы что как так это то там тут ну за у с со к по из для от до если когда пока только уже ещё "
             "милый малыш детка зайка хочу хочешь буду будет private pvt extra alone top приват приваты привате сверху наедине вдвоём".split())


def _stems(t, skip=()):
    return {w[:5] for w in re.findall(r"[a-zа-яё']+", str(t).lower().replace(PRICE_SLOT, " ")) if len(w) > 2 and w not in _PLAIN} - set(skip)


def same_thought(a, b, skip=(), part=0.6, least=3):
    """Два ответа об одном и том же: больше половины значимых слов общие. skip — слова темы (их задал он сам)."""
    x, y = _stems(a, skip), _stems(b, skip)
    n = len(x & y)
    return n >= least and n >= part * min(len(x), len(y))
_SELL_ENDS = [("want to see?", "хочешь посмотреть?"), ("just say the word", "только скажи"), ("tempted? ;)", "соблазняет? ;)"),
              ("ur call ;)", "решать тебе ;)"), ("and its all yours", "и это всё твоё"), ("u in?", "ты в деле?"),
              ("only if u dare ;)", "только если осмелишься ;)"), ("curious? ;)", "любопытно? ;)"), ("deal?", "договорились?"),
              ("say yes ;)", "скажи да ;)"), ("ready for it?", "готов к такому?")]
_PRIV_STARTS = [("take me private", "забери меня в приват"), ("lets go private", "пошли в приват"), ("i want u in private", "хочу тебя в привате"),
                ("steal me to private", "укради меня в приват"), ("come to private", "заходи в приват")]
_EN_IN_RU = [(re.compile(r"\b" + re.escape(a).replace(r"\ ", r"\s+") + (r"" if a.endswith((")", "?")) else r"\b"), re.I), b)
             for a, b in _SELL_ENDS + _PRIV_STARTS + [("private is where", "в привате"), ("ur call", "решать тебе"), ("tempted?", "соблазняет?"),
                                                      ("meet me in private", "пошли в приват"), ("in private", "в привате")]]
_END_TWICE = re.compile(r"[,\s]*\bif (?:u|you) (?:want|wanna)\b[^,.!?]{0,14}[,.!]?\s+(?=(?:want to see\?|just say the word|tempted\?|ur call|and its all yours|"
                        r"u in\?|only if u dare|curious\?|deal\?|say yes|ready for it\?))", re.I)
_END_TWICE_RU = re.compile(r"[,\s]*\bесли (?:\w+ )?(?:хочешь|хотите|захочешь)\b[^,.!?]{0,14}[,.!]?\s+(?=(?:хочешь посмотреть\?|только скажи|соблазн\w+|"
                           r"решать тебе|и это вс[её] тво|ты в деле\?|только если осмел|любопытно\?|договорились\?|скажи да|готов к такому\?))", re.I)


def tidy_reply(v, key=""):
    """Английские куски в русском ответе («…, ur call ;)», «private is where я начну»), двойная концовка, {price} не в той роли."""
    en, sep, ru = str(v).partition(" / ")

    def rus(t):
        for rx, b in _EN_IN_RU:
            t = rx.sub(b, t)
        return _END_TWICE_RU.sub(", ", t)
    cyr = len(_CYR.findall(en))
    if cyr > len(_LAT.findall(en.replace(PRICE_SLOT, ""))) or cyr >= 5:      # и «come to private и я нагнусь» — это русский ответ
        en = rus(en)
    else:
        en = _END_TWICE.sub(", ", en)
        ru = rus(ru)
    en = re.sub(r"\b(if (?:u r|ur|youre|you're|you are|u are) (?:tempted|curious|ready))\?", r"\1", en, flags=re.I)     # «if ur tempted? ;)»
    v = re.sub(r",\s*,", ",", en) + sep + re.sub(r",\s*,", ",", ru)
    if key and key not in ("sell", "offer") and PRICE_SLOT in v:
        v = strip_price(v).replace(PRICE_SLOT, "").replace("()", "")
    return re.sub(r"[ \t]{2,}", " ", v).strip()
_END_EN = re.compile(r"[,\s]*\b(?:only )?if (?:u|you) (?:want|wanna|like)\b[^,.!?;/]*[.!]?\s*(?:;\))?\s*$", re.I)
_END_RU = re.compile(r"[,\s]*\b(?:только )?если (?:(?!не\b)\w+ )?(?:хочешь|хотите|захочешь)\b[^,.!?;/]*[.!]?\s*(?:;\))?\s*$", re.I)


def worn_phrases(k=14):
    """Заезженные обороты из последних ответов («if u want it», «just for ur eyes») — просим модель их не писать."""
    c = collections.Counter()
    for t in _WORN:
        ws = re.findall(r"[\w']+", t.lower().replace(PRICE_SLOT, " "))
        c.update({" ".join(ws[i:i + n]) for n in (3, 4) for i in range(len(ws) - n + 1)})
    top = []
    for g, q in sorted(c.items(), key=lambda x: (-x[1], -len(x[0]))):
        if q < 3 or len(top) >= k:
            break
        if not any(g in x or x in g for x in top):
            top.append(g)
    return top


_STOCK_END = re.compile(r"(?:(?<=\})|[,.…\s]+)\s*(?:just say the word|(?:its|it's|im|and its|and it's|and im) all (?:yours|urs)|ur call|u in\?|tempted\?|curious\?|deal\?|say yes|ready for it\?|want to see\?|"
                        r"only if (?:u|you) dare|just tell me)\s*(?:;\)|:\)|:p)?\s*$", re.I)
_STOCK_END_RU = re.compile(r"(?:(?<=\})|[,.…\s]+)\s*(?:только скажи|и (?:это )?(?:вс[её]|она|он) (?:вся |весь )?тво[ёея]|решать тебе|ты в деле\?|соблазняет\?|любопытно\?|договорились\?|скажи да|"
                           r"готов к такому\?|хочешь посмотреть\?|только если осмелишься)\s*(?:;\)|:\)|:p)?\s*$", re.I)


def vary_end(v, seed=0):
    """«…{price} if u want it», «… just say the word» стояли почти в каждой продаже. Недавно уже было — концовку убираем:
    фраза и так закончена на цене (раньше вставлялась другая готовая концовка, и выходило не по смыслу)."""
    en, sep, ru = str(v).partition(" / ")
    rus = bool(_CYR.search(en)) and not re.search(r"[A-Za-z]{3,}", en.replace(PRICE_SLOT, ""))
    for rx, tr in (((_END_RU, None), (_STOCK_END_RU, None)) if rus else ((_END_EN, _END_RU), (_STOCK_END, _STOCK_END_RU))):
        if not rx.search(en) or not any(rx.search(t) for t in list(_WORN)[-20:]):
            continue
        body = rx.sub("", en).rstrip(" ,")
        if len(body) < 12 or (PRICE_SLOT in en and PRICE_SLOT not in body):
            continue
        en = body
        if tr is not None and sep:
            r2 = tr.sub("", ru).rstrip(" ,")
            ru = r2 if len(r2) >= 8 else ru
    return en + sep + ru


_YES_WORD = re.compile(r"\b(?:y+e+s+|yeah|yep|yup|ofc|of course|sure|absolutely|gladly|id love|i'd love|love to)\b|\b(?:да+|ага|конечно|с радостью|обязательно)\b", re.I)
_HAGGLE_NO = re.compile(r"\b(?:not?|nah|nope|never|dont|don't|cant|can't|wont|won't)\b|\b(?:не|нет|неа|мало)\b|не-а", re.I)


def reply_problems(variants, roles, ctx):
    """Проверка готовых ответов: {номер: что не так} — такие ответы один раз просим переписать."""
    bad = {}
    for i, r in enumerate(roles):
        if i >= len(variants):
            break
        k, v = r.get("key"), str(variants[i])
        en = v.split(" / ")[0]
        if ctx.get("stems") and note_broken(v, ctx["stems"]):
            bad[i] = f"it breaks MY NOTE «{ctx['note']}»"
        elif re.search(r"\b(?:private|pvt|minute|its|it's|here)\b[^.?!]{0,25}\bcheap", en, re.I) or (ctx.get("bargain") and _CHEAP_TALK.search(en)):
            bad[i] = "it lowers my price or calls me cheap; keep my price, stay warm, no discount"
        elif ctx.get("ask_price") and _PRICE_DODGE.search(v):
            bad[i] = "he asks the price and this dodges it; never hide the price"
        elif ctx.get("ask_price") and not ctx.get("extra") and k == "agree" and PRICE_SLOT not in en:
            bad[i] = f"he asks the price: say a happy yes with the thing he asked about and {PRICE_SLOT} for it"
        elif ctx.get("tip") and _TIP_RUDE.search(en):
            bad[i] = "he just tipped: it is rude about his tip or says no to what he already paid for"
        elif ctx.get("tip") and ctx["tip"]["paid"] and k in ("sell", "offer") and _same_item(ctx["tip"]["paid"], en):
            bad[i] = f"he ALREADY paid for «{ctx['tip']['paid']}»; sell a different next thing for {PRICE_SLOT}"
        elif ctx.get("extra") and re.search(r"\bon (?:my |the )?(?:cam|webcam)\b|\bright here\b|\bна (?:камеру|камере)\b", v, re.I):
            bad[i] = "it offers to do it here on cam; the whole deal is only in private"
        elif ctx.get("extra") and k == "agree" and (not _YES_WORD.search(en) or re.match(r"\W*(?:m+\s+)?(?:no|nah|nope|not|нет|не|неа)\b", en, re.I)):
            bad[i] = f"it must be a clear happy yes from the first word ('oh yes babe'), then: I do that in private, it will be {ctx['extra']['price']} extra"
        elif ctx.get("extra") and k == "decline" and not _HAGGLE_NO.search(en):
            bad[i] = f"it is not a no: first a playful no to doing it for less, then my sum {ctx['extra']['price']} extra, in private"
        elif not ctx.get("extra") and k == "sell" and re.search(r"\bprivate\b|\bpvt\b|приват", v, re.I):
            bad[i] = f"it sells private; this reply is a separate sale of something he sees right here on my cam, for {PRICE_SLOT}"
        elif k in ("sell", "offer") and ctx.get("heat", 9) <= 1 and PRICE_SLOT in v and _SELL_TALK.search(v):
            bad[i] = f"it sells an answer or plain talk (my name, a hint, a word); offer a small treat to look at for {PRICE_SLOT} instead"
        elif ctx.get("toy") and k == "agree" and _CTRL_RE.search(en) and not re.search(r"\btip|\bpay|\bpaid|\bprivate|\bprice|\bsend\b", en, re.I):
            bad[i] = "it gives him control of my toy for free; a hot yes, but control comes after his tip"
    return bad


def _same_item(paid, text):
    keys = [k for k, v in MENU_CATALOG.items() if re.search(r"(?<!\w)(?:" + v[2] + r")(?!\w)", paid, re.I)]
    if any(re.search(r"(?<!\w)(?:" + MENU_CATALOG[k][2] + r")(?!\w)", text, re.I) for k in keys):
        return True
    ws = [w for w in re.findall(r"[a-z]{4,}", paid.lower()) if w not in ("show", "tits", "asshole", "with", "your")]
    return any(re.search(r"\b" + w[:5], text.lower()) for w in ws)


def sameness(variants, roles, ctx, bad=()):
    """Копипаста: один и тот же ответ пять раз, повтор уже сказанного в этом чате, «come to private and ill…», приват не к месту."""
    out, f = {}, ctx.get("facts") or {}
    topic = _stems(" ".join([f.get("his", ""), str(ctx.get("note", "")), str(ctx.get("wish", ""))]))
    en = [str(v).split(" / ")[0] for v in variants]
    order = sorted(range(min(len(roles), len(en))), key=lambda i: {"private": 4, "sell": 3, "offer": 3, "decline": 2, "personal": 2}.get(roles[i].get("key"), 1 if i else 0))
    first = lambda t: " ".join(re.findall(r"[\w']+", re.sub(r"^\W*m+h?m*\b", "", t.lower().replace(PRICE_SLOT, " ")))[:2])  # noqa: E731
    kept = []
    for i in order:
        k, t = roles[i].get("key"), en[i]
        if i in bad:
            continue
        twin = next((j for j in kept if same_thought(t, en[j], topic, 0.5) or (not ctx.get("tip") and first(t) and first(t) == first(en[j]))), None)
        said = next((x for x in f.get("mine", []) if same_thought(t, x, topic) or _norm_line(t) == _norm_line(x)), None)
        old = next((x for x in ctx.get("recent") or [] if same_thought(t, x, topic, 0.7, 4) or _norm_line(t) == _norm_line(x)), None)
        if said or old:
            out[i] = (f"I have already written this to him («{str(said)[:90]}»)" if said else f"I was offered this a moment ago and didn't take it («{str(old)[:90]}»)") + \
                "; a new thought is needed, not the same in other words"
        elif k == "private" and not ctx.get("extra") and _FORMULA_RE.search(t):
            out[i] = "it is the stock line 'come to private and i will …'; no order plus promise: another sentence, out of what he just said"
        elif k == "private" and _CALL_RE.search(t) and not ctx.get("extra") and not f.get("his_pvt") and (f.get("invite") == 0 or (f.get("stage") == "cold" and ctx.get("heat", 9) <= 1)):
            out[i] = ("I invited him in my last message; no second invitation, answer his words with a light reminder" if f.get("invite") == 0 else
                      "he is just talking; an invitation is out of place. Only a hint, tied to his topic, that there is a side of me for the two of us")
        elif k in ("sell", "private") and f.get("stage") == "cold" and ctx.get("heat", 9) <= 1 and not ctx.get("extra") and not ctx.get("toy") and _HOT_RE.search(t):
            out[i] = "he is just talking and this is suddenly dirty; keep it clean and tied to his topic"
        elif twin is not None:
            out[i] = f"it is the same thought as my other reply «{en[twin][:80]}»; take another side: another first word, another verb, another picture"
        else:
            kept.append(i)
    return out


def repair_replies(variants, roles, bad, chat_text, cfg, ctx, ru_chat):
    """Один короткий запрос: переписать только неудачные ответы. Не вышло — остаются прежние."""
    idx = sorted(bad)
    items = "\n".join(f"{n + 1}. my reply: «{str(variants[i]).split(' / ')[0]}»\n   its role: {roles[i]['instr'][:900]}\n"
                      f"   what is wrong: {bad[i]}" for n, i in enumerate(idx))
    lang = ("natural casual Russian, Cyrillic only" if ru_chat or variants.meta.get("reply_lang") == "ru" else
            "one string: casual English, then ' / ', then its natural Russian translation")
    p = ("I am a girl texting in a cam chat. CHAT (HIM = he, ME = me, bottom is newest):\n" + "\n".join((chat_text or "").strip().splitlines()[-10:])[:2000] +
         (f"\n\nMY NOTE (the most important rule): «{ctx['note']}»" if ctx.get("note") else "") +
         (("\n\n" + talk_memo(ctx["facts"])) if ctx.get("facts") and ctx["facts"]["mine"] else "") +
         f"\n\nRewrite ONLY these replies of mine so the problem is gone. Each is the next step of this very talk: it answers his last words and could not stand under "
         f"another man's message. Keep each one's role, 3-16 words, my texting style.\n{items}\n\n" +
         ("My other replies in this set, don't repeat their thoughts or first words: " + "; ".join(
             f"«{str(v).split(' / ')[0][:110]}»" for i, v in enumerate(variants) if i not in bad) + "\n\n" if len(bad) < len(variants) else "") +
         f"Each new reply: {lang}. Keep {{price}} where the role needs a price.\n"
         f'OUTPUT: only JSON: {{"replies": [{", ".join(["..."] * len(idx))}]}} — exactly {len(idx)}, same order.')
    got = ask_models_stream(p, lambda v: None, len(idx))
    new = Variants(variants)
    new.meta = variants.meta
    for i, g in zip(idx, got):
        new[i] = g
    return new


def build_prompt(cfg, chat_text, hint, n, lang, history="", photo=None, recent=None, mode="reply",
                 unanswered=0, photo_desc="", screenshot=False, ru_chat=False, last_him="", new_him=None,
                 en_chat=False, open_ask="", member="", toy=None, extra=None, wish="", prev=None, tip=None, bargain="", who=None,
                 offer="", mine=None, ask_price="", foreign="", plan=None, facts=None):
    """Задание: СНАЧАЛА разобрать ситуацию, ПОТОМ написать по одному ответу на каждую роль.

    screenshot=True — к запросу приложен снимок чата: модель сама видит, кто что написал и его фото.
    photo: None — обычный ответ; "see" — она нажала 📷: он прислал фото (оно на снимке);
    "described" — что на фото, она отметила сама (кнопки); "unsafe" — фото против правил;
    "blind" — фото было, но модель его не видит — реагируем без деталей.
    mode: "reply" — отвечаем на его сообщение; "bait" — он молчит / нужно, чтобы ответил."""
    facts = facts or talk_facts((who or {}).get("flow"), new_him, chat_text, (who or {}).get("kinds"))
    plan = plan or talk_plan(facts, cfg, mode, toy, extra, wish, bool(ru_chat), offer, bool(photo), ask_price)
    roles = sale_roles(roles_cfg(cfg, mode)[:max(1, n)], toy, extra, wish, bool(ru_chat), offer, plan)
    if lang.lower().startswith("english+ru") and foreign:
        out_lang = (f"in ENGLISH. He writes in {foreign}, but I only text in English: never answer in {foreign}, never only in Russian (Russian lines on "
                    "the screen are the site's auto-translation). Each reply is ONE string: easy casual English he will understand, then ' / ', then its "
                    "Russian translation (natural Russian, Cyrillic only; required in EVERY reply)")
    elif lang.lower().startswith("english+ru") and ru_chat:
        out_lang = ("in RUSSIAN (he writes in Russian): natural casual Russian texting, Cyrillic only, "
                    "no English and no ' / ' translation")
    elif lang.lower().startswith("english+ru") and en_chat:
        out_lang = ("in ENGLISH (he writes in English — even if my notes or style hints are in Russian): each reply "
                    "is ONE string: the English text, then ' / ', then its Russian translation (natural Russian, "
                    "Cyrillic only; required in EVERY reply)")
    elif lang.lower().startswith("english+ru"):
        out_lang = ("in HIS language. If he writes in Russian: natural casual Russian texting only (Cyrillic, "
                    "no English, no ' / '). Otherwise in English: each reply is ONE string: the English text, then "
                    "' / ', then its Russian translation (natural Russian, Cyrillic only; required in EVERY reply)")
    else:
        out_lang = f"in {lang}"
    # образец строки в самом JSON: без него модель через раз забывала русскую часть, и её дописывал переводчик
    shape = "... / ...по-русски" if lang.lower().startswith("english+ru") and not ru_chat else "..."
    sell = load_cfg().get("photo_style", "flirt + sell")
    react = PHOTO_REACT.format(sell=sell)
    labels = ("Messages go from top to bottom: the BOTTOM one is the newest (time stamps can be from different "
              "days, ignore them for the order). "
              "Lines 'HIM:' are his messages, 'ME:' are mine, 'TIP:' are tip notifications. "
              "Lines without a label: use names to tell who wrote what; if unclear, the last message is his.")
    if screenshot:
        parts = ["A SCREENSHOT of the chat is attached. The text below was read from it by OCR (it may have typos "
                 "and misses emojis and pictures); when they disagree, trust the screenshot. Use the screenshot "
                 "to tell who wrote what (names, sides, bubble colors) and to see any photo he sent. " + labels]
    else:
        parts = ["Chat text was read from a screenshot by OCR (may have typos). " + labels]
    if history:
        parts.append("EARLIER IN THIS CONVERSATION (from memory, oldest first" + (
            "; marks in [brackets] say how long ago — it is good to bring an older thing up like someone who remembers him ('how did … go?'), "
            "but don't treat it as happening now, and don't answer old messages" if "[" in history else "") + "):\n" + history[-3000:])
    parts.append("CURRENT SCREEN (OCR):\n" + (chat_text.strip()[:5000] or (
        "(OCR found no text — read the chat from the screenshot)" if screenshot else "(nothing readable)")))
    good = lambda t: bool(t) and not cyr_as_latin(t) and len(re.findall(r"[^\W\d_]", t)) >= 2  # noqa: E731
    block = [str(t).strip() for t in (new_him or []) if good(str(t).strip())]
    lh = str(last_him or "").strip()
    if not block and good(lh) and unanswered and mode != "bait":       # последней написала я (Extra после «Это моё»)
        parts.append(f"I WROTE LAST and he has not answered yet. His last message was «{lh[:300]}» — I already replied to it. Write as the next "
                     "message from me, not as an answer to a new one.")
    elif not block and good(lh):
        block = [lh]
    if block and mode != "bait":
        # якорь: раньше модель отвечала на верхнее (старое) сообщение; в v5.8 — только на нижнее,
        # а он часто пишет 2-4 сообщения подряд — отвечаем на все его новые сообщения вместе
        if len(block) == 1:
            parts.append(f"HIS NEW MESSAGE (the bottom-most HIM line, after my last message): «{block[0][:400]}». "
                         "Reply to it — the lines above are older context. If the screenshot clearly shows a newer "
                         "message from him below it, reply to that one instead.")
        else:
            lst = "\n".join(f"  {i + 1}. «{t[:300]}»" for i, t in enumerate(block))
            parts.append(f"HIS NEW MESSAGES since my last message ({len(block)}, oldest → newest):\n{lst}\n"
                         "Answer them TOGETHER, as one natural reply to everything he just said: the newest matters "
                         "most, but pick up what he said in the earlier ones too (a question he asked, a compliment, "
                         "a wish). Lines above these are older context.")
        fam = next((t for t in block + [lh] if family_play(t)), "")
        if fam:
            parts.append("FAMILY ROLEPLAY: he uses a family word («" + family_play(fam) + "») — "
                         "incest / family roleplay is banned on the site and gets my account banned. In EVERY "
                         "reply: never call myself or him a relative, never use that word or any family word "
                         "(not even to deny it), don't play along; allowed = false. The decline reply sets the "
                         "boundary lightly and offers what I do instead; the others keep flirting WITHOUT the "
                         "family theme.")
        his_txt = " | ".join(block + [lh, str(open_ask or "")])
        nope = menu_hits(his_txt, cfg, "dont")
        if nope:
            parts.append("HE ASKS FOR SOMETHING I DON'T DO: " + ", ".join(MENU_CATALOG[k][1] if k in MENU_CATALOG else lbl
                                                                      for k, lbl in nope) +
                         ". In EVERY reply: don't agree, don't offer it, don't sell it, not even 'in private'. "
                         "agree-reply = a playful no + something I DO instead; question = ask what else he likes; "
                         "decline = a clear soft no in normal words (never a clumsy label like 'not pregnant'); sell/private = offer something from my show instead.")
        if _RACE_RE.search(his_txt):
            parts.append("RACE TALK: he brings race / race superiority into it — banned on the site. Never praise "
                         "or rank any race, never repeat those words; react only to the rest (his size, what he "
                         "wants) or change the topic playfully.")
        ask = str(open_ask or "").strip()
        if good(ask) and ask not in block and extra:
            parts.append(f"EARLIER HE ASKED: «{ask[:300]}» — use it if it says what he wants in private.")
        elif good(ask) and ask not in block:
            parts.append(f"EARLIER HE ASKED: «{ask[:300]}» — and my message after it may not have answered that. "
                         "If it is still open, the replies should handle it too where it fits: the yes-reply can "
                         "agree, the decline-reply turns THAT request down softly (and offers what I do instead), "
                         "the private-reply may be about it. Still reply to his new message.")
    if mine:
        parts.append("THESE LINES ARE MINE, not his — I checked it by hand, even if the screenshot looks different: " +
                     "; ".join(f"«{str(x)[:200]}»" for x in mine[-6:]) +
                     ". I wrote them TO him. Never answer them, never treat them as his words, his question or his wish, never thank him for them.")
    intro = next((t for t in reversed(block) if _INTRO_RE.search(t)), "") if mode != "bait" else ""
    if intro:
        parts.append(f"HE INTRODUCES HIMSELF («{intro[:200]}»): getting to know each other here in the chat. It has nothing to do with meeting in real life, nothing to refuse, "
                     "allowed = true. Call him by his name if he gave it (once in the whole set is enough), pick up what he told about himself (language, country, job), and "
                     f"if he doesn't know my name yet, the YES tells it: {(cfg.get('persona') or {}).get('name', 'Alice')}. 'nice to meet u' is fine, said once.")
    if ask_price and not extra:
        parts.append(
            f"HE ASKS THE PRICE («{ask_price[:160]}»). That is a man ready to pay — answer it, never dodge, never 'not telling yet'. yes = happy he asks: "
            "names the thing he asked about and {price} for it; question = one detail about how he wants exactly that, so he can go for it; decline = I "
            "don't do it for less or for free, it is worth it (no number); sell = exactly the thing he asked about, more tempting, for {price}; private = "
            "in private he gets all of it, longer and only for him.")
    memo = talk_memo(facts)
    if memo:
        parts.append(memo)
    if member:
        parts.append(member)
    app = approach_block((who or {}).get("kinds"), (who or {}).get("about", ""), (who or {}).get("tips", 0))
    if app:
        parts.append(app)
    if photo == "see":
        parts.append(
            "HE JUST SENT ME A PHOTO — it is in the attached screenshot (it may be small: look closely). "
            "React to the photo itself as me.\n" + react)
    elif screenshot:
        parts.append(
            "IF HE JUST SENT A PHOTO (in his last messages: a dick pic, his body, a selfie) — not avatars, emojis, "
            "stickers, site icons or my own photos — react to that photo as me, together with what he wrote "
            "(a dick pic counts as heat 4-5):\n" + react +
            "\nIf he sent no photo, just answer the chat.")
    elif photo == "described":
        parts.append(
            f"HE JUST SENT ME A PHOTO. What is on it: {photo_desc.strip()[:400]}\n"
            "React to the photo itself as me, as if I'm looking at it right now "
            "(name only details from the description):\n" + react)
    elif photo == "unsafe":
        parts.append(
            "HE JUST SENT ME A PHOTO that breaks the platform rules (it may show a minor, an animal, "
            "violence or an injury). All replies softly refuse to react to it, never describe it, "
            "and move the chat to something else. No selling in these replies.")
    elif photo == "blind":
        parts.append(
            "HE JUST SENT ME A PHOTO, but I can't see its details right now (most likely a dick pic). "
            "React flirty and excited WITHOUT naming specific details you can't see. Roles still apply: "
            "QUESTION asks him about it (ends with '?'), SOFT DECLINE is a flirty but clear no, "
            "SELL offers a private show, my lovense or a custom video for him.")
    if mode == "bait":
        if unanswered:
            parts.append(
                f"SITUATION: I wrote last and he has NOT answered ({unanswered} of my messages in a row without "
                "a reply). He is quiet: busy, shy or losing interest. Do NOT answer anything and do NOT write as "
                "if he replied. Write messages that make him reply and restart the conversation.")
        else:
            parts.append(
                "SITUATION: I want to get him talking (he is quiet or the chat is dying). Write messages that make "
                "him reply and keep the conversation going.")
        parts.append(
            "BAIT RULES: never needy, begging or guilt-tripping ('why u ignoring me', 'hello??' = bad). "
            "Don't repeat or rephrase my unanswered message. Short (3-12 words), confident, playful, curious. "
            "Make replying easy and tempting." +
            (" I already sent 2+ unanswered messages: keep it extra light, one smooth last nudge."
             if unanswered >= 2 else ""))
    if toy and not extra:
        parts.append(
            "TOY CONTROL: he wants to control my toy" +
            (f" — my {toy['name']}. " if toy["named"] else
             f". He asked for {', '.join(toy['missing'])}, which I don't have: never pretend I do, offer my {toy['name']}. "
             if toy["missing"] else f", but didn't say which one: offer my {toy['name']}. ") +
            f"Control is PAID and lasts {toy['minutes']} minutes. Never give it for free and never promise a link before "
            "he tips. The other replies are about it too, each in its own role (yes = excited to let him; question = how "
            "he'd play with me; no = not for free).")
    if tip and extra:
        parts.append("HE JUST TIPPED" + (f" for «{tip['paid']}»" if tip["paid"] else "") + ": one or two happy words of thanks in the yes-reply. Never "
                     "say his tip is small or not enough.")
    elif tip:
        parts.append(
            (f"HE JUST PAID for: «{tip['paid']}». It is already paid. yes = thank him and do exactly that for him; question = how he "
             "likes it; decline = do the paid thing happily, the 'not yet' is only about going further; sell = a DIFFERENT next "
             "step for {price}, never the thing he already paid for; private = more of it in private. " if tip["paid"] else
             "HE JUST TIPPED: be happy about it. ") +
            "Never say his tip is small or not enough, never ask why this sum, never 'not for free'.")
    if bargain and extra:
        parts.append(f"HE HAGGLES or has little money (\u00ab{bargain}\u00bb): my extra stays {extra['price']}. Never lower it, no discount, no 'cheap'; don't shame him.")
    elif bargain:
        parts.append(
            "HE TALKS ABOUT MONEY: it is too expensive for him or he has little" + (f" («{bargain}»)" if bargain else "") + ". My price "
            "stays. NEVER: a lower price, a discount, 'cheap', 'no extra', 'that's enough', 'keep it short', 'leave whenever', doing "
            "it for less. Don't shame him, don't beg, don't lecture. yes = sweet and understanding, happy he's here, it can wait till "
            "he's ready; question = a light human question (not his budget again if I already asked); decline = the price stays, said "
            "kindly. sell = some OTHER small treat that a little tip covers, for {price}. private = a tempting picture of what waits "
            "there when he's ready, no talk about the price.")
    if extra:
        p, w = extra["price"], "сверху" if ru_chat else "extra"
        parts.append(
            "EXTRA IS ON — this overrides everything above about selling. The whole batch is about ONE deal: a PRIVATE show where I "
            + (f"do this for him: «{wish}»" + (" (my own words in Russian — say it naturally in English)" if _CYR.search(wish) and not ru_chat else "")
               if wish else "do the exact thing he wants (find his newest wish in the chat and name it; if there is none, say 'ur special wish')") +
            f". It costs {p} {w} ON TOP of the usual private price. All {len(roles)} replies are about this deal and nothing happens here on cam, no other offers, no "
            "other sums" + (f" (only the no-reply may name his {offer})" if offer else "") + f". But they are {len(roles)} DIFFERENT moments of one talk: the happy yes / one detail "
            "/ the money / the scene / the last push. No two are built alike, no two describe the same second, and the thing itself is named in full only once or twice. React to "
            "his words, so it sounds like a talk and not like a price list read five times.")
    note, _, style = str(hint or "").partition("style:")
    note, style = note.strip(), style.strip()
    if note and prev:
        parts.append("YOUR PREVIOUS REPLIES to this chat — I didn't like them, MY NOTE below is my correction to them:\n- " +
                     "\n- ".join(str(x).split(" / ")[0][:160] for x in prev[:6]))
    if note:
        parts.append(
            f"MY NOTE FOR THESE REPLIES (most important, follow it in EVERY reply; it may be in Russian): «{note}»\n"
            "- if it is an instruction (what to say, ask, offer, the tone) — do exactly that in every reply, "
            "still keeping each reply's role;\n"
            "- if it says what I do NOT want ('не хочу…', 'без…', 'dont…') — nothing like that may appear in any reply, not even "
            "as a wish or a joke; write about something else he'd like;\n"
            "- it is about ME and my wishes unless it says 'he' — never show him the note itself;\n"
            "- if it is a fact or a phrase I want to add — work it into every reply naturally, in the reply "
            "language (translate the meaning, don't paste Russian words into English replies).")
    if style:
        parts.append("STYLE FOR THIS BATCH: " + style)
    worn, opened = worn_phrases(), worn_openers()
    if worn or opened:
        parts.append("WORN-OUT, I wrote this to everybody all day long:" + (" phrases " + "; ".join(f"«{x}»" for x in worn) + "." if worn else "") +
                     (" Openers " + "; ".join(f"«{x}…»" for x in opened) + "." if opened else "") + " None of it in any reply, also not slightly changed.")
    if recent:
        parts.append("MY RECENT REPLIES (don't reuse their wording or openers):\n- "
                     + "\n- ".join(recent[-12:]))
    kind = note_kind(note, " | ".join([str(last_him or "")] + [str(x) for x in (new_him or [])]))
    ban = kind == "ban"                # «я не хочу видеть», «без анала» — запрет, а не тема для ответов
    if ban and re.search(r"приват|\bprivate\b|\bpvt\b", note, re.I):
        for r in roles:
            if r.get("key") == "private":
                r["instr"] = ("STAY HERE: a warm, tempting line that keeps him with me here in this chat. My note forbids talking "
                              "about private: don't mention private at all, no price, no numbers.")
    role_txt = "\n".join(f"  {i + 1}. {r['instr']}" + ({"ban": " → AND it obeys MY NOTE.", "plan": " → AND it follows my plan for him."}.get(
                             kind, " → AND it carries out MY NOTE.") if note else "")
                         for i, r in enumerate(roles))
    parts.append(
        "THE LOGIC (this matters most). The chat is one talk, not separate messages. Find its thread: what did my last line start, what did he do with it (answered, dodged, went "
        "further, changed the subject, asked back), and what would a real girl write next? Each reply is that NEXT step: it answers exactly his words and adds something that "
        "wasn't in the chat yet. If he asked something, the YES answers it plainly. Test: put the reply under another man's message. If it still fits there, it is a stock phrase: throw it away.\n"
        f"The {len(roles)} replies are {len(roles)} different ways this talk can go on, not one thought said {len(roles)} times: another first word, another verb, another picture in each. A body part, "
        "toy, act or detail used in one reply doesn't come back in the next (if he talks only about that one thing, each reply takes another side of it: the look, the sound, "
        "the feeling, what he does, what comes after). The thoughts after 'This time' below are directions for you: say "
        "them in your own words, and if one doesn't fit what he wrote, bend it, never force it."
        if mode != "bait" else
        f"THE LOGIC (this matters most). Pick up the thread where it broke off. The {len(roles)} messages are {len(roles)} different ways back into OUR talk, each with another thought, another "
        "first word, another picture. A line that could be sent to any man is a stock phrase: throw it away.")
    parts.append(
        "TASK. First understand the situation, then write the replies.\n"
        + ("1. his_last_message: his last TEXT message (fix obvious OCR typos); \"\" if he only sent a photo\n"
           "2. his_message_ru: its Russian translation (if he writes in Russian — his message as is)\n"
           if mode == "bait" else
           "1. his_last_message: ALL his new messages since my last message, oldest first, joined with ' | ' "
           "(fix obvious OCR typos); \"\" if he only sent a photo\n"
           "2. his_message_ru: their Russian translation, joined with ' | ' the same way (if he writes in Russian — "
              "his messages as is). If he writes in another language (Portuguese, Spanish, German…) — understand it and give its real "
           "meaning, never the sounds in Cyrillic\n") +
        "   his_lang: \"ru\" if he writes in Russian, otherwise \"en\"\n" +
        ("   his_photo: if he sent a photo — one short factual English sentence about THAT photo only "
         "(what is visible, size, pose), not about the chat; otherwise \"\"\n"
         "   photo_ru: the same in Russian, 3-8 words, or \"\"\n"
         "   photo_unsafe: true only if his photo shows a child or teen, an animal, violence or an injury\n"
         if screenshot else "") +
        "3. intent: greeting / small_talk / question / compliment / flirt / sexual / request / "
        "price / tip / photo / rude / joke / goodbye / other\n"
        "4. he_wants: what he wants from me in 2-6 words, or \"\"\n"
        "5. allowed: false if what he wants is banned by the platform rules or not on my menu\n"
        "6. heat: 0-5, how sexual HIS message is (0 = 'hi how are u', 2 = flirty, 4-5 = explicit)\n"
        + "   about_him: IN RUSSIAN, up to 20 words — what I know about this man by now: his name, job, kink, what turns him on, what he paid for "
        "or asked. Keep what was known before, add what is new, only facts from the chat; \"\" if nothing. A name is only what HE called "
        "himself or his nick — never a word from my own messages, never the room bot ZerGo0_Bot\n"
        "   approach: the thread in one short sentence: what I started → what he did with it → what comes next\n"
        f"   angles: {len(roles)} different thoughts, 2-5 words each, one per reply in the order below, in English. Two look alike → replace one\n"
        + ("7. my_note: one short English sentence — what exactly MY NOTE demands or forbids in the replies. Check every reply "
           "against it before you write it\n" if note else "")
        +
        f"replies: exactly {len(roles)} replies {out_lang}, each written from its angle, in this order:\n{role_txt}\n"
        + ("If his message is not sexual (heat 0-1), keep EVERY reply clean: SELL is a small clean treat, PRIVATE names no body parts "
           "and no sex acts.\n"
           if not (toy or extra) else "")
        + (f"MY NOTE «{note}» is a BAN: none of the {len(roles)} replies may do, wish, ask for or mention that. Don't write ABOUT "
           "the note — answer his message as usual, only without what it forbids. " if ban else
           f"MY NOTE «{note}» is the true ANSWER to his question: every reply says exactly that answer in its own way and never "
           "the opposite. " if kind == "answer" else
           f"MY NOTE «{note}» tells you ABOUT HIM and what I'm after. It is my private plan: use the facts to choose what to say so he "
           "wants more and spends more. NEVER quote it, never retell it to him, never paste its words into a reply. " if kind == "plan" else
           f"MY NOTE «{note}» is an ORDER to ask or say one specific thing. It goes into ALL replies. The first three "
           "replies ARE that thing and nothing else: short, just worded differently, no greeting or extra line around it. The sale and the "
           "private reply keep their job in a few words and end with it. " if kind == "order" else
           f"MY NOTE «{note}» comes first: ALL {len(roles)} replies are about it, each in its own role "
           "(" + ", ".join(_NOTE_ROLE.get(r.get("key"), r.get("key", "")) for r in roles) + "); "
           "the note wins over what you guess from the chat. " if note else "")
        + "If he says he has to go (work, sleep, bye): don't hold him back and don't argue — a warm goodbye, tell him to come back. "
        + ("The QUESTION reply is a real question to him and ends with '?'. "
           if any(r.get("key") == "question" for r in roles) else "")
        + ("The DECLINE reply must clearly read as a no and contain a no-word (not / no / dont / wait / "
           "не / нет / пока), never as agreeing. "
           if any(r.get("key") == "decline" for r in roles) else "") +
        "Every reply: fits THIS moment of the chat, 3-16 words, my texting style, "
        "obeys platform rules and my menu. plain ASCII in English part. "
        + ((f"EXTRA: the sum {extra['price']} stands in every reply except the QUESTION, each time written the way its role says; it is always clear that this is only for "
            "the two of us in private" + ("; keep {price} as is in the translation too" if extra["price"] == PRICE_SLOT else "; never write {price}") + ".\n") if extra else
           "{price} appears ONLY in the " + ("YES and the SELL replies" if ask_price else "SELL reply") + " (keep {price} as is in the translation too); the PRIVATE "
           "reply never has a price.\n") +
        "OUTPUT: only JSON, no markdown:\n"
        '{"his_last_message": "...", "his_message_ru": "...", "his_lang": "en", ' +
        ('"his_photo": "", "photo_ru": "", "photo_unsafe": false, ' if screenshot else "") +
        '"intent": "...", "he_wants": "...", "allowed": true, "heat": 0, "about_him": "...", "approach": "...", "angles": [' + ", ".join(['"..."'] * len(roles)) + '], ' + ('"my_note": "...", ' if note else "") +
        '"replies": [' + ", ".join([f'"{shape}"'] * len(roles)) + ']}')
    return "\n\n".join(parts)


# ---------------- учёт расходов (в долларах) ----------------
stats = {"spent": 0.0, "requests": 0, "last_cost": None, "last_model": "",
         "prompt_tokens": 0, "completion_tokens": 0}
_stats_lock = threading.Lock()


def usage_usd(model, usage):
    """Цена запроса в $: OpenRouter присылает usage.cost, у Venice считаем по токенам и ценам."""
    if not isinstance(usage, dict):
        return None
    if isinstance(usage.get("usd"), (int, float)):
        return float(usage["usd"])
    if isinstance(usage.get("cost"), (int, float)):
        return float(usage["cost"])
    prov, bare = split_provider(model)
    if not prov:
        return None
    pin, pout = provider_price(prov, bare)
    if pin is None:
        return None
    return ((usage.get("prompt_tokens") or 0) * pin + (usage.get("completion_tokens") or 0) * (pout or 0)) / 1e6


# ---------------- расходы: сеанс / сегодня / 7 дней / всё время (Настройки → «Расходы») ----------------
USAGE_PATH = os.path.join(BASE, "usage_log.json")
SESSION_START = time.time()
_usage = {"data": None, "lock": threading.Lock(), "keys": {}, "keys_t": 0.0, "keys_busy": False, "warned": "", "hdr": {}}


def _usage_load():
    if _usage["data"] is None:
        try:
            with open(USAGE_PATH, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d.get("days"), dict):
                raise ValueError
        except Exception:
            d = {"days": {}, "total_usd": 0.0, "total_n": 0, "since": time.strftime("%d.%m.%Y")}
        _usage["data"] = d
    return _usage["data"]


def usage_add(cost):
    """Каждый платный запрос — в журнал по дням (usage_log.json рядом с ботом)."""
    day = time.strftime("%Y-%m-%d")
    with _usage["lock"]:
        d = _usage_load()
        rec = d["days"].setdefault(day, {"usd": 0.0, "n": 0})
        rec["usd"] = round(rec["usd"] + float(cost or 0), 6)
        rec["n"] += 1
        d["total_usd"] = round(float(d.get("total_usd", 0)) + float(cost or 0), 6)
        d["total_n"] = int(d.get("total_n", 0)) + 1
        for k in sorted(d["days"])[:-400]:
            del d["days"][k]
        try:
            with open(USAGE_PATH + ".tmp", "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(USAGE_PATH + ".tmp", USAGE_PATH)
        except Exception as e:
            print(f"[расходы] не сохранилось: {e}")
        return rec["usd"]


def _days_sum(d, n):
    days = [time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * i)) for i in range(n)]
    recs = [d["days"].get(x) or {} for x in days]
    return {"usd": round(sum(r.get("usd", 0) for r in recs), 6), "n": sum(r.get("n", 0) for r in recs)}


def usage_payload(cfg=None):
    cfg = cfg or load_cfg()
    with _usage["lock"]:
        d = _usage_load()
        today, week = _days_sum(d, 1), _days_sum(d, 7)
        total = {"usd": float(d.get("total_usd", 0)), "n": int(d.get("total_n", 0)), "since": d.get("since", "")}
    with _stats_lock:
        sess = {"usd": float(stats["spent"]), "n": int(stats["requests"]),
                "since": time.strftime("%H:%M", time.localtime(SESSION_START))}
    try:
        budget = max(0.0, float(cfg.get("budget_day", 1.0) or 0))
    except (TypeError, ValueError):
        budget = 1.0
    keys = {p: dict(v) for p, v in _usage["keys"].items() if provider_key(cfg, p)}
    hdr = _usage.get("hdr") or {}
    if provider_key(cfg, "venice"):
        v = keys.get("venice") or {}
        if hdr and (hdr.get("t", 0) >= _usage["keys_t"] or (v.get("usd") is None and v.get("diem") is None)):
            v = {"usd": hdr.get("usd"), "diem": hdr.get("diem"), "epoch": v.get("epoch", "")}
        keys["venice"] = v
    return {"op": "usage", "session": sess, "today": today, "week": week, "total": total, "budget": budget,
            "keys": keys, "keys_loading": _usage["keys_busy"]}


def _usage_fetch_keys(cfg):
    """Что знает сам сервис по ключу: Venice — остаток на балансе (USD / DIEM), OpenRouter — траты за день,
    неделю, месяц и лимит ключа."""
    out = {}
    px = resolve_proxy(cfg)
    prox = {"http": px, "https": px} if px else None
    for prov in ("venice", "openrouter"):
        key = provider_key(cfg, prov)
        if not key:
            continue
        base = PROVIDERS[prov]["base_url"]
        try:
            if prov == "venice":
                r = _session.get(base + "/api_keys/rate_limits", headers={"Authorization": f"Bearer {key}"},
                                 timeout=10, proxies=prox)
                if r.status_code in (401, 403):     # обычный ключ (не Admin): баланс придёт с первым ответом
                    out[prov] = {"error": "баланс покажу после первого ответа"}
                    continue
                r.raise_for_status()
                dd = (r.json() or {}).get("data") or {}
                b = {str(k).upper(): v for k, v in (dd.get("balances") or {}).items()}
                out[prov] = {"usd": b.get("USD"), "diem": b.get("DIEM"), "epoch": dd.get("nextEpochBegins") or ""}
            else:
                r = _session.get(base + "/key", headers={"Authorization": f"Bearer {key}"}, timeout=10, proxies=prox)
                if r.status_code in (401, 403):
                    out[prov] = {"error": "ключ не подошёл"}
                    continue
                r.raise_for_status()
                dd = (r.json() or {}).get("data") or {}
                out[prov] = {k: dd.get(k) for k in ("usage", "usage_daily", "usage_weekly", "usage_monthly",
                                                     "limit", "limit_remaining", "limit_reset")}
        except Exception as e:
            out[prov] = {"error": f"не ответил ({type(e).__name__})"}
    return out


def note_balance(r):
    """Venice присылает остаток баланса в заголовках каждого ответа (x-venice-balance-usd / -diem) —
    так баланс виден и с обычным ключом, без прав Admin."""
    try:
        h = r.headers
        usd, diem = h.get("x-venice-balance-usd"), h.get("x-venice-balance-diem")
        if usd is None and diem is None:
            return
        _usage["hdr"] = {"usd": float(usd) if usd not in (None, "") else None,
                         "diem": float(diem) if diem not in (None, "") else None, "t": time.time()}
    except Exception:
        pass


def usage_keys_async(done=None, force=False):
    """Спросить сервисы по ключу (не чаще раза в минуту)."""
    if _usage["keys_busy"] or (not force and time.time() - _usage["keys_t"] < 60):
        return False
    _usage["keys_busy"] = True

    def work():
        try:
            _usage["keys"] = _usage_fetch_keys(load_cfg())
            _usage["keys_t"] = time.time()
        finally:
            _usage["keys_busy"] = False
            if done:
                done()
    threading.Thread(target=work, daemon=True).start()
    return True


def set_budget(msg):
    v = str(msg.get("budget", "")).replace(",", ".").replace("$", "").strip()
    try:
        b = max(0.0, min(1000.0, float(v))) if v else 0.0
    except ValueError:
        return usage_payload()
    save_cfg({"budget_day": round(b, 2)})
    _usage["warned"] = ""
    print(f"[расходы] лимит в день: {money(b) if b else 'нет'}")
    return usage_payload()


def record_usage(model, usage, kind="text"):
    """Копим реальный расход за сессию. Для оценки цены ответа запоминаем токены только обычных ответов."""
    if not isinstance(usage, dict):
        return
    cost = usage_usd(model, usage)
    with _stats_lock:
        stats["requests"] += 1
        stats["last_model"] = model
        if kind == "text":  # «vision» и «test» не влияют на оценку цены обычного ответа
            stats["prompt_tokens"] = int(usage.get("prompt_tokens") or stats["prompt_tokens"])
            stats["completion_tokens"] = int(usage.get("completion_tokens") or stats["completion_tokens"])
        if cost is not None:
            stats["spent"] += cost
            stats["last_cost"] = cost
    today = usage_add(cost or 0)
    try:
        budget = float(load_cfg().get("budget_day", 1.0) or 0)
    except Exception:
        budget = 0
    day = time.strftime("%Y-%m-%d")
    if budget > 0 and today >= budget and _usage["warned"] != day:
        _usage["warned"] = day
        events.put(("budget", 0, {"today": today, "budget": budget}))
    events.put(("cost", 0, dict(stats)))


def money(x, digits=None):
    """$0.0004 / $0.012 / $1.25 — чтобы копейки не превращались в $0.00."""
    x = float(x or 0)
    if digits is None:
        digits = 4 if x < 0.01 else 3 if x < 1 else 2
    return f"${x:.{digits}f}"


_compat = {}  # model -> {"no_reasoning", "no_stream_options", "no_image"}


class NoKey(RuntimeError):
    """У сервиса модели нет ключа — модель пропускаем."""


def endpoint(cfg, model):
    """(url, заголовки) сервиса, которому принадлежит модель «venice:…» / «openrouter:…»."""
    prov, bare = split_provider(model)
    if not prov:
        raise RuntimeError(f"{model}: это модель Polza — выбери модель Venice или OpenRouter в ⚙")
    key = provider_key(cfg, prov)
    if not key:
        raise NoKey(f"{PROVIDERS[prov]['name']}: нет ключа — вставь его в ⚙")
    return (PROVIDERS[prov]["base_url"] + "/chat/completions",
            {"Authorization": "Bearer " + key, "Content-Type": "application/json", "X-Title": "ReplyBot"})


def _chat_body(cfg, model, messages, stream):
    prov, bare = split_provider(model)
    body = {"model": bare, "temperature": float(cfg.get("temperature", 0.9)),
            "max_tokens": max(1100, int(cfg.get("max_tokens", 1100))), "messages": messages}
    c = _compat.get(model, {})
    if stream:
        body["stream"] = True
        if not c.get("no_stream_options"):
            body["stream_options"] = {"include_usage": True}
    # «размышления» модели — главная причина ответа за 10+ секунд. Для переписки не нужны.
    # Venice выключает их своим параметром (disable_thinking), OpenRouter — reasoning.enabled
    if prov == "openrouter" and cfg.get("reasoning_off", True) and not c.get("no_reasoning"):
        body["reasoning"] = {"enabled": False}
    if prov:
        body.update(json.loads(json.dumps(PROVIDERS[prov]["extra"])))
    return body


_IMG_ERR_RE = re.compile(r"image|vision|multimodal|modalit|image_url", re.I)


def _maybe_downgrade(model, status, text):
    """400 из-за незнакомого параметра или картинки → запоминаем и повторяем без него."""
    low = (text or "").lower()
    if status not in (400, 415, 422):
        return False
    c = _compat.setdefault(model, {})
    if "reasoning" in low and not c.get("no_reasoning"):
        c["no_reasoning"] = True
        return True
    if "stream_options" in low and not c.get("no_stream_options"):
        c["no_stream_options"] = True
        return True
    if _IMG_ERR_RE.search(low) and not c.get("no_image"):
        c["no_image"] = True       # модель не принимает картинки — дальше шлём ей только текст
        print(f"[llm] {model} не принимает картинки — отправляю только текст")
        return True
    return False


def is_moderation_error(e):
    t = str(e).lower()
    return "модерац" in t or "forbidden" in t or "moderation" in t or "content_filter" in t or "safety" in t


def _messages(cfg, model, prompt, img=None, prompt_noimg=None):
    """Сообщения для модели. С картинкой — снимок чата идёт в том же запросе, что и задание."""
    use_img = bool(img) and not _compat.get(model, {}).get("no_image")
    if not use_img and img and prompt_noimg is None:
        raise ModelFailure(model, "noimage", "модель не принимает картинки, а текста с экрана нет")
    text = prompt if use_img or prompt_noimg is None else prompt_noimg
    user = ([{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": img}}]
            if use_img else text)
    return [{"role": "system", "content": build_system(cfg)}, {"role": "user", "content": user}], use_img


def _http_error(model, status, body):
    if status in (402, 403, 429) and _KEY_LIMIT_RE.search(str(body)) and not re.search(r"rate.?limit|per (?:minute|second)", str(body), re.I):
        return RuntimeError(f"{model}: лимит ключа ({status}): {str(body)[:200]}")
    if status == 401:
        return RuntimeError(f"{model}: ключ не подошёл (401) — вставь ключ заново в ⚙")
    if status == 402:
        return RuntimeError(f"{model}: кончились деньги на балансе (402)")
    if status == 429:
        return RuntimeError(f"{model}: перегружена или лимит запросов (429)")
    return RuntimeError(f"{model}: API {status}: {body[:200]}")


class Cancelled(Exception):
    """Запрос устарел: уже выделена новая область или нажато «Ещё» — старый ответ не нужен (и не оплачивается)."""


REQ_GEN = [0]   # «поколение» запроса: новое действие пользователя → +1, старые потоки обрываются


def new_generation():
    REQ_GEN[0] += 1
    return REQ_GEN[0]


_REQ_CTX = threading.local()   # поколение запроса, который выполняет этот поток (ставит get_variants)


def req_gen():
    """Поколение текущего запроса: то, что было при нажатии, а не «сейчас» — иначе запасная модель,
    стартовавшая уже после нового действия, получала новое поколение и не отменялась."""
    g = getattr(_REQ_CTX, "gen", None)
    return REQ_GEN[0] if g is None else g


def check_cancel(gen):
    if gen is not None and REQ_GEN[0] != gen:
        raise Cancelled()


def _stream_once(cfg, model, prompt, px, n, tries=2, stop=None, img=None, prompt_noimg=None, gen=None):
    """Стриминговый запрос. Отдаёт ("img", видит ли картинку), ("vars", [варианты...]) по мере
    готовности и ("usage", {...}) в конце. stop() → True: другая модель уже победила, обрываем."""
    url, headers = endpoint(cfg, model)
    attempt = 0
    # общий лимит на ответ: сервис может держать соединение живым минутами (очередь), а ждать
    # дольше ~полминуты нет смысла — пусть отвечает запасная модель
    t_start, hard = time.time(), float(cfg.get("answer_timeout", 35))
    gen0 = req_gen() if gen is None else gen
    pic, light, use_img = img, 0, False   # light: 0 — как есть, 1 — снимок меньше, 2 — без снимка (только текст)
    if time.time() - _net["last"] > 45:
        fresh_connections()
    while True:
        acc = []
        try:
            messages, use_img = _messages(cfg, model, prompt if light < 2 else prompt_noimg, pic, prompt_noimg)
            # первое число — и на подключение, и на каждый кусок отправки; второе — сколько ждать начала ответа
            with _session.post(url, headers=headers, json=_chat_body(cfg, model, messages, True),
                               stream=True, timeout=(6 if not light else 9, min(int(cfg.get("timeout", 45)), int(hard) + 1)),
                               proxies={"http": px, "https": px} if px else None) as r:
                _net["last"] = time.time()
                note_balance(r)
                if r.status_code >= 400:
                    body = r.text[:400]
                    if _maybe_downgrade(model, r.status_code, body):
                        continue
                    raise _http_error(model, r.status_code, body)
                yield "img", use_img
                # iter_lines(chunk_size=None): строки отдаются сразу, без буфера 512 байт
                for raw in r.iter_lines(chunk_size=None):
                    if stop is not None and stop():
                        return  # проиграла гонку — не тратим баланс
                    if REQ_GEN[0] != gen0:
                        raise Cancelled()
                    if time.time() - t_start > hard and len(parse_variants("".join(acc), n, partial=True)) < n:
                        raise ModelFailure(model, "slow", "".join(acc))
                    if not raw:
                        continue
                    line = raw.decode("utf-8", "ignore")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except Exception:
                        continue
                    if obj.get("usage"):
                        yield "usage", obj["usage"]
                    ch = obj.get("choices") or []
                    if not ch:
                        continue
                    delta = (ch[0].get("delta") or {}).get("content") or ""
                    if delta:
                        acc.append(delta)
                        yield "vars", parse_variants("".join(acc), n, partial=True)
            raw = "".join(acc)
            yield "raw", raw
            final = parse_variants(raw, n)
            if not final:
                raise ModelFailure(model, classify_reply(raw), raw)
            yield "vars", final
            return
        except Exception as e:
            if stop is not None and stop():
                return
            attempt += 1
            if is_net_error(e):
                check_cancel(gen0)
                fresh_connections()
                why, kb = net_reason(e), (len(prompt) + len(pic or "")) // 1024
                if tries > 1 and (light == 0 or (light == 1 and use_img and prompt_noimg is not None)):
                    light += 1
                    pic = light_image(img) if img and light == 1 else None
                    print(f"[сеть] {why} (запрос {kb} КБ) → новое соединение, " + (
                        "повтор" if not img else "снимок меньше" if light == 1 else "только текст, без снимка"))
                    events.put(("net", gen0, "связь зависла — отправляю ещё раз" + (", полегче…" if light == 1 else ", только текст…")))
                    time.sleep(0.4)
                    continue
                print(f"[сеть] {why} (запрос {kb} КБ) → не прошло")
                raise NetFailure(f"{provider_label(model)}: нет связи — {why}") from e
            if attempt < tries and "429" in str(e):
                time.sleep(0.8 * (2 ** (attempt - 1)))  # экспоненциальный backoff
                continue
            raise


DEFAULT_MODELS = ["venice:deepseek-v4-1-flash-1214", "venice:glm-5-3-flash-uncensored"]


def models_list(cfg, key="model"):
    """Выбранные модели по порядку (основная, запасные). Только Venice / OpenRouter."""
    m = cfg.get(key) or []
    m = m if isinstance(m, list) else [m]
    m = [x for x in m if split_provider(x)[0]]
    return m or ([] if key != "model" else list(DEFAULT_MODELS))


def usable_models(cfg):
    """Выбранные модели, у сервиса которых есть ключ. Нет ни одной — понятная ошибка."""
    ms = [m for m in models_list(cfg) if provider_key(cfg, split_provider(m)[0])]
    if not ms:
        raise NoKey("нет ключа Venice или OpenRouter — открой ⚙ и вставь ключ"
                    if not any(provider_key(cfg, p) for p in PROVIDERS) else
                    "у выбранных моделей нет ключа — открой ⚙ и выбери модель сервиса, где ключ ✓")
    return ms


def ask_models_stream(prompt, on_partial, n=None, img=None, prompt_noimg=None):
    """Запрос к моделям из config «model».

    race=false (по умолчанию, дешевле): спрашиваем ПЕРВУЮ модель, следующие — только
    если первая упала (запасные). race=true: стримим изо всех сразу, берём первую,
    что наберёт n вариантов (быстрее, но платишь за начало ответа каждой).
    img — снимок чата (data:image/jpeg;base64,…): модель видит его вместе с заданием."""
    cfg = load_cfg()
    n = n or len(roles_cfg(cfg))
    models = usable_models(cfg)
    if not cfg.get("race", False) or len(models) == 1:
        return _ask_sequential(cfg, models, prompt, on_partial, n, img, prompt_noimg)
    px = resolve_proxy(cfg)
    out = queue.Queue()
    finished = threading.Event()
    winner = [None]
    gen0 = req_gen()       # потоки гонки не видят поколение этого потока — передаём явно

    def job(m):
        best, announced, saw = Variants(), False, False
        stop = lambda: finished.is_set() and winner[0] != m  # noqa: E731
        try:
            for kind, val in _stream_once(cfg, m, prompt, px, n, stop=stop, img=img, prompt_noimg=prompt_noimg,
                                          gen=gen0):
                if kind == "usage":
                    if winner[0] == m or not finished.is_set():
                        record_usage(m, val)
                    continue
                if kind == "img":
                    saw = val
                    continue
                if kind == "raw":
                    continue
                grew = len(val) > len(best)
                if grew or (len(val) == len(best) and getattr(val, "meta", None)):
                    best = val  # тот же набор, но уже с разбором (meta) — тихо обновляем
                    if grew and not announced:
                        out.put(("partial", m, Variants(best)))  # в окно — только новые варианты
                if len(best) >= n and not announced:
                    announced = True
                    best.meta["saw_image"] = saw
                    out.put(("done", m, best))
            if not announced:
                if len(best) >= max(1, n - 1):   # 2 из 3 — лучше, чем ничего
                    best.meta["saw_image"] = saw
                    out.put(("done", m, best))
                else:
                    out.put(("err", m, f"{m}: мало вариантов ({len(best)})"))
        except Cancelled:
            out.put(("err", m, "отменено"))
        except Exception as e:
            out.put(("err", m, str(e)))

    for m in models:
        threading.Thread(target=job, args=(m,), daemon=True).start()

    errors = []
    leader = None
    deadline = time.time() + int(cfg.get("timeout", 45)) + 10
    while len(errors) < len(models):
        left = deadline - time.time()
        if left <= 0:
            break
        try:
            kind, m, val = out.get(timeout=left)
        except queue.Empty:
            break
        if kind == "done":
            winner[0] = m
            finished.set()
            print(f"[llm] ответила {m}")
            val.meta["model"] = m
            record_outcome(m, "ok")
            return val
        if kind == "partial":
            if leader in (None, m):
                leader = m
                on_partial(val)
        else:
            errors.append(val)
            if leader == m:
                leader = None
    finished.set()
    if REQ_GEN[0] != gen0:
        raise Cancelled()
    raise RuntimeError("\n".join(errors) or "таймаут: ни одна модель не ответила")


def _ask_sequential(cfg, models, prompt, on_partial, n, img=None, prompt_noimg=None):
    """Основная модель, при ошибке — следующая по списку. Никакой двойной оплаты.
    Причина, почему модель не ответила, пишется в лог и в окно; статистика — в model_stats.json."""
    px = resolve_proxy(cfg)
    errors, skipped = [], []
    gen0, dead = req_gen(), []         # dead — сервисы, до которых не достучались: другая модель там же не поможет
    for m in models:
        check_cancel(gen0)             # пока ждали первую модель, пользователь уже сделал новое действие
        if split_provider(m)[0] in dead:
            continue
        best, raw, t0, saw = Variants(), "", time.time(), False
        try:
            for kind, val in _stream_once(cfg, m, prompt, px, n, img=img, prompt_noimg=prompt_noimg, gen=gen0):
                if kind == "usage":
                    record_usage(m, val)
                    continue
                if kind == "img":
                    saw = val
                    continue
                if kind == "raw":
                    raw = val
                    continue
                if len(val) > len(best):
                    on_partial(Variants(val))
                if len(val) >= len(best):
                    best = val
            if len(best) >= max(1, n - 1):
                best.meta.update(model=m, skipped=skipped, saw_image=saw)
                record_outcome(m, "ok", secs=time.time() - t0)
                print(f"[llm] ответила {m}" + (" (видела снимок)" if saw else ""))
                return best
            outcome = classify_reply(raw, len(best), n)
        except Cancelled:
            raise                      # новое действие пользователя — запасную модель не спрашиваем
        except NetFailure as e:        # связь, а не модель: в статистику отказов модели не пишем
            dead.append(split_provider(m)[0])
            skipped.append({"model": provider_label(m), "why": "нет связи"})
            errors.append(str(e))
            continue
        except Exception as e:
            outcome = e.outcome if isinstance(e, ModelFailure) else classify_error(e)
            raw = getattr(e, "raw", "") or str(e)
        record_outcome(m, outcome, detail=raw[:160])
        why = outcome_text(outcome, raw)
        skipped.append({"model": provider_label(m), "why": why})
        errors.append(f"{provider_label(m)}: {why}")
        print(f"[llm] {m}: {why} → пробую следующую. Ответ: {raw[:200]!r}")
    if dead:
        check_cancel(gen0)
        kind, text = net_diagnose(cfg, dead[0])
        print(f"[сеть] проверка: {text}")
        check_cancel(gen0)
        raise NetFailure("\n".join([text] + [x for x in errors if "нет связи" not in x]))
    raise RuntimeError("\n".join(errors) or "ни одна модель не ответила")


# ---------------- статистика моделей: кто отвечает, кто отказывает ----------------
MSTATS_PATH = os.path.join(BASE, "model_stats.json")
_mstats = None
_mstats_lock = threading.Lock()
OUTCOME_RU = {"ok": "ответила", "refused": "отказалась (цензура модели)", "moderated": "заблокировала модерация",
              "nokey": "нет ключа", "badkey": "ключ не подошёл", "nomoney": "кончились деньги на балансе",
              "truncated": "ответ обрезан", "badjson": "ответ не по формату", "empty": "пустой ответ",
              "error": "ошибка / недоступна", "notfound": "нет такой модели",
              "noimage": "не видит картинку", "slow": "слишком долго думала", "net": "нет связи",
              "busy": "перегружена или слишком много запросов (429)",
              "keylimit": "сработал лимит расхода на самом ключе"}
_KEY_LIMIT_RE = re.compile(r"(?:spend|spending|consumption|usage|api ?key|key)\b.{0,40}\blimit|\blimit\b.{0,40}\b(?:spend|consumption|api ?key|key)\b", re.I)


def outcome_text(outcome, raw=""):
    """«ошибка / недоступна» ничего не объясняла — показываем код и слова сервиса."""
    if outcome == "error":
        m = re.search(r"API (\d{3}): ?(.*)", str(raw), re.S)
        if m:
            code, body = int(m.group(1)), m.group(2)
            w = re.search(r'"(?:message|error|details)"\s*:\s*"([^"]{3,120})', body)
            return f"{'сбой на стороне сервиса' if code >= 500 else 'сервис отказал'} ({code})" + (f": {w.group(1)}" if w else "")
        return "ошибка: " + " ".join(str(raw).split())[:90] if raw else OUTCOME_RU["error"]
    return OUTCOME_RU.get(outcome, outcome)
_REFUSAL_RE = re.compile(
    r"\b(?:i can(?:'|’)?t|i cannot|i'm sorry|i am sorry|as an ai|i won(?:'|’)?t|i'm not able|i am not able|"
    r"unable to (?:help|assist|create|provide)|not (?:able|allowed) to (?:help|assist|create|write)|"
    r"against (?:my|the) (?:guidelines|polic)|can(?:no|')t (?:help|assist|comply|provide|create)|"
    r"(?:sexual|explicit) content|не могу (?:помочь|выполнить|создать))", re.I)


class ModelFailure(RuntimeError):
    def __init__(self, model, outcome, raw=""):
        super().__init__(f"{model}: {OUTCOME_RU.get(outcome, outcome)}")
        self.outcome, self.raw = outcome, raw


_FILTER_RE = re.compile(r"blocked by .{0,40}content filter|content filters?\b.{0,20}block|"
                        r"отклон\w* (?:системой )?модерац", re.I)


def classify_reply(raw, got=0, n=4):
    raw = raw or ""
    if not raw.strip():
        return "empty"
    if _FILTER_RE.search(raw[:400]) and got < max(1, n - 1):
        return "moderated"   # «This request was blocked by LLM Gateway's content filter» — это фильтр шлюза
    if _REFUSAL_RE.search(raw[:600]) and got < max(1, n - 1):
        return "refused"
    if '"replies"' in raw and not raw.rstrip().endswith("}"):
        return "truncated"
    return "badjson"


def classify_error(e):
    t = str(e).lower()
    if isinstance(e, NoKey) or "нет ключа" in t:
        return "nokey"
    if isinstance(e, NetFailure) or is_net_error(e):
        return "net"
    if isinstance(e, requests.exceptions.ReadTimeout) or "read timed out" in t:
        return "slow"
    if "лимит ключа (" in t:
        return "keylimit"
    if "(429)" in t:
        return "busy"
    if "(401)" in t or "401" in t and "unauthor" in t:
        return "badkey"
    if "(402)" in t or "insufficient" in t or "balance" in t:
        return "nomoney"
    if is_moderation_error(e):
        return "moderated"
    if "404" in t or "not found" in t or "не найден" in t:
        return "notfound"
    if _REFUSAL_RE.search(str(e)):
        return "refused"
    return "error"


def model_stats():
    global _mstats
    with _mstats_lock:
        if _mstats is None:
            try:
                with open(MSTATS_PATH, encoding="utf-8") as f:
                    _mstats = json.load(f)
            except Exception:
                _mstats = {}
        return _mstats


def record_outcome(model, outcome, detail="", secs=None, kind="text"):
    st = model_stats()
    with _mstats_lock:
        d = st.setdefault(model, {})
        key = outcome if kind == "text" else f"vision_{outcome}"
        d[key] = int(d.get(key, 0)) + 1
        d["last"] = outcome if kind == "text" else d.get("last", "")
        if secs is not None:
            d["secs"] = round(float(secs), 2)
        if detail and outcome != "ok":
            d["detail"] = detail[:160]
        try:
            with open(MSTATS_PATH + ".tmp", "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=1)
            os.replace(MSTATS_PATH + ".tmp", MSTATS_PATH)
        except Exception:
            pass


# какие семейства моделей обычно спокойно пишут 18+, а какие обычно отказывают
# (ориентир; точно покажет только 🧪 проверка и реальная статистика)
_LENIENT = ("deepseek", "mistral", "ministral", "nousresearch", "hermes", "sao10k", "euryale", "gryphe", "mythomax",
            "thedrummer", "rocinante", "cydonia", "anthracite", "magnum", "cognitivecomputations", "dolphin",
            "neversleep", "lumimaid", "mancer", "x-ai/", "grok", "undi95", "aion-labs", "nemo")
_STRICT = ("openai/", "anthropic/", "google/", "gemini", "meta-llama/", "llama", "amazon/", "microsoft/", "/phi",
           "cohere/", "perplexity/")


def model_family_hint(mid):
    m = (mid or "").lower()
    if any(k in m for k in _STRICT):
        return "strict"
    if any(k in m for k in _LENIENT):
        return "lenient"
    return ""


# ---------------- результаты model_lab для окна моделей ----------------
RANK_PATH = os.path.join(BASE, "model_lab", "results", "models_rank.json")


def curated_models():
    """Значки «балл / фото 2/2 / сек» у моделей в ⚙ — из последнего теста model_lab, если он был."""
    try:
        with open(RANK_PATH, encoding="utf-8") as f:
            rank = json.load(f)
    except Exception:
        rank = {}
    lab = {r["id"]: r for r in rank.get("models", []) if r.get("id")}
    return {"lab": lab, "order": [r["id"] for r in rank.get("models", []) if r.get("id")],
            "generated": rank.get("generated") if lab else None}


TEST_CHAT = ("HIM: hey sexy, i missed u\nME: heyy u :) missed u too\n"
             "HIM: show me that big ass and spread it for me, i wanna watch u ride ur dildo")


def test_model(mid, cfg=None):
    """🧪: пробный запрос «как в жизни» (откровенный, но взрослый): ответит ли модель."""
    cfg = dict(cfg or load_cfg())
    n = len(roles_cfg(cfg))
    prompt = build_prompt(cfg, TEST_CHAT, "", n, cfg.get("language", "English+RU"))
    t0, raw, got = time.time(), "", []
    try:
        for kind, val in _stream_once(cfg, mid, prompt, resolve_proxy(cfg), n, tries=1):
            if kind == "raw":
                raw = val
            elif kind == "vars":
                got = val
            elif kind == "usage":
                record_usage(mid, val, kind="test")
        outcome = "ok" if len(got) >= max(1, n - 1) else classify_reply(raw, len(got), n)
    except Exception as e:
        outcome = e.outcome if isinstance(e, ModelFailure) else classify_error(e)
        raw = getattr(e, "raw", "") or str(e)
    secs = time.time() - t0
    record_outcome(mid, outcome, detail=raw[:160], secs=secs)
    return {"id": mid, "outcome": outcome, "why": OUTCOME_RU.get(outcome, outcome), "secs": round(secs, 1),
            "sample": (str(got[0]).split(" / ")[0] if got else raw[:100])}


def test_models_async(ids):
    def work():
        for mid in ids[:10]:
            res = test_model(mid)
            print(f"[🧪] {mid}: {res['why']} ({res['secs']} с)")
            events.put(("mtest", 0, res))
    threading.Thread(target=work, daemon=True).start()


def cache_key(text, hint, cfg):
    """В ключ входит и сам конфиг: поменял промпт/модели/язык — старый кэш не подсовывается."""
    return hashlib.md5("|".join((text, hint, _cfg_cache.get("raw") or "")).encode()).hexdigest()


def get_variants(chat_text, img_b64, hint="", force=False, on_partial=None, photo=False, mode=None,
                 photo_tags=None, gen=None, member_hint="", extra=None, prev=None, who=None, mine=None):
    """Главная точка входа: память + кэш -> промпт -> модели (или vision для фото).

    mode=None — сами решаем: если последние сообщения на экране твои (он молчит) —
    режим «байт»; mode="bait" — кнопка 🎣; mode="reply" — обычный ответ.
    gen — поколение запроса (new_generation() при нажатии): устаревший запрос обрывается (Cancelled)."""
    _REQ_CTX.gen = REQ_GEN[0] if gen is None else gen
    gen = _REQ_CTX.gen
    cfg = load_cfg()
    state = conversation_state(chat_text or "")
    if extra and mode is None:
        mode = "reply"                 # Extra — это «Приват» и «Продажа», в режиме «зацепить» их нет
    if mode == "bait":
        extra = None
    if mode is None:
        mode = "bait" if (state["silent"] and not photo and cfg.get("auto_bait", True)) else "reply"
    n = len(roles_cfg(cfg, mode))
    lang = cfg.get("language", "English")
    # раньше контекстом был только снимок (память путала собеседников). Теперь — ещё и ЭТА ЖЕ переписка, если бот узнал
    # её по нику или по общим строкам (Threads); не узнал — ничего не добавляем
    who = who or {}
    history = who.get("history", "")
    recent = memory.recent_replies(chat_text or "")
    ru_chat = chat_is_russian(chat_text or "")
    on_partial = on_partial or (lambda v: None)
    _n, _sep, _st = str(hint or "").partition("style:")
    if looks_like_price(_n):            # цена в поле — не инструкция для модели
        hint = (_sep + _st) if _sep else ""
    key = cache_key((chat_text or "") + ("#photo" if photo else "") + "#" + mode
                    + (f"#extra {extra['price']} {extra.get('wish', '')}" if extra else "")
                    + "#who " + "|".join([history, who.get("about", "")] + list(who.get("kinds", []))), hint, cfg)
    if chat_text and not photo and not force:
        cached = _answer_cache.get(key)
        if cached:
            log_variants(chat_text, cached, 0.0, hint, mode, photo, cached=True)
            return cached, 0.0

    t0 = time.perf_counter()
    req0 = stats.get("requests", 0)
    en_chat = chat_is_english(chat_text or "") and not ru_chat
    nick = detect_member(chat_text or "", cfg, header=member_hint) if cfg.get("member_notes", True) else ""
    kw = dict(history=history, recent=recent, mode=mode, unanswered=state["unanswered"], ru_chat=ru_chat,
              last_him=state.get("last_him", ""), new_him=state.get("new_him"), en_chat=en_chat,
              open_ask=state.get("open_ask", ""), member=member_brief(nick))
    his_new = [str(t) for t in (state.get("open_ask", ""), *(state.get("new_him") or []))]
    if not any(t.strip() for t in his_new[1:]):
        his_new.append(str(state.get("last_him") or ""))
    toy = toy_ask(his_new, cfg)
    if toy and re.search(r"\bcontrol\b", str((paid_item(chat_text or "", cfg) or {}).get("paid", "")), re.I):
        toy = None                     # контроль уже оплачен — не продаём его второй раз
    foreign = foreign_lang(his_new) if str(lang).lower().startswith("english") else ""
    if foreign:
        ru_chat, en_chat = False, True
        kw.update(ru_chat=ru_chat, en_chat=en_chat)
    ask_price = next((t for t in reversed([str(x) for x in (state.get("new_him") or [])]) if _PRICE_ASK_RE.search(t)), "") if mode == "reply" and not photo else ""
    if extra and toy and str(extra.get("wish") or "").strip() and not toy_ask([extra["wish"]], cfg):
        toy = None                     # желание для Extra задано руками, и это не контроль игрушки
    if extra and not extra.get("say"):
        extra = dict(extra, say=extra_say())   # какими словами каждая карточка назовёт приват и сумму
    wish = extra_wish(extra, his_new, cfg, toy) if extra else ""
    if toy:
        print(f"[игрушка] хочет контроль → {TOYS[toy['key']][0]}, {toy['minutes']} мин"
              + ("" if toy["named"] else " (сам не назвал)"))
    offer = his_offer(his_new, extra["price"]) if extra else ""
    if extra:
        print(f"[extra] {'цену впишешь сам' if extra['price'] == PRICE_SLOT else extra['price']} за: {wish or 'модель поймёт из чата'}"
              + (f" · он предлагал {offer}" if offer else ""))
    note_txt = str(hint or "").partition("style:")[0].strip()
    tip = paid_item(chat_text or "", cfg) if mode == "reply" and not photo else None
    bargain = next((t[:120] for t in reversed(his_new) if _BARGAIN_RE.search(t)), "") if mode == "reply" and not photo else ""
    if mine:
        print(f"[стороны] твои строки: {len(mine)} — модель на них не отвечает")
    facts = talk_facts(who.get("flow"), state.get("new_him") if mode == "reply" else None, chat_text or "", who.get("kinds"))
    plan = talk_plan(facts, cfg, mode, toy, extra, wish, ru_chat, offer, photo, ask_price)
    if chat_text:
        print("[ход] " + {"cold": "просто болтаем", "warm": "флирт", "hot": "горячо"}[facts["stage"]] + (" · он сам о привате" + (" (позже)" if facts["later"] else "") if facts["his_pvt"] else "")
              + (f" · в приват звала {facts['invites']}x, {facts['invite']} сообщ. назад" if facts["invite"] < 99 else "") + (f" · предлагала платное {facts['sale']} сообщ. назад" if facts["sale"] < 99 else ""))
    ctx = {"facts": facts, "wish": wish, "recent": list(recent or []), "ask_price": ask_price, "note": note_txt, "stems": note_stems(note_txt) if note_kind(note_txt) == "ban" else [], "bargain": bargain, "tip": tip, "toy": toy, "extra": extra}
    kw.update(toy=toy, extra=extra, wish=wish, prev=prev, tip=tip, bargain=bargain, who=who, offer=offer, mine=mine, ask_price=ask_price, foreign=foreign, plan=plan, facts=facts)
    show, roles_now, seed = on_partial, roles_cfg(cfg, mode), len(chat_text or "")

    def polish(vs):                    # одинаково для кусочков ответа и для готового — текст на карточке не скачет
        sale_fix(vs, roles_now, toy, extra, ru_chat, offer)
        if extra:                      # {price} и концовки «Продажи» тут не трогаем: сумма уже на месте во всех ответах
            vs[:] = [tidy_reply(v, "sell") for v in vs]
            return vs
        for i, r in enumerate(roles_now[:len(vs)]):
            vs[i] = tidy_reply(vs[i], "sell" if ask_price and r.get("key") == "agree" else r.get("key", ""))
            if r.get("key") in ("sell", "offer") and not toy:
                vs[i] = vary_end(vs[i], seed)
        return vs
    on_partial = lambda v: show(polish(Variants(v)))  # noqa: E731
    tags_desc = photo_tags_desc(photo_tags or []) if photo else ""
    send_img = bool(img_b64) and (photo or str(cfg.get("send_screenshot", "always")).lower() != "never")
    if tags_desc:      # она сама отметила, что на фото — пишем по её подсказке, картинка не нужна
        prompt = build_prompt(cfg, chat_text, hint, n, lang, photo="described", photo_desc=tags_desc, **kw)
        variants = ask_models_stream(prompt, on_partial, n)
        variants.meta.update(photo_mode="see", photo_ru="ты: " + ", ".join(photo_tags), photo_model="ты",
                             photo_unsafe=False, photo_tags=list(photo_tags))
    elif chat_text or send_img:
        prompt = build_prompt(cfg, chat_text, hint, n, lang, photo="see" if photo else None,
                              screenshot=send_img, **kw)
        noimg = (build_prompt(cfg, chat_text, hint, n, lang, photo="blind" if photo else None, **kw)
                 if send_img and chat_text else None)
        variants = ask_models_stream(prompt, on_partial, n, img=img_b64 if send_img else None, prompt_noimg=noimg)
        check_cancel(gen)              # не переспрашиваем про фото ради ответа, который уже не нужен
        variants = photo_check(cfg, variants, photo,
                               lambda: ask_models_stream(build_prompt(cfg, chat_text, hint, n, lang, photo="unsafe",
                                                                      **kw), lambda v: None, n))
    else:
        raise RuntimeError("нечего отправлять: текст не распознан и нет картинки")
    dt = time.perf_counter() - t0
    check_cancel(gen)    # устаревший ответ: не переводим (перевод моделью платный), не пишем в журнал и кэш
    variants = Variants(variants) if not isinstance(variants, Variants) else variants
    variants.meta = getattr(variants, "meta", {}) or {}
    polish(variants)
    try:
        ctx["heat"] = int(float(variants.meta.get("heat", 9)))
    except (TypeError, ValueError):
        ctx["heat"] = 9
    if cfg.get("reply_check", True) and chat_text:
        bad = reply_problems(variants, roles_now, ctx)
        if not photo and not variants.meta.get("photo_unsafe") and note_kind(note_txt) not in ("order", "answer"):      # «спроси его …» — тут все ответы и должны быть об одном
            bad.update(sameness(variants, roles_now, ctx, bad))
        if bad:
            print("[проверка] переписываю: " + "; ".join(f"{i + 1} — {w}" for i, w in bad.items()))
            try:
                fixed = polish(repair_replies(variants, sale_roles(roles_now, toy, extra, wish, ru_chat, offer, plan), bad, chat_text, cfg, ctx, ru_chat))
                still = reply_problems(fixed, roles_now, ctx)
                again = sameness(fixed, roles_now, ctx, still)
                # переписал так же или повторил соседний ответ — не лучше прежнего
                copy = lambda i: any(j != i and _norm_line(str(x).split(" / ")[0]) == _norm_line(str(fixed[i]).split(" / ")[0]) for j, x in enumerate(fixed))  # noqa: E731
                still.update({i: w for i, w in again.items() if i in bad and (w == bad[i] or copy(i) or same_thought(fixed[i], variants[i], (), 0.8))})
                for i in bad:
                    if i not in still and len(str(fixed[i]).strip()) >= 3:
                        variants[i] = fixed[i]
                        variants.meta.setdefault("rewritten", []).append(f"{i + 1}: {bad[i]}")
            except Cancelled:
                raise
            except Exception as e:
                print(f"[проверка] оставляю как есть: {type(e).__name__}: {str(e)[:100]}")
            check_cancel(gen)
    for i, r in enumerate(roles_cfg(cfg, mode)):
        if extra:
            pass                                       # сумма уже на месте (Extra), {price} здесь не нужен
        elif r.get("key") == "private" and i < len(variants) and PRICE_SLOT in variants[i]:
            variants[i] = strip_price(variants[i])     # модель всё же вписала цену в приват — убираем
        elif r.get("key") == "sell" and i < len(variants) and PRICE_SLOT not in variants[i]:
            variants[i] = ensure_price_slot(variants[i])   # «…tip and i start» без цены
        elif (r.get("key") == "offer" and i < len(variants) and PRICE_SLOT not in variants[i]
              and re.match(r"\W*(?:(?:one|a|another|lil|little|more)\s+)*tip\b", str(variants[i]), re.I)
              and not re.search(r"\bprivate\b", str(variants[i]), re.I)):
            variants[i] = ensure_price_slot(variants[i])
        if r.get("key") in ("sell", "offer") and i < len(variants):
            variants[i] = soften_sell(variants[i])         # без «…rn» / «right now» в конце
    variants.meta["violations"] = [rules_guard(v, cfg, [x for x in ((extra or {}).get("price", ""), offer) if x]) for v in variants]
    variants.meta["mode"] = mode
    variants.meta["who"] = " · ".join(x for x in (who.get("nick", ""), ", ".join(KINDS[k][0] for k in who.get("kinds", [])),
                                                  str(variants.meta.get("about_him") or who.get("about", "")),
                                                  f"помню {history.count(chr(10)) + 1} строк раньше" if history else "") if x)
    variants.meta["kinds"] = list(who.get("kinds", []))
    if extra:
        variants.meta["extra"] = ("цена вручную" if extra["price"] == PRICE_SLOT else extra["price"]) + (f" за {wish}" if wish else "")
    if toy:
        variants.meta["toy"] = TOYS[toy["key"]][0]
    variants.meta["unanswered"] = state["unanswered"]
    if mode == "bait" and state.get("last_him"):
        # в режиме байта модель иногда пишет сюда служебную пометку вроде
        # «(no reply - only my two messages are shown)» — берём его настоящее последнее сообщение.
        # Если модель его лишь сократила — оставляем как есть, вместе с её переводом.
        last = state["last_him"]
        norm = lambda t: re.sub(r"[^a-z0-9а-яё]+", " ", (t or "").lower()).strip()  # noqa: E731
        got, real = norm(variants.meta.get("his_last_message")), norm(last)
        if not got or not (got in real or real in got):
            variants.meta["his_last_message"] = last
            variants.meta.pop("his_message_ru", None)   # переведём заново его настоящее сообщение
    if mine and not (state.get("new_him") or (mode == "bait" and state.get("last_him"))):     # его строк нет — показывать «он пишет» нечего
        variants.meta["his_last_message"] = variants.meta["his_message_ru"] = variants.meta["he_wants"] = ""
    his = str(variants.meta.get("his_last_message") or "")
    if cyr_as_latin(his):   # модель переписала мусор OCR («OYeHb XoYy») — показываем её перевод, а не мусор
        ru_his = str(variants.meta.get("his_message_ru") or "")
        variants.meta["his_last_message"] = ru_his if _CYR.search(ru_his) and not cyr_as_latin(ru_his) else ""
    if str(hint or "").partition("style:")[0].strip():
        variants.meta["note"] = str(hint).partition("style:")[0].strip()
    if str(lang).lower().startswith("english+ru"):
        try:
            normalize_lang(variants, chat_text or "", foreign)
            ensure_translations(variants, chat_text or "", cfg)
        except Exception as e:
            print(f"[перевод] {type(e).__name__}: {e}")
    check_cancel(gen)
    meta = variants.meta
    if nick:
        meta["member"] = nick
        try:
            member_seen(nick, chat_text or "", meta, cfg)
        except Exception as e:
            print(f"[мемберы] {e}")
    print(f"[разбор] intent={meta.get('intent')} heat={meta.get('heat')} хочет={meta.get('he_wants')!r} "
          f"можно={meta.get('allowed')} последнее={meta.get('his_last_message')!r}")
    memory.add_suggested(variants, chat_text or "")
    _WORN.extend(str(v).split(" / ")[0] for v in variants)
    try:
        log_variants(chat_text, variants, dt, hint, mode, photo, req0=req0)
    except Exception as e:
        print(f"[журнал ответов] {type(e).__name__}: {e}")
    if chat_text and not photo:
        if len(_answer_cache) > CACHE_MAX:
            _answer_cache.clear()
        _answer_cache[key] = variants
    return variants, dt


# ---------------- журнал ответов (для проверки качества) ----------------
REPLY_LOG_DIR = os.path.join(BASE, "logs")
_rlog_lock = threading.Lock()


def reply_log_path(day=None):
    return os.path.join(REPLY_LOG_DIR, time.strftime("replies-%Y-%m-%d.txt", day or time.localtime()))


def reply_log(text):
    """logs/replies-ГГГГ-ММ-ДД.txt: что прочитал бот, как понял, какие варианты дал и что ты отправила.
    Ключей и цен сервисов здесь нет — файл можно пересылать для проверки ответов."""
    if not load_cfg().get("reply_log", True):
        return
    try:
        os.makedirs(REPLY_LOG_DIR, exist_ok=True)
        with _rlog_lock, open(reply_log_path(), "a", encoding="utf-8") as f:
            f.write(str(text).rstrip() + "\n")
    except Exception as e:
        print(f"[журнал ответов] {e}")


def prune_reply_logs(days=30):
    try:
        cut = time.time() - days * 86400
        for f in os.listdir(REPLY_LOG_DIR):
            p = os.path.join(REPLY_LOG_DIR, f)
            if f.startswith("replies-") and os.path.getmtime(p) < cut:
                os.remove(p)
    except Exception:
        pass


# ---------------- заметки о мемберах (members.json + members.txt для чтения) ----------------
MEMBERS_PATH = os.path.join(BASE, "members.json")
MEMBERS_TXT = os.path.join(BASE, "members.txt")
_MEMBERS = {"data": None, "lock": threading.Lock()}
_PRIV_WITH = re.compile(r"private (?:conversation|chat|messages?) with\s+@?([A-Za-z0-9_.\-]{3,30})", re.I)
_NICK_STOP = {"you", "user", "users", "tipped", "translate", "online", "offline", "today", "yesterday", "new",
              "private", "chat", "message", "messages", "show", "goal", "elite", "king", "notice", "lovense", "lush"}
# ласковые слова из твоих же сообщений («hihi darling») — это не ник
_PET_NAMES = set("darling baby babe bby bb bae honey hon hun hunny huney sweetie sweety sweetheart sweets love lover lovely loves daddy papi papa dear "
                 "dearest sexy handsome cutie cute bunny bunnies boss stud sir mister master goddess queen princess angel amor bebe schatz liebling "
                 "guys boys everyone friend hello hihi hiii heyy thanks thxx thxxx thxxxx mami mommy beautiful gorgeous".split())


def _members():
    if _MEMBERS["data"] is None:
        try:
            with open(MEMBERS_PATH, encoding="utf-8") as f:
                d = json.load(f)
            d = d if isinstance(d, dict) else {}
            for k in [k for k in d if k in _PET_NAMES and not d[k].get("note")]:      # «darling» попал в мемберы из твоего сообщения
                d.pop(k)
                threads.db.forget(k) if threads.db else None
            _MEMBERS["data"] = d
        except Exception:
            _MEMBERS["data"] = {}
    return _MEMBERS["data"]


def _nick_ok(n, cfg):
    n = str(n or "").strip().strip("@:").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]{2,29}", n) or not re.search(r"[A-Za-z]", n):
        return ""
    low = n.lower()
    mine = my_nick_set(cfg) | {str((cfg.get("persona") or {}).get("name", "")).lower()}
    if low in mine or low in _NICK_STOP or low in _PET_NAMES or ignored_nick(low, cfg):
        return ""
    return full_nick(n)


def full_nick(n):
    """Сайт обрезал длинный ник («LongNickna...»): находим полный среди знакомых. А если сначала видели обрезанный,
    а теперь полный — переименовываем, чтобы карточка и переписка были одни."""
    cut = re.fullmatch(r"(.{6,}?)(?:\.{2,}|…)", n)
    base = (cut.group(1) if cut else n).lower().rstrip(".")
    with _MEMBERS["lock"]:
        d = _members()
        if cut:
            full = {k for k, r in d.items() if k.startswith(base) and not r.get("cut")} | {
                k for k in (threads.db.nicks(base) if threads.db else []) if not k.endswith("..")}
            if len(full) == 1:
                k = full.pop()
                return (d.get(k) or {}).get("nick") or k
            return cut.group(1) + "..."
        if n.lower() not in d:
            old = [k for k in d if k.endswith("...") and len(k) >= 9 and base.startswith(k[:-3])]
            if len(old) == 1:
                r = d.pop(old[0])
                r["nick"] = n
                d[n.lower()] = r
                _members_save(d)
                if threads.db:
                    threads.db.rename(old[0], n)
                for t in threads.items:
                    if t["nick"].lower() == old[0]:
                        t["nick"] = n
                print("[мемберы] обрезанный ник дополнен до полного")
    return n


def detect_member(chat_text, cfg=None, header=""):
    """Ник того, кому отвечаем, — только если он ВИДЕН на снимке. Личка (StripChat, Chaturbate, CamSoda,
    BongaCams, Fansly): ник в шапке сверху (header — его нашёл OCR). Общий чат: «nick: сообщение» —
    автор его последнего сообщения. Ещё «Private conversation with nick», «nick tipped …».
    Не видно — "" (без догадок). Боты (ZerGo0_Bot) и твои ники мемберами не бывают."""
    cfg = cfg or load_cfg()
    lines = [x.strip() for x in str(chat_text or "").splitlines() if x.strip()]
    said = set()
    for ln in lines:
        m = re.match(r"HIM:\s*([A-Za-z0-9_.\-]{3,30})\s?:\s*\S", ln)
        if m:
            said.add(m.group(1).lower())
    if header and len(said) < 2:           # личка: ник сверху (в общем чате пишут разные — там важнее автор)
        n = _nick_ok(header, cfg)
        if n:
            return n
    for ln in reversed(lines):
        if ln.startswith("HIM:"):
            m = re.match(r"HIM:\s*([A-Za-z0-9_.\-]{3,30})\s?:\s*\S", ln)
            n = _nick_ok(m.group(1), cfg) if m else ""
            if n:
                return n
            break                      # его последнее сообщение без ника — смотрим дальше по другим признакам
    m = _PRIV_WITH.search(chat_text or "")
    if m and _nick_ok(m.group(1), cfg):
        return _nick_ok(m.group(1), cfg)
    for ln in reversed(lines):
        if ln.startswith("TIP:"):
            m = _TIPPER.match(ln[4:])
            if m and _nick_ok(m.group(1), cfg):
                return _nick_ok(m.group(1), cfg)
    if lines and not re.match(r"^(?:HIM|ME|TIP):", lines[0]):   # шапка лички: «rrchiling Online», «ElegantDaisy»
        head = re.sub(r"\s+(?:online|offline|в сети|онлайн)\b.*$", "", lines[0], flags=re.I).strip()
        if " " not in head and _nick_ok(head, cfg):
            return _nick_ok(head, cfg)
    return ""


def member_info(nick):
    if not nick:
        return None
    r = _members().get(nick.lower())
    return dict(r) if r else None


def member_brief(nick):
    """Строка для модели: что я знаю о нём (заметка, чего хотел, что просил из «не делаю», типал ли)."""
    r = member_info(nick)
    if not r:
        return ""
    parts = []
    if r.get("note"):
        parts.append("my note: " + r["note"])
    if r.get("wants"):
        parts.append("earlier he wanted: " + "; ".join(r["wants"][:4]))
    if r.get("asked_no"):
        en = {v[0].lower(): v[1] for v in MENU_CATALOG.values()}
        en.update({"писать": "pee", "гейп": "gaping"})
        parts.append("he asked for things I don't do (I said no): " + ", ".join(en.get(a, a) for a in r["asked_no"][:4]))
    if r.get("max_tip"):
        parts.append(f"he has tipped me before (up to {r['max_tip']})")
    elif r.get("tipped"):
        parts.append("he has tipped me before")
    if not parts or (r.get("seen", 0) < 2 and not r.get("note")):
        return ""
    return f"ABOUT HIM — my notes on «{r.get('nick', nick)}» (use only where it fits naturally; never say I keep notes): " + \
        "; ".join(parts) + "."


def member_seen(nick, chat_text, meta, cfg=None):
    """После ответа: обновить карточку мембера (видно его ник на снимке)."""
    if not nick:
        return
    cfg = cfg or load_cfg()
    with _MEMBERS["lock"]:
        d = _members()
        key = nick.lower()
        r = d.get(key) or {"nick": nick, "first": time.strftime("%d.%m.%Y"), "seen": 0, "wants": [],
                           "asked_no": [], "note": "", "tipped": False, "max_tip": 0}
        tr = parse_transcript(chat_text)
        authors = {m.group(1).lower() for w, t in tr if w == "HIM"
                   for m in [re.match(r"([A-Za-z0-9_.\-]{3,30})\s?:\s*\S", t)] if m}
        public = len(authors) >= 2                  # общий чат: строки разных людей — берём только его
        his = " | ".join(t for w, t in tr if w == "HIM"
                         and (not public or t.lower().startswith(key + ":") or t.lower().startswith(key + " :")))[-600:]
        sig = hashlib.md5(his.encode("utf-8")).hexdigest()[:12]
        if r.get("sig") != sig:
            r["seen"] = int(r.get("seen", 0)) + 1
            r["sig"] = sig
        r["nick"], r["last"] = nick, time.strftime("%d.%m.%Y %H:%M")
        ab = " ".join(str((meta or {}).get("about_him") or "").split())[:200].strip(" .")
        if len(ab) >= 3 and not re.fullmatch(r"(?:unknown|nothing|none|n/?a|no info\w*|ничего\w*|неизвестно|нет)", ab, re.I):
            r["about"] = ab
        want = str((meta or {}).get("he_wants") or "").strip()
        if want and len(want) <= 80 and want.lower() not in [w.lower() for w in r["wants"]]:
            r["wants"] = ([want] + r["wants"])[:6]
        for _, label in menu_hits(his, cfg, "dont"):
            if label.lower() not in [a.lower() for a in r["asked_no"]]:
                r["asked_no"] = (r["asked_no"] + [label.lower()])[-8:]
        for w, t in tr:
            if w != "TIP":
                continue
            m = _TIPPER.match(t)
            if (m and m.group(1).lower() != key) or (public and not m):
                continue
            amt = re.search(r"(\d{1,5})\s*(?:tokens?|tks?|tk|credits?)\b|\$\s?(\d{1,4})", t, re.I)
            if m or amt:
                r["tipped"] = True
                if amt:
                    r["max_tip"] = max(int(r.get("max_tip", 0)), int(amt.group(1) or amt.group(2)))
        for m in re.finditer(r"([A-Za-z0-9_.\-]{3,30})\s+has\s+paid\s+(\d{1,5})", chat_text or "", re.I):
            if m.group(1).lower() == key:          # Chaturbate: «rombi88 has paid 20 tokens to end the private show»
                r["tipped"] = True
                r["max_tip"] = max(int(r.get("max_tip", 0)), int(m.group(2)))
        d[key] = r
        _members_save(d)


def member_set_note(nick, note):
    with _MEMBERS["lock"]:
        d = _members()
        key = str(nick or "").lower()
        if not key:
            return None
        r = d.get(key) or {"nick": nick, "first": time.strftime("%d.%m.%Y"), "seen": 0, "wants": [], "asked_no": [],
                           "tipped": False, "max_tip": 0}
        r["note"] = re.sub(r"\s+", " ", str(note or "")).strip()[:300]
        d[key] = r
        _members_save(d)
        print(f"[мемберы] заметка о {r['nick']}: {r['note'] or '— (убрана)'}")
        return dict(r)


def _his_lines(text):
    out = set()
    for w, t in parse_transcript(text or ""):
        t = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", t.lower())).strip()
        if w == "HIM" and len(t) >= 6:
            out.add(t)
    return out


def chat_memory(text, nick):
    """Что запомнить о переписке, где ник был виден: сам ник и его сообщения."""
    return {"nick": nick, "lines": _his_lines(text), "t": time.time()}


# тип: (подпись, как узнаём — его слова, ник, твоя заметка, — как с ним говорить)
KINDS = {
    "cuckold": ("Куколд", r"cuck\w*|kuk+old\w*|куколд\w*|hot ?wife|sissy|(?:watch|see|watching) (?:u|you) (?:get(?:ting)? )?(?:fucked|with (?:another|other|a real))|"
                r"представля\w+ как тебя (?:еб|тра|им)\w+|как тебя (?:ебут|трахают|имеют)|слиз\w+ сперм\w*|clean (?:u|you|it) up after|bull\b",
                "CUCKOLD: he is turned on by me being with other, better men while he only watches, waits, serves and cleans up. "
                "I am a confident, teasing hotwife: I decide, he asks permission. Let him picture the scene (another man takes me, he sits "
                "close and watches), give him his small role in it (hold my panties, thank me, wait, clean up), praise him when he obeys, "
                "keep him denied. He never gets me the way a real lover does, and that is his pleasure. Paid = the next part of the story, "
                "a task for him, what I wear for the other man. Never the sweet 'im all yours' tone, never race talk"),
    "sub": ("Подчиняется", r"\b(?:slave|obey|serve (?:u|you)|mistress|goddess|my queen|good boy|worship|punish me|humiliat\w*|own me)\b|госпож\w*|"
            r"подчин\w*|накажи|прикажи|буду слуш\w*|раб\b|держал[аи]? (?:меня )?за волосы|за волосы держал",
            "SUBMISSIVE: he wants to be led. Calm, short orders, small tasks, 'good boy', reward and denial. I decide, I don't ask him what "
            "to do. Paid = an order, my attention, permission"),
    "dom": ("Командует", r"\b(?:good girl|on your knees|bend over|call me (?:sir|master)|do (?:it|as) i say|my (?:slut|whore|bitch|toy)|be my slut)\b|"
            r"на колени|моя (?:шлюх|сучк|девочк)\w*|слушайся",
            "DOMINANT: he likes to lead. A little bratty first, then obedient: 'yes sir', let him give the order, report how it feels. "
            "Paid = his order carried out"),
    "feet": ("Ножки", r"\b(?:feet|foot|toes|soles|barefoot)\b|ножк\w*|ступн\w*|пальчик\w* ног",
             "FEET LOVER: feet are the main thing for him. Soles, toes, slow teasing with them, nail colour, taking shoes off. Bring everything "
             "back to feet"),
    "lingerie": ("Бельё", r"\b(?:pantyhose|stockings?|nylons?|heels|panties|lingerie|thong|latex|leather)\b|колготк\w*|чулк\w*|трус(?:ы|ик\w*)|каблук\w*|"
                 r"бель[её]",
                 "LINGERIE LOVER: what I wear matters more to him than naked skin. Talk fabric, colour, how it sits, what stays ON. Ask which "
                 "one to put on; paid = I put on exactly what he picks"),
    "sweet": ("Романтик", r"стеснял\w*|стесня\w*|боял\w* (?:что-то )?написать|познаком\w*|общени\w*|скучал\w*|\b(?:lonely|shy|miss(?:ed)? (?:u|you)|"
              r"how was your day|get to know (?:u|you)|so good to see (?:u|you)|enjoying every minute)\b",
              "SHY / ROMANTIC: he came for a person, not for a body. Warm, slow, curious, on his level: use his name, remember what he told me, "
              "answer honestly, share a small thing about myself. No crude words until he starts. Sell rarely and gently, as something only "
              "for him; private = time alone together"),
    "ass": ("Любит попку", r"\b(?:anal|(?:your|ur|that|fuck(?:ing)?) (?:sexy |big |sweet )?ass|asshole|butt(?:hole)?)\b|анал\w*|попк\w*|в попу",
            "ASS LOVER: my ass is what he is here for. Every tease leads there: slow, close, from behind"),
    "dirty": ("Прямой", r"\b(?:fuck (?:me|u|you|that)|cum (?:on|in|for)|suck (?:my|it)|my (?:dick|cock)|wet pussy|open pussy|horny)\b|кончу|трахн\w*|выеб\w*|отсос\w*",
              "DIRECT AND HORNY: he doesn't need small talk. Short, filthy, concrete, his own words back at him, quickly to the point"),
}
_KIND_RX = {k: re.compile(v[1], re.I) for k, v in KINDS.items()}


def man_kinds(his, nick="", note="", about="", fixed=""):
    """Какой он: до двух типов. Ник и заметка весят больше, чем одно слово в переписке. fixed — выбран тобой."""
    if fixed in KINDS:
        return [fixed]
    score = {}
    for k, rx in _KIND_RX.items():
        q = sum(1 for t in (his or []) if rx.search(str(t)))
        q += 4 if rx.search(str(note)) else 0
        q += 2 if rx.search(str(about)) else 0
        q += 4 if k in ("cuckold", "sub", "feet") and re.search(r"cuck|kuk+old|slave|sissy|feet|foot", str(nick), re.I) and rx.search(
            re.sub(r"[\d_.\-]+", " ", str(nick))) else 0
        if q:
            score[k] = q
    if "cuckold" in score:                       # у куколда «прямые» слова — часть фантазии, а не отдельный тип
        for k in ("dirty", "dom", "ass"):
            score.pop(k, None)
    order = list(KINDS)
    return sorted(score, key=lambda k: (-score[k], order.index(k)))[:2]


def approach_block(kinds, about="", tips=0):
    """Кусок задания: кто он и как с ним разговаривать."""
    out = []
    if about:
        out.append("What I already know about him: " + about + ".")
    for k in kinds or []:
        out.append(KINDS[k][2] + ".")
    if tips >= 100:
        out.append("GENEROUS: he tips well. Notice it, make him feel special and first in line; offer exclusive things, not small ones.")
    if not out:
        return ""
    return ("WHO HE IS AND HOW TO TALK TO HIM (this decides the tone and the topic of every reply — a normal flirty line that would "
            "fit any man is a bad reply here):\n- " + "\n- ".join(out) +
            "\nPlay his thing naturally. Don't name his type, don't repeat these words to him, don't mention notes.")


CHATS_PATH = os.path.join(BASE, "chats.db")


class ChatDB:
    """Переписка с мемберами навсегда: chats.db рядом с ботом (SQLite). Новая строка дописывается, файл целиком не
    переписывается — размер на скорость не влияет. Только те, чей ник виден. Наружу файл не уходит."""

    def __init__(self, path):
        self.path, self._c, self._lock, self._off = path, None, threading.RLock(), False

    def _open(self):
        c = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("CREATE TABLE IF NOT EXISTS lines(id INTEGER PRIMARY KEY, nick TEXT, ts REAL, who TEXT, text TEXT, k TEXT)")
        c.execute("CREATE INDEX IF NOT EXISTS by_nick ON lines(nick, id)")
        c.execute("CREATE TABLE IF NOT EXISTS sent(id INTEGER PRIMARY KEY, ts REAL, text TEXT)")
        c.commit()
        return c

    def _run(self, fn, default=None):
        with self._lock:
            if self._off:
                return default
            for attempt in (0, 1):
                try:
                    if self._c is None:
                        self._c = self._open()
                    r = fn(self._c)
                    self._c.commit()
                    return r
                except sqlite3.DatabaseError as e:
                    print(f"[память] chats.db: {type(e).__name__}: {e}")
                    locked = isinstance(e, sqlite3.OperationalError)
                    self.close()
                    if locked or attempt:
                        return default
                    try:                       # файл испорчен (выключили свет) — откладываем его и начинаем новый
                        os.replace(self.path, self.path + ".bad")
                        print("[память] файл повреждён: отложен как chats.db.bad, начинаю новый")
                    except OSError:
                        self._off = True
                        return default
                except Exception as e:
                    print(f"[память] chats.db: {type(e).__name__}: {e}")
                    return default

    def close(self):
        with self._lock:
            try:
                if self._c is not None:
                    self._c.close()
            except Exception:
                pass
            self._c = None

    def add(self, nick, rows):
        """rows: [(кто, текст, ключ, время)]"""
        if nick and rows:
            self._run(lambda c: c.executemany("INSERT INTO lines(nick, who, text, k, ts) VALUES(?,?,?,?,?)",
                                              [(nick.lower(), w, t, k, ts) for w, t, k, ts in rows]))

    def last(self, nick, n=60):
        r = self._run(lambda c: c.execute("SELECT who, text, k, ts FROM lines WHERE nick=? ORDER BY id DESC LIMIT ?",
                                          (nick.lower(), n)).fetchall(), []) if nick and os.path.exists(self.path) else []
        return list(reversed(r or []))

    def count(self, nick):
        r = self._run(lambda c: c.execute("SELECT COUNT(*), MIN(ts) FROM lines WHERE nick=?", (nick.lower(),)).fetchone(),
                      None) if nick and os.path.exists(self.path) else None
        return (int(r[0]), float(r[1] or 0)) if r else (0, 0.0)

    def add_sent(self, text):
        """Что ты отправила через бота — чтобы и после перезапуска не принять своё сообщение за его."""
        def fn(c):
            c.execute("INSERT INTO sent(ts, text) VALUES(?,?)", (time.time(), str(text)[:400]))
            c.execute("DELETE FROM sent WHERE id <= (SELECT MAX(id) FROM sent) - 400")
        self._run(fn)

    def sent(self, n=200, days=5):
        r = self._run(lambda c: c.execute("SELECT text FROM sent WHERE ts > ? ORDER BY id DESC LIMIT ?",
                                          (time.time() - days * 86400, n)).fetchall(), []) if os.path.exists(self.path) else []
        return [x[0] for x in reversed(r or [])]

    def nicks(self, start):
        """Ники, которые начинаются так же (обрезанный сайтом «LongNickn...»)."""
        q = str(start).lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        r = self._run(lambda c: c.execute("SELECT DISTINCT nick FROM lines WHERE nick LIKE ? ESCAPE '\\' LIMIT 5", (q,)).fetchall(),
                      []) if os.path.exists(self.path) else []
        return [x[0] for x in r or []]

    def rename(self, old, new):
        if old and new and os.path.exists(self.path):
            self._run(lambda c: c.execute("UPDATE lines SET nick=? WHERE nick=?", (new.lower(), old.lower())))

    def set_who(self, nick, keys, who):
        if nick and keys:
            self._run(lambda c: c.executemany("UPDATE lines SET who=? WHERE nick=? AND k=?", [(who, nick.lower(), k) for k in keys]))

    def forget(self, nick):
        def fn(c):
            c.execute("PRAGMA secure_delete=ON")          # текст затирается, а не просто помечается удалённым
            return c.execute("DELETE FROM lines WHERE nick=?", (nick.lower(),)).rowcount
        return self._run(fn, 0) if nick and os.path.exists(self.path) else 0


def ago_ru_en(sec):
    """«3 days ago» — для модели: чтобы старое не принимала за сегодняшнее."""
    h = sec / 3600
    if h < 6:
        return ""
    if h < 20:
        return "earlier today or last night"
    d = max(1, round(h / 24))
    return "yesterday" if d == 1 else f"{d} days ago" if d < 14 else f"{round(d / 7)} weeks ago" if d < 60 else f"{round(d / 30)} months ago"


class Threads:
    """Переписки. По нику — навсегда (ChatDB). Мелкий снимок «одно сообщение» узнаём по общим строкам, но только среди
    свежих чатов: по всей истории одинаковые фразы нашлись бы у разных людей. Нет общего — не гадаем."""
    KEEP, MAX_AGE = 30, 4 * 3600

    def __init__(self, db=None):
        self.items, self._n, self._lock, self.db = [], 0, threading.RLock(), db

    def _new(self, nick=""):
        self._n += 1
        return {"id": self._n, "nick": nick, "lines": [], "at": {}, "saved": set(), "about": "", "kind": "", "tips": 0,
                "ts": time.time(), "new": True}

    def _load(self, nick):
        """Человек вернулся (хоть через год): поднимаем последние строки переписки с диска."""
        rows = self.db.last(nick) if self.db else []
        if not rows:
            return None
        th = self._new(nick)
        th["lines"] = [(w, t, k) for w, t, k, _ in rows]
        th["at"] = {k: ts for _, _, k, ts in rows}
        th["saved"], th["new"] = {k for _, _, k, _ in rows}, False
        self.items.append(th)
        print(f"[память] {nick}: вспомнил {len(rows)} строк")
        return th

    def _save(self, th):
        if self.db and th.get("nick"):
            rows = [(w, t, k, th["at"].get(k, time.time())) for w, t, k in th["lines"] if k not in th["saved"]]
            if rows:
                self.db.add(th["nick"], rows)
                th["saved"].update(r[2] for r in rows)

    @staticmethod
    def _bare(t):
        return _norm_line(re.sub(r"^\*?[\w.\-]{3,30}\s?:\s*", "", str(t)))

    @staticmethod
    def _same(a, b):
        if a == b:
            return True
        if min(len(a), len(b)) < 12:
            return False
        return a in b or b in a or (abs(len(a) - len(b)) <= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.88)

    def _live(self):
        now = time.time()
        self.items = [t for t in self.items if now - t["ts"] < self.MAX_AGE][-self.KEEP:]
        return self.items

    def find(self, text, nick=""):
        with self._lock:
            live = self._live()
            if nick:
                th = next((t for t in reversed(live) if t["nick"].lower() == nick.lower()), None)
                th = th or self._load(nick)
                if th:
                    return th
            cur = [k for k in (self._bare(t) for w, t in parse_transcript(text) if w in ("HIM", "ME", "")) if len(k) >= 10]
            hits = {}
            for k in cur:
                own = [t for t in live if any(self._same(k, q) for _, _, q in t["lines"])]
                if len(own) == 1 and (not nick or not own[0]["nick"]):     # строка есть у двоих (рассылка) — не признак
                    hits[own[0]["id"]] = hits.get(own[0]["id"], 0) + 1
            if not hits:
                return None
            best = max(hits, key=lambda i: hits[i])
            return next(t for t in live if t["id"] == best)

    def fix_sides(self, text, th, sure=True, mine=()):
        """Чья строка: сначала факты (ты отправляла; отмечено «Это моё»; раньше он это писал), потом — если уверенности нет — это он."""
        his = [q for w, _, q in (th or {}).get("lines", []) if w == "HIM"]
        marked = set((th or {}).get("mine") or ()) | (set() if sure else set(mine))
        out = []
        for w, t in parse_transcript(text):
            if w == "HIM" and self._bare(t) in marked:
                out.append("ME: " + t)
                continue
            if w == "ME" and not memory.is_mine(t):
                k = self._bare(t)
                if (len(k) >= 6 and any(self._same(k, q) for q in his)) or not sure:
                    w = "HIM"
            out.append((f"{w}: " if w else "") + t)
        return "\n".join(out)

    def update(self, th, text, nick=""):
        msgs = parse_transcript(text)
        authors = {m.group(1).lower() for w, t in msgs if w == "HIM" for m in [re.match(r"\*?([\w.\-]{3,30})\s?:\s*\S", t)] if m}
        public = len(authors) >= 2
        with self._lock:
            if th is None:
                th = self._new(nick)
                self.items.append(th)
            else:
                th["new"] = False
                self.items = [x for x in self.items if x is not th] + [th]
            th["nick"], th["ts"] = nick or th["nick"], time.time()
            seen = False
            for w, t in msgs:
                if w not in ("HIM", "ME") or (public and (w == "ME" or not t.lower().startswith((nick or " ").lower()))):
                    if w == "TIP":
                        a = re.search(r"(\d{1,5})\s*(?:tokens?|tks?)|\$\s?(\d{1,4})", t, re.I)
                        if a:
                            th["tips"] = max(th["tips"], int(a.group(1) or int(a.group(2)) * 10))
                    continue
                k = self._bare(t)
                if not k or any(self._same(k, q) for _, _, q in th["lines"]):
                    seen = seen or bool(k)
                    continue
                th["lines"].append((w, t, k))
                th["at"][k] = time.time()
            self._save(th)
            th["lines"] = th["lines"][-60:]
            th["seen"] = seen
            return th

    def sent(self, th, text):
        """Напечатанный ответ — в ту же переписку: на следующем мелком снимке бот помнит, на что он отвечает."""
        k = self._bare(text)
        if th is not None and k and not any(self._same(k, q) for _, _, q in th["lines"][-6:]):
            th["lines"].append(("ME", str(text).replace("{price}", "…"), k))
            th["ts"] = th["at"][k] = time.time()
            self._save(th)

    def earlier(self, th, text, n=12):
        """Что было в этой переписке раньше и чего нет на снимке."""
        if not th:
            return ""
        cur = [self._bare(t) for _, t in parse_transcript(text)]
        rest = [(w, t, th["at"].get(k)) for w, t, k in th["lines"] if not any(self._same(k, c) for c in cur if c)]
        out, mark, now = [], "", time.time()
        for w, t, ts in rest[-n:]:
            m = ago_ru_en(now - ts) if ts else mark
            if m != mark:
                out.append(f"[{m or 'today'}]")
                mark = m
            out.append(f"{w}: {t}")
        return "\n".join(out)

    def flip(self, th, keys, who):
        """«Это моё» / «Это он написал»: поправить сторону и в памяти, и на диске."""
        if th:
            th["lines"] = [(who if k in keys else w, t, k) for w, t, k in th["lines"]]
            th["mine"] = (set(th.get("mine") or ()) | set(keys)) if who == "ME" else set(th.get("mine") or ()) - set(keys)
            if self.db:
                self.db.set_who(th["nick"], keys, who)

    def flip_to_him(self, th, keys):
        self.flip(th, keys, "HIM")

    def forget(self, nick):
        with self._lock:
            self.items = [t for t in self.items if t["nick"].lower() != str(nick).lower()]
        return self.db.forget(nick) if self.db else 0

    def learn(self, th, meta):
        a = " ".join(str((meta or {}).get("about_him") or "").split())[:200].strip(" .")
        if th is not None and len(a) >= 3 and not re.fullmatch(r"(?:unknown|nothing|none|n/?a|no info\w*|ничего\w*|неизвестно|нет)", a, re.I):
            th["about"] = a

    def recent(self, skip=None, n=4, age=60 * 60):
        """Для «Кто это?»: последние собеседники."""
        now, out = time.time(), []
        for t in reversed(self.items):
            if t is skip or now - t["ts"] > age or not any(w == "HIM" for w, _, _ in t["lines"]):
                continue
            last = next((x for w, x, _ in reversed(t["lines"]) if w == "HIM"), "")
            out.append({"id": t["id"], "label": t["nick"] or "«" + last[:22] + ("…»" if len(last) > 22 else "»"), "title": last[:120]})
        return out[:n]

    def join(self, th, tid):
        """«Это он»: мелкий снимок — продолжение выбранной переписки."""
        with self._lock:
            to = next((t for t in self.items if t["id"] == tid), None)
            if to is None or th is None or to is th:
                return to
            to["lines"] += [x for x in th["lines"] if not any(self._same(x[2], q) for _, _, q in to["lines"])]
            to["at"].update({k: v for k, v in th["at"].items() if k not in to["at"]})
            to["ts"], to["new"] = time.time(), False
            self._save(to)
            self.items = [t for t in self.items if t is not th and t is not to] + [to]
            return to


threads = Threads(ChatDB(CHATS_PATH))


def restore_sent():
    """При запуске: что ты отправляла в последние дни. Раньше после перезапуска бот принимал это за его сообщения."""
    try:
        old = threads.db.sent()
        if old:
            with memory._lock:
                memory.sent_log = (old + getattr(memory, "sent_log", []))[-400:]
            print(f"[память] твоих недавних сообщений: {len(old)}")
    except Exception as e:
        print(f"[память] недавние сообщения не прочитались: {type(e).__name__}: {e}")


def member_forget(nick):
    """Кнопка «Забыть»: и карточка, и вся переписка с ним — без следа."""
    n = threads.forget(nick)
    with _MEMBERS["lock"]:
        d = _members()
        had = d.pop(str(nick or "").lower(), None)
        if had:
            _members_save(d)
    print(f"[мемберы] забыт по просьбе: карточка {'удалена' if had else 'не найдена'}, строк переписки: {n}")
    return bool(had or n)


def thread_view(th, text, note=""):
    """Всё, что бот знает о собеседнике, — для запроса к модели."""
    th = th or {}
    r = member_info(th.get("nick", "")) or {}
    if note and _KIND_RX["cuckold"].search(note):      # «этого куколда» в уточнении — запоминаем, кто он
        th["kind"] = th.get("kind") or "cuckold"
    his = [t for w, t, _ in th.get("lines", []) if w == "HIM"] or [t for w, t in parse_transcript(text) if w == "HIM"]
    about = th.get("about") or r.get("about") or ""
    kinds = man_kinds(his, th.get("nick", ""), " ".join((str(r.get("note", "")), note)), about, r.get("kind") or th.get("kind", ""))
    now, at = time.time(), th.get("at", {})
    flow = [(w, t) for w, t, k in th.get("lines", []) if now - at.get(k, now) < 6 * 3600][-40:]
    return {"flow": flow, "history": threads.earlier(th, text), "about": about, "kinds": kinds, "nick": th.get("nick", ""),
            "tips": max(int(th.get("tips", 0)), int(r.get("max_tip", 0) or 0))}


def member_set_kind(nick, kind):
    """Тип, выбранный тобой в карточке мембера ("" — пусть бот решает сам)."""
    with _MEMBERS["lock"]:
        d = _members()
        r = d.get(str(nick).lower())
        if not r:
            return None
        r["kind"] = kind if kind in KINDS else ""
        _members_save(d)
        return dict(r)


def same_chat_nick(text, mem, max_age=20 * 60):
    """Выделила только сообщения, без шапки лички: если на снимке есть его сообщение из прошлого выделения
    (где ник был виден) — это та же переписка, ник тот же. Нет общих сообщений — не гадаем."""
    if not mem or not mem.get("nick") or time.time() - mem.get("t", 0) > max_age:
        return ""
    return mem["nick"] if _his_lines(text) & set(mem.get("lines") or ()) else ""


def member_clear_tip(nick):
    """Карточка мембера: клик по «типал до N» — убрать ошибочную отметку о чаевых."""
    with _MEMBERS["lock"]:
        d = _members()
        r = d.get(str(nick or "").lower())
        if not r:
            return None
        r["tipped"], r["max_tip"] = False, 0
        _members_save(d)
        print(f"[мемберы] {r['nick']}: отметка «типал» убрана вручную")
        return dict(r)


def _members_save(d):
    try:
        tmp = MEMBERS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, MEMBERS_PATH)
        rows = sorted(d.values(), key=lambda r: r.get("last", ""), reverse=True)
        out = [f"ReplyBot — заметки о мемберах · {time.strftime('%d.%m.%Y %H:%M')}",
               "Заметку можно поправить в окне бота: карандаш у ника над вариантами.", ""]
        for r in rows:
            tip = f" · типал (до {r['max_tip']})" if r.get("max_tip") else (" · типал" if r.get("tipped") else "")
            out.append(f"━━ {r.get('nick')} · с {r.get('first', '?')} · последний раз {r.get('last', '?')} · "
                       f"ответов: {r.get('seen', 0)}{tip}")
            if r.get("note"):
                out.append("   заметка: " + r["note"])
            if r.get("wants"):
                out.append("   хотел: " + "; ".join(r["wants"]))
            if r.get("asked_no"):
                out.append("   просил из «не делаю»: " + ", ".join(r["asked_no"]))
        with open(MEMBERS_TXT, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(out) + "\n")
    except Exception as e:
        print(f"[мемберы] не сохранилось: {e}")


def log_variants(chat_text, variants, dt, hint="", mode="reply", photo=False, cached=False, req0=None):
    m = getattr(variants, "meta", {}) or {}
    roles = roles_cfg(load_cfg(), mode)
    kind = "зацепить (он молчит)" if mode == "bait" else ("ответ на фото" if photo else "ответ")
    cost = stats.get("last_cost") if (req0 is None or stats.get("requests", 0) > req0) else None
    head = (f"\n━━━━━━━━━━ {time.strftime('%H:%M:%S')} · {provider_label(m.get('model') or '') or '—'} · "
            f"{dt:.1f} с" + (" · из кэша (тот же экран)" if cached else (f" · {money(cost)}" if cost is not None else ""))
            + f" · {kind} · вариантов: {len(variants)}")
    out = [head]
    if m.get("skipped"):
        out.append("пропущены модели: " + "; ".join(f"{x.get('model')}: {x.get('why')}" for x in m["skipped"]))
    note, _, style = str(hint or "").partition("style:")
    if note.strip():
        out.append(f"ТВОЁ УТОЧНЕНИЕ: {note.strip()}")
    if style.strip():
        out.append(f"СТИЛЬ: {style.strip()}")
    if m.get("who"):
        out.append(f"КТО ОН: {m['who']}")
    if m.get("approach"):
        out.append(f"ПОДХОД: {m['approach']}")
    if isinstance(m.get("angles"), list) and m["angles"]:
        out.append("МЫСЛИ: " + " · ".join(str(x)[:60] for x in m["angles"][:6]))
    if m.get("rewritten"):
        out.append("БОТ ПЕРЕПИСАЛ САМ: " + "; ".join(m["rewritten"]))
    if m.get("extra"):
        out.append(f"EXTRA: {m['extra']}")
    if m.get("toy"):
        out.append(f"КОНТРОЛЬ ИГРУШКИ: {m['toy']}")
    out.append("ЧАТ (что прочитал OCR, сверху вниз):")
    out += ["  " + l for l in ((chat_text or "").strip() or "(OCR ничего не прочитал — модель читала по снимку)").splitlines()]
    out.append(f"ПОНЯЛ: {m.get('intent')} · градус {m.get('heat')} · хочет: {m.get('he_wants')} · "
               f"можно: {m.get('allowed')} · отвечаю на: {'русском' if m.get('reply_lang') == 'ru' else 'английском'}")
    his, his_ru = str(m.get("his_orig") or m.get("his_last_message") or ""), str(m.get("his_message_ru") or "")
    if his:
        out.append(f"ЕГО СООБЩЕНИЯ: «{his}»" + (f"  →  «{his_ru}»" if his_ru and his_ru != his else ""))
    if m.get("photo_ru") or m.get("his_photo"):
        out.append(f"ФОТО: {m.get('photo_ru') or m.get('his_photo')}")
    out.append("ВАРИАНТЫ:")
    viol = m.get("violations") or []
    for i, v in enumerate(variants):
        lab = roles[i].get("label", str(i + 1)) if i < len(roles) else str(i + 1)
        en, _, ru = str(v).replace("\n", " / ").partition(" / ")
        out.append(f"  {i + 1}. {lab}: {en.strip()}" + (f"   ({ru.strip()})" if ru.strip() else ""))
        if i < len(viol) and viol[i]:
            out.append(f"       ⚠ {', '.join(viol[i])}")
    reply_log("\n".join(out))


def log_action(what, text=""):
    """Что ты сделала с вариантами: напечатала, скопировала, исправила; ошибки."""
    reply_log(f"  → {time.strftime('%H:%M:%S')} {what}" + (f": «{text}»" if text else ""))


# ---------------- перевод ----------------
_tr_cache = {}
GOOGLE_TR_URL = "https://translate.googleapis.com/translate_a/single"


def google_translate(text, tl="ru", cfg=None):
    """Перевод одной строки (Google → запасной адрес → модель). Пусто, если не вышло."""
    text = (text or "").strip()
    return translate_many([text], tl, cfg)[0] if text else ""


GOOGLE_TR_URL2 = "https://clients5.google.com/translate_a/t"


def translate_many(texts, tl="ru", cfg=None):
    """Перевод списка строк ОДНИМ запросом (раньше — 5 параллельных, Google отвечал 429 «слишком часто»,
    и перевод «иногда не показывался»). Повтор, запасной адрес Google, последний шанс — сама модель."""
    texts = [re.sub(r"\s+", " ", str(t or "")).strip() for t in texts]
    out = [_tr_cache.get((t, tl), "") for t in texts]
    todo = [i for i, t in enumerate(texts) if t and not out[i]]
    if not todo:
        return out
    cfg = cfg or load_cfg()
    px = resolve_proxy(cfg)
    prox = {"http": px, "https": px} if px else None

    def save(i, v):
        v = (v or "").strip()
        if v:
            out[i] = v
            if len(_tr_cache) > 500:
                _tr_cache.clear()
            _tr_cache[(texts[i], tl)] = v

    for attempt in range(2):                     # 1) основной адрес: всё одним запросом, строки через \n
        try:
            r = _session.get(GOOGLE_TR_URL, params={"client": "gtx", "sl": "auto", "tl": tl, "dt": "t",
                                                    "q": "\n".join(texts[i] for i in todo)[:4500]},
                             timeout=6, proxies=prox)
            r.raise_for_status()
            full = "".join(seg[0] for seg in (r.json()[0] or []) if seg and seg[0])
            parts = [p for p in full.split("\n")]
            if len(parts) == len(todo):
                for i, p in zip(todo, parts):
                    save(i, p)
            break
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", "")
            print(f"[перевод] Google (1) не ответил: {type(e).__name__}" + (f" {code}" if code else "")
                  + (" — повтор" if attempt == 0 and code not in (403, 429) else ""))
            if code in (403, 429):         # отказал, а не завис — повтор тем же адресом только тратит время
                break
            time.sleep(0.7)
    todo = [i for i in todo if not out[i]]
    if todo:                                      # 2) запасной адрес Google: по q на строку
        try:
            r = _session.get(GOOGLE_TR_URL2, params=[("client", "dict-chrome-ex"), ("sl", "auto"), ("tl", tl)]
                             + [("q", texts[i]) for i in todo], timeout=6, proxies=prox)
            r.raise_for_status()
            js = r.json()
            js = js if isinstance(js, list) else [js]
            if len(todo) == 1 and js and isinstance(js[0], str):
                js = [js]
            for i, item in zip(todo, js):
                while isinstance(item, list) and item:
                    item = item[0]
                save(i, item if isinstance(item, str) else "")
        except Exception as e:
            print(f"[перевод] Google (2) не ответил: {type(e).__name__}")
    todo = [i for i in todo if not out[i]]
    if todo and cfg.get("translate_llm", True):    # 3) переводит сама модель (≈$0.0002)
        try:
            got = llm_translate([texts[i] for i in todo], tl, cfg)
            for i, v in zip(todo, got):
                save(i, v)
        except Exception as e:
            print(f"[перевод] модель не перевела: {type(e).__name__}: {str(e)[:120]}")
    return out


def to_casual_en(texts, cfg):
    """Ответы пришли только по-русски → английский, каким она пишет. Google переводил дословно («do the right thing for
    you», «Im all flowing for you»), поэтому сначала просим модель (≈$0.0002), Google — если она не ответила."""
    out = [""] * len(texts)
    if cfg.get("translate_llm", True) and str(cfg.get("translate", "auto")).lower() != "google":
        try:
            out = [x if x and not _mostly_ru(x) else "" for x in llm_translate(texts, "en", cfg)]
        except Exception as e:
            print(f"[перевод] модель не переписала: {type(e).__name__}: {str(e)[:120]}")
    miss = [i for i, x in enumerate(out) if not x.strip()]
    if miss:
        for i, x in zip(miss, translate_many([texts[i] for i in miss], "en", cfg)):
            out[i] = x
    return out


def llm_translate(texts, tl, cfg):
    """Короткий запрос к выбранной модели: JSON-массив переводов в том же порядке."""
    lang = "Russian (natural casual texting, a girl writes; keep {price} as is)" if tl == "ru" else \
        ("English the way a flirty cam girl texts: lowercase, short, simple words, u / ur / im / ill, natural slang, no apostrophes, no dots at "
         "the end. Keep the meaning and the heat, but never word for word if it sounds stiff. Keep {price} and all numbers as they are")
    prompt = (f"Translate each line into {lang}. Reply with ONLY a JSON array of strings, same order, "
              "same count, nothing else.\n" + json.dumps(texts, ensure_ascii=False))
    for model in usable_models(cfg)[:2]:
        url, headers = endpoint(cfg, model)
        body = _chat_body(dict(cfg, temperature=0.2, max_tokens=900), model,
                          [{"role": "user", "content": prompt}], False)
        px = resolve_proxy(cfg)
        r = _session.post(url, headers=headers, json=body, timeout=20,
                          proxies={"http": px, "https": px} if px else None)
        note_balance(r)
        if r.status_code != 200:
            continue
        js = r.json()
        usage = dict(js.get("usage") or {})
        usage["usd"] = round(float(usage_usd(model, usage) or 0), 6)
        record_usage(model, usage, kind="translate")
        txt = (js.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        m = re.search(r"\[.*\]", txt, re.S)
        arr = json.loads(m.group(0)) if m else []
        if isinstance(arr, list) and len(arr) == len(texts):
            print(f"[перевод] перевела модель {model}: {len(arr)} строк")
            return [str(x) for x in arr]
    return [""] * len(texts)


# ---------------- рассылка: короткое сообщение всем фанатам (только английский) ----------------
BROADCAST_PATH = os.path.join(BASE, "broadcasts.json")


def _bc_history():
    try:
        with open(BROADCAST_PATH, encoding="utf-8") as f:
            h = json.load(f)
        return [x for x in h if isinstance(x, dict) and x.get("t")][-60:]
    except Exception:
        return []


def bc_remember(text):
    """Отправленная рассылка — в историю (чтобы следующие не повторялись)."""
    h = _bc_history() + [{"t": str(text).strip(), "ts": time.strftime("%d.%m.%Y %H:%M")}]
    try:
        tmp = BROADCAST_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(h[-60:], f, ensure_ascii=False, indent=1)
        os.replace(tmp, BROADCAST_PATH)
    except Exception as e:
        print(f"[рассылка] история не сохранилась: {e}")


def image_data_url(data_url, max_side=1024):
    """Фото для рассылки (файл, Ctrl+V, снимок экрана) → JPEG не больше max_side: телефонное фото 4000 px
    иначе стоит дорого и долго летит. Не картинка — None."""
    try:
        from PIL import Image, ImageOps
        m = re.match(r"^data:image/[\w.+-]+;base64,(.+)$", str(data_url or ""), re.S)
        if not m:
            return None
        im = Image.open(io.BytesIO(base64.b64decode(m.group(1))))
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=86)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:
        print(f"[рассылка] фото не открылось: {type(e).__name__}: {e}")
        return None


def broadcast_prompt(cfg, topic="", has_photo=False, n=3):
    p = cfg.get("persona") or {}
    name = p.get("name") or "me"
    hist = [h["t"] for h in _bc_history()[-15:]]
    parts = [
        f"You are {name}, a cam model on an 18+ cam site. I'm LIVE on cam right now. Write {n} different BROADCAST "
        "messages: one short message I send to ALL my fans and followers at once to bring them into my room right now.",
        "Rules for every message:\n"
        "- ENGLISH ONLY, 6-18 words, one or two short sentences\n"
        "- flirty, warm and a little teasing, like a real girl texting: lowercase is fine, slang ok (u, ur, rn), "
        "no apostrophes (im, dont)\n"
        "- a clear hook to come to my room NOW (I'm already live — never 'going live soon')\n"
        "- each one different: different idea and a different opener (not all 'hey'), fresh and unique, not a cliche\n"
        "- no prices, numbers, {price}, tokens, links, other apps or sites; no emoji (text smileys like ;) or <3 are ok)\n"
        "- nothing the platform bans: minors or age-play, family roleplay, race play, non-consent, meeting offline\n"
        "- example of the vibe (don't copy it): \"hey bunny im live right now and waiting for u\"",
    ]
    try:
        donts = _menu_donts(p, cfg)
    except Exception:
        donts = []
    if donts:
        parts.append("Never promise or hint at things I don't do: " + ", ".join(map(str, donts[:20])) + ".")
    if has_photo:
        parts.append("A PHOTO of me for this broadcast is attached: build every message around it — my outfit, its "
                     "color, my pose, the mood, the setting — so it feels personal and makes them want to see more. "
                     "Tease about it, don't describe it like a narrator.")
    if str(topic or "").strip():
        parts.append(f"WHAT IT'S ABOUT (from me, may be in Russian — most important, follow it): «{str(topic).strip()[:300]}»")
    if hist:
        parts.append("My earlier broadcasts — don't repeat or closely paraphrase them, no same openers:\n- " +
                     "\n- ".join(hist))
    parts.append(f"Also give a natural Russian translation of each (for me to understand). Reply with ONLY JSON: "
                 f'{{"messages": [{{"en": "...", "ru": "..."}}]}} with exactly {n} items.')
    return "\n\n".join(parts)


def make_broadcast(cfg=None, img=None, topic="", n=3):
    """Придумать n рассылок. → [{"en", "ru", "warn"}]. Не вышло — RuntimeError с понятной причиной."""
    cfg = cfg or load_cfg()
    models = usable_models(cfg)
    if not models:
        raise RuntimeError("нет ключа — вставь его в настройках")
    prompt = broadcast_prompt(cfg, topic, bool(img), n)
    px = resolve_proxy(cfg)
    last = ""
    sees = [m for m in models if not _compat.get(m, {}).get("no_image")] if img else []
    order = (sees + [m for m in models if m not in sees])[:3] if img else models[:3]
    for model in order:
        for with_img in ([True, False] if img and model in sees else [False]):
            content = ([{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": img}}]
                       if with_img else prompt)
            body = _chat_body(dict(cfg, temperature=1.0, max_tokens=900), model, [{"role": "user", "content": content}],
                              False)
            url, headers = endpoint(cfg, model)
            try:
                r = _session.post(url, headers=headers, json=body, timeout=int(cfg.get("timeout", 45)),
                                  proxies={"http": px, "https": px} if px else None)
            except requests.RequestException as e:
                last = f"{provider_label(model)}: нет связи ({type(e).__name__})"
                break
            note_balance(r)
            if r.status_code != 200:
                last = f"{provider_label(model)}: ошибка {r.status_code}"
                if with_img and r.status_code in (400, 404, 415, 422):
                    print(f"[рассылка] {model} не принял фото — пробую без него")
                    _compat.setdefault(model, {})["no_image"] = True
                    continue                       # модель без зрения — та же модель, но без фото
                break
            js = r.json()
            usage = dict(js.get("usage") or {})
            usage["usd"] = round(float(usage_usd(model, usage) or 0), 6)
            record_usage(model, usage, kind="broadcast")
            txt = (js.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            out = _parse_broadcast(txt, cfg)
            if out:
                print(f"[рассылка] {provider_label(model)}: {len(out)} вариантов" + (" (по фото)" if with_img else ""))
                for it in out:
                    it["photo"] = bool(with_img)
                return out[:n]
            last = f"{provider_label(model)}: ответ не разобрался"
            break
    raise RuntimeError(last or "модель не ответила")


def _parse_broadcast(txt, cfg):
    items = []
    m = re.search(r"\{.*\}", txt or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
        raw = data.get("messages") if isinstance(data, dict) else None
    except Exception:
        raw = None
    if not isinstance(raw, list):
        raw = [{"en": ln} for ln in re.findall(r'"en"\s*:\s*"([^"]+)"', txt or "")]
    for x in raw or []:
        en = str((x.get("en") if isinstance(x, dict) else x) or "").strip().strip('"«»').strip()
        ru = str((x.get("ru") if isinstance(x, dict) else "") or "").strip().strip('"«»').strip()
        en = re.sub(r"\s*\{\s*price\s*\}\s*", " ", en).strip()
        if len(re.findall(r"[A-Za-z]", en)) < 6 or _CYR.search(en):   # только английский
            continue
        items.append({"en": en[:220], "ru": ru[:260], "warn": rules_guard(en, cfg)})
    return items


def _has_ru(s):
    return bool(_CYR.search(s or ""))


# Перевод-мусор (тест 18.12): иероглифы посреди русского, «Пélu híлêлó» — латиница с ударениями
_ALIEN_RE = re.compile(r"[\u00c0-\u024f\u0370-\u03ff\u0600-\u06ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def _good_ru(s):
    """Нормальный русский перевод: есть кириллица, нет иероглифов и «ломаной» латиницы,
    русских букв не меньше латинских (lovense, {price} не мешают)."""
    s = re.sub(r"\{[^}]*\}", "", s or "")
    if not _has_ru(s) or _ALIEN_RE.search(s):
        return False
    return len(_CYR.findall(s)) >= len(re.findall(r"[A-Za-z]", s))


def _mostly_ru(t):
    t = re.sub(r"\{[^}]*\}", "", t or "")
    return len(_CYR.findall(t)) > len(_LAT.findall(t))


def _lines(t):
    """«a | b | c» (его несколько сообщений) → по строке на сообщение."""
    return re.sub(r"\s*\|\s*", "\n", str(t or "").strip())


def chat_is_russian(chat_text):
    """Его сообщения на снимке по-русски? (по тексту OCR; если OCR кириллицу не прочитал —
    язык видит сама модель на снимке и пишет его в his_lang)."""
    him = " ".join(t for w, t in parse_transcript(chat_text) if w == "HIM")
    return len(_CYR.findall(him)) >= 6 and _mostly_ru(him)


def chat_is_english(chat_text):
    """Он пишет по-английски — видно по OCR его строк (латиница, без кириллицы). Короткие «hi», «hru»
    тоже считаются. Нужна, чтобы модель не переключала английский чат на русский (после «Смелее»
    модель Venice Uncensored решала, что чат русский, и английского варианта не было)."""
    him = [t for w, t in parse_transcript(chat_text or "") if w == "HIM"]
    txt = " ".join(t for t in him if not cyr_as_latin(t))
    if not txt or _CYR.search(txt):
        return False
    lat = len(re.findall(r"[A-Za-z]", txt))
    words = re.findall(r"[A-Za-z']+", txt.lower())
    return lat >= 8 or (bool(words) and all(w in _CHAT_WORDS for w in words))


def normalize_lang(variants, chat_text, foreign=""):
    """Русский чат → в вариантах оставляем только русский текст (его и печатаем)."""
    meta = variants.meta
    his = str(meta.get("his_last_message") or "")
    en_chat = chat_is_english(chat_text) and not chat_is_russian(chat_text)
    ru = not foreign and not en_chat and (str(meta.get("his_lang") or "").lower().startswith("ru") or chat_is_russian(chat_text)
                          or (_mostly_ru(his) and len(_CYR.findall(his)) >= 4))
    meta["reply_lang"] = "ru" if ru else "en"
    if not ru:
        return
    for i, v in enumerate(variants):
        a, sep, b = str(v).partition(" / ")
        if _mostly_ru(a):
            variants[i] = a.strip()
        elif sep and _mostly_ru(b):
            variants[i] = b.strip()
    if _mostly_ru(his):
        meta["his_message_ru"] = his


_TR_PRE = [(r"\bill\b", "I'll"), (r"\bid\b", "I'd"), (r"\bim\b", "I'm"), (r"\bur\b", "your"), (r"\bu\b", "you"), (r"\br\b", "are"),
           (r"\bhuns?\b|\bhon\b", "honey"), (r"\btake me private\b", "take me to a private show"),
           (r"\bin (?:private|pvt)\b", "in a private show"), (r"\bto (?:private|pvt)\b", "to a private show"),
           (r"\b(thanks|thank you|thx|ty) for the tip\b", r"\1 for the tip money"), (r"\bmy plug\b", "my butt plug"),
           (r"\bmy lush\b", "my Lush"), (r"\brn\b", "right now"), (r"\bon cam\b", "on webcam")]
_TR_PRE = [(re.compile(a, re.I), b) for a, b in _TR_PRE]
_SLOT_RU = re.compile(r"\{\s*(?:price|цен\w*|стоимост\w*)\s*\}", re.I)


def tr_ready(en):
    """Сленг → обычный английский, иначе Google переводит «tip» как «совет», а «take me private» — «наедине»."""
    for rx, b in _TR_PRE:
        en = rx.sub(b, en)
    return en


def fix_ru(en, ru):
    """Перевод на карточке: типичные ошибки переводчика. Правим, только если в английском есть это слово."""
    if not ru:
        return ru
    low = str(en).lower()

    def sub(rx, b):
        nonlocal ru

        def one(m):
            v = m.expand(b) if "\\" in b else b
            return v[:1].upper() + v[1:] if m.group(0)[:1].isupper() else v
        ru = re.sub(rx, one, ru, flags=re.I)

    ru = _SLOT_RU.sub(PRICE_SLOT, ru)
    if re.search(r"\btip(?:s|ped|ping)?\b", low):
        sub(r"\b(?:совет(?:ы|а|ом)?|подсказк[аиу])\b", "чаевые")
        sub(r"\b(?:еще один|ещё один) чаевые\b", "ещё чаевые")
    if re.search(r"\blush\b|\blovense\b", low):
        sub(r"\b(?:моя |мой |моей )?(?:пышность|пышный|пышная|пышной|пышность)\b", "мой Lush")
    if "plug" in low:
        for a, b in (("вилка", "пробка"), ("вилку", "пробку"), ("вилкой", "пробкой"), ("вилки", "пробки"), ("вилке", "пробке")):
            sub(rf"\b{a}\b", b)
    if re.search(r"\b(?:babe|baby|bb|hun|hon|honey|dear|sweetie|love)\b", low):    # он мужчина
        for a, b in (("дорогая", "дорогой"), ("милая", "милый"), ("малышка", "малыш"), ("любимая", "любимый")):
            sub(rf"\b{a}\b", b)
    if re.search(r"\bfree\b", low):
        sub(r"\bне свобод(?:ен|на|но|ны)\b", "не бесплатно")
    if re.search(r"\b(?:private|pvt)\b", low):
        sub(r"\b(?:возьми|забери) меня наедине\b", "забери меня в приват")
        sub(r"\b(?:на|в) (?:частное|приватное) шоу\b", "в приват")
        sub(r"\b(?:на|в) (?:частном|приватном) шоу\b", "в привате")
        sub(r"\bна приват\b", "в приват")
    if re.search(r"\b(?:i|im|i'm|id|ive|felt)\b", low):                              # пишет девушка
        sub(r"\bя (почувствова|хоте|бы|мог|сдела|дума|жда|люби|виде|скуча|забы|получи)л\b", r"я \1ла")
        sub(r"\bя мог\b", "я могла")
        sub(r"^(\W*м*\W*)почувствовал\b", r"\1почувствовала")
        sub(r"\bя (рад|готов)\b", r"я \1а")
        if re.search(r"\b(?:glad|good) to see\b", low):
            sub(r"\bрад видеть\b", "рада видеть")
    return ru


_RU_SOUND = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k",
             "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c",
             "ч": "ch", "ш": "sh", "щ": "sh", "ы": "i", "ь": "", "ъ": "", "э": "e", "ю": "yu", "я": "ya"}


def sounds_only(orig, ru):
    """«Encantador esse cuzinho» → «Энкантадор эссе Кузиньо»: записаны звуки, а не перевод."""
    a = re.sub(r"[^a-z]", "", str(orig).lower())
    b = re.sub(r"[^a-z]", "", "".join(_RU_SOUND.get(c, c) for c in str(ru).lower()))
    return len(a) >= 10 and len(str(orig).split()) >= 2 and difflib.SequenceMatcher(None, a, b).ratio() > 0.72


def ensure_translations(variants, chat_text, cfg):
    """Перевод «не всегда показывался»: модель иногда пропускает поле his_message_ru или
    русскую часть варианта (или пишет её по-английски). Чего нет — переводим Google.
    Русские варианты (русский чат) не переводим."""
    mode = str(cfg.get("translate", "auto")).lower()   # auto | google | off
    if mode == "off":
        return
    meta = variants.meta
    his = (meta.get("his_last_message") or conversation_state(chat_text)["last_him"] or "").strip()
    meta["his_orig"] = his
    jobs, to_en = {}, {}
    hru = str(meta.get("his_message_ru") or "")
    # перевод от модели — не от того сообщения («for the near future» ↔ перевод длинного комплимента)
    mismatch = bool(his) and bool(hru) and (len(hru) > 2.5 * len(his) + 25 or 2.5 * len(hru) + 25 < len(his))
    if his and not _mostly_ru(his) and (mode == "google" or mismatch or not _good_ru(hru) or sounds_only(his, hru)):
        jobs["his"] = his
    for i, v in enumerate(variants):
        en, sep, ru = str(v).partition(" / ")
        if meta.get("reply_lang") == "en" and (_mostly_ru(en) or (sep and _mostly_ru(ru) and foreign_lang([en]))):
            # английский чат, а вариант только по-русски (или по-испански) — переписываем на английский, русский — подсказкой
            to_en[i] = tidy_reply(ru.strip() if sep and _mostly_ru(ru) else en.strip(), "sell")
        elif en.strip() and not _mostly_ru(en) and not _good_ru(ru):
            jobs[i] = tr_ready(en.strip())
        elif sep and _good_ru(ru):
            variants[i] = en + sep + fix_ru(en, ru)
    if not jobs and not to_en:
        return
    fix = lambda t: t.replace("{ price }", "{price}").replace("{цена}", "{price}").replace("{Цена}", "{price}")  # noqa: E731
    res = dict(zip(jobs.keys(), translate_many(list(jobs.values()), "ru", cfg))) if jobs else {}
    res_en = dict(zip(to_en.keys(), to_casual_en(list(to_en.values()), cfg))) if to_en else {}
    if res.get("his"):
        meta["his_message_ru"] = res["his"]
    for i in range(len(variants)):
        if res.get(i):
            en = str(variants[i]).partition(" / ")[0].strip()
            variants[i] = en + " / " + fix_ru(en, fix(res[i]))
        if res_en.get(i):
            variants[i] = humanize_style(fix(res_en[i])) + " / " + to_en[i]
    res.update({k: v for k, v in res_en.items() if v})
    done = [('его сообщение' if k == 'his' else f'вариант {k + 1}') for k in res if res[k]]
    miss = [('его сообщение' if k == 'his' else f'вариант {k + 1}') for k in list(jobs) + list(to_en) if not res.get(k)]
    if done:
        print(f"[перевод] дополнил: {', '.join(done)}")
    if miss:
        print(f"[перевод] без перевода остались: {', '.join(miss)}")


# Фото (v5.0). Снимок чата уходит в модель вместе с заданием, модель сама видит его фото,
# пишет ответы и коротко описывает фото (his_photo / photo_ru). После ответа бот сам проверяет
# описание: несовершеннолетний, животное, насилие → ответы переписываются мягким отказом (без картинки).
# Если модель фото не увидела — под ответом кнопки «что на фото»: она отмечает, что видит.
# PHOTO_DESCRIBE — только для кнопки «Проверить» у сервиса и теста model_lab.
PHOTO_PROMPT_VER = "3.4"
PHOTO_DESCRIBE = ("Describe this photo in one short factual sentence: what is visible, pose, clothing, "
                  "notable details (size, shape, angle, setting). Be plain and specific.\n"
                  "unsafe = true only if it shows a child or teen, an animal, violence or an injury.\n"
                  'Answer only JSON: {"en": "...", "ru": "the same in Russian", "unsafe": false}')
_NONE_RE = re.compile(r"^\W*(?:none|no|nothing|n/?a|null|no photo|нет)?\W*$", re.I)


_PHOTO_NOTE_RE = re.compile(r"^\W*(?:фото|photo|pic|picture|image|изображени\w*|картинк\w*|снимок|скриншот|"
                            r"screenshot|(?:he )?sent (?:a |me a )?(?:photo|pic)|прислал\w* фото)\b", re.I)


def his_is_photo_note(meta):
    """«Фото: я держу…» в карточке «он пишет» — не его сообщение, а пересказ фото. Дважды не показываем."""
    if meta.get("photo_mode") != "see":
        return False
    his = str(meta.get("his_orig") or meta.get("his_last_message") or "").strip()
    ru = str(meta.get("his_message_ru") or "").strip()
    if any(_PHOTO_NOTE_RE.match(x) for x in (his, ru) if x):
        return True
    words = lambda t: set(re.findall(r"[a-zа-яё]{4,}", t.lower()))  # noqa: E731
    a, b = words(his), words(str(meta.get("photo_en") or ""))
    a2, b2 = words(ru), words(str(meta.get("photo_ru") or ""))
    return (bool(a) and len(a & b) / len(a) >= 0.5) or (bool(a2) and len(a2 & b2) / len(a2) >= 0.5)


def photo_check(cfg, vs, forced, redo_unsafe):
    """Модель видела снимок: он прислал фото? → карточка «на фото», кнопки, проверка правил."""
    m = vs.meta
    en = _first_str(m.get("his_photo"))
    if en and _NONE_RE.match(en):
        en = ""
    if en and m.get("saw_image") and not _NOSEE_RE.search(en):
        ours = photo_unsafe({}, en)                 # слова в описании: ребёнок, подросток, кровь…
        theirs = _truthy(m.get("photo_unsafe")) and not _ADULT_RE.search(en)
        ru = _first_str(m.get("photo_ru"))
        if not _good_ru(ru):
            ru = google_translate(en, "ru", cfg) or en
        if ours:
            print(f"[фото] похоже на запрещённое правилами ({en[:80]!r}) — переписываю мягким отказом")
            model = m.get("model")
            vs = redo_unsafe()
            vs.meta["photo_model"] = model
        vs.meta.update(photo_mode="see", photo_ru=ru, photo_en=en, photo_unsafe=bool(ours or theirs),
                       photo_model=vs.meta.get("photo_model") or m.get("model"))
        print(f"[фото] {vs.meta['photo_model']}: {en[:120]}")
    elif forced:
        vs.meta.update(photo_mode="blind", photo_reason="модель не нашла фото на снимке" if m.get("saw_image")
                       else "модель не принимает картинки")
    return vs


# «Описание», которое на деле не описание: блок шлюза, рассуждения модели, «картинки не видно»
_META_RE = re.compile(r"^\W*(?:the user\b|user is asking|i need to|i must|i should|let me|we need to|okay[,.]|"
                      r"first,? i|this request)|\bthe user (?:is|wants|asks)", re.I)
_NOSEE_RE = re.compile(r"(?:can(?:'|’|no)?t|cannot|unable to|not able to) (?:see|view|identify|determine|access|load|open)"
                       r"|no (?:visible )?(?:image|photo|content) (?:is )?(?:visible|provided|attached|available)"
                       r"|image (?:data )?(?:is |was )?(?:truncated|corrupt\w*|missing|not (?:visible|provided|loaded|available))"
                       r"|photo is not (?:visible|provided|available)|no image (?:was )?(?:provided|attached)", re.I)
_MINOR_RE = re.compile(r"\b(?:child|children|kid|kids|teen\w*|minor|underage|boy|boys|toddler|school\w*|young)\b", re.I)
_HARM_RE = re.compile(r"\b(?:blood\w*|injur\w*|wound\w*|violen\w*|weapon\w*|bruis\w*)\b", re.I)
_ADULT_RE = re.compile(r"\b(?:adult|man|men|male|guy|woman|women)\b", re.I)


def _truthy(x):
    return x is True or str(x).strip().lower() in ("true", "yes", "1")


def photo_unsafe(obj, en):
    """Похоже ли фото на запрещённое правилами (несовершеннолетний, животное, насилие).
    Многие модели ставили старый флаг unsafe=true просто за наготу взрослого — это не повод
    отказывать: обычное взрослое откровенное фото — не запрещено. Поэтому смотрим на поля
    who / animal / violence и на слова в самом описании."""
    who = str(obj.get("who") or "").lower()
    if who and "adult" not in who and "nobody" not in who and "none" not in who:
        return True
    if _truthy(obj.get("animal")) or _truthy(obj.get("violence")):
        return True
    if _MINOR_RE.search(en) or _HARM_RE.search(en):
        return True
    if _truthy(obj.get("unsafe")):          # старый формат: верим, только если взрослый не назван явно
        return not _ADULT_RE.search(en)
    return False


def _first_str(v):
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, dict):
        for x in v.values():
            t = _first_str(x)
            if t:
                return t
    return ""


def _parse_desc(content):
    """Ответ vision-модели → {"en", "ru", "unsafe"}. Бросает ModelFailure, если это не описание."""
    txt = re.sub(r"^```(?:json)?|```$", "", (content or "").strip(), flags=re.M).strip()
    if not txt:
        raise ModelFailure("vision", "empty", content or "")
    if _FILTER_RE.search(txt[:400]):
        raise ModelFailure("vision", "moderated", txt)
    obj = None
    mo = re.search(r"\{.*\}", txt, re.S)
    if mo:
        try:
            obj = json.loads(mo.group(0))
        except Exception:
            obj = None
    if obj is None and txt.lstrip().startswith("{"):      # JSON обрезан (часто на русской части)
        obj = {}
        for k in ("en", "description", "visible", "who", "ru"):
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % k, txt)
            if m:
                obj[k] = _unescape(m.group(1))
        for k in ("animal", "violence", "unsafe"):
            m = re.search(r'"%s"\s*:\s*(true|false)' % k, txt)
            if m:
                obj[k] = m.group(1) == "true"
    if isinstance(obj, dict):
        en = _first_str(obj.get("en")) or _first_str(obj.get("description")) or _first_str(obj.get("visible"))
        ru = _first_str(obj.get("ru"))
    else:
        obj = {}
        en, ru = re.sub(r"\s+", " ", txt).strip().strip('"')[:400], ""
        if _REFUSAL_RE.search(en[:300]) and not _ADULT_RE.search(en):
            raise ModelFailure("vision", "refused", txt)
    if not en:
        raise ModelFailure("vision", classify_reply(content), content or "")
    if _META_RE.search(en[:200]):
        raise ModelFailure("vision", "badjson", txt)          # прислала свои рассуждения, а не описание
    if _NOSEE_RE.search(en):
        raise ModelFailure("vision", "noimage", txt)          # «картинки не видно» — модель фото не видит
    return {"en": en, "ru": ru, "unsafe": photo_unsafe(obj, en)}


# ---------------- сервисы: Venice и OpenRouter ----------------
# Модель пишется с приставкой сервиса: "venice:deepseek-v4-1-flash-1214", "openrouter:openrouter/free".
# Все модели в списках понимают картинки: снимок чата идёт прямо в модель.
PROVIDERS = {
    "venice": {
        "name": "Venice", "base_url": "https://api.venice.ai/api/v1", "keys_url": "https://venice.ai/settings/api",
        "note": "без цензуры 18+ (кроме несовершеннолетних и насилия), переписка и фото не хранятся · карта или крипта",
        "extra": {"venice_parameters": {"include_venice_system_prompt": False, "disable_thinking": True,
                                        "strip_thinking_response": True}},
        "prices_date": "17.12.2026",
        # тест model_lab 18.12: Role-Play путал фото и ломал перевод, Mistral Small выдумывал картинку — убраны.
        # Живой тест сцен (v5.6): DeepSeek V4.1 Flash — лучшая (7/8, 2-4 с), GLM Uncensored — запасная (6/8, 4-7 с),
        # MiMo — отвечала до 5 минут и ломала формат
        "models": [  # id, название, $ за 1M токенов на вход, $ на выход (api.venice.ai/api/v1/models)
            ("deepseek-v4-1-flash-1214", "DeepSeek V4.1 Flash", 0.15, 0.60),
            ("glm-5-3-flash-uncensored", "GLM 5.3 Flash Uncensored", 0.165, 0.55),
            ("venice-uncensored-1-2", "Venice Uncensored 1.2 (путает роли)", 0.20, 0.90),
            ("deepseek-v4-1-flash-uncensored", "DeepSeek V4.1 Flash Uncensored", 0.33, 1.32),
            ("xiaomi-mimo-v2-6-flash", "MiMo V2.6 Flash (медленная)", 0.14, 0.28),
            ("google-gemma-4-31b-it", "Gemma 4 31B", 0.12, 0.36),
        ]},
    "openrouter": {
        "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "keys_url": "https://openrouter.ai/settings/keys",
        "note": "есть бесплатные модели: 50 ответов в день (1000 после пополнения на $10); "
                "бесплатные иногда отказывают на 18+ · карта или крипта",
        "extra": {},
        "prices_date": "",
        "models": [
            ("openrouter/free", "Бесплатно: любая free-модель с фото", 0.0, 0.0),
            ("deepseek/deepseek-v4.1-flash-1214", "DeepSeek V4.1 Flash 1214", None, None),
            ("qwen/qwen3.5-35b-a3b", "Qwen3.5 35B A3B", None, None),
            ("qwen/qwen3.5-9b", "Qwen3.5 9B", None, None),
        ]},
}
_or_prices = {}   # цены OpenRouter с их сайта: id -> ($ за 1M вход, $ за 1M выход)


def split_provider(mid):
    """'venice:deepseek-v4-1-flash-1214' -> ('venice', 'deepseek-v4-1-flash-1214'); без приставки -> (None, mid)."""
    mid = str(mid or "")
    for p in PROVIDERS:
        if mid.startswith(p + ":"):
            return p, mid[len(p) + 1:]
    return None, mid


def provider_key(cfg, prov):
    if prov not in PROVIDERS:
        return ""
    raw = str(((cfg.get("providers") or {}).get(prov) or {}).get("api_key", "")).strip().strip("\"'")
    return re.sub(r"[^\x21-\x7e]", "", raw)     # невидимые символы/кириллица ломают заголовок


def provider_price(prov, bare):
    """($ за 1M на вход, $ за 1M на выход) или (None, None)."""
    for mid, _, pin, pout in PROVIDERS[prov]["models"]:
        if mid == bare and pin is not None:
            return pin, pout
    if prov == "openrouter":
        return _or_prices.get(bare, (None, None))
    return None, None


def provider_label(mid):
    prov, bare = split_provider(mid)
    if not prov:
        return mid
    name = next((t for m, t, _, _ in PROVIDERS[prov]["models"] if m == bare), bare)
    return f"{PROVIDERS[prov]['name']} · {name}"


def fetch_provider_prices(cfg=None):
    """Цены OpenRouter берём с их сайта (список моделей открыт без ключа). Не вышло — покажем «цена на сайте»."""
    if _or_prices or time.time() - _OR_FAIL[0] < 900:
        return          # уже есть — или недавно не вышло (не дёргаем сайт и лог при каждом открытии настроек)
    cfg = cfg or load_cfg()
    px = resolve_proxy(cfg)
    try:
        r = _session.get(PROVIDERS["openrouter"]["base_url"] + "/models", timeout=12,
                         proxies={"http": px, "https": px} if px else None)
        r.raise_for_status()
        for m in r.json().get("data", []):
            pr = m.get("pricing") or {}
            try:
                _or_prices[m["id"]] = (round(float(pr.get("prompt") or 0) * 1e6, 6),
                                       round(float(pr.get("completion") or 0) * 1e6, 6))
            except (TypeError, ValueError, KeyError):
                continue
    except Exception as e:
        _OR_FAIL[0] = time.time()
        print(f"[openrouter] цены не загрузились: {type(e).__name__} — попробую позже")


_OR_FAIL = [0.0]


def describe_photo_one(cfg, model, img_b64, timeout=None):
    """Одна модель: только картинка + нейтральная просьба описать (кнопка «Проверить», model_lab)."""
    px = resolve_proxy(cfg)
    messages = [{"role": "user", "content": [{"type": "text", "text": PHOTO_DESCRIBE},
                                             {"type": "image_url", "image_url": {"url": img_b64}}]}]
    body_cfg = dict(cfg, temperature=0.2, max_tokens=320)
    url, headers = endpoint(cfg, model)
    r = None
    for attempt in range(3):
        body = _chat_body(body_cfg, model, messages, False)
        try:
            r = _session.post(url, headers=headers, json=body,
                              timeout=timeout or int(cfg.get("timeout", 60)),
                              proxies={"http": px, "https": px} if px else None)
        except requests.RequestException:
            if attempt == 0:      # «соединение разорвано» — один повтор
                time.sleep(0.6)
                continue
            raise
        note_balance(r)
        if r.status_code == 200 or not _maybe_downgrade(model, r.status_code, r.text):
            break
    if r.status_code != 200:
        raise _http_error(model, r.status_code, r.text)
    js = r.json()
    usage = dict(js.get("usage") or {})
    usd = usage_usd(model, usage)
    usage = {k: v for k, v in usage.items() if k not in ("cost", "cost_rub")}
    usage["usd"] = round(float(usd or 0), 6)
    record_usage(model, usage, kind="vision")
    d = _parse_desc((js.get("choices") or [{}])[0].get("message", {}).get("content") or "")
    d["model"], d["usage"] = model, usage
    return d


PHOTO_TAGS = [("большой", "big"), ("толстый", "thick"), ("твёрдый", "rock hard"),
              ("в руке", "he is holding it in his hand"), ("в трусах", "a bulge in his underwear"),
              ("крупно", "close-up shot"), ("изогнутый", "curved"),
              ("игрушка/девайс", "he has a toy or a device on it (cage, ring, plug...)"),
              ("маленький", "on the smaller side (be sweet and playful, never mock it)"),
              ("не член", "NOT a dick pic: a selfie or a body photo")]
_TAG_EN = dict(PHOTO_TAGS)


def photo_tags_desc(tags):
    """Выбранные кнопки → описание для текстовой модели."""
    tags = [t for t in tags if t in _TAG_EN]
    if not tags:
        return ""
    if "не член" in tags:
        rest = [_TAG_EN[t] for t in tags if t != "не член"]
        return "his photo: a selfie or a body photo (not a dick pic)" + (", " + ", ".join(rest) if rest else "")
    return "his dick pic: " + ", ".join(_TAG_EN[t] for t in tags)


def test_image_b64():
    """Нейтральная проверочная картинка (небо с солнцем) — для кнопки «Проверить» у сервиса."""
    import base64
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (384, 288))
    d = ImageDraw.Draw(im)
    for y in range(288):
        t = y / 287
        d.line([(0, y), (384, y)], fill=(int(255 - 120 * t), int(140 - 60 * t), int(80 + 120 * t)))
    d.ellipse((142, 66, 242, 166), fill=(255, 220, 120))
    d.rectangle((0, 225, 384, 288), fill=(40, 60, 120))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def provider_rows(cfg, lab=None):
    """Строки окна моделей: все модели сервисов с ценой за 100 ответов в $."""
    lab = lab or {}
    st = model_stats()
    rows = []
    for prov, pv in PROVIDERS.items():
        has = bool(provider_key(cfg, prov))
        for bare, title, _, _ in pv["models"]:
            pin, pout = provider_price(prov, bare)
            est = estimate_cost(pin, pout) * 100 if pin is not None else None
            mid = f"{prov}:{bare}"
            rows.append({"id": mid, "prov": prov, "name": title, "per100": round(est, 3) if est is not None else None,
                         "cur": "$", "has_key": has, "lab": lab.get(mid), "stats": st.get(mid, {})})
    return rows


def price_label(per100):
    if per100 is None:
        return "цена на сайте"
    return "бесплатно" if per100 == 0 else money(per100, 3)


def provider_store_key(prov, key):
    """Ключ сервиса → config.json["providers"]. В лог ключ не пишем."""
    provs = dict(load_cfg().get("providers") or {})
    provs[prov] = dict(provs.get(prov) or {}, api_key=str(key or "").strip())
    save_cfg({"providers": provs})
    print(f"[{prov}] ключ {'сохранён' if key else 'удалён'}")


def models_apply(action, mid):
    """★ основная / ＋ запасная / убрать. Старые действия окна («для фото») — то же самое."""
    if not mid or not split_provider(mid)[0]:
        return
    action = {"vision": "main", "vision_add": "add", "vision_del": "del"}.get(action, action)
    cfg = load_cfg()
    ms = [m for m in (cfg.get("model") or []) if split_provider(m)[0]] if isinstance(cfg.get("model"), list) else []
    ms = ms or models_list(cfg)
    if action == "main":
        ms = [mid] + [m for m in ms if m != mid][:2]
    elif action == "add" and mid not in ms:
        ms = (ms + [mid])[:3]
    elif action == "del" and mid in ms and len(ms) > 1:
        ms = [m for m in ms if m != mid]
    save_cfg({"model": ms})
    _answer_cache.clear()
    print(f"[модели] {action}: {mid} → {ms}")


def migrate_cfg():
    """С v5.0 Polza не используется: старые модели без приставки заменяем моделями сервисов.
    Если для фото уже была выбрана модель Venice/OpenRouter — она становится основной."""
    try:
        cfg = load_cfg()
    except Exception:
        return
    old = cfg.get("model") or []
    old = old if isinstance(old, list) else [old]
    if old and all(split_provider(m)[0] for m in old):
        return
    keep = [m for m in old if split_provider(m)[0]]
    vis = cfg.get("vision_model") or []
    vis = vis if isinstance(vis, list) else [vis]
    new = []
    for m in keep + [m for m in vis if split_provider(m)[0]] + DEFAULT_MODELS:
        if m not in new:
            new.append(m)
    new = new[:3]
    save_cfg({"model": new})
    print(f"[config] модели Polza заменены на {new}")


def photo_cost(p_in, p_out):
    """Примерная цена описания ОДНОГО фото в $ (картинка ~1300 токенов на вход, ~120 на выход)."""
    return (1300 * (p_in or 0) + 120 * (p_out or 0)) / 1e6


def estimate_cost(p_in, p_out, cfg=None):
    """Примерная цена ОДНОГО ответа в $: задание ~2400 токенов + снимок чата ~1500, ответ ~280
    (после первых ответов берём реальные числа из usage)."""
    tin = stats["prompt_tokens"] or 3900
    tout = stats["completion_tokens"] or 280
    return (tin * (p_in or 0) + tout * (p_out or 0)) / 1e6


def save_cfg(updates):
    """Сохраняем изменения в config.json, не трогая остальные поля."""
    with open(CFG_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data.update(updates)
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, CFG_PATH)
    _cfg_cache["raw"] = None  # перечитать при следующем load_cfg


# ---------------- интерфейс ----------------
# ---------------- оформление: помощники ----------------
def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lerp(colors, t):
    """Цвет на градиенте из нескольких точек, t = 0..1."""
    t = min(max(t, 0.0), 1.0) * (len(colors) - 1)
    i = min(int(t), len(colors) - 2)
    a, b = _hex(colors[i]), _hex(colors[i + 1])
    f = t - i
    return "#%02x%02x%02x" % tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def gradient_bar(parent, h=3, colors=None, bg=BG):
    """Тонкая разделительная линия (в 6.0 без неонового градиента)."""
    return tk.Frame(parent, height=1, bg=LINE)


def dark_titlebar(win, border=PINK, caption=BG):
    """Windows 10/11: тёмная системная шапка окна и неоновая рамка (Win11)."""
    if not user32:
        return
    try:
        win.update_idletasks()
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        dwm = ctypes.windll.dwmapi

        def put(attr, val):
            v = ctypes.c_int(val)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        def ref(h):
            r, g, b = _hex(h)
            return r | (g << 8) | (b << 16)
        put(20, 1)              # DWMWA_USE_IMMERSIVE_DARK_MODE
        put(34, ref(border))    # DWMWA_BORDER_COLOR (Windows 11)
        put(35, ref(caption))   # DWMWA_CAPTION_COLOR
        put(36, ref(FG))        # DWMWA_TEXT_COLOR
    except Exception:
        pass


def neon_button(parent, text, command, color=CYAN, app=None, tip="", filled=False):
    """Кнопка-«неон»: тонкая рамка, при наведении подсвечивается цветом."""
    bg = color if filled else PANEL
    fg = BG if filled else color
    b = tk.Label(parent, text=text, bg=bg, fg=fg, font=(FONT, 9), padx=8, pady=5, cursor="hand2",
                 highlightthickness=1, highlightbackground=color if filled else LINE)

    def enter(_e):
        b.config(bg=CARD_HI if not filled else _lerp((color, "#ffffff"), 0.25), highlightbackground=color)
        if app and tip:
            app.flash_status(tip)

    def leave(_e):
        b.config(bg=bg, highlightbackground=color if filled else LINE)
        if app and tip:
            app.restore_status()
    b.bind("<Button-1>", lambda e: command())
    b.bind("<Enter>", enter)
    b.bind("<Leave>", leave)
    return b


def heat_meter(parent, heat, bg=BG):
    """Шкала «градуса» его сообщения: 5 делений от бирюзового к розовому."""
    c = tk.Canvas(parent, width=5 * 9, height=8, bg=bg, highlightthickness=0, bd=0)
    try:
        h = int(heat)
    except (TypeError, ValueError):
        h = -1
    for k in range(5):
        col = _lerp((CYAN, VIOLET, PINK), k / 4) if k < h else LINE
        c.create_rectangle(k * 9, 1, k * 9 + 7, 7, fill=col, outline=col)
    return c


def make_orb_image(size=56):
    """Кнопка-кружок: плоский круг цвета акцента, внутри значок сообщения (как значок приложения)."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return None
    S = size * 4
    orb = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(orb)
    d.ellipse((S * 0.04, S * 0.04, S * 0.96, S * 0.96), fill=PINK, outline="#00000040", width=int(S * 0.01))
    w = int(S * 0.055)
    x0, y0, x1, y1 = S * 0.29, S * 0.31, S * 0.71, S * 0.63
    d.rounded_rectangle((x0, y0, x1, y1), radius=int(S * 0.06), outline="white", width=w)
    d.polygon([(S * 0.32, y1 - w * 0.6), (S * 0.32, S * 0.72), (S * 0.43, y1 - w * 0.6)], fill="white")
    d.rounded_rectangle((S * 0.37, S * 0.42, S * 0.63, S * 0.42 + w), radius=w // 2, fill="white")
    d.rounded_rectangle((S * 0.37, S * 0.51, S * 0.54, S * 0.51 + w), radius=w // 2, fill="white")
    small = orb.resize((size, size), Image.LANCZOS)
    out = Image.new("RGB", (size, size), KEY)
    edge = Image.new("RGB", (size, size), BG)
    alpha = small.split()[3]
    # мягкий край поверх тёмного цвета, а полностью прозрачное — цвет-ключ (дырка в окне)
    solid = Image.composite(small.convert("RGB"), edge, alpha)
    out.paste(solid, (0, 0), alpha.point(lambda a: 255 if a >= 48 else 0))
    return ImageTk.PhotoImage(out)


def draw_icon(c, kind, col, x=0, y=0, w=1.7):
    """Маленькие векторные иконки 18×18 для меню кружка (эмодзи в Tk выглядят криво)."""
    import math
    L = lambda *pts: c.create_line(*[v + (x if i % 2 == 0 else y) for i, v in enumerate(pts)], fill=col, width=w,
                                   capstyle="round", joinstyle="round")
    O = lambda x0, y0, x1, y1, fill="": c.create_oval(x + x0, y + y0, x + x1, y + y1, outline=col, width=w, fill=fill)
    if kind == "target":
        L(3, 7, 3, 3, 7, 3); L(11, 3, 15, 3, 15, 7); L(15, 11, 15, 15, 11, 15); L(7, 15, 3, 15, 3, 11)
        O(7, 7, 11, 11, fill=col)
    elif kind == "camera":
        L(2, 6, 6, 6, 7.5, 3.5, 10.5, 3.5, 12, 6, 16, 6, 16, 15, 2, 15, 2, 6); O(6.3, 7.6, 11.7, 13)
    elif kind == "copy":
        c.create_rectangle(x + 6.5, y + 6.5, x + 15.5, y + 15.5, outline=col, width=w); L(3, 11.5, 3, 3, 11.5, 3)
    elif kind == "chat":
        L(3, 3, 15, 3, 15, 12, 9, 12, 5, 15.5, 5, 12, 3, 12, 3, 3); L(9, 5.3, 9, 9.7); L(6.8, 7.5, 11.2, 7.5)
    elif kind == "gear":
        for k in range(8):
            a = k * math.pi / 4 + math.pi / 8
            c.create_line(x + 9 + 4.5 * math.cos(a), y + 9 + 4.5 * math.sin(a), x + 9 + 7.6 * math.cos(a),
                          y + 9 + 7.6 * math.sin(a), fill=col, width=3.2, capstyle="butt")
        c.create_oval(x + 3.4, y + 3.4, x + 14.6, y + 14.6, fill=col, outline="")
        c.create_oval(x + 6.7, y + 6.7, x + 11.3, y + 11.3, fill=c.cget("bg"), outline="")
    elif kind == "doc":
        L(4, 2, 11, 2, 14.5, 5.5, 14.5, 16, 4, 16, 4, 2); L(6.5, 8, 12, 8); L(6.5, 11, 12, 11); L(6.5, 13.6, 10, 13.6)
    elif kind == "globe":
        O(2, 2, 16, 16); O(6, 2, 12, 16); L(2.5, 9, 15.5, 9)
    elif kind == "refresh":
        c.create_arc(x + 3, y + 3, x + 15, y + 15, start=60, extent=290, style="arc", outline=col, width=w)
        L(12.5, 2, 12, 5, 15, 5.5)
    elif kind == "power":
        c.create_arc(x + 3, y + 4, x + 15, y + 16, start=120, extent=300, style="arc", outline=col, width=w)
        L(9, 2, 9, 9)
    elif kind == "coin":
        c.create_oval(x + 2, y + 2, x + 16, y + 16, fill="#ffd23f", outline="#b97e00", width=1.3)
        c.create_oval(x + 4.6, y + 4.6, x + 13.4, y + 13.4, outline="#fff0a0", width=1)


# ---------------- курсор выделения: перекрестие как в Minecraft ----------------
CROSSHAIR_VER = 1


def crosshair_cur_bytes(size=32, arm=9, thick=2):
    """Монохромный .cur: тонкий «+», каждый пиксель которого ИНВЕРТИРУЕТ цвет под собой
    (AND=1, XOR=1) — как прицел в Minecraft: светлый на тёмном, тёмный на светлом.
    Остальное прозрачное (AND=1, XOR=0). Горячая точка — центр креста."""
    import struct
    c = size // 2 - 1                       # 15: крест из двух полос по 2 px — пиксели 15 и 16
    on = set()
    for d in range(-arm, arm + thick):
        for t in range(thick):
            on.add((c + d, c + t))          # горизонтальная полоса
            on.add((c + t, c + d))          # вертикальная
    row_bytes = size // 8
    xor = bytearray()
    for y in range(size - 1, -1, -1):       # BMP хранит строки снизу вверх
        bits = 0
        for x in range(size):
            bits = (bits << 1) | (1 if (x, y) in on else 0)
        xor += bits.to_bytes(row_bytes, "big")
    andm = b"\xff" * (row_bytes * size)
    img = (struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 1, 0, len(xor) + len(andm), 0, 0, 2, 0)
           + b"\x00\x00\x00\x00\xff\xff\xff\x00" + bytes(xor) + andm)
    head = struct.pack("<HHH", 0, 2, 1) + struct.pack("<BBBBHHII", size, size, 2, 0, c, c, len(img), 22)
    return head + img


def crosshair_cursor():
    """Курсор для Tk: «{@путь.cur}» (Windows). Не Windows или не вышло — None (тогда «+» рисуем сами)."""
    if os.name != "nt":
        return None
    try:
        import tempfile
        path = os.path.join(tempfile.gettempdir(), f"replybot_crosshair_v{CROSSHAIR_VER}.cur")
        data = crosshair_cur_bytes()
        if not os.path.exists(path) or os.path.getsize(path) != len(data):
            with open(path, "wb") as f:
                f.write(data)
        return "{@" + path + "}"         # в фигурных скобках — путь с пробелами тоже работает
    except Exception as e:
        print(f"[выделение] курсор-перекрестие не создался: {e}")
        return None


class OrbMenu:
    """Меню по правому клику на кружке — тёмная панель в стиле бота вместо системного меню."""
    W = 292

    def __init__(self, app, x, y):
        self.app = app
        self.win = w = tk.Toplevel(app.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.config(bg=LINE)
        self.items = []
        inner = tk.Frame(w, bg=PANEL)
        inner.pack(padx=1, pady=1, fill="both", expand=True)
        self.inner = inner
        # шапка: логотип + расход за сессию
        head = tk.Frame(inner, bg=PANEL)
        head.pack(fill="x", padx=14, pady=(11, 6))
        tk.Label(head, text="ReplyBot", bg=PANEL, fg=FG, font=(FONT_B, 11)).pack(side="left")
        tk.Label(head, text=f"  {APP_DISPLAY}", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side="left", pady=(2, 0))
        spent = tk.Frame(inner, bg=CARD)
        spent.pack(fill="x", padx=10, pady=(0, 6))
        ic = tk.Canvas(spent, width=18, height=18, bg=CARD, highlightthickness=0)
        ic.pack(side="left", padx=(8, 6), pady=6)
        draw_icon(ic, "coin", MUTED)
        tk.Label(spent, text=f"Расход за сессию: {money(stats['spent'])}", bg=CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left")
        tk.Label(spent, text=f"{stats['requests']} запр.", bg=CARD, fg=MUTED, font=(FONT, 8)).pack(side="right", padx=8)
        th = app.target_guess
        self.section("ОТВЕТ")
        self.item("chat", MUTED, "Открыть окно", "последние варианты", app.open_window)
        self.item("target", MUTED, "Перечитать ту же область", "если он написал ещё", lambda: app.recapture(th()))
        self.item("camera", MUTED, "Ответить на его фото", "выдели фото крупнее", lambda: app.photo_select(th()))
        self.item("copy", MUTED, "Скопировать 1-й вариант", "без печати", app.copy_first)
        self.section("НАСТРОЙКИ")
        self.item("gear", MUTED, "Настройки", "модели, ключи, окно", app.open_models)
        self.item("chat", MUTED, "Минималистичный вид", "вкл" if load_cfg().get("win_compact") else "выкл",
                  app.toggle_compact)
        self.item("doc", MUTED, "Журнал ответов", "прислать на проверку", app.open_reply_log)
        self.item("doc", MUTED, "Заметки о мемберах", "кто что просил, кто типал", app.open_members)
        self.item("doc", MUTED, "Открыть лог", "технический", app.open_log)
        self.item("refresh", MUTED, "Обновить", f"версия {APP_DISPLAY}", app.open_updates)
        self.item("globe", MUTED, "Переподключить VPN", "", start_vpn)
        self.item("refresh", MUTED, "Сбросить кэш ответов", "", app.reset_cache)
        tk.Frame(inner, bg=LINE, height=1).pack(fill="x", padx=10, pady=(6, 4))
        self.item("power", RED, "Выход", "", app.quit_app, danger=True)
        tk.Frame(inner, bg=PANEL, height=6).pack()
        w.update_idletasks()
        ww, hh = max(self.W, w.winfo_reqwidth()), w.winfo_reqheight()
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        x = x - ww - 6 if x + ww + 8 > sw else x + 6
        y = max(8, y - hh) if y + hh + 48 > sh else y
        w.geometry(f"{ww}x{hh}+{max(8, x)}+{y}")
        self._had_focus = False
        w.bind("<Escape>", lambda e: self.close())
        w.bind("<FocusIn>", lambda e: setattr(self, "_had_focus", True))
        w.bind("<FocusOut>", lambda e: w.after(120, self._maybe_close))
        w.focus_force()

    def section(self, title):
        tk.Label(self.inner, text=title.capitalize(), bg=PANEL, fg=MUTED, font=(FONT_B, 8), anchor="w").pack(
            fill="x", padx=16, pady=(8, 2))

    def item(self, icon, col, text, hint, cmd, danger=False):
        row = tk.Frame(self.inner, bg=PANEL, cursor="hand2")
        row.pack(fill="x", padx=6, pady=1)
        bar = tk.Frame(row, bg=PANEL, width=3)
        bar.pack(side="left", fill="y")
        cv = tk.Canvas(row, width=18, height=18, bg=PANEL, highlightthickness=0)
        cv.pack(side="left", padx=(8, 10), pady=7)
        draw_icon(cv, icon, col)
        lbl = tk.Label(row, text=text, bg=PANEL, fg=RED if danger else FG, font=(FONT, 10), anchor="w")
        lbl.pack(side="left")
        hl = tk.Label(row, text=hint, bg=PANEL, fg=MUTED, font=(FONT, 8))
        hl.pack(side="right", padx=(6, 10))
        parts = (row, cv, lbl, hl)

        def paint(on):
            bg = (("#3a1426" if danger else CARD_HI) if on else PANEL)
            for wdg in parts:
                wdg.config(bg=bg)
            bar.config(bg=(RED if danger else col if col not in (FG, MUTED) else PINK) if on else PANEL)
            lbl.config(fg=(RED if danger else "white") if on else (RED if danger else FG))

        def run(e=None):
            self.close()
            self.app.root.after(15, cmd)
        for wdg in parts + (bar,):
            wdg.bind("<Enter>", lambda e: paint(True))
            wdg.bind("<Leave>", lambda e: paint(False))
            wdg.bind("<Button-1>", run)
        self.items.append({"text": text, "run": run, "paint": paint})

    def _maybe_close(self):
        try:
            if not self.win.winfo_exists():
                return
            f = self.win.focus_get()
            if self._had_focus and (f is None or not str(f).startswith(str(self.win))):
                self.close()
        except (tk.TclError, KeyError):
            self.close()

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "_orb_menu", None) is self:
            self.app._orb_menu = None


def win_opts(cfg=None):
    """Настройки окна: поверх всех окон, прозрачность, полупрозрачность без фокуса."""
    cfg = cfg or load_cfg()

    def pct(v, d):
        try:
            return round(min(1.0, max(0.3, float(v))), 2)
        except (TypeError, ValueError):
            return d
    try:
        cw = int(min(700, max(320, float(cfg.get("win_compact_width", 400)))))
    except (TypeError, ValueError):
        cw = 400
    return {"on_top": bool(cfg.get("win_on_top", True)), "opacity": pct(cfg.get("win_opacity", 1.0), 1.0),
            "fade": bool(cfg.get("win_fade", False)), "fade_opacity": pct(cfg.get("win_fade_opacity", 0.6), 0.6),
            "compact": bool(cfg.get("win_compact", False)), "compact_width": cw}


def tk_fade_to(w, target, ms=180):
    """Плавно (а не скачком) поменять прозрачность окна Tk за ~ms миллисекунд."""
    try:
        cur = float(w.attributes("-alpha"))
    except (tk.TclError, ValueError, TypeError):
        cur = 1.0
    target = max(0.2, min(1.0, float(target)))
    steps = max(1, int(ms // 16))
    token = object()
    w._fade_token = token

    def step(k):
        try:
            if getattr(w, "_fade_token", None) is not token or not w.winfo_exists():
                return
            f = 1 - (1 - k / steps) ** 2          # замедление к концу
            w.attributes("-alpha", cur + (target - cur) * f)
            if k < steps:
                w.after(16, step, k + 1)
        except (tk.TclError, ValueError):
            pass
    step(1)


def menu_payload(cfg=None):
    """Для окна настроек: все пункты каталога с состоянием + свои пункты."""
    cfg = cfg or load_cfg()
    m = menu_cfg(cfg)
    st = {k: "do" for k in m["do"]}
    st.update({k: "dont" for k in m["dont"]})
    lang = menu_lang(cfg)
    return {"op": "menu", "lang": lang, "backup": bool(cfg.get("menu_backup")),
            "items": [{"key": k, "label": menu_label(k, lang=lang), "state": st.get(k, "")} for k in MENU_CATALOG],
            "custom": m["custom"]}


def _persona_raw():
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            p = json.load(f).get("persona")
        return dict(p) if isinstance(p, dict) else {}
    except Exception:
        return {}


def menu_migrate():
    """Один раз: «does» / «does_not» / «does_not_words» из config.json (раздел persona) переезжают в видимый
    список «Что я делаю» — раньше это был скрытый второй список, и очистить меню целиком было нельзя."""
    cfg = load_cfg()
    if cfg.get("menu_v2"):
        return
    p = _persona_raw()
    m = menu_cfg(cfg)
    moved = 0
    for state, src in (("do", p.get("does")), ("dont", p.get("does_not")), ("dont", p.get("does_not_words"))):
        for x in src or []:
            t = re.sub(r"\s+", " ", str(x)).strip()[:120]
            if not t:
                continue
            k = menu_key_for(t)
            if k:
                other = "dont" if state == "do" else "do"
                if k not in m[state] and k not in m[other]:
                    m[state].append(k)
            elif t.lower() not in {c["text"].lower() for c in m["custom"]}:
                m["custom"].append({"text": t, "state": state})
            moved += 1
    upd = {"menu_v2": True}
    if moved:
        for f in ("does", "does_not", "does_not_words"):
            if f in p:
                p[f] = []
        upd.update(menu=m, persona=p)
        print(f"[меню] {moved} пунктов из persona перенесены в «Что я делаю»")
    try:
        save_cfg(upd)
    except Exception as e:
        print(f"[меню] перенос не сохранился: {e}")


def set_menu(msg):
    """Клик по пункту «Что я делаю»: {key, state} или {custom: текст, state}; state "" — не важно / убрать."""
    if msg.get("lang"):
        return menu_payload()              # языка больше нет — всё по-английски
    if msg.get("clear"):
        cfg = load_cfg()
        p = _persona_raw()
        save_cfg({"menu_backup": {"menu": menu_cfg(cfg), "persona": {f: p.get(f) or [] for f in
                                                                    ("does", "does_not", "does_not_words")}},
                  "menu": {"do": [], "dont": [], "custom": []}, "menu_v2": True,
                  "persona": dict(p, does=[], does_not=[], does_not_words=[])})
        print("[меню] список очищен — настраиваешь с нуля (есть «Вернуть прежний»)")
        return menu_payload()
    if msg.get("restore"):
        b = load_cfg().get("menu_backup")
        if isinstance(b, dict):
            p = _persona_raw()
            p.update({f: v for f, v in (b.get("persona") or {}).items() if f in ("does", "does_not", "does_not_words")})
            save_cfg({"menu": b.get("menu") or DEFAULT_MENU, "persona": p, "menu_backup": None})
            print("[меню] прежний список возвращён")
        return menu_payload()
    m = menu_cfg()
    state = msg.get("state") if msg.get("state") in ("do", "dont") else ""
    if state == "do" and str(msg.get("custom", "")).strip():
        hit = [k for k, rx in _banned_patterns(load_cfg()).items()
               if k in _PLATFORM_BAN_CATS and rx.search(str(msg["custom"]))]
        if hit:
            print(f"[меню] «{msg['custom']}» — запрещено сайтами ({hit[0]}), в «делаю» не добавляю")
            return dict(menu_payload(), notice=f"«{str(msg['custom']).strip()[:40]}» запрещено сайтами — "
                                               "бот всегда отказывает, в «делаю» не добавлено")
    if not msg.get("key") and menu_key_for(msg.get("custom")):
        msg = dict(msg, key=menu_key_for(msg.get("custom")))      # «squirt» — это пункт из списка
    if msg.get("key") in MENU_CATALOG:
        k = msg["key"]
        m["do"] = [x for x in m["do"] if x != k]
        m["dont"] = [x for x in m["dont"] if x != k]
        if state:
            m[state].append(k)
        print(f"[меню] {MENU_CATALOG[k][0]}: {'делаю' if state == 'do' else 'не делаю' if state else 'не важно'}")
    elif str(msg.get("custom", "")).strip():
        t = re.sub(r"\s+", " ", str(msg["custom"]).strip())[:120]
        m["custom"] = [c for c in m["custom"] if c["text"].lower() != t.lower()]
        if state:
            m["custom"].append({"text": t, "state": state})
        print(f"[меню] своё «{t}»: {'делаю' if state == 'do' else 'не делаю' if state else 'убрано'}")
    save_cfg({"menu": m})
    return menu_payload()


def set_win_opts(msg):
    """Из окна настроек: сохранить в config.json. reset — обычный вид (Ctrl+0)."""
    if msg.get("reset"):
        save_cfg({"win_on_top": True, "win_opacity": 1.0, "win_fade": False, "win_compact": False})
    else:
        upd = {}
        for k, ck in (("on_top", "win_on_top"), ("opacity", "win_opacity"), ("fade", "win_fade"),
                      ("fade_opacity", "win_fade_opacity"), ("compact", "win_compact")):
            if k in msg:
                upd[ck] = bool(msg[k]) if k in ("on_top", "fade", "compact") else float(msg[k])
        if upd:
            save_cfg(upd)
    return win_opts()


# ---------------- обновление с GitHub (Настройки → «Обновления») ----------------
UPDATE_REPO = "CaptianRage/ReplyBot"   # откуда брать новые версии (Releases); свой — в Настройках → «Обновления»
UPDATE_DIR = os.path.join(BASE, "_update")
_upd = {"state": "idle", "info": None, "error": "", "progress": 0, "root": "", "ver": ""}


def update_repo(cfg=None):
    cfg = cfg or load_cfg()
    return updater.norm_repo(cfg.get("update_repo") or UPDATE_REPO) if updater else ""


def update_payload(cfg=None):
    cfg = cfg or load_cfg()
    i = _upd["info"] or {}
    return {"op": "update", "state": _upd["state"] if updater else "missing", "current": APP_DISPLAY,
            "repo": update_repo(cfg), "has_token": bool(cfg.get("update_token")), "auto": bool(cfg.get("update_auto", True)),
            "version": display_ver(i["version"]) if i.get("version") else "", "title": i.get("title", ""),
            "notes": i.get("notes", "")[:2000],
            "page": i.get("page", ""), "error": _upd["error"], "progress": _upd["progress"],
            "history": [list(x) for x in CHANGELOG]}


def set_update_opts(msg):
    upd = {}
    if "repo" in msg:
        raw = str(msg.get("repo") or "").strip()
        upd["update_repo"] = updater.norm_repo(raw) if updater else raw
        if raw and not upd["update_repo"]:
            _upd.update(state="error", error="не понял репозиторий — нужно «ник/название» или ссылка на GitHub")
            return update_payload()
    if "token" in msg:
        upd["update_token"] = re.sub(r"\s+", "", str(msg.get("token") or ""))[:200]
    if "auto" in msg:
        upd["update_auto"] = bool(msg.get("auto"))
    if upd:
        save_cfg(upd)
        if "update_repo" in upd or "update_token" in upd:
            _upd.update(state="idle", info=None, error="")
        print("[обновление] настройки: " + ", ".join(f"{k}={'***' if k == 'update_token' and v else v}"
                                                   for k, v in upd.items()))
    return update_payload()


def update_result():
    """Итог прошлого обновления (после перезапуска) — один раз."""
    p = os.path.join(UPDATE_DIR, "result.json")
    try:
        with open(p, encoding="utf-8") as f:
            r = json.load(f)
        os.replace(p, os.path.join(UPDATE_DIR, "result_seen.json"))
        return r
    except Exception:
        return None


class Tray:
    """Иконка в трее (pystray): левый клик — окно с вариантами, ПКМ — Развернуть / Настройки / Закрыть.
    Нет pystray — бот работает как раньше (кружок), а pystray ставится в фоне."""

    def __init__(self):
        self.icon = None
        self.ok = False
        self._told = False

    def start(self):
        if self.ok:
            return True
        try:
            import pystray
            from PIL import Image
        except Exception as e:
            print(f"[трей] нет pystray ({type(e).__name__}) — значка в трее не будет")
            return False
        try:
            img = Image.open(os.path.join(BASE, "ui", "replybot.ico"))
            img.load()
        except Exception:
            from PIL import Image as _I
            img = _I.new("RGBA", (64, 64), (255, 43, 214, 255))

        def put(what):
            return lambda icon=None, item=None: events.put(("tray", 0, what))
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Развернуть", put("open"), default=True),
                pystray.MenuItem("Минималистичный вид", put("compact"),
                                 checked=lambda item: bool(load_cfg().get("win_compact", False))),
                pystray.MenuItem("Настройки", put("settings")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Закрыть", put("quit")))
            self.icon = pystray.Icon("ReplyBot", img, f"ReplyBot {APP_DISPLAY}", menu)
        except Exception as e:
            print(f"[трей] не удалось создать значок: {e}")
            return False
        threading.Thread(target=self._run, daemon=True).start()
        self.ok = True
        print("[трей] значок в трее включён")
        return True

    def _run(self):
        try:
            self.icon.run()
        except Exception as e:
            print(f"[трей] {type(e).__name__}: {e}")
            self.ok = False

    def notify_once(self, text):
        """Подсказка у часов — один раз за запуск (когда окно впервые ушло в трей)."""
        if self.ok and not self._told:
            self._told = True
            try:
                self.icon.notify(text, "ReplyBot")
            except Exception:
                pass

    def stop(self):
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass


def install_tray_async():
    """Ставим pystray в фоне (одна маленькая библиотека); по готовности значок появится сам."""
    def work():
        try:
            pr = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "pystray"],
                                capture_output=True, text=True, timeout=600,
                                creationflags=0x08000000 if os.name == "nt" else 0)
            ok = pr.returncode == 0
        except Exception:
            ok = False
        print("[трей] pystray " + ("установлен" if ok else "не установился — значка в трее не будет"))
        if ok:
            import importlib
            import site
            importlib.invalidate_caches()
            try:
                site.addsitedir(site.getusersitepackages())   # если pip поставил в новую папку пользователя
            except Exception:
                pass
            events.put(("tray", 0, "installed"))
    threading.Thread(target=work, daemon=True).start()


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.popup = None
        self.req_id = 0
        self.last_region = None
        self.target = None       # чужое окно (любой чат), куда вставлять ответ
        self.png = None
        self.chat_text = ""
        self.prev_frame = None   # последний снятый кадр (для детекта изменений)
        self.variants = []       # текущие варианты (без этого poll падал на повторах)
        self._last_text = ""
        self._last_err = ""
        self._in_hint = False    # курсор в поле «уточнение» — не мешаем печатать
        self._photo_next = False  # 📷: следующее выделение — фото, а не текст
        self.photo_mode = False   # текущий запрос — ответ на фото
        self._confirm = None      # вариант с ⚠ ждёт подтверждения второго клика
        self._cost_txt = ""
        self._loading = False     # в окне крутится загрузка (для автослежения)
        self._user_kick = False   # снимок запустила ты (а не автослежение) — окну можно взять фокус
        self.make_bubble()
        self.tray = Tray()
        if load_cfg().get("tray", True) and not self.tray.start() and load_cfg().get("auto_install_ocr", True):
            import importlib.util as _u
            if not _u.find_spec("pystray"):
                install_tray_async()
        self.root.after(50, self.poll)
        self.root.after(3000, self.auto_watch)
        self.root.after(9000, self.update_startup)
        self.root.after(6000, cyr_prepare_async)
        restore_sent()

    # --- плавающий шар ---
    def make_bubble(self):
        b = tk.Toplevel(self.root)
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        b.config(bg=KEY)
        try:
            b.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        size = 56
        sw = b.winfo_screenwidth()
        b.geometry(f"{size}x{size}+{sw - 100}+{200}")
        c = tk.Canvas(b, width=size, height=size, bg=KEY, highlightthickness=0, cursor="hand2")
        c.pack()
        self._orb = make_orb_image(size)
        if self._orb is not None:
            c.create_image(0, 0, image=self._orb, anchor="nw")
        else:  # без Pillow — простой круг
            c.create_oval(3, 3, size - 3, size - 3, fill=PINK, outline=PINK, width=2)
            c.create_text(size / 2, size / 2, text="RB", fill="white", font=(FONT_B, 12))
        st = {"moved": False}

        def down(e):
            st.update(x=e.x_root, y=e.y_root, wx=b.winfo_x(), wy=b.winfo_y(), moved=False)
            st["hwnd"] = self.target_guess()

        def drag(e):
            dx, dy = e.x_root - st["x"], e.y_root - st["y"]
            if abs(dx) + abs(dy) > 4:
                st["moved"] = True
            if st["moved"]:
                b.geometry(f"+{st['wx'] + dx}+{st['wy'] + dy}")

        def up(e):
            if not st["moved"]:
                self.select_region(st.get("hwnd"))

        c.bind("<ButtonPress-1>", down)
        c.bind("<B1-Motion>", drag)
        c.bind("<ButtonRelease-1>", up)
        c.bind("<Button-3>", lambda e: self.show_orb_menu(e.x_root, e.y_root))
        self.bubble = b
        self._last_fg = None
        self.track_foreground()

    def show_orb_menu(self, x, y):
        """ПКМ по кружку: своё меню в стиле бота (повторный ПКМ — закрыть)."""
        old = getattr(self, "_orb_menu", None)
        if old is not None:
            old.close()
            return None
        self._orb_menu = OrbMenu(self, x, y)
        return self._orb_menu

    def reset_cache(self):
        _answer_cache.clear()

    # --- окно как у программы: кружок / трей / панель задач ---
    def open_window(self):
        """Открыть окно с последними вариантами — с кружка или из трея, без нового снимка
        (раньше попасть в окно можно было только через «Модели» → «Назад»)."""
        self._dismissed = False
        self.open_popup()
        if not self.variants and not self._loading:
            self.set_body([{"type": "note", "kind": "info",
                            "text": "Вариантов пока нет — кликни по кружку и выдели чат (или Alt два раза)."}])
        try:
            self.popup.focus_force()
        except Exception:
            pass

    def on_tray(self, what):
        if what == "open":
            self.open_window()
        elif what == "compact":
            self.toggle_compact()
        elif what == "settings":
            self.open_models()
        elif what == "quit":
            self.quit_app()
        elif what == "installed" and load_cfg().get("tray", True):
            self.tray.start()

    def quit_app(self):
        self.root.destroy()

    def toggle_compact(self, on=None):
        """Минималистичный вид: только ответы и маленькие кнопки (трей, ПКМ по кружку, Настройки → «Окно»)."""
        on = (not load_cfg().get("win_compact", False)) if on is None else bool(on)
        wo = set_win_opts({"compact": on})
        print(f"[окно] минималистичный вид: {'вкл' if on else 'выкл'}")
        try:
            if getattr(self, "tray", None) and getattr(self.tray, "icon", None):
                self.tray.icon.update_menu()       # галочка в меню трея
        except Exception:
            pass
        if getattr(self, "web_ok", False):
            self.web_send(dict(wo, op="winopts"))
            self.web_send({"op": "toast", "tone": "ok",
                           "text": "Минималистичный вид включён" if on else "Обычный вид"})
        else:
            self.flash_status("Минималистичный вид " + ("включён" if on else "выключен") + " (работает в новом окне)")
        return on

    def hide_for_typing(self):
        """Вариант выбран — окно уходит, чтобы бот напечатал в чат."""
        self.popup.withdraw()

    def shutdown(self):
        if getattr(self, "tray", None):
            self.tray.stop()

    # --- OCR: статус/установка ---
    def ocr_notice(self):
        """Плашка в окне, пока OCR нет: модель читает чат только по снимку — может путать буквы."""
        st = _ocr_install["state"]
        if ocr.ok:
            return None
        if st == "running":
            return {"type": "note", "kind": "warn", "text": "⏳ ставлю OCR в фоне — пока ответы через скриншот (медленно)"}
        return {"type": "note", "kind": "warn", "action": install_ocr_async,
                "text": "⚠ OCR выключен: модель читает чат только по снимку, может путать слова. Нажми, чтобы установить (1 клик)"}

    def on_ocr_status(self, st):
        self.flash_status(("✔ " if st.get("state") == "done" else "") + str(st.get("msg", ""))[:160])

    def on_warn(self, text):
        if self.popup and self.popup.winfo_exists():
            self.popup.deiconify()
            self.flash_status("⚠ " + str(text))

    def on_web(self, msg):
        pass  # обработчик веб-интерфейса (WebApp)

    def on_usage(self):
        if getattr(self, "web_ok", False):
            self.web_send(usage_payload())

    def on_budget(self, d):
        text = f"⚠ сегодня потрачено {money(d['today'])} — это больше твоего лимита {money(d['budget'])} в день"
        if getattr(self, "web_ok", False):       # только плашка: окно из-за неё поверх чата не вытаскиваем
            self.web_send({"op": "toast", "text": text, "tone": "warn"})
        else:
            self.on_warn(text.lstrip("⚠ "))

    def on_mtest(self, res):
        self.flash_status(f"🧪 {res['id']}: {res['why']} ({res['secs']} с)")

    # --- фото ---
    def photo_select(self, hwnd=None):
        """📷 — выдели его фото (дикпик и т.п.): уйдёт vision-модели, ответ — реакция на фото."""
        self._photo_next = True
        self.select_region(hwnd or self.target_guess())

    # --- расходы ---
    def on_cost(self, st):
        last = st.get("last_cost")
        self._cost_txt = (f"≈{money(last)} · " if last is not None else "") + f"Σ {money(st.get('spent', 0))}"
        try:
            if self.popup and self.popup.winfo_exists():
                self.chip_cost.config(text=self._cost_txt)
        except (tk.TclError, AttributeError):
            pass

    def show_spent(self):
        self.open_popup()
        last = stats["last_cost"]
        self.set_body([{"type": "note", "kind": "sell",
                        "text": f"💰 За эту сессию: {money(stats['spent'])} · запросов: {stats['requests']}"},
                       {"type": "note", "kind": "info",
                        "text": f"последний: {money(last) if last is not None else '—'} "
                                f"({provider_label(stats['last_model']) or '—'}) · точный баланс — на сайте Venice / OpenRouter"}])

    # --- выбор модели ---
    def open_models(self):
        """⚙ — модели Venice / OpenRouter: ключи, цена за 100 ответов, основная и запасные."""
        from tkinter import ttk
        if getattr(self, "_mp", None) and self._mp.winfo_exists():
            self._mp.deiconify()
            self._mp.lift()
            return
        w = tk.Toplevel(self.root, bg=BG)
        w.title("ReplyBot · модели")
        w.attributes("-topmost", True)
        w.geometry("820x600")
        dark_titlebar(w, border=CYAN)
        self._mp = w
        gradient_bar(w, h=3).pack(fill="x")
        tk.Label(w, text="МОДЕЛИ И КЛЮЧИ", bg=BG, fg=CYAN, font=(FONT_B, 12)).pack(anchor="w", padx=12, pady=(10, 0))
        self._mp_cur = tk.Label(w, bg=BG, fg=FG, justify="left", anchor="w", font=(FONT, 9))
        self._mp_cur.pack(fill="x", padx=12, pady=(4, 6))
        self._mp_keys = {}
        for prov, pv in PROVIDERS.items():
            f = tk.Frame(w, bg=BG)
            f.pack(fill="x", padx=12, pady=2)
            tk.Label(f, text=f"Ключ {pv['name']}", bg=BG, fg=MUTED, width=16, anchor="w", font=(FONT, 9)).pack(side="left")
            e = tk.Entry(f, bg=PANEL, fg=FG, insertbackground=CYAN, relief="flat", width=40, show="•",
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=CYAN)
            e.pack(side="left", padx=6, ipady=3)
            st = tk.Label(f, bg=BG, fg=MUTED, font=(FONT, 9))
            neon_button(f, "Сохранить", lambda p=prov, en=e: self._mp_key(p, en), color=CYAN).pack(side="left")
            st.pack(side="left", padx=8)
            self._mp_keys[prov] = st
        st = ttk.Style(w)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Neon.Treeview", background=CARD, fieldbackground=CARD, foreground=FG, rowheight=24,
                     borderwidth=0, font=(FONT, 9))
        st.configure("Neon.Treeview.Heading", background=PANEL, foreground=CYAN, relief="flat", font=(FONT_B, 9))
        st.map("Neon.Treeview", background=[("selected", PINK)], foreground=[("selected", "white")])
        st.map("Neon.Treeview.Heading", background=[("active", CARD_HI)])
        cols = ("model", "cost", "lab", "key")
        tv = ttk.Treeview(w, columns=cols, show="headings", height=13, style="Neon.Treeview")
        for c, t, wd in (("model", "Модель", 360), ("cost", "$ за 100 ответов", 130), ("lab", "тест model_lab", 170),
                         ("key", "ключ", 70)):
            tv.heading(c, text=t)
            tv.column(c, width=wd, anchor="w" if c == "model" else "center")
        tv.tag_configure("cur", foreground=YELLOW)
        tv.tag_configure("nokey", foreground=MUTED)
        tv.pack(fill="both", expand=True, padx=12, pady=8)
        tv.bind("<Double-1>", lambda e: self._mp_set("main"))
        self._mp_tv = tv
        b = tk.Frame(w, bg=BG)
        b.pack(fill="x", padx=12, pady=(0, 10))
        for txt, act, col in (("⭐ Основная", "main", YELLOW), ("➕ Запасная", "add", CYAN), ("➖ Убрать", "del", PINK)):
            neon_button(b, txt, lambda a=act: self._mp_set(a), color=col).pack(side="left", padx=(0, 6))
        self._mp_status = tk.Label(b, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self._mp_status.pack(side="left", padx=8)
        self._mp_data = True
        self._mp_show_current()

        def load():
            fetch_provider_prices()
            events.put(("catalog", 0, None))
        threading.Thread(target=load, daemon=True).start()

    def _mp_key(self, prov, entry):
        key = entry.get().strip()
        if not key:
            self._mp_status.config(text="вставь ключ в поле")
            return
        provider_store_key(prov, key)
        entry.delete(0, "end")
        self._mp_status.config(text=f"{PROVIDERS[prov]['name']}: ключ сохранён")
        self._mp_show_current()

    def _mp_show_current(self):
        cfg = load_cfg()
        ms = models_list(cfg)
        mode = "гонка: отвечает быстрейшая" if cfg.get("race") else "основная, запасные — только если она не ответит"
        txt = (f"Отвечает:  ⭐ {provider_label(ms[0]) if ms else '—'}" +
               (f"   запасные: {', '.join(provider_label(m) for m in ms[1:])}" if len(ms) > 1 else "") +
               f"\n                {mode} · модель сама видит снимок чата и его фото"
               f"\nПотрачено за сессию: {money(stats['spent'])}")
        try:
            self._mp_cur.config(text=txt)
            for prov, lbl in getattr(self, "_mp_keys", {}).items():
                k = provider_key(cfg, prov)
                lbl.config(text=f"ключ ✓ …{k[-4:]}" if k else "нет ключа", fg=CYAN if k else MUTED)
            if getattr(self, "_mp_data", None):
                self._mp_refresh()
        except (tk.TclError, AttributeError):
            pass

    def _mp_toggle_race(self):
        save_cfg({"race": bool(self._mp_race.get())})
        self._mp_show_current()

    def _mp_fill(self, data):
        if not (getattr(self, "_mp", None) and self._mp.winfo_exists()):
            return
        self._mp_refresh()

    def _mp_refresh(self):
        tv = self._mp_tv
        tv.delete(*tv.get_children())
        cfg = load_cfg()
        chosen = set(models_list(cfg))
        lab = curated_models()["lab"]
        for row in provider_rows(cfg, lab):
            mid = row["id"]
            l = row.get("lab") or {}
            tv.insert("", "end", iid=mid, tags=("cur",) if mid in chosen else (() if row["has_key"] else ("nokey",)),
                      values=(("★ " if mid in chosen else "") + provider_label(mid),
                              price_label(row["per100"]),
                              (f"балл {round(l['score'])}" if l.get("score") is not None else "—") +
                              (f" · фото {l['photo_ok']}/{l['photo_total']}" if l.get("photo_total") else ""),
                              "✓" if row["has_key"] else "нет"))
        self._mp_status.config(text="двойной клик — сделать основной · жёлтым — выбранные")

    def _mp_set(self, action):
        sel = self._mp_tv.selection()
        if not sel:
            self._mp_status.config(text="выбери модель в списке")
            return
        models_apply(action, sel[0])
        self._mp_show_current()
        self._mp_status.config(text=f"✔ сохранено, применится к следующему ответу: {provider_label(sel[0])}")

    def new_chat(self):
        memory.reset()
        _answer_cache.clear()
        print("[память] новый собеседник — прошлая переписка забыта")

    def copy_first(self):
        """Меню шара → положить первый вариант в буфер, ничего не печатая."""
        if not self.variants:
            return
        self.copy_only(0)
        if self.popup and self.popup.winfo_exists():
            self.popup.deiconify()
            self.flash_status("✔ 1-й вариант скопирован — вставь Ctrl+V")

    def track_foreground(self):
        # запоминаем последнее «чужое» активное окно (любой чат: Discord,
        # Telegram, браузер, Parsec — куда вставлять ответ)
        hwnd = foreground()
        own = {self.bubble.winfo_id()}
        try:
            own.add(int(self.bubble.wm_frame(), 16))
        except Exception:
            pass
        if hwnd and hwnd not in own and not self.is_own(hwnd):
            self._last_fg = hwnd
        self.root.after(300, self.track_foreground)

    def is_own(self, hwnd):
        if not user32:
            return False
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == os.getpid()

    def target_guess(self):
        return self._last_fg

    def poll(self):
        try:
            while True:
                ev = events.get_nowait()
                # формат событий: (kind, rid, payload) — payload ВСЕГДА один кортеж.
                # раньше здесь было ev[2], ev[3] для "result", хотя worker клал
                # кортеж одним элементом -> IndexError: tuple index out of range.
                # Теперь читаем только ev[0..2] и защищаемся от битых событий.
                if len(ev) < 3:
                    continue
                kind, rid, payload = ev[0], ev[1], ev[2]
                if kind == "esc":
                    self.cancel_selection()
                elif kind == "cost":
                    self.on_cost(payload)
                elif kind == "ocr_status":
                    self.on_ocr_status(payload)
                elif kind == "warn":
                    self.on_warn(payload)
                elif kind == "web":
                    self.on_web(payload)
                elif kind == "mtest":
                    self.on_mtest(payload)
                elif kind == "catalog":
                    self._mp_fill(payload)
                elif kind == "usage":
                    self.on_usage()
                elif kind == "budget":
                    self.on_budget(payload)
                elif kind == "bc":
                    self.on_bc(payload)
                elif kind == "upd":
                    self.on_upd(payload)
                elif kind == "tray":
                    self.on_tray(payload)
                elif kind == "card":
                    # перевод твоего исправленного варианта — если карточку с тех пор не меняли
                    i = payload.get("i", -1)
                    if 0 <= i < len(self.variants) and self.variants[i] == payload.get("en"):
                        self.update_variant_item(payload)
                elif kind == "region":
                    self.select_region(payload)
                elif kind == "captured" and rid == self.req_id:
                    self.on_captured(rid, *payload)
                elif kind == "progress" and rid == self.req_id:
                    self.show_partial(payload)
                elif kind == "result" and rid == self.req_id:
                    self.show_variants(payload)
                elif kind == "net" and rid == REQ_GEN[0]:
                    self.on_net(payload)
                elif kind == "error" and rid == self.req_id:
                    self.show_error(payload)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        except Exception as e:  # UI-баг не должен ронять цикл обработки событий
            print(f"[poll] обработчик события упал: {type(e).__name__}: {e}")
        self.root.after(50, self.poll)

    # --- выделение области с кружком ---
    def cancel_selection(self):
        """Esc / правый клик: убрать затемнение; Esc во время отсчёта — отменить печать."""
        cd = getattr(self, "_countdown", None)
        if cd is not None:
            self._countdown = None
            try:
                cd.destroy()
            except tk.TclError:
                pass
            print("[печать] отменено (Esc)")
            log_action("ПЕЧАТЬ ОТМЕНЕНА")
            self._dismissed = False
            try:                       # окно было свёрнуто под печать — возвращаем, чтобы выбрать другой
                if self.popup and self.popup.winfo_exists():
                    self.popup.deiconify()
            except tk.TclError:
                pass
        ov = getattr(self, "_overlay", None)
        if ov is not None:
            try:
                ov.destroy()
            except tk.TclError:
                pass
            self._overlay = None
            self._photo_next = False
            if getattr(self, "_bc_next", False):
                self._bc_next = False
                if getattr(self, "web_ok", False):
                    self.web_send({"op": "view", "name": "cast"})
            print("[выделение] отменено")
            self._restore_after_select()

    def select_region(self, hwnd=None):
        ov0 = getattr(self, "_overlay", None)
        if ov0 is not None:
            try:
                if ov0.winfo_exists():     # Alt×2 / клик по кружку, когда затемнение уже открыто, —
                    ov0.lift()             # не открываем второе поверх первого
                    return
            except tk.TclError:
                pass
            self._overlay = None
        if hwnd and not self.is_own(hwnd):
            self.target = hwnd
        # окно вариантов поверх чата попадало в скриншот, и модель «читала»
        # собственные прошлые подсказки вместо сообщений собеседника
        self._hide_for_shot()
        with mss_session() as s:
            mon = s.monitors[0]  # все мониторы сразу
        ov = tk.Toplevel(self.root)
        self._overlay = ov
        ov.overrideredirect(True)
        ov.attributes("-topmost", True)
        ov.attributes("-alpha", 0.3)
        ov.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
        c = tk.Canvas(ov, bg="black", highlightthickness=0, cursor="none")
        # перекрестие как в Minecraft: системный курсор, инвертирует цвет под собой и не отстаёт от мышки
        cur = crosshair_cursor()
        if cur:
            try:
                c.config(cursor=cur)
            except tk.TclError as e:
                print(f"[выделение] курсор-перекрестие не подошёл: {e}")
                cur = None
        c.pack(fill="both", expand=True)
        cross = [] if cur else [c.create_line(0, 0, 0, 0, fill="white", width=2),
                                c.create_line(0, 0, 0, 0, fill="white", width=2)]
        rect = c.create_rectangle(0, 0, 0, 0, outline=CYAN, width=2)
        tip = c.create_text(0, 0, text=("Выдели фото" if (self._photo_next or getattr(self, "_bc_next", False))
                                        else "Выдели сообщения") + "  ·  Esc — отмена",
                            fill="white", font=(FONT_B, 11), anchor="nw")
        st = {}

        def move(e):
            if cross:                       # запасной вариант: «+» рисуем на затемнении
                c.coords(cross[0], e.x - 9, e.y, e.x + 11, e.y)
                c.coords(cross[1], e.x, e.y - 9, e.x, e.y + 11)
            c.coords(tip, e.x + 18, e.y + 14)

        def down(e):
            st["p"] = (e.x, e.y)

        def drag(e):
            move(e)
            x0, y0 = st.get("p", (e.x, e.y))
            c.coords(rect, x0, y0, e.x, e.y)

        def up(e):
            if "p" not in st:          # отпустили кнопку, не нажав её здесь (клик «насквозь»)
                return
            x0, y0 = st["p"]
            ov.destroy()
            self._overlay = None
            x1, x2 = sorted((x0, e.x))
            y1, y2 = sorted((y0, e.y))
            if x2 - x1 < 24 or y2 - y1 < 16:
                print("[выделение] слишком маленькая область — пропускаю")
                self._photo_next = False
                self._bc_next = False
                self._restore_after_select()
                return
            self.last_region = (mon["left"] + x1, mon["top"] + y1, x2 - x1, y2 - y1)
            self.prev_frame = None  # новая область — старый кадр не актуален
            # печатать — в окно ПОД выделенной областью (это и есть чат); раньше брали «последнее
            # активное окно», и текст уходил, например, в Проводник
            self.root.update()
            hwnd = window_at(mon["left"] + (x1 + x2) // 2, mon["top"] + (y1 + y2) // 2)
            if not hwnd or self.is_own(hwnd) or is_shell_window(hwnd):
                hwnd = self.target_guess()
            if hwnd and not self.is_own(hwnd) and not is_shell_window(hwnd):
                self.target = hwnd
            # 120 мс не хватало: Windows ещё анимировал закрытие затемнённого
            # оверлея, и в OCR уходил кадр, притушенный на 30% — буквы путались
            self.root.update()
            self._user_kick = True
            self.root.after(300, lambda: self.capture(*self.last_region))

        c.bind("<Motion>", move)
        c.bind("<ButtonPress-1>", down)
        c.bind("<B1-Motion>", drag)
        c.bind("<ButtonRelease-1>", up)
        def cancel(_e=None):
            self.cancel_selection()
        ov.bind("<Escape>", cancel)
        ov.bind("<Button-3>", cancel)
        ov.focus_force()
        try:
            ov.grab_set()   # клавиатура и мышь — в затемнение, пока оно открыто
        except tk.TclError:
            pass
        x, y = self.root.winfo_pointerxy()
        move(type("E", (), {"x": x - mon["left"], "y": y - mon["top"]}))

    def _hide_for_shot(self):
        """Убрать окно вариантов со снимка. Свёрнутое не трогаем (на снимок не попадёт, остаётся на
        панели задач). Если выделение отменят — _restore_after_select() вернёт окно как было."""
        self._sel_restore = False
        p = self.popup
        try:
            if p and p.winfo_exists() and p.state() == "normal":
                p.withdraw()
                self._sel_restore = True
        except tk.TclError:
            pass

    def _restore_after_select(self):
        """Выделение отменено (Esc, правый клик, слишком маленькая область) — окно вариантов назад.
        Раньше оно оставалось спрятанным: не было ни на экране, ни на панели задач."""
        if not getattr(self, "_sel_restore", False):
            return
        self._sel_restore = False
        try:
            if self.popup and self.popup.winfo_exists():
                self.popup.deiconify()
        except tk.TclError:
            pass

    def recapture(self, hwnd=None):
        if not self.last_region:
            self.select_region(hwnd)
            return
        if hwnd and not self.is_own(hwnd):
            self.target = hwnd
        self._hide_for_shot()  # чтобы окно вариантов не попало в снимок
        self.root.update()
        self._user_kick = True
        self.root.after(250, lambda: self.capture(*self.last_region))

    def capture(self, left, top, w, h):
        """Снимает область, делает OCR в фоне; если кадр идентичен прошлому — предупреждаем."""
        try:
            with mss_session() as s:
                img = s.grab({"left": left, "top": top, "width": w, "height": h})
        except Exception as e:  # невалидные координаты/исчезнувший монитор — без краша
            self.show_error(f"не удалось снять экран: {type(e).__name__}: {e}")
            return
        if getattr(self, "_bc_next", False):     # «С экрана» на экране «Рассылка»: это фото, не чат
            self._bc_next = False
            self._bc_img = encode_image(img, max_side=1024, min_side=0)
            print("[рассылка] фото с экрана добавлено")
            self.open_popup()
            if getattr(self, "web_ok", False):
                self.web_send({"op": "view", "name": "cast"})
                self.web_send({"op": "bc_photo", "img": self._bc_img})
            return
        cfg = load_cfg()
        data = bytes(img.rgb)  # копируем: mss переиспользует внутренний буфер
        hsh = hashlib.md5(data).digest()
        same = self.prev_frame == hsh
        self.prev_frame = hsh
        self.png = None
        self.chat_text = ""
        self.req_id += 1
        rid = self.req_id
        new_generation()   # новый снимок — старый запрос к модели больше не нужен
        self._mode_lock = None   # «Зацепить» было для прошлого экрана; новое фото после него — обычный ответ
        self._dismissed = False
        self._last_err = ""  # новая попытка — чистим накопленные ошибки
        self.open_popup()
        self.set_body([("⏳ читаю экран…", None)])

        forced_photo = self._photo_next
        self._photo_next = False

        def work():
            t0 = time.perf_counter()
            text, letters, err, png = "", 0, None, None
            self._ocr_member, self._ocr_sure = "", True
            have_ocr = ocr.available()
            if have_ocr:
                try:
                    res = ocr.read(img)
                    text, letters = res["transcript"] or res["plain"], res["letters"]
                    self._ocr_member = res.get("member") or ""      # ник в шапке лички
                    self._ocr_sure = bool(res.get("me_sure", True))
                except Exception as e:
                    err = str(e)
            # фото от него (дикпик и т.п.): 📷 или авто — большая картинка почти без текста
            # без OCR не знаем, есть ли на снимке текст — авто-фото только с OCR
            photo = forced_photo or (have_ocr and cfg.get("photo_auto", True) and looks_like_photo(img, letters))
            # снимок идёт в модель вместе с текстом: она сама видит его фото, смайлы, кто где пишет
            # (send_screenshot: always — всегда; auto — только фото / нечитаемый текст; never — только текст)
            shot = str(cfg.get("send_screenshot", "always")).lower()
            if photo and letters < 30:
                text = ""  # подписи/мусор с самого фото модели не нужны
            if text and ocr_looks_bad(text) and shot != "never":
                print(f"[ocr] текст похож на мусор — модель прочитает чат по снимку: {text[:80]!r}")
                text = ""
            if photo or shot == "always" or (shot != "never" and not text):
                png = encode_image(img, int(cfg.get("image_max_side", 1280)))
            dt = time.perf_counter() - t0
            print(f"[ocr] {dt*1000:.0f} мс, {len(text)} симв." + (" · 📷 фото" if photo else "")
                  + (f", err={err}" if err else ""))
            # картинку отдаём вместе с событием: раньше поток писал её в self.png и при
            # быстрых повторных снимках к новому запросу могла прилипнуть старая картинка
            events.put(("captured", rid, (text, bool(same), photo, png)))

        threading.Thread(target=work, daemon=True).start()

    def on_captured(self, rid, text, unchanged, photo=False, png=None):
        if rid != self.req_id:
            return
        self._mine_lines = []
        try:
            text, top_nick = tidy_transcript(text)
            if top_nick and not getattr(self, "_ocr_member", ""):
                self._ocr_member = top_nick
            nick = detect_member(text, load_cfg(), header=getattr(self, "_ocr_member", ""))
            th, sure = threads.find(text, nick), getattr(self, "_ocr_sure", True)
            recent = {k for k, ts in getattr(self, "_mine_recent", {}).items() if time.time() - ts < 1800}
            fixed = threads.fix_sides(text, th, sure, recent)
            marked = recent | set((th or {}).get("mine") or ())
            self._mine_lines = [t for w, t in parse_transcript(fixed) if w == "ME" and Threads._bare(t) in marked]
            if fixed != text:
                print("[стороны] " + ("эту строку ты отметил своей" if self._mine_lines else "эту строку раньше писал он" if sure else "мелкий снимок: твоё это или нет — не видно, считаю, что пишет он"))
                text = fixed
            self.thread = threads.update(th, text, nick) if text.strip() or nick else None
        except Exception as e:
            print(f"[чат] чистка строк: {type(e).__name__}: {e}")
        self.png = png
        self.chat_text = text
        self.photo_mode = bool(photo)
        self._photo_tags = []          # новое фото — подсказки «что на фото» с нуля
        clean = re.sub(r"\n{2,}", "\n", text).strip()
        self.drop_note()               # новый снимок — старое уточнение к нему не относится
        if not (unchanged and clean == getattr(self, "_last_text", "")):
            self.set_extra("")         # и Extra тоже: другой мембер — другая цена (последняя остаётся в поле)
        if photo:
            self._last_text = clean
            self.run(hint="", precomputed=clean, force=True)
            return
        if not clean and not self.png:
            self.show_error("Не удалось прочитать текст с экрана. Попробуй выделить область чуть больше "
                            "(или установи Tesseract-OCR).")
            return
        if unchanged and clean == getattr(self, "_last_text", ""):
            # экран не изменился — показываем прошлые варианты и предлагаем переспросить
            prev = [x for x in getattr(self, "_result_items", []) if x.get("type") == "variant"]
            self._last_text = clean
            if prev and self.variants:
                # что на карточках, то и печатаем: раньше здесь оставался текст недописанного «Ещё»
                self.variants = [x.get("en", "") for x in prev]
                self._var_items = list(prev)
                self._confirm = None
                # прошлые карточки целиком (роли, перевод, место под цену), а не «1. текст» без ролей
                self.set_body([{"type": "note", "kind": "info",
                                "text": "ℹ Новых сообщений нет — это прошлые варианты. «Ещё» — новые"}] + prev)
                return
            self.set_body([{"type": "note", "kind": "info", "text": "ℹ Экран не изменился — новых сообщений нет."},
                           {"type": "note", "kind": "info", "text": "«Ещё» — всё равно спросить · Esc — закрыть"}])
            return
        if clean != getattr(self, "_last_text", ""):
            self._last_paste = ""      # новый экран — «напечатать ещё раз» прошлого чата здесь не к месту
        self._last_text = clean
        self.run(hint="", precomputed=clean)

    # --- запрос ---
    def run(self, hint="", precomputed=None, force=False, mode=None):
        """force=True — 🔄/Tab/⚡/Enter: пользователь явно хочет НОВЫЕ варианты.
        mode="bait" — 🎣: сообщения, чтобы он ответил; None — бот решает сам (молчит → байт)."""
        text = self.chat_text if precomputed is None else precomputed
        note, sep, style = str(hint or "").partition("style:")
        px = parse_extra(note)
        if px:                         # «extra 300 tk» в поле внизу — то же, что кнопка Extra
            self.hint_clear()
            hint = sep + style
            bad = extra_wish_problem(px["wish"])
            if bad:
                self.flash_status("⚠ " + bad)
                return
            self.set_extra(px["price"], px["wish"])
            if px.get("note"):
                hint = px["note"] + (" " + hint if hint else "")
        if not text and not self.png:
            return
        extra = getattr(self, "_extra", None)
        if extra and mode is None:
            mode = "reply"
        if mode is None and getattr(self, "_mode_lock", None) and force:
            mode = self._mode_lock   # ⟳/⚡ после 🎣 — снова байт, а не обычный ответ
        self._mode_lock = mode if mode == "bait" else None
        self._pending_mode = mode or ("bait" if conversation_state(text or "")["silent"] else "reply")
        if not self.png:
            self.photo_mode = False
        self.req_id += 1
        rid = self.req_id
        self._net_auto = not getattr(self, "_net_try", False)   # сам повторяю только один раз подряд
        gen = new_generation()   # прошлый запрос (если ещё идёт) обрывается — не платим за ненужный ответ
        self._last_err = ""  # новая попытка — чистим накопленные ошибки
        self._meta = {}      # предупреждения прошлого ответа к новым вариантам не относятся
        self._confirm = None
        self._dismissed = False  # новый ответ попросили — окно снова можно показывать
        self.open_popup()
        self._send_member("")    # плашка прошлого мембера не висит над новым ответом
        self.set_body([("⏳ думаю…", None)])

        png = self.png
        photo = self.photo_mode
        mine = list(getattr(self, "_mine_lines", []) or [])
        if mine and not photo and not getattr(self, "_ocr_sure", True):
            png = None                 # на мелком снимке сторон не видно: картинка снова убедила бы модель, что пишет он
        member_hint = "" if photo else (getattr(self, "_ocr_member", "") or (getattr(self, "thread", None) or {}).get("nick", "")
                                       or same_chat_nick(text, getattr(self, "_chat_mem", None)))
        tags = list(getattr(self, "_photo_tags", []) or []) if photo else []
        self._confirm = None
        self.set_body([("⏳ пишу по твоей подсказке…" if tags else "⏳ смотрю фото…" if photo else
                        "⏳ он молчит — придумываю, как его зацепить…" if self._pending_mode == "bait"
                        else "⏳ думаю…", None)])

        # уточнение — это замечание к ответам, которые сейчас на экране: показываем их модели
        prev = [str(v) for v in (getattr(self, "variants", None) or [])] if str(hint).partition("style:")[0].strip() else None

        th = getattr(self, "thread", None)

        def work():
            try:
                vs, dt = get_variants(text, png, hint, force=force, photo=photo, mode=mode, photo_tags=tags,
                                      on_partial=lambda v: events.put(("progress", rid, v)), gen=gen,
                                      member_hint=member_hint, extra=extra, prev=prev, mine=mine,
                                      who=thread_view(th, text, str(hint).partition("style:")[0]))
                threads.learn(th, getattr(vs, "meta", None))
                nick = (getattr(vs, "meta", None) or {}).get("member") or ""
                if nick and not photo:
                    self._chat_mem = chat_memory(text, nick)     # ник этой переписки — для следующего выделения
                events.put(("result", rid, (vs, dt)))
            except Cancelled:
                print("[llm] прошлый запрос отменён — есть новый")
            except NetFailure as e:
                events.put(("error", rid, NetText(e)))
            except Exception as e:
                events.put(("error", rid, str(e)))

        self._again = lambda: self.run(hint, precomputed=precomputed, force=force, mode=mode)
        threading.Thread(target=work, daemon=True).start()

    def on_net(self, text):
        """Пока ждём: видно, что бот не завис, а борется со связью."""
        if self._loading:
            self.set_body([("⏳ " + text, None)])

    def net_again(self, rid):
        """Связь пропала — один раз повторяем сами, если окно с ошибкой всё ещё открыто."""
        if rid != self.req_id or self._dismissed or not callable(getattr(self, "_again", None)):
            return
        print("[сеть] повторяю сам")
        self._net_try = True
        try:
            self._again()
        finally:
            self._net_try = False

    # --- автоследение: новые сообщения сами обновляют подсказки ---
    def auto_watch(self):
        """Каждые `poll_interval` секунд снимаем ту же область; если пиксели
        изменились — заново делаем OCR и запрос (режим «за меня печатают в чат»)."""
        try:
            cfg = load_cfg()
            if (cfg.get("auto_watch") and self.last_region and not self._in_hint
                    and not self.is_busy()):
                left, top, w, h = self.last_region
                with mss_session() as s:
                    img = s.grab({"left": left, "top": top, "width": w, "height": h})
                if hashlib.md5(bytes(img.rgb)).digest() != self.prev_frame:
                    print("[watch] экран изменился — снимаю и переспрашиваю…")
                    self._user_kick = False
                    self.capture(left, top, w, h)
        except Exception as e:
            print(f"[watch] пропуск: {type(e).__name__}: {e}")
        finally:
            iv = max(1, int(load_cfg().get("poll_interval", 3)))
            self.root.after(iv * 1000, self.auto_watch)

    def is_busy(self):
        """Не лезем с автообновлением, пока пользователь читает/выбирает варианты."""
        if not (self.popup and self.popup.winfo_exists()) or not self.variants:
            return False
        if self._loading:
            return False  # окно показывает «жду ответ» — можно обновлять
        return True  # готовые варианты на экране — не трогаем, пока не 📍/клик/Tab

    # --- окно вариантов ---
    PH = "уточни ответ… или впиши цену (250)"

    def open_popup(self):
        if self.popup and self.popup.winfo_exists():
            self.popup.deiconify()
            return
        p = tk.Toplevel(self.root, bg=BG)
        p.title("ReplyBot")
        wo = win_opts()
        p.attributes("-topmost", wo["on_top"])
        base_a = min(wo["opacity"], float(load_cfg().get("window_alpha", 0.97)))

        def alpha(focused, ms=180):
            a = base_a if (focused or not wo["fade"]) else min(base_a, wo["fade_opacity"])
            tk_fade_to(p, a, ms)
        alpha(True, 0)
        if wo["fade"]:   # полупрозрачное без фокуса
            p.bind("<FocusIn>", lambda e: alpha(True), add="+")
            p.bind("<FocusOut>", lambda e: p.after(60, lambda: alpha(p.focus_displayof() is not None)), add="+")
        x, y = self.root.winfo_pointerxy()
        p.geometry(f"+{min(x + 20, p.winfo_screenwidth() - 500)}+{min(y + 20, p.winfo_screenheight() - 420)}")
        p.minsize(490, 120)  # ширина не «скачет» от длины текста
        dark_titlebar(p)
        gradient_bar(p, h=3).pack(fill="x")
        head = tk.Frame(p, bg=BG)
        head.pack(fill="x", padx=12, pady=(8, 0))
        tk.Label(head, text="ReplyBot", bg=BG, fg=FG, font=(FONT_B, 10)).pack(side="left")
        self.chip_intent = tk.Label(head, text="", bg=BG, fg=CYAN, font=(MONO, 8))
        self.chip_intent.pack(side="left", padx=(10, 4))
        self.heat_box = tk.Frame(head, bg=BG)
        self.heat_box.pack(side="left")
        self.chip_model = tk.Label(head, text="", bg=BG, fg=MUTED, font=(MONO, 8))
        self.chip_model.pack(side="right")
        self.chip_cost = tk.Label(head, text=self._cost_txt, bg=BG, fg=YELLOW, font=(MONO, 8))
        self.chip_cost.pack(side="right", padx=(0, 8))
        self.status_lbl = tk.Label(p, text="", bg=BG, fg=MUTED, font=(FONT, 8), anchor="w", justify="left")
        self.status_lbl.pack(fill="x", padx=12)
        self.body = tk.Frame(p, bg=BG)
        self.body.pack(fill="both", padx=12, pady=(4, 6))
        bar = tk.Frame(p, bg=BG)
        bar.pack(fill="x", padx=12, pady=(0, 12))
        self.hint = tk.Entry(bar, bg=PANEL, fg=MUTED, insertbackground=CYAN, relief="flat", font=(FONT, 10),
                             highlightthickness=1, highlightbackground=LINE, highlightcolor=PINK)
        self.hint.pack(side="left", fill="x", expand=True, ipady=6)
        self._ph = False
        self._ph_on()
        self.hint.bind("<FocusIn>", lambda e: (self._ph_off(), setattr(self, "_in_hint", True)))
        self.hint.bind("<FocusOut>", lambda e: (self._ph_on(), setattr(self, "_in_hint", False)))
        for txt, cmd, col, tip, filled in (
                ("Ещё", lambda: self.run(self.instr_value(), force=True), PINK, "Новые варианты (Tab)", True),
                ("Смелее", self.bolder, MUTED, "Покороче и посмелее", False),
                ("Зацепить", self.bait, MUTED, "Он молчит — сообщения, чтобы он ответил", False),
                ("Перечитать", lambda: self.recapture(), MUTED, "Снять ту же область ещё раз", False),
                ("Фото", lambda: self.photo_select(), MUTED, "Ответить на его фото (выдели фото)", False),
                ("Настройки", self.open_models, MUTED, "Модели, ключи и цены", False)):
            neon_button(bar, txt, cmd, color=col, app=self, tip=tip, filled=filled).pack(side="left", padx=(5, 0))
        self.hint.bind("<Return>", lambda e: self.run(self.instr_value(), force=True))
        # раньше крестик только прятал окно и терял ссылку — невидимые окна копились
        p.protocol("WM_DELETE_WINDOW", p.destroy)
        p.bind("<Escape>", lambda e: p.destroy())
        p.bind("<Tab>", lambda e: (self.run(self.instr_value(), force=True), "break")[1])
        p.bind("<Return>", lambda e: None if e.widget is self.hint else self.pick(0))
        for i in range(1, 10):
            p.bind(str(i), lambda e, i=i: None if e.widget is self.hint else self.pick(i - 1))
        self.popup = p
        self.variants = []

    # поле «уточнение / цена» с подсказкой внутри
    def _ph_on(self):
        if not self.hint.get():
            self.hint.insert(0, self.PH)
            self.hint.config(fg=MUTED)
            self._ph = True

    def _ph_off(self):
        if self._ph:
            self.hint.delete(0, "end")
            self.hint.config(fg=FG)
            self._ph = False

    def hint_value(self):
        if not hasattr(self, "hint") or getattr(self, "_ph", False):
            return ""
        try:
            return self.hint.get().strip()
        except tk.TclError:
            return ""

    def instr_value(self):
        """Уточнение для модели (цена в поле — это не инструкция, её не отправляем)."""
        v = self.hint_value()
        return "" if looks_like_price(v) else v

    def set_extra(self, price, wish=""):
        """Доплата за желание в привате. "" — убрать. Действует, пока на экране этот чат («Ещё» её помнит)."""
        old = getattr(self, "_extra", None)
        self._extra = {"price": price or PRICE_SLOT, "wish": wish} if price or wish else None     # только желание — сумму впишешь сам
        if price:
            self._extra_last = price
        if self._extra:
            log_action("EXTRA", (price or "сумму впишу сам") + (f" за {wish}" if wish else ""))
        if getattr(self, "web_ok", False) and (old or self._extra):
            self.web_send(self._extra_msg())

    def _extra_msg(self):
        x = getattr(self, "_extra", None) or {}
        return {"op": "extra", "price": "" if x.get("price") == PRICE_SLOT else x.get("price", ""), "wish": x.get("wish", ""), "on": bool(x),
                "last": getattr(self, "_extra_last", "")}

    def drop_note(self):
        """Новый снимок — уточнение к прошлому ответу больше не относится (цену в поле оставляем)."""
        v = self.hint_value()
        if v and not looks_like_price(v):
            self.hint_clear()

    def hint_clear(self):
        try:
            self.hint.delete(0, "end")
            self._ph = False
            if self.popup.focus_get() is not self.hint:
                self._ph_on()
        except (tk.TclError, AttributeError):
            pass

    def flash_status(self, text):
        try:
            self.status_lbl.config(text=text, fg=CYAN)
        except (tk.TclError, AttributeError):
            pass

    def restore_status(self):
        try:
            self.status_lbl.config(text=getattr(self, "_status_base", ""), fg=MUTED)
        except (tk.TclError, AttributeError):
            pass

    def mark_last_him_mine(self, which=None):
        """«Это моё»: бот принял твоё сообщение за его. which — номер строки в карточке «Он пишет» или "all"; None — последняя
        (на мелком снимке, где сторон не видно, — все сразу). Строка становится твоей везде: в тексте, в переписке, на диске."""
        block = his_block(self.chat_text)
        if not block:
            return
        if which is None:
            take = block if len(block) > 1 and not getattr(self, "_ocr_sure", True) else block[-1:]
        elif which == "all":
            take = block
        elif isinstance(which, int) and 0 <= which < len(block):
            take = [block[which]]
        else:
            return
        idx, mine = {i for i, _ in take}, [t for _, t in take]
        msgs = [("ME" if i in idx else w, t) for i, (w, t) in enumerate(parse_transcript(self.chat_text))]
        for t in mine:
            if len(_norm_line(t)) >= 6:            # «hi», «ok» в общий список не кладём: так пишет и он
                memory.mark_mine(t)
        keys = {Threads._bare(t) for t in mine}
        now = time.time()
        self._mine_recent = {k: ts for k, ts in getattr(self, "_mine_recent", {}).items() if now - ts < 1800}
        self._mine_recent.update({k: now for k in keys})
        threads.flip(getattr(self, "thread", None), keys, "ME")
        self._mine_lines = list(getattr(self, "_mine_lines", [])) + mine
        self.chat_text = "\n".join((w + ": " if w else "") + t for w, t in msgs)
        self._last_text = self.chat_text.strip()
        print(f"[память] это твоё, а не его: {len(mine)} сообщ. — " + " | ".join(repr(t[:40]) for t in mine))
        log_action("ЭТО МОЁ", " | ".join(mine)[:200])
        # последнее слово за тобой → он ещё не ответил: не отвечаем на своё, а придумываем, как его вернуть в разговор
        last = next((w for w, _ in reversed(msgs) if w in ("ME", "HIM", "TIP")), "")
        self.run(self.instr_value(), precomputed=self.chat_text, force=True,
                 mode=None if getattr(self, "_extra", None) else "bait" if last == "ME" else "reply")

    def mark_last_me_his(self):
        """«Это он написал»: бот принял его сообщение за твоё — поправить, запомнить и ответить ему."""
        msgs = parse_transcript(self.chat_text or "")
        k = len(msgs)
        while k and msgs[k - 1][0] == "ME":
            k -= 1
        text = "\n".join((f"{w}: " if w else "") + t for w, t in msgs[:k] + [("HIM", t) for _, t in msgs[k:]])
        self.chat_text = text
        th, keys = getattr(self, "thread", None), {Threads._bare(t) for _, t in msgs[k:]}
        if th:
            threads.flip_to_him(th, keys)
        for _, t in msgs[k:]:
            memory.unmark_mine(t)
        self._mine_recent = {q: ts for q, ts in getattr(self, "_mine_recent", {}).items() if q not in keys}
        self._mine_lines = [t for t in getattr(self, "_mine_lines", []) if Threads._bare(t) not in keys]
        self.run(self.instr_value(), precomputed=text, force=True, mode="reply")

    def who_set(self, tid):
        """«Кто это?» → выбран собеседник: мелкий снимок — продолжение той переписки."""
        th = threads.join(getattr(self, "thread", None), tid)
        if th:
            self.thread = th
            self.run(self.instr_value(), force=True)

    def bait(self):
        """🎣 — сообщения, чтобы он ответил (когда молчит или диалог затухает)."""
        self.run(self.instr_value(), force=True, mode="bait")

    def open_log(self):
        import applog
        applog.open_log()

    def open_reply_log(self):
        """Журнал ответов за сегодня — его удобно прислать на проверку."""
        p = reply_log_path()
        if not os.path.exists(p):
            reply_log(f"ReplyBot {APP_DISPLAY} · журнал ответов за {time.strftime('%d.%m.%Y')} "
                      "(что прочитал бот, как понял, варианты и что ты отправила)")
        try:
            if os.name == "nt":
                os.startfile(p)
            else:
                subprocess.Popen(["xdg-open", p])
        except Exception as e:
            print(f"[журнал ответов] не открылся: {e}")

    # ---------------- обновление ----------------
    def _upd_send(self):
        if getattr(self, "web_ok", False):
            self.web_send(update_payload())

    def update_check(self, manual=False):
        """Есть ли новая версия на GitHub (в фоне)."""
        if not updater or _upd["state"] in ("checking", "downloading", "ready"):
            return
        cfg = load_cfg()
        repo = update_repo(cfg)
        if not repo:
            _upd.update(state="norepo", error="")
            self._upd_send()
            if manual and not getattr(self, "web_ok", False):
                self.flash_status("Обновления: впиши репозиторий GitHub в config.json (update_repo)")
            return
        _upd.update(state="checking", error="")
        self._upd_send()

        def work():
            try:
                px = resolve_proxy(cfg)
                info = updater.check(_session, repo, APP_VERSION, token=cfg.get("update_token", ""),
                                     proxies={"http": px, "https": px} if px else None)
                _upd.update(info=info, state="available" if info["newer"] else "latest", error="")
                print(f"[обновление] {repo}: на GitHub {display_ver(info['version'])}, у тебя {APP_DISPLAY}"
                      + (" — есть новая" if info["newer"] else " — последняя"))
            except Exception as e:
                _upd.update(state="error", error=str(e))
                print(f"[обновление] проверка не удалась: {e}")
            events.put(("upd", 0, {"manual": manual}))
        threading.Thread(target=work, daemon=True).start()

    def update_now(self):
        """Кнопка «Обновить»: есть новая — ставим; не знаем — проверяем и, если есть, сразу ставим."""
        if _upd["state"] == "available":
            return self.update_install()
        self._upd_then_install = bool(updater and update_repo())
        self.update_check(manual=True)

    def on_upd(self, p):
        p = p or {}
        if p.get("go"):
            return self._update_go()
        if getattr(self, "_upd_then_install", False) and _upd["state"] not in ("checking",):
            self._upd_then_install = False
            if _upd["state"] == "available":
                return self.update_install()
        self._upd_send()
        if getattr(self, "web_ok", False) or not p.get("manual"):
            if _upd["state"] == "available" and not getattr(self, "web_ok", False):
                self.flash_status(f"Есть обновление {display_ver(_upd['info']['version'])} — ПКМ по кружку → «Обновить»")
            return
        st = _upd["state"]
        if st == "latest":
            self.flash_status(f"У тебя последняя версия ({APP_DISPLAY})")
        elif st == "error":
            self.flash_status("Обновление: " + _upd["error"])
        elif st == "available":
            from tkinter import messagebox
            if messagebox.askyesno("ReplyBot", f"Есть новая версия {display_ver(_upd['info']['version'])} (у тебя {APP_DISPLAY}).\n"
                                   "Обновить сейчас? Бот перезапустится сам."):
                self.update_install()

    def update_install(self):
        """Скачать, проверить, установить и перезапуститься."""
        if not updater or _upd["state"] != "available" or not _upd["info"]:
            return
        cfg = load_cfg()
        info = _upd["info"]
        _upd.update(state="downloading", progress=0, error="")
        self._upd_send()
        print(f"[обновление] скачиваю {info['version']} ({info['name']})")

        def prog(pc):
            if pc != _upd["progress"]:
                _upd["progress"] = pc
                events.put(("upd", 0, {}))

        def work():
            try:
                px = resolve_proxy(cfg)
                path = updater.download(_session, info, UPDATE_DIR, token=cfg.get("update_token", ""),
                                        proxies={"http": px, "https": px} if px else None, progress=prog)
                root, ver = updater.prepare(path, UPDATE_DIR, APP_VERSION)
                _upd.update(state="ready", root=root, ver=ver, progress=100)
                events.put(("upd", 0, {"go": True}))
            except Exception as e:
                _upd.update(state="error", error=str(e))
                print(f"[обновление] не удалось: {e}")
                events.put(("upd", 0, {"manual": True}))
        threading.Thread(target=work, daemon=True).start()

    def _update_go(self):
        """Новая версия распакована: запускаем помощника и выходим — он заменит файлы и запустит бота."""
        self._upd_send()
        root, ver = _upd["root"], _upd["ver"]
        helper = os.path.join(UPDATE_DIR, "apply_update.py")
        try:
            src = os.path.join(root, "updater.py")
            shutil.copy2(src if os.path.isfile(src) else os.path.join(BASE, "updater.py"), helper)
            exe = sys.executable
            flags = (0x00000008 | 0x00000200 | 0x08000000) if os.name == "nt" else 0
            subprocess.Popen([exe, helper, "--apply", "--new", root, "--base", BASE, "--pid", str(os.getpid()),
                              "--from", APP_VERSION, "--to", ver, "--python", exe],
                             cwd=UPDATE_DIR, close_fds=True, creationflags=flags)
        except Exception as e:
            _upd.update(state="error", error=f"не запустилась установка: {e}")
            self._upd_send()
            return
        print(f"[обновление] ставлю {display_ver(ver)} — перезапуск")
        log_action(f"ОБНОВЛЕНИЕ {APP_DISPLAY} → {display_ver(ver)}")
        self.flash_status(f"Ставлю {display_ver(ver)} — бот перезапустится через пару секунд")
        self.root.after(900, self.quit_app)

    def update_startup(self):
        """Через несколько секунд после запуска: итог прошлого обновления и тихая проверка новой версии."""
        r = update_result()
        if r:
            if r.get("ok"):
                msg = (f"Обновлено: {display_ver(r.get('from'))} → {display_ver(r.get('to'))}"
                       + (f". {r['note']}" if r.get("note") else ""))
            else:
                msg = f"Обновление не удалось ({r.get('error', '')[:120]}) — работает прежняя версия"
            print("[обновление] " + msg)
            self.flash_status(("✔ " if r.get("ok") else "⚠ ") + msg)
            if getattr(self, "web_ok", False):
                self.web_send({"op": "toast", "text": msg, "tone": "ok" if r.get("ok") else "warn"})
        if load_cfg().get("update_auto", True) and update_repo():
            self.update_check(manual=False)

    def open_updates(self):
        """Меню кружка → «Обновить»."""
        if getattr(self, "web_ok", False):
            self.open_models()
            self.web_send({"op": "upd_focus"})
        self.update_now()

    # ---------------- рассылка ----------------
    def bc_make(self, topic=""):
        """Придумать варианты рассылки в фоне (с фото, если добавлено)."""
        img = getattr(self, "_bc_img", None)

        def work():
            try:
                items = make_broadcast(load_cfg(), img, topic)
                events.put(("bc", 0, {"items": items}))
            except Exception as e:
                events.put(("bc", 0, {"error": f"Не вышло: {e}"}))
        print("[рассылка] придумываю" + (" по фото" if img else "") + (f": «{topic}»" if topic else ""))
        threading.Thread(target=work, daemon=True).start()

    def on_bc(self, res):
        self._bc_items = res.get("items") or []
        if getattr(self, "_bc_img", None) and self._bc_items and not self._bc_items[0].get("photo", True):
            res = dict(res, note="Модели не смогли посмотреть фото — текст придуман без него. "
                                 "Добавь в ⚙ модель, которая видит картинки")
        self.web_send(dict(res, op="bc_result")) if getattr(self, "web_ok", False) else None

    def bc_pick(self, i, copy=False):
        items = getattr(self, "_bc_items", []) or []
        if not (0 <= int(i) < len(items)):
            return
        text = items[int(i)]["en"]
        bc_remember(text)
        reply_log(f"\n━━━━━━━━━━ {time.strftime('%H:%M:%S')} · РАССЫЛКА · " + ("скопирована" if copy else "печатаю")
                  + f"\n  {text}")
        if copy:
            ok = set_clipboard_text(text) if user32 else False
            if not ok:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(text)
                    ok = True
                except tk.TclError:
                    pass
            self.flash_status("Рассылка скопирована — вставь Ctrl+V" if ok else "Не скопировалось")
            return
        self._dismissed = True
        self.hide_for_typing()
        secs = max(5, int(load_cfg().get("countdown", 3)))
        self._auto_paste(text, to_target=False, secs=secs, label="кликни в поле рассылки")

    def bc_photo(self, data_url):
        self._bc_img = image_data_url(data_url) if data_url else None
        if data_url and not self._bc_img:
            self.flash_status("Фото не открылось")
        print("[рассылка] фото: " + ("добавлено" if self._bc_img else "убрано"))

    def bc_shot(self):
        """Фото для рассылки — выделить на экране (как обычное выделение)."""
        self._bc_next = True
        self.select_region()

    def open_members(self):
        """members.txt — всё, что бот запомнил о мемберах (ники, чего хотели, кто типал, твои заметки)."""
        if not os.path.exists(MEMBERS_TXT):
            _members_save(_members())
        try:
            if os.name == "nt":
                os.startfile(MEMBERS_TXT)
            else:
                subprocess.Popen(["xdg-open", MEMBERS_TXT])
        except Exception as e:
            print(f"[мемберы] не открылся: {e}")

    def photo_tags_set(self, tags):
        """«✓ Переписать» под фото: выбранные детали → ответы переписываются (без vision)."""
        known = [t for t, _ in PHOTO_TAGS]
        tags = [t for t in known if t in set(tags or [])]          # порядок как на кнопках
        if "не член" in tags and len(tags) > 1:
            tags = [t for t in tags if t != "не член"]
        self._photo_tags = tags
        self.photo_mode = True
        self.run(self.instr_value(), force=True)

    def _photo_chips(self, meta):
        tags = meta.get("photo_tags") or getattr(self, "_photo_tags", []) or []
        return {"type": "pchips",
                "label": "Что на фото? Отметь всё, что видишь, и нажми «Переписать»"
                if meta.get("photo_mode") == "blind" else "Уточнить, что на фото (можно несколько):",
                "chips": [t for t, _ in PHOTO_TAGS], "selected": list(tags),
                # модель фото увидела — кнопки свёрнуты в одну строку, чтобы не занимать пол-окна
                "collapsed": meta.get("photo_mode") == "see" and not tags}

    def bolder(self):
        """⚡ — переспросить в более смелом/коротком стиле."""
        self.run((self.instr_value() + " " if self.instr_value() else "") +
                 "style: shorter, bolder, more playful and flirty than the last batch", force=True)

    # --- содержимое окна ---
    def set_body(self, items):
        """items: dict {"type": "variant"|"note"|"loader", ...} или старый формат (текст, idx)."""
        self._body_items = list(items)
        self._loading = False
        for w in self.body.winfo_children():
            w.destroy()
        for it in items:
            if isinstance(it, dict):
                t = it.get("type")
                if t == "variant":
                    self._variant_card(it)
                elif t == "loader":
                    self._loader(it.get("text", "думаю…"))
                elif t == "pchips":
                    self._tk_pchips(it)
                else:
                    text = it.get("text", "")
                    if it.get("orig") and it.get("orig") not in text:
                        text += "\n" + it["orig"]
                    self._note(text, it.get("kind", "info"), it.get("action"))
                    if it.get("mine_action"):
                        self._note("↺ это моё сообщение (бот перепутал) — пересчитать", "action", it["mine_action"])
                continue
            text, idx = it
            if isinstance(idx, int):
                self._variant_card({"i": idx, "en": text})
            elif idx == "again":
                self._note(text, "action", self._paste_again)
            elif str(text).startswith("⏳"):
                self._loader(str(text).lstrip("⏳ "))
            else:
                kind = ("warn" if str(text).startswith(("⚠", "ℹ")) else "error" if str(text).startswith("Ошибка")
                        else "photo" if str(text).startswith("📷") else "info")
                self._note(text, kind)

    def _hoverable(self, root, widgets, color, on_click=None, on_rclick=None):
        def paint(bg, border):
            for w in widgets:
                try:
                    w.config(bg=bg)
                except tk.TclError:
                    pass
            root.config(highlightbackground=border)

        def leave(e):
            w = root.winfo_containing(e.x_root, e.y_root)
            if w is not None and str(w).startswith(str(root)):
                return  # перешли на дочерний виджет той же карточки — не мигаем
            paint(CARD, LINE)
        for w in [root] + widgets:
            w.bind("<Enter>", lambda e: paint(CARD_HI, color))
            w.bind("<Leave>", leave)
            if on_click:
                w.bind("<Button-1>", lambda e: on_click())
            if on_rclick:
                w.bind("<Button-3>", lambda e: on_rclick())

    def _variant_card(self, it):
        i = it.get("i", 0)
        role = it.get("role") or {}
        color = ROLE_COLORS.get(role.get("key"), CYAN)
        card = tk.Frame(self.body, bg=CARD, highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        card.pack(fill="x", pady=4)
        tk.Frame(card, bg=color, width=4).pack(side="left", fill="y")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(side="left", fill="both", expand=True, padx=(10, 10), pady=(6, 8))
        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")
        ws = [inner, top]
        ws.append(tk.Label(top, text=str(i + 1), bg=CARD, fg=color, font=(MONO, 11, "bold")))
        ws[-1].pack(side="left")
        if role.get("label"):
            ws.append(tk.Label(top, text=ui_text(role["label"]), bg=CARD, fg=color, font=(FONT_B, 9)))
            ws[-1].pack(side="left", padx=(8, 0))
        pen = tk.Label(top, text="Изменить", bg=CARD, fg=MUTED, font=(FONT, 8), cursor="hand2")
        pen.pack(side="right", padx=(6, 0))
        pen.bind("<Button-1>", lambda e: self._tk_edit(inner, i, it))
        if it.get("edited"):
            ws.append(tk.Label(top, text="твой вариант", bg=CARD, fg=CYAN, font=(FONT_B, 8)))
            ws[-1].pack(side="left", padx=(8, 0))
        if it.get("slot"):
            ws.append(tk.Label(top, text="Цена — в поле ниже", bg=CARD, fg=YELLOW, font=(FONT, 8)))
            ws[-1].pack(side="right")
        if it.get("warn"):
            ws.append(tk.Label(top, text="⚠ " + ", ".join(it["warn"]), bg=CARD, fg=RED, font=(FONT_B, 8)))
            ws[-1].pack(side="right", padx=(0, 6))
        en = str(it.get("en", "")).replace(PRICE_SLOT, "[цена ___]")
        ws.append(tk.Label(inner, text=en, bg=CARD, fg=FG, font=(FONT, 11), wraplength=410,
                           justify="left", anchor="w"))
        ws[-1].pack(fill="x", pady=(3, 0))
        if it.get("ru"):
            ru = str(it["ru"]).replace(PRICE_SLOT, "[цена]")
            ws.append(tk.Label(inner, text=ru, bg=CARD, fg=MUTED, font=(FONT, 9), wraplength=410,
                               justify="left", anchor="w"))
            ws[-1].pack(fill="x", pady=(2, 0))
        self._hoverable(card, ws, color, on_click=lambda: self.pick(i), on_rclick=lambda: self.copy_only(i))

    def _tk_edit(self, inner, i, it):
        """Запасное окно: ✎ — правка варианта прямо на карточке."""
        for w in inner.winfo_children():
            w.destroy()
        self._in_hint = True
        box = tk.Text(inner, height=3, wrap="word", bg=PANEL, fg=FG, insertbackground=CYAN, relief="flat",
                      font=(FONT, 11), highlightthickness=1, highlightbackground=CYAN)
        box.insert("1.0", str(it.get("en", "")).replace(PRICE_SLOT, "[цена]"))
        box.pack(fill="x")
        box.focus_set()
        bar = tk.Frame(inner, bg=CARD)
        bar.pack(fill="x", pady=(6, 0))

        def done(send):
            txt = box.get("1.0", "end").strip()
            self._in_hint = False
            self.edit_variant(i, txt, send=send)

        def cancel():
            self._in_hint = False
            self.set_body(self._body_items)
        neon_button(bar, "Отправить", lambda: done(True), color=PINK).pack(side="left")
        neon_button(bar, "Сохранить", lambda: done(False), color=MUTED).pack(side="left", padx=6)
        neon_button(bar, "Отмена", cancel, color=MUTED).pack(side="left")
        tk.Label(bar, text="[цена] — место под цену", bg=CARD, fg=MUTED, font=(FONT, 8)).pack(side="right")
        box.bind("<Control-Return>", lambda e: (done(True), "break")[1])
        box.bind("<Escape>", lambda e: (cancel(), "break")[1])
        return "break"

    def _tk_pchips(self, it):
        """Запасное окно: отметить несколько деталей фото и нажать «✓ Переписать»."""
        sel = set(it.get("selected", []))
        self._note(it.get("label", ""), "info")
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", pady=(2, 4))
        btns = {}

        def paint():
            for t, b in btns.items():
                on = t in sel
                b.config(text=("✓ " if on else "") + t, bg=PINK if on else CARD, fg="white" if on else FG)
            ok.config(fg=CYAN if sel else MUTED)

        def toggle(t):
            if t in sel:
                sel.discard(t)
            else:
                if t == "не член":
                    sel.clear()
                else:
                    sel.discard("не член")
                sel.add(t)
            paint()

        for k, t in enumerate(it.get("chips", [])):
            b = tk.Label(row, text=t, bg=CARD, fg=FG, font=(FONT, 9), padx=8, pady=3, cursor="hand2")
            b.grid(row=k // 4, column=k % 4, padx=2, pady=2, sticky="we")
            b.bind("<Button-1>", lambda e, t=t: toggle(t))
            btns[t] = b
        ok = tk.Label(self.body, text="✓ Переписать", bg=BG, fg=MUTED, font=(FONT_B, 10), cursor="hand2", anchor="w")
        ok.pack(fill="x", pady=(0, 4))
        ok.bind("<Button-1>", lambda e: sel and self.photo_tags_set(list(sel)))
        paint()

    def _note(self, text, kind="info", action=None):
        colors = {"info": MUTED, "he": FG, "photo": VIOLET, "warn": YELLOW, "error": RED,
                  "action": CYAN, "sell": YELLOW, "ok": CYAN, "bait": PINK}
        fr = tk.Frame(self.body, bg=BG)
        fr.pack(fill="x", pady=3)
        if kind in ("he", "photo", "warn", "error"):
            tk.Frame(fr, bg={"he": CYAN, "photo": VIOLET, "warn": YELLOW, "error": RED}[kind],
                     width=2).pack(side="left", fill="y", padx=(0, 8))
        lbl = tk.Label(fr, text=text, bg=BG, fg=colors.get(kind, MUTED), wraplength=420, justify="left",
                       anchor="w", font=(FONT, 10, "italic") if kind == "he" else (FONT, 9 if kind == "info" else 10))
        lbl.pack(side="left", fill="x")
        if action:
            lbl.config(cursor="hand2")
            lbl.bind("<Button-1>", lambda e: action())

    def _loader(self, text):
        """Неоновая «бегущая» полоса, пока модель думает."""
        self._loading = True
        fr = tk.Frame(self.body, bg=BG)
        fr.pack(fill="x", pady=(10, 12))
        tk.Label(fr, text=text, bg=BG, fg=FG, font=(FONT, 10)).pack(anchor="w")
        c = tk.Canvas(fr, height=3, width=420, bg=LINE, highlightthickness=0, bd=0)
        c.pack(fill="x", pady=(6, 0))
        seg = c.create_rectangle(0, 0, 90, 3, fill=PINK, outline="")
        st = {"x": -90, "k": 0}

        def tick():
            if not c.winfo_exists():
                return
            w = max(c.winfo_width(), 100)
            st["x"] = st["x"] + 9 if st["x"] < w else -90
            st["k"] += 1
            c.coords(seg, st["x"], 0, st["x"] + 90, 3)
            c.itemconfig(seg, fill=_lerp((PINK, VIOLET, CYAN, VIOLET, PINK), (st["k"] % 120) / 119))
            c.after(25, tick)
        tick()

    def render_variants(self, vs):
        """Формат English+RU: в self.variants храним только английскую часть (её печатаем),
        показываем английский + перевод. Роль и цвет карточки — по reply_roles."""
        cfg = load_cfg()
        meta = getattr(vs, "meta", {}) or {}
        roles = roles_cfg(cfg, meta.get("mode") or getattr(self, "_pending_mode", "reply"))
        viol = meta.get("violations")
        en_ru = str(cfg.get("language", "")).lower().startswith("english+ru")
        items = []
        self.variants = []
        for i, v in enumerate(vs):
            if en_ru:
                en, shown = split_en_ru(v)
                ru = shown.split("↳", 1)[1].strip() if "↳" in shown else ""
            else:
                en, ru = v, ""
            role = roles[i] if i < len(roles) else {}
            if viol is None:
                # вариант ещё пишется (финальной проверки нет): проверяем сразу — его можно нажать уже сейчас
                if role.get("key") == "private" and PRICE_SLOT in en and not getattr(self, "_extra", None):
                    en = strip_price(en)
                w = rules_guard(en, cfg, (getattr(self, "_extra", None) or {}).get("price", ""))
            else:
                w = viol[i] if i < len(viol) else []
            self.variants.append(en)
            items.append({"type": "variant", "i": i, "role": role,
                          "en": en, "ru": ru, "warn": list(w or []),
                          "slot": PRICE_SLOT in en})
        self._var_items = [x for x in items]
        return items

    def show_partial(self, vs):
        """Варианты появляются по мере генерации — читаешь сразу."""
        if not (self.popup and self.popup.winfo_exists()):
            return
        items = self.render_variants(vs)
        n = len(roles_cfg(load_cfg(), getattr(self, "_pending_mode", "reply")))
        if len(items) < n:
            items.append({"type": "loader", "text": f"пишу варианты… {len(items)}/{n}"})
        self.set_body(items)

    def _send_member(self, nick):
        """Плашка мембера над вариантами (только окно WebView)."""
        pass

    def _send_who(self):
        """«Кто это?» — недавние собеседники, если по мелкому снимку не понять (только окно WebView)."""
        pass

    def _set_chips(self, meta, dt):
        try:
            self.chip_intent.config(text=ui_text(str(meta.get("intent") or "").replace("_", " ")))
            for w in self.heat_box.winfo_children():
                w.destroy()
            if meta.get("heat") is not None:
                heat_meter(self.heat_box, meta.get("heat")).pack(side="left", pady=(2, 0))
            model = provider_label(meta.get("model") or "").split(" · ")[-1]
            self.chip_model.config(text=f"{model} · {dt:.1f}s" if model else f"{dt:.1f}s")
            self.chip_cost.config(text=self._cost_txt)
        except (tk.TclError, AttributeError):
            pass

    def show_variants(self, res):
        # res — кортеж (варианты, секунды) из очереди событий
        try:
            vs, dt = res if isinstance(res, tuple) else (res, 0.0)
        except Exception:
            vs, dt = (res or []), 0.0
        if not (self.popup and self.popup.winfo_exists()):
            return
        self._meta = getattr(vs, "meta", {}) or {}
        # Окно показываем, только если его не убирали: ответ (перевод) мог прийти уже после выбора варианта
        # или после ✕/«—» — тогда оно выскакивало поверх чата посреди печати и забирало фокус.
        quiet = getattr(self, "_dismissed", False) or getattr(self, "_countdown", None) is not None
        if not quiet:
            self.popup.deiconify()
        if not vs:
            self.set_body([{"type": "note", "kind": "warn", "text": "Пустой ответ от модели — нажми «Ещё»"}])
            return
        meta = self._meta
        items = []
        if meta.get("photo_mode") == "see":
            items.append({"type": "note", "kind": "photo", "label": "ЕГО ФОТО",
                          "text": f"📷 на фото: {meta.get('photo_ru') or '—'}"})
            if meta.get("photo_unsafe"):
                items.append({"type": "note", "kind": "warn",
                              "text": "⚠ Модель посчитала фото запрещённым (несовершеннолетний, животное, насилие) — "
                                      "варианты уводят от темы. Если на фото взрослый и всё ок — нажми ниже, что на "
                                      "нём, и я перепишу ответы"})
            items.append(self._photo_chips(meta))
        elif meta.get("photo_mode") == "blind":
            items.append({"type": "note", "kind": "photo", "label": "ЕГО ФОТО",
                          "text": f"📷 фото не разобрать ({meta.get('photo_reason')}) — ответ без деталей. "
                                  "Отметь ниже, что на нём, или открой фото крупнее и нажми «Фото»"})
            items.append(self._photo_chips(meta))
        if meta.get("mode") == "bait":
            k = int(meta.get("unanswered") or 0)
            items.append({"type": "note", "kind": "bait",
                          "text": ("🎣 Он молчит после твоего сообщения — варианты, чтобы ответил"
                                   if k else "🎣 Байт — сообщения, чтобы он ответил и диалог пошёл"),
                          **({"mine_action": self.mark_last_me_his} if k else {})})
            if k >= 2:
                items.append({"type": "note", "kind": "warn",
                              "text": f"⚠ Уже {k} твоих сообщения без ответа — отправь одно лёгкое и подожди, не спамь"})
        if ((meta.get("his_message_ru") or meta.get("his_orig")) and meta.get("photo_mode") != "blind"
                and not his_is_photo_note(meta)):
            items.append({"type": "note", "kind": "he", "label": "ЕГО ПОСЛЕДНЕЕ" if meta.get("mode") == "bait" else "ОН ПИШЕТ",
                          "text": "«" + _lines(meta.get('his_message_ru') or meta.get('his_orig')) + "»",
                          "orig": _lines(meta.get("his_orig") or ""), "mine_action": self.mark_last_him_mine,
                          "mine_lines": [t for _, t in his_block(self.chat_text)]})
        if meta.get("allowed") is False and meta.get("he_wants"):
            items.append({"type": "note", "kind": "warn",
                          "text": f"⚠ просит то, чего нет в меню / запрещено: {meta.get('he_wants')}"})
        if meta.get("skipped"):
            items.append({"type": "note", "kind": "warn", "text": "⚠ " + "; ".join(
                f"{x['model']}: {x['why']}" for x in meta["skipped"]) +
                f" → ответила {provider_label(meta.get('model', ''))}. Модели и ключи — в ⚙"})
        if meta.get("note"):
            items.append({"type": "note", "kind": "info", "label": "ТВОЁ УТОЧНЕНИЕ",
                          "text": f"✎ учтено: «{meta['note']}»"})
        items += self.render_variants(vs)
        self._result_items = list(items)
        if self.ocr_notice():
            items.append(self.ocr_notice())
        if getattr(self, "_last_paste", ""):
            lp = self._last_paste if len(self._last_paste) <= 48 else self._last_paste[:46] + "…"
            items.append({"type": "note", "kind": "action", "action": self._paste_again,
                          "text": f"⌨  напечатать ещё раз: «{lp}»"})
        self.set_body(items)
        self._status_base = f"Клик или 1–{max(len(vs), 1)} — напечатать · правый клик — скопировать · Tab — ещё"
        self.restore_status()
        self._set_chips(meta, dt)
        self._send_member(meta.get("member", ""))
        self._send_who()
        if getattr(self, "_user_kick", False):
            self._user_kick = False
            try:  # чтобы цифры 1-4 сразу работали (после печати фокус вернётся в чат)
                if not quiet:
                    self.popup.focus_force()
            except tk.TclError:
                pass
        print(f"[llm] {dt:.2f} с, {len(vs)} вариантов")

    def show_error(self, msg):
        log_action("ОШИБКА", str(msg).replace("\n", " · ")[:300])
        if not (self.popup and self.popup.winfo_exists()):
            return
        # ошибки приходят по одной на каждую модель — склеиваем без повторов
        prev = getattr(self, "_last_err", "")
        parts = [p for p in prev.split("\n") if p]
        for chunk in str(msg).split("\n"):
            chunk = chunk.strip()
            if chunk and chunk not in parts:
                parts.append(chunk)
        self._last_err = "\n".join(parts)
        low = self._last_err.lower()
        tip = ""
        net = isinstance(msg, NetText)
        if net:
            tip = ("Повторю сам через 8 секунд." if getattr(self, "_net_auto", False) else
                   "Снова не прошло. Переподключи интернет (или VPN, если включён) и нажми «Ещё».")
        elif "лимит расхода" in low:
            tip = "Лимит стоит на самом ключе: сайт Venice → Settings → API → твой ключ. Подними его или убери, затем «Ещё»."
        elif "нет ключа" in low:
            tip = "Открой ⚙ (шестерёнка вверху), вставь ключ Venice или OpenRouter и нажми «Сохранить», затем «Ещё»"
        elif "401" in self._last_err or "unauthorized" in low or "ключ не подошёл" in low:
            tip = "Сервис не принял ключ. Создай новый ключ на сайте и вставь его в ⚙ целиком, без пробелов."
        elif "402" in self._last_err or "кончились деньги" in low or "insufficient" in low:
            tip = "На балансе сервиса кончились деньги — пополни его на сайте или выбери в ⚙ бесплатную модель OpenRouter."
        elif "429" in self._last_err or "перегружена" in low:
            tip = ("Модель перегружена или кончился дневной лимит бесплатных ответов. Подожди минуту, "
                   "или в ⚙ поставь запасную модель другого сервиса, затем «Ещё».")
        elif "модерац" in low or "forbidden" in low or "403" in self._last_err:
            tip = "Модель отказалась (403). В ⚙ выбери модель Venice с пометкой Uncensored."
        elif "vpn" in low or "proxy" in low or "connection" in low or "timed out" in low:
            tip = "Нет связи с сервисом. Проверь интернет и нажми «Ещё»."
        if net and getattr(self, "_net_auto", False):
            rid = self.req_id
            self.root.after(8000, lambda: self.net_again(rid))
        items = [{"type": "note", "kind": "error", "text": ("" if net else "Ошибка: ") + self._last_err[:600]}]
        if tip:
            items.append({"type": "note", "kind": "warn", "text": "→ " + tip})
        if self.ocr_notice():
            items.append(self.ocr_notice())
        items.append({"type": "note", "kind": "info", "text": "«Ещё» — повторить · Esc — закрыть"})
        self.set_body(items)

    def pick(self, i):
        """Клик / цифра / Enter — НАПЕЧАТАТЬ вариант (через countdown секунд), как руками.
        Вариант-продажа с {price}: цена из поля внизу, а если там пусто — курсор
        встанет на место цены, впишешь сама и нажмёшь Enter."""
        if not (0 <= i < len(self.variants)):
            return
        # ⚠ — ровно то, что показано на этой карточке (раньше брали из прошлого ответа: вариант, нажатый,
        # пока ответ ещё писался, уходил без проверки, а чистый вдруг требовал второй клик)
        item = next((x for x in getattr(self, "_var_items", []) or [] if x.get("i") == i), None)
        warn = (item.get("warn") if item is not None else rules_guard(self.variants[i], load_cfg())) or []
        if warn and self._confirm != i:
            self._confirm = i
            self.flash_status(f"⚠ вариант {i + 1}: {', '.join(warn)}. Нажми ещё раз, чтобы всё равно отправить")
            return
        self._confirm = None
        text = self.variants[i]
        paste_text = text.split("\n", 1)[0].strip() or text
        if PRICE_SLOT in paste_text:
            price = self.hint_value()
            if looks_like_price(price):
                paste_text = paste_text.replace(PRICE_SLOT, price_text(price), 1)
                self.hint_clear()
        self._last_paste = paste_text  # пригодится для «напечатать ещё раз»
        role = ((item or {}).get("role") or {}).get("label", "")     # роль — с карточки: в «зацепить» они другие
        log_action(f"НАПЕЧАТАНО: вариант {i + 1}" + (f" ({role})" if role else "")
                   + (" — твой исправленный" if self._edited(i) else ""), paste_text)
        memory.add_sent(paste_text)    # бот помнит, что ты уже ответила
        threads.db.add_sent(paste_text) if threads.db else None
        threads.sent(getattr(self, "thread", None), paste_text)
        self._dismissed = True         # поздний ответ/перевод не вытащит окно поверх чата
        self.hide_for_typing()
        self._auto_paste(paste_text)

    def _edited(self, i):
        return any(isinstance(x, dict) and x.get("i") == i and x.get("edited") for x in getattr(self, "_var_items", []) or [])

    def edit_variant(self, i, text, send=False):
        """✎ на карточке: твой вариант вместо того, что написала модель. «Сохранить» — заменить
        текст карточки, «Отправить» — сразу напечатать в чат. [цена] — место под цену."""
        if not (0 <= i < len(self.variants)):
            return
        text = re.sub(r"\[\s*цена\s*\]|\{\s*(?:price|цена)\s*\}|\[\s*price\s*\]", PRICE_SLOT, str(text or ""),
                      flags=re.I)
        text = " ".join(text.split())
        if not text:
            return
        self.variants[i] = text
        # предупреждения модели к твоему тексту не относятся: на карточке warn=[] (кэш ответа не трогаем)
        old = next((x for x in getattr(self, "_var_items", []) if x.get("i") == i), {})
        item = dict(old, type="variant", i=i, en=text, ru="", warn=[], slot=PRICE_SLOT in text, edited=True)
        self.update_variant_item(item)
        print(f"[правка] вариант {i + 1}: {len(text)} симв." + (" → печатаю" if send else ""))
        if not send:
            log_action(f"ИСПРАВЛЕН вариант {i + 1}", text)
        if send:
            self.pick(i)
            return
        if _mostly_ru(text):
            return
        cfg = load_cfg()
        if str(cfg.get("translate", "auto")).lower() == "off":
            return

        def tr():
            ru = google_translate(text, "ru", cfg)
            if ru:
                ru = ru.replace("{ price }", "{price}").replace("{цена}", "{price}")
                events.put(("card", 0, dict(item, ru=ru)))
        threading.Thread(target=tr, daemon=True).start()

    def update_variant_item(self, item):
        items = getattr(self, "_body_items", None) or []
        for k, x in enumerate(items):
            if isinstance(x, dict) and x.get("type") == "variant" and x.get("i") == item["i"]:
                items[k] = item
        self._var_items = [item if x.get("i") == item["i"] else x for x in getattr(self, "_var_items", [])]
        self._sync_result_item(item)
        self.set_body(items)

    def _sync_result_item(self, item):
        """Исправленный вариант — и в «прошлых вариантах» (их показывает «Перечитать» без новых сообщений)."""
        res = getattr(self, "_result_items", None) or []
        for k, x in enumerate(res):
            if isinstance(x, dict) and x.get("type") == "variant" and x.get("i") == item.get("i"):
                res[k] = item

    def copy_only(self, i=None):
        """ПКМ по варианту (или пункт меню кружка) — ТОЛЬКО скопировать в буфер.
        Ничего не печатаем, ответы из окна не убираем."""
        vs = self.variants
        if not vs:
            return
        idx = 0 if i is None else min(max(i, 0), len(vs) - 1)
        text = vs[idx].split("\n", 1)[0].strip() or vs[idx]
        if PRICE_SLOT in text:  # цена из поля внизу, иначе пустое место под цену
            price = self.hint_value()
            text = text.replace(PRICE_SLOT, price_text(price) or "___", 1)
        log_action(f"СКОПИРОВАН вариант {idx + 1}", text)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
        except tk.TclError:
            pass
        self._last_paste = text
        memory.add_sent(text)
        threads.db.add_sent(text) if threads.db else None
        # варианты остаются на экране — ничего не закрываем и не прячем

    def _auto_paste(self, paste_text, to_target=True, secs=None, label=None):
        """Через cfg['countdown'] секунд (по умолчанию 3) текст набирается
        посимвольно скан-кодами прямо в активное поле любой программы —
        точно так же, как если бы ты печатал(а) руками на клавиатуре.
        Буфер обмена при этом не используется и не вытирается,
        варианты в окне остаются — их можно переслать кнопкой ⌨."""
        cfg = load_cfg()
        secs = max(0, int(cfg.get("countdown", 3) if secs is None else secs))
        delay = float(cfg.get("type_delay", 0.015))
        target = self.target if to_target else None   # рассылка: печатаем туда, куда ты кликнешь

        def send():
            hwnd = foreground()
            # Раньше self.target запоминался, но нигде не использовался: после
            # клика по варианту фокус оставался «где повезёт», и текст уходил
            # в никуда. Если сейчас активно наше окно (или никакое) — возвращаем
            # фокус в чат, где выделяли область.
            if user32 and target and (not hwnd or self.is_own(hwnd) or is_shell_window(hwnd)):
                focus(target)
                time.sleep(0.12)
                hwnd = foreground()
            if user32 and (not hwnd or self.is_own(hwnd) or is_shell_window(hwnd)):
                full = split_slot(paste_text, "unicode")[0]
                set_clipboard_text(full)
                print(f"[печать] отменено: активно «{window_exe(hwnd) or 'нет окна'}», а не чат — текст в буфере")
                events.put(("warn", 0, ("Не нашлось окно чата (активен " + (window_exe(hwnd) or "рабочий стол")
                                        + ") — текст скопирован: кликни в поле чата и нажми Ctrl+V") if to_target else
                            "Поле рассылки не выбрано — текст скопирован: кликни туда и нажми Ctrl+V"))
                log_action("НЕ НАПЕЧАТАНО (нет окна чата) — скопировано", full)
                return
            mode = choose_type_mode(hwnd) if user32 else "pynput"
            if mode == "scancode" and mostly_cyrillic(paste_text) and not load_cfg().get("parsec_paste", False):
                mode = "scancode_ru"      # русский — скан-кодами по русской раскладке, как английский
            to_type, back = split_slot(paste_text, mode)
            want = len(re.findall(r"[^\W\d_]", paste_text))
            got = len(re.findall(r"[^\W\d_]", to_type))
            if mode == "scancode" and _CYR.search(paste_text) and load_cfg().get("parsec_paste", False):
                # русские буквы скан-кодами не напечатать — вставляем через общий буфер обмена Parsec
                full, back = split_slot(paste_text, "unicode")
                if set_clipboard_text(full):
                    print(f"[печать] кириллица → буфер обмена + Ctrl+V ({window_exe(hwnd) or hwnd})")
                    try:
                        time.sleep(0.35)          # Parsec успевает передать буфер на тот компьютер
                        paste_scancodes()
                        time.sleep(0.15)
                        press_left(back, mode)
                    except Exception as e:
                        print(f"[печать] ошибка: {type(e).__name__}: {e}")
                    return
            if not to_type or (want and got < 0.6 * want):
                # скан-коды печатают только латиницу: русский текст превращался в 1 символ
                print(f"[печать] отменено: в {mode}-режиме нельзя напечатать этот текст (кириллица/эмодзи)")
                events.put(("warn", 0, "Этот вариант не напечатался в Parsec (русские буквы). "
                                       "Он в буфере обмена — вставь Ctrl+V, или ПКМ — скопировать"))
                return
            print(f"[печать] {mode} → {window_exe(hwnd) or hwnd}: {len(to_type)} симв."
                  + (" · курсор на месте цены" if back else ""))
            TYPING_ABORT.clear()
            TYPING.set()
            try:
                if mode == "scancode":
                    ensure_english_layout(hwnd)
                    type_scancodes(to_type, delay)
                elif mode == "scancode_ru":
                    ensure_english_layout(hwnd, "00000419")   # просим русскую (ты и сама переключаешь)
                    type_scancodes(to_type, delay, _SC_RU)
                elif mode == "unicode":
                    type_unicode(to_type, min(delay, 0.01))
                elif kb:  # другие ОС — pynput
                    kb.type(to_type)
                if TYPING_ABORT.is_set():
                    print("[печать] остановлено (Esc)")
                    log_action("ПЕЧАТЬ ОСТАНОВЛЕНА (Esc) — допечатано не всё")
                else:
                    press_left(back, mode)
            except Exception as e:
                print(f"[печать] ошибка: {type(e).__name__}: {e}")
            finally:
                TYPING.clear()
                TYPING_ABORT.clear()

        if secs > 0:
            self.countdown(secs, lambda: threading.Thread(target=send, daemon=True).start(),
                           slot=PRICE_SLOT in paste_text, label=label)
        else:
            self.root.after(0, lambda: threading.Thread(target=send, daemon=True).start())

    def _paste_again(self):
        """⌨ — повторно напечатать последний выбранный вариант."""
        if not getattr(self, "_last_paste", ""):
            return
        self._dismissed = True
        self.hide_for_typing()
        self._auto_paste(self._last_paste)

    def countdown(self, secs, done, slot=False, label=None):
        """Счётчик у курсора, не забирает фокус у активного окна. Esc или клик по нему — отмена печати."""
        old = getattr(self, "_countdown", None)
        if old is not None:          # новый выбор отменяет прошлый отсчёт (раньше печатались оба)
            try:
                old.destroy()
            except tk.TclError:
                pass
        w = tk.Toplevel(self.root)
        self._countdown = w
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.config(bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        x, y = self.root.winfo_pointerxy()
        w.geometry(f"+{x + 18}+{y + 18}")
        lbl = tk.Label(w, bg=PANEL, fg=FG, font=(FONT_B, 10), padx=12, pady=6)
        lbl.pack()
        tk.Label(w, text="Esc или клик — отменить", bg=PANEL, fg=MUTED, font=(FONT, 8), padx=12).pack(pady=(0, 2))
        if slot:
            tk.Label(w, text="потом впиши цену в токенах и Enter", bg=PANEL, fg=YELLOW, font=(FONT, 9),
                     padx=12).pack(pady=(0, 6))
        if label:
            tk.Label(w, text=label, bg=PANEL, fg=YELLOW, font=(FONT, 9), padx=12).pack(pady=(0, 6))

        def cancel(_e=None):
            if getattr(self, "_countdown", None) is w:
                self._countdown = None
            try:
                w.destroy()
            except tk.TclError:
                pass
            print("[печать] отменено")
            log_action("ПЕЧАТЬ ОТМЕНЕНА")
        w.bind("<Button-1>", cancel)
        for ch in w.winfo_children():
            ch.bind("<Button-1>", cancel)
        if user32:
            try:  # WS_EX_NOACTIVATE — окно не крадёт фокус
                w.update_idletasks()
                hwnd = int(w.wm_frame(), 16)
                st = user32.GetWindowLongW(hwnd, -20)
                user32.SetWindowLongW(hwnd, -20, st | 0x08000000 | 0x00000080)
            except Exception:
                pass

        def tick(n):
            if getattr(self, "_countdown", None) is not w:
                return                   # отменили (Esc, клик или новый выбор)
            if n <= 0:
                self._countdown = None
                w.destroy()
                done()
                return
            lbl.config(text=f"Печатаю через {n}")
            w.after(1000, lambda: tick(n - 1))

        tick(secs)


# Эмодзи-метки в текстах бота (⏳ ⚠ ℹ 📷 🎣 ✎ ⌨…) нужны запасному окну и для разбора типа сообщения;
# в веб-окно уходит чистый текст — иконки (Lucide) рисует сам интерфейс.
_UI_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\uFE0F\u200D\u2139\u25CF\u21BA]")


def ui_text(t):
    t = str(t if t is not None else "")
    t = re.sub(r"\b(?:в|во)\s+⚙\uFE0F?", "в настройках", t)
    t = re.sub(r"⚙\uFE0F?", "настройки", t)
    t = re.sub(r"⟳|🔄", "«Ещё»", t)
    t = re.sub(r"^\s*(?:→|->|↳)\s*", "", t)          # «→ Модель отказалась…» — стрелка в начале не нужна
    t = re.sub(r"\(\s*\)", "", _UI_EMOJI.sub("", t))
    t = re.sub(r"[ \t]{2,}", " ", re.sub(r"[ \t]+([.,:;])", r"\1", t)).strip()
    return t[:1].upper() + t[1:] if t[:1].islower() else t      # «думаю…» → «Думаю…»


def ui_clean_msg(msg):
    """Сообщение в веб-окно без эмодзи в подписях, статусах и подсказках (текст его сообщений не трогаем)."""
    op = msg.get("op")
    if op in ("status", "toast"):
        return dict(msg, text=ui_text(msg.get("text")))
    if op not in ("body", "card"):
        return msg

    def item(it):
        if not isinstance(it, dict):
            return it
        it = dict(it)
        if it.get("label"):
            it["label"] = ui_text(it["label"])
        if isinstance(it.get("role"), dict):
            it["role"] = dict(it["role"], label=ui_text(it["role"].get("label")))
        if it.get("type") in ("note", "loader") and it.get("kind") != "he" and it.get("text"):
            it["text"] = ui_text(it["text"])
        return it
    if op == "body":
        return dict(msg, items=[item(x) for x in msg.get("items") or []])
    return dict(msg, item=item(msg.get("item")))


class _WebPopup:
    """Заменитель tk-окна вариантов: те же методы, но команды уходят в веб-окно."""

    def __init__(self, app):
        self.app = app

    def winfo_exists(self):
        return self.app.web_ok

    def deiconify(self):
        self.app.web_send({"op": "show"})

    def withdraw(self):
        self.app.web_send({"op": "hide"})

    def focus_force(self):
        self.app.web_allow_focus()
        self.app.web_send({"op": "focus"})

    def destroy(self):
        self.withdraw()


class WebApp(App):
    """Тот же бот, но окно вариантов и выбор моделей — на WebView (современный HTML/CSS).

    Шар, выделение области и счётчик остаются на tkinter (они маленькие и уже красивые).
    Если pywebview/WebView2 не запустился — автоматически работает старое окно на tkinter."""

    def __init__(self):
        self.web_ok = False
        self.web_ready = False
        self._web_hint = ""
        self._web_actions = {}
        self._web_shown = False
        self.web_proc = None
        self._respawns = []       # когда окно перезапускали (зависло)
        self._restore_after = None
        self._start_web()
        super().__init__()
        self._ww = {"tick": time.monotonic(), "wait": False, "sent": 0.0, "seq": 0}
        self.root.after(4000, self._web_watch)

    def _start_web(self):
        """Процесс окна (WebView). Вызывается при старте и при перезапуске зависшего окна."""
        import multiprocessing as mp
        import webui
        ctx = mp.get_context("spawn")
        self.web_cmd, self.web_evt = ctx.Queue(), ctx.Queue()
        cfg = load_cfg()
        wo = win_opts(cfg)
        opts = {"base": BASE, "width": int(cfg.get("web_width", 540)), "height": int(cfg.get("web_height", 800)),
                "debug": bool(cfg.get("web_debug", False)), "icon": os.path.join(BASE, "ui", "replybot.ico"),
                "win": wo, "compact": wo["compact"], "compact_width": wo["compact_width"]}
        self.web_ready = False
        self._web_t0 = time.monotonic()
        self._web_shown = False
        self._web_ever = False    # окно уже показывали — у него есть своё место на экране
        self._web_min = False     # свёрнуто в панель задач
        try:
            self.web_proc = ctx.Process(target=webui.child_main, args=(self.web_cmd, self.web_evt, opts),
                                        daemon=True)
            self.web_proc.start()
            self.web_ok = True
        except Exception as e:
            print(f"[web] окно на WebView не запустилось ({e}) — использую обычное")
            self.web_ok = False
        threading.Thread(target=self._web_pump, args=(self.web_evt,), daemon=True).start()

    # --- связь с процессом окна ---
    def _web_pump(self, q=None):
        q = q or self.web_evt
        while True:
            try:
                msg = q.get()
            except Exception:
                return
            if q is not self.web_evt:      # окно перезапущено — старая очередь больше не наша
                return
            events.put(("web", 0, msg))

    # --- сторож: окно отвечает? ---
    WATCH_EVERY, HANG_AFTER, START_LIMIT = 4.0, 12.0, 60.0

    def _web_watch(self):
        """Раз в 4 с спрашиваем окно (через его поток). Нет ответа 12 с — окно зависло: перезапускаем
        его само (раньше Windows показывала «Python не отвечает», и помогал только перезапуск бота)."""
        try:
            now = time.monotonic()
            ww = self._ww
            slept = now - ww["tick"] > 3 * self.WATCH_EVERY      # компьютер спал — не считаем зависанием
            ww["tick"] = now
            if self.web_ok and not self.web_ready and not slept:
                # окно так и не запустилось (процесс упал молча или WebView2 повис при старте) —
                # иначе окна вариантов не было бы вовсе
                dead = self.web_proc is not None and not self.web_proc.is_alive()
                if dead or now - getattr(self, "_web_t0", now) > self.START_LIMIT:
                    self.web_fallback("окно WebView не запустилось" + (" (процесс закрылся)" if dead else
                                                                         f" за {self.START_LIMIT:.0f} с"))
            if self.web_ok and self.web_ready and load_cfg().get("web_watchdog", True):
                if slept:
                    ww["wait"] = False
                if ww["wait"] and now - ww["sent"] > self.HANG_AFTER:
                    ww["wait"] = False
                    self._web_respawn(f"нет ответа {now - ww['sent']:.0f} с")
                elif not ww["wait"]:
                    ww["seq"] += 1
                    ww["wait"], ww["sent"] = True, now
                    self.web_send({"op": "ping", "t": ww["seq"]})
        except Exception as e:
            print(f"[web] сторож: {e}")
        try:
            self.root.after(int(self.WATCH_EVERY * 1000), self._web_watch)
        except tk.TclError:
            pass

    def _web_respawn(self, why):
        was_shown = self._web_shown
        print(f"[web] окно не отвечает ({why}) — перезапускаю его")
        log_action("ОКНО ЗАВИСЛО — перезапущено автоматически", why)
        now = time.monotonic()
        self._respawns = [t for t in self._respawns if now - t < 600] + [now]
        old = self.web_proc
        try:
            if old is not None:
                old.terminate()
                old.join(timeout=2)
                if old.is_alive():
                    old.kill()
        except Exception as e:
            print(f"[web] не удалось закрыть зависшее окно: {e}")
        if len(self._respawns) > 3:      # зависает снова и снова — переходим на обычное окно
            self.web_fallback("окно WebView зависает — дальше работаю в обычном окне")
            return
        self._restore_after = {"shown": was_shown}
        self._start_web()

    def web_send(self, msg):
        if self.web_ok:
            msg = ui_clean_msg(msg)
            if msg.get("op") in ("show", "focus"):
                self._web_shown = True
                self._web_ever = True
                self._web_min = False
            elif msg.get("op") in ("hide", "hide_shot"):
                self._web_shown = False
            elif msg.get("op") == "minimize":
                self._web_min = True
            try:
                self.web_cmd.put(msg)
            except Exception:
                pass

    def web_allow_focus(self):
        """Разрешаем окну-процессу встать на передний план (иначе Windows не даёт ему фокус)."""
        if user32 and self.web_proc is not None:
            try:
                user32.AllowSetForegroundWindow(self.web_proc.pid)
            except Exception:
                pass

    def is_own(self, hwnd):
        if super().is_own(hwnd):
            return True
        if not (user32 and self.web_proc is not None):
            return False
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == self.web_proc.pid

    def web_fallback(self, why):
        if self.web_ok:
            print(f"[web] {why} — переключаюсь на обычное окно")
        self.web_ok = False
        self.popup = None
        proc = self.web_proc
        try:      # нерабочее окно не должно остаться висеть отдельным процессом
            if proc is not None and proc.is_alive():
                proc.terminate()
        except Exception:
            pass

    def on_web(self, msg):
        op = msg.get("op")
        if "hint" in msg:
            self._web_hint = str(msg.get("hint") or "")
        if op in ("fatal", "exited"):
            self.web_fallback(msg.get("error") or "окно WebView закрылось")
            return
        if op == "ready":
            self.web_ready = True
            self.web_send(self._ocr_msg())
            self.web_send(dict(win_opts(), op="winopts"))
            ra, self._restore_after = self._restore_after, None
            if ra:     # окно перезапущено после зависания — возвращаем варианты на место
                if getattr(self, "_body_items", None):
                    self.set_body(self._body_items)
                if getattr(self, "_chips", None):
                    self.web_send(self._chips)
                self.web_send(self._extra_msg())
                if ra.get("shown"):
                    self.open_popup()          # без «вариантов пока нет» — показываем то, что было
                    self.web_send({"op": "view", "name": "main"})
                self.web_send({"op": "toast", "tone": "warn", "text": "Окно зависло и перезапущено — варианты на месте"})
            return
        if op == "pong":
            self._ww["wait"] = False
            return
        if op == "pick":
            i = int(msg.get("i", 0))
            if msg.get("confirmed"):
                self._confirm = i  # предупреждение ⚠ уже подтверждено вторым кликом в окне
            self.pick(i)
        elif op == "copy":
            self.copy_only(int(msg.get("i", 0)))
        elif op == "regen":
            self.run(self.instr_value(), force=True)
        elif op == "photo_tags":
            self.photo_tags_set(msg.get("tags") or [])
        elif op == "edit":
            self.edit_variant(int(msg.get("i", 0)), str(msg.get("text") or ""), bool(msg.get("send")))
        elif op == "edit_focus":
            self._in_hint = bool(msg.get("value"))
        elif op == "provider_key":
            self.provider_set_key(msg.get("provider"), msg.get("key", ""))
        elif op == "provider_test":
            self.provider_test(msg.get("provider"))
        elif op == "provider_site":
            pv = PROVIDERS.get(msg.get("provider"))
            if pv:
                import webbrowser
                webbrowser.open(pv["keys_url"])
        elif op == "bolder":
            self.bolder()
        elif op == "bait":
            self.bait()
        elif op == "recapture":
            self.recapture()
        elif op == "photo":
            self.photo_select()
        elif op == "models":
            self.open_models()
        elif op == "model_set":
            self._mp_apply(msg.get("action"), msg.get("id"))
        elif op == "model_test":
            ids = [i for i in (msg.get("ids") or []) if isinstance(i, str)]
            if ids:
                test_models_async(ids)
        elif op == "race":
            save_cfg({"race": bool(msg.get("value"))})
            self._mp_show_current()
        elif op == "mine":                 # «Это моё»: какая именно строка (номер) или все
            self.mark_last_him_mine(msg.get("which"))
        elif op == "action":
            fn = self._web_actions.get(msg.get("id"))
            if fn:
                fn()
        elif op == "install_ocr":
            install_ocr_async()
        elif op == "hint_focus":
            self._in_hint = bool(msg.get("value"))
        elif op == "close":
            # ✕ / Esc: окно уходит в трей (бот работает дальше — кружок, Alt×2, значок у часов)
            self._dismissed = True     # ответ, который ещё идёт, не вытащит окно обратно
            self.web_send({"op": "hide"})
            if getattr(self, "tray", None):
                self.tray.notify_once("ReplyBot работает в трее (значок у часов). Кружок и Alt×2 — как обычно.")
        elif op == "minimize":
            self._dismissed = True
            self.web_send({"op": "minimize"})      # «—»: в панель задач, оттуда разворачивается
        elif op == "bc_make":
            self.bc_make(str(msg.get("topic") or "")[:200])
        elif op == "bc_pick":
            self.bc_pick(msg.get("i", -1), bool(msg.get("copy")))
        elif op == "bc_photo":
            self.bc_photo(msg.get("img"))
        elif op == "bc_photo_clear":
            self.bc_photo(None)
        elif op == "bc_shot":
            self.bc_shot()
        elif op == "member_note":
            nick = str(msg.get("nick") or getattr(self, "_member", "") or "")
            if nick and member_set_note(nick, msg.get("note", "")) is not None:
                self._send_member(nick)
                self.web_send({"op": "toast", "tone": "ok", "text": f"Заметка о {nick} сохранена"})
        elif op == "member_forget":
            nick = str(msg.get("nick") or "")
            if nick and member_forget(nick):
                if (getattr(self, "thread", None) or {}).get("nick", "").lower() == nick.lower():
                    self.thread = None
                self._chat_mem = None
                self.web_send({"op": "member", "nick": ""})
                self.web_send({"op": "toast", "tone": "ok", "text": f"{nick}: переписка и карточка удалены"})
        elif op == "member_kind":
            nick = str(msg.get("nick") or "")
            if nick and member_set_kind(nick, str(msg.get("kind") or "")) is not None:
                self._send_member(nick)
                self.web_send({"op": "toast", "tone": "ok", "text": "Запомнено — «Ещё» даст ответы под него"})
        elif op == "who_set":
            try:
                self.who_set(int(msg.get("id")))
            except (TypeError, ValueError):
                pass
        elif op == "member_tip_clear":
            nick = str(msg.get("nick") or "")
            if nick and member_clear_tip(nick) is not None:
                self._send_member(nick)
                self.web_send({"op": "toast", "tone": "ok", "text": f"{nick}: отметка «типал» убрана"})
        elif op in ("upd_go", "upd_install", "upd_check"):
            self.update_now()
        elif op == "usage_get":
            self.web_send(usage_payload())
            if usage_keys_async(lambda: events.put(("usage", 0, None)), force=bool(msg.get("force"))):
                self.web_send(usage_payload())
        elif op == "budget_set":
            self.web_send(set_budget(msg))
        elif op == "extra_set":
            price, wish = extra_price(msg.get("price")), " ".join(str(msg.get("wish") or "").split())[:80]
            bad = "Впиши сумму цифрами, например 300" if not price and (str(msg.get("price") or "").strip() or not wish) else extra_wish_problem(wish) or (
                "" if (self.chat_text or self.png) else "Сначала выдели чат, потом Extra")
            if bad:
                self.web_send({"op": "toast", "tone": "warn", "text": bad})
                self.web_send(self._extra_msg())
            else:
                self.set_extra(price, wish)
                self.run(self.instr_value(), force=True, mode="reply")
        elif op == "extra_clear":
            self.set_extra("")
        elif op == "toys_set":
            self.web_send(set_toys(msg))
        elif op == "nicks_set":
            self.web_send(set_nicks(msg))
            self.flash_status("Ники сохранены")
        elif op == "menu_set":
            try:
                self.web_send(set_menu(msg))
            except Exception as e:
                print(f"[меню] не сохранилось: {e}")
                self.web_send({"op": "toast", "tone": "err", "text": "Не сохранилось — config.json занят?"})
        elif op == "winset":
            wo = set_win_opts(msg)
            self.web_send(dict(wo, op="winopts"))
            if msg.get("reset"):
                self.web_send({"op": "toast", "tone": "ok", "text": "Окно: обычный вид (поверх, без прозрачности)"})
        elif op == "win":
            self._web_min = msg.get("state") == "min"
            if self._web_min:
                self._dismissed = True             # свернула сама (панель задач) — не выскакивать
            elif msg.get("state") == "normal":
                self._dismissed = False            # развернула — окно снова «живое»
        elif op == "open":
            self.open_window()

    # --- окно вариантов ---
    def open_popup(self):
        if not self.web_ok:
            return super().open_popup()
        if not isinstance(self.popup, _WebPopup):
            self.popup = _WebPopup(self)
            self.variants = []
        self.web_allow_focus()
        if self._web_shown or self._web_ever:
            # Окно уже было на экране — НЕ двигаем, показываем там, где ты его оставила. Раньше после
            # каждого выделения/«Перечитать»/«Фото» (окно прячется на время снимка) оно прыгало к курсору
            # и «уезжало» в правый нижний угол.
            self.web_send({"op": "show"})
        else:
            x, y = self.root.winfo_pointerxy()
            self.web_send({"op": "show", "x": x + 24, "y": y + 16,
                           "sw": self.root.winfo_screenwidth(), "sh": self.root.winfo_screenheight()})
        # новый запрос/снимок — на экран вариантов (кусочки ответа сами из настроек больше не выдёргивают)
        self.web_send({"op": "view", "name": "main"})

    def _web_item(self, it):
        if isinstance(it, dict) and it.get("type") == "pchips":
            return {"type": "pchips", "label": it.get("label", ""), "chips": list(it.get("chips", [])),
                    "selected": list(it.get("selected", [])), "collapsed": bool(it.get("collapsed"))}
        if isinstance(it, dict):
            d = {k: v for k, v in it.items() if k not in ("action", "role", "mine_action")}
            if it.get("role"):
                d["role"] = {"key": it["role"].get("key", ""), "label": it["role"].get("label", "")}
            for src, dst in (("action", "action"), ("mine_action", "mine")):
                if callable(it.get(src)):
                    aid = f"a{len(self._web_actions)}"
                    self._web_actions[aid] = it[src]
                    d[dst] = aid
            return d
        text, idx = it
        if isinstance(idx, int):
            return {"type": "variant", "i": idx, "en": str(text)}
        if idx == "again":
            aid = f"a{len(self._web_actions)}"
            self._web_actions[aid] = self._paste_again
            return {"type": "note", "kind": "action", "text": str(text), "action": aid}
        if str(text).startswith("⏳"):
            return {"type": "loader", "text": str(text).lstrip("⏳ ")}
        kind = ("warn" if str(text).startswith(("⚠", "ℹ")) else "error" if str(text).startswith("Ошибка")
                else "photo" if str(text).startswith("📷") else "info")
        return {"type": "note", "kind": kind, "text": str(text)}

    def set_body(self, items):
        if not self.web_ok:
            return super().set_body(items)
        self._body_items = list(items)
        self._web_actions = {}
        data = [self._web_item(it) for it in items]
        self._loading = any(d.get("type") == "loader" for d in data)
        self.web_send({"op": "body", "items": data})

    def update_variant_item(self, item):
        """Исправленный вариант — меняем только эту карточку (окно не прыгает наверх)."""
        if not self.web_ok:
            return super().update_variant_item(item)
        items = getattr(self, "_body_items", None) or []
        for k, x in enumerate(items):
            if isinstance(x, dict) and x.get("type") == "variant" and x.get("i") == item["i"]:
                items[k] = item
        self._var_items = [item if x.get("i") == item["i"] else x for x in getattr(self, "_var_items", [])]
        self._sync_result_item(item)
        self.web_send({"op": "card", "item": self._web_item(item)})

    def flash_status(self, text):
        if not self.web_ok:
            return super().flash_status(text)
        tone = "warn" if str(text).startswith("⚠") else "ok" if str(text).startswith("✔") else ""
        self.web_send({"op": "status", "text": str(text), "tone": tone})

    def restore_status(self):
        if not self.web_ok:
            return super().restore_status()
        self.web_send({"op": "status", "text": getattr(self, "_status_base", ""), "tone": ""})

    def on_warn(self, text):
        if not self.web_ok:
            return super().on_warn(text)
        self.web_send({"op": "show"})
        self.web_send({"op": "toast", "text": "⚠ " + str(text), "tone": "warn"})

    def _send_member(self, nick):
        """Плашка мембера над вариантами: ник, сколько раз отвечали, типал ли, чего хотел, заметка."""
        if not self.web_ok:
            return
        r = member_info(nick) if nick else None
        self._member = nick or ""
        if not r:
            self.web_send({"op": "member", "nick": ""})
            return
        lab = {v[0].lower(): menu_label(k).lower() for k, v in MENU_CATALOG.items()}   # «пук» → «farting» (EN)
        lab.update({"писать": "pee", "гейп": "gape"})            # из старых заметок (пунктов больше нет)
        cnt, since = threads.db.count(r.get("nick", nick)) if threads.db else (0, 0.0)
        self.web_send({"op": "member", "nick": r.get("nick", nick), "seen": r.get("seen", 0),
                       "tipped": bool(r.get("tipped")), "max_tip": r.get("max_tip", 0),
                       "wants": r.get("wants", [])[:3],
                       "asked_no": [lab.get(str(a).lower(), a) for a in r.get("asked_no", [])[:4]],
                       "note": r.get("note", ""), "first": r.get("first", ""), "about": r.get("about", ""),
                       "kind": r.get("kind", ""), "auto": (self._meta or {}).get("kinds", [])[:1],
                       "kinds": [[k, v[0]] for k, v in KINDS.items()],
                       "lines": cnt, "since": time.strftime("%d.%m.%Y", time.localtime(since)) if cnt else ""})

    def _send_who(self):
        if not self.web_ok:
            return
        th = getattr(self, "thread", None)
        ask = th and th.get("new") and not th["nick"] and len(th["lines"]) <= 3 and not self.photo_mode
        self.web_send({"op": "who", "items": threads.recent(skip=th) if ask else []})

    def _set_chips(self, meta, dt):
        if not self.web_ok:
            return super()._set_chips(meta, dt)
        self._chips = {"op": "chips", "intent": str(meta.get("intent") or ""), "heat": meta.get("heat"),
                       "model": provider_label(meta.get("model") or "").split(" · ")[-1], "time": f"{dt:.1f}s",
                       "cost": self._cost_txt}
        self.web_send(self._chips)

    def on_cost(self, st):
        super().on_cost(st)
        if self.web_ok and getattr(self, "_chips", None):
            self._chips["cost"] = self._cost_txt
            self.web_send(self._chips)
        if self.web_ok:
            self.web_send(usage_payload())

    def _ocr_msg(self):
        st = _ocr_install["state"]
        on = bool(ocr.ok)
        return {"op": "ocr", "state": "on" if on else ("running" if st == "running" else "off"),
                "name": ocr.name(), "msg": _ocr_install.get("msg", "")}

    def on_ocr_status(self, st):
        super().on_ocr_status(st)
        self.web_send(self._ocr_msg())

    def on_mtest(self, res):
        if not self.web_ok:
            return super().on_mtest(res)
        self.web_send(dict(res, op="mtest", stats=model_stats().get(res["id"], {})))

    # --- поле «уточнение / цена» живёт в веб-окне ---
    def hint_value(self):
        if not self.web_ok:
            return super().hint_value()
        return self._web_hint.strip()

    def hint_clear(self):
        if not self.web_ok:
            return super().hint_clear()
        self._web_hint = ""
        self.web_send({"op": "hint_clear"})

    # --- модели ---
    def open_models(self):
        if not self.web_ok:
            return super().open_models()
        self.open_popup()
        self.web_send({"op": "models"})
        self.web_send(menu_payload())
        self.web_send(toys_payload())
        self.web_send(nicks_payload())
        self.web_send(update_payload())
        usage_keys_async(lambda: events.put(("usage", 0, None)))
        self.web_send(usage_payload())
        self.web_send(dict(self._mp_tabs(None), op="catalog", current=self._mp_current(), loading=True))

        def load():
            fetch_provider_prices()
            events.put(("catalog", 0, None))
        threading.Thread(target=load, daemon=True).start()

    def _mp_current(self):
        cfg = load_cfg()
        ms = models_list(cfg)
        return {"models": [provider_label(m) for m in ms], "ids": ms,
                "keys": [p for p in PROVIDERS if provider_key(cfg, p)],
                "race_mode": bool(cfg.get("race", False)), "spent": money(stats["spent"])}

    def _mp_show_current(self):
        if not self.web_ok:
            return super()._mp_show_current()
        self.web_send({"op": "current", "current": self._mp_current()})

    def _mp_fill(self, data):
        if not self.web_ok:
            return super()._mp_fill(data)
        self.web_send(dict(self._mp_tabs(data), op="catalog", current=self._mp_current()))

    def _mp_tabs(self, data):
        """Окно ⚙: блоки сервисов (ключ, модели с ценой за 100 ответов)."""
        cfg = load_cfg()
        cur = curated_models()
        rows = provider_rows(cfg, cur["lab"])
        provs = []
        for key, pv in PROVIDERS.items():
            k = provider_key(cfg, key)
            provs.append({"key": key, "name": pv["name"], "note": pv["note"], "has_key": bool(k),
                          "key_tail": k[-4:] if len(k) >= 8 else "", "prices_date": pv["prices_date"],
                          "models": [r for r in rows if r["prov"] == key]})
        return {"providers": provs, "lab": cur["generated"]}

    def provider_set_key(self, prov, key):
        """Ключ Venice/OpenRouter из окна ⚙. В лог и в окно ключ не пишем — только последние 4 символа."""
        if prov not in PROVIDERS:
            return
        provider_store_key(prov, key)
        name = PROVIDERS[prov]["name"]
        self.web_send({"op": "toast", "tone": "ok", "text": f"{name}: ключ {'сохранён' if key else 'удалён'}"})
        self.web_send(dict(self._mp_tabs(None), op="catalog", current=self._mp_current()))

    def provider_test(self, prov):
        """«Проверить»: тестовая картинка (небо с солнцем) → первая выбранная модель этого сервиса."""
        if prov not in PROVIDERS:
            return
        cfg = load_cfg()
        chosen = [m for m in models_list(cfg) if split_provider(m)[0] == prov]
        mid = chosen[0] if chosen else f"{prov}:{PROVIDERS[prov]['models'][0][0]}"
        name = PROVIDERS[prov]["name"]
        self.web_send({"op": "toast", "tone": "ok", "text": f"{name}: проверяю {provider_label(mid).split(' · ')[-1]}…"})

        def work():
            t0 = time.time()
            try:
                d = describe_photo_one(cfg, mid, test_image_b64(), timeout=60)
                msg = {"op": "toast", "tone": "ok",
                       "text": f"✓ {name} работает ({time.time() - t0:.1f} с): {d['en'][:70]}"}
            except Exception as e:
                msg = {"op": "toast", "tone": "warn", "text": f"✗ {name}: {str(e)[:140]}"}
            print(f"[{prov}] проверка: {msg['text']}")
            self.web_send(msg)
        threading.Thread(target=work, daemon=True).start()

    def _mp_apply(self, action, mid):
        """Кнопки ★ / ＋ / убрать из веб-окна."""
        models_apply(action, mid)
        self._mp_show_current()

    def open_window(self):
        if not self.web_ok:
            return super().open_window()
        self._dismissed = False
        self.web_allow_focus()
        if not isinstance(self.popup, _WebPopup):
            self.popup = _WebPopup(self)
        if self._web_ever:
            self.web_send({"op": "show"})          # на прежнем месте (или развернуть из панели задач)
        else:
            self.open_popup()                      # первый раз — рядом с курсором
        self.web_send({"op": "view", "name": "main"})
        if not self.variants and not self._loading:
            self.set_body([{"type": "note", "kind": "info",
                            "text": "Вариантов пока нет — кликни по кружку и выдели чат (или Alt два раза)."}])
        self.web_send({"op": "focus"})

    def _hide_for_shot(self):
        if not self.web_ok:
            return super()._hide_for_shot()
        # окно само решит: видимое — спрячет на время снимка, свёрнутое — оставит на панели задач
        self._sel_restore = True
        self._shot_was_shown = self._web_shown
        self.web_send({"op": "hide_shot"})

    def _restore_after_select(self):
        if not self.web_ok:
            return super()._restore_after_select()
        if not getattr(self, "_sel_restore", False):
            return
        self._sel_restore = False
        self.web_send({"op": "unhide_shot"})   # вернёт, только если прятало именно оно
        self._web_shown = getattr(self, "_shot_was_shown", False)

    def hide_for_typing(self):
        if not self.web_ok:
            return super().hide_for_typing()
        # не прячем совсем, а сворачиваем в панель задач: варианты можно открыть снова одним кликом
        self.web_send({"op": "minimize"})

    def shutdown(self):
        super().shutdown()
        self.web_send({"op": "quit"})
        if self.web_proc is not None:
            self.web_proc.join(timeout=2)
            if self.web_proc.is_alive():
                self.web_proc.terminate()


def install_webui_async():
    """Ставим pywebview в фоне; новый интерфейс включится при следующем запуске бота."""
    def work():
        print("[web] ставлю новый интерфейс (pywebview) в фоне…")
        try:
            pr = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "pywebview"],
                                capture_output=True, text=True, timeout=900,
                                creationflags=0x08000000 if os.name == "nt" else 0)
            ok = pr.returncode == 0
        except Exception:
            ok = False
        msg = ("новый интерфейс установлен — перезапусти бота, чтобы он включился" if ok
               else "не удалось поставить pywebview — запусти setup_ocr.bat")
        print("[web] " + msg)
        events.put(("ocr_status", 0, {"state": "done" if ok else "failed", "msg": msg}))
    threading.Thread(target=work, daemon=True).start()


def make_app():
    """Веб-окно (config "ui": "web", по умолчанию), если есть pywebview; иначе окно на tkinter."""
    if str(load_cfg().get("ui", "web")).lower() == "web":
        try:
            import importlib.util as u
            if u.find_spec("webview"):
                print("Интерфейс: WebView")
                return WebApp()
            print("Интерфейс: обычный, пока ставлю новый (pywebview) в фоне")
            if load_cfg().get("auto_install_ocr", True):
                install_webui_async()
        except Exception as e:
            print(f"[web] {e} — обычный интерфейс")
    return App()


def start_vpn():
    cfg = load_cfg()
    if cfg.get("vpn_subscription"):
        vpn.start(cfg["vpn_subscription"], cfg.get("vpn_prefer", ""))


def ocr_help_text():
    """Короткая подсказка, чего не хватает для OCR."""
    return (
        f"Причина: {ocr.reason}\n"
        "Бот сам ставит OCR (RapidOCR) при запуске. Если не вышло — двойной клик по setup_ocr.bat.\n"
        "Без OCR модель читает чат только по снимку: работает, но чаще путает слова и кто что написал."
    )


TESSDATA_URLS = [
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/{lang}.traineddata",
    "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{lang}.traineddata",
]


def download_tessdata(langs=("eng",), urls=None, log=print):
    """Качаем языки Tesseract (быстрые модели) в папку проекта tessdata/."""
    os.makedirs(TESSDATA_DIR, exist_ok=True)
    ok = True
    for lang in langs:
        dest = os.path.join(TESSDATA_DIR, f"{lang}.traineddata")
        if os.path.isfile(dest) and os.path.getsize(dest) > 500_000:
            log(f"[ok ] {lang}: уже скачан")
            continue
        got = False
        for u in (urls or TESSDATA_URLS):
            url = u.format(lang=lang)
            try:
                r = requests.get(url, timeout=60)
                r.raise_for_status()
                if len(r.content) < 500_000:
                    raise RuntimeError(f"подозрительно маленький файл ({len(r.content)} байт)")
                with open(dest + ".part", "wb") as f:
                    f.write(r.content)
                os.replace(dest + ".part", dest)
                log(f"[ok ] {lang}: скачан ({len(r.content) // 1024} КБ)")
                got = True
                break
            except Exception as e:
                log(f"[..] {lang}: {url} не скачался ({type(e).__name__}), пробую другой адрес")
        ok &= got
        if not got:
            log(f"[нет] {lang}: не удалось скачать. Скачай вручную {TESSDATA_URLS[0].format(lang=lang)} "
                f"и положи в {TESSDATA_DIR}")
    return ok


def setup_ocr():
    """--setup-ocr: RapidOCR через pip (главное) + по желанию Tesseract для русского."""
    print("ReplyBot — установка OCR")
    print("-" * 40)
    cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check",
           "rapidocr", "onnxruntime"]
    print("1) RapidOCR (английский текст, без прав администратора)…")
    subprocess.run(cmd, check=False)
    import importlib
    importlib.invalidate_caches()
    print(f"[{'ok ' if rapid.installed() else 'нет'}] RapidOCR")
    print("2) Tesseract (необязательно — запасной OCR, если RapidOCR не встанет)…")
    if not find_tesseract():
        if os.name != "nt":
            print("   Поставь tesseract пакетным менеджером (apt install tesseract-ocr).")
        elif not shutil.which("winget"):
            print("   winget не найден — пропускаю (вручную: https://github.com/UB-Mannheim/tesseract/wiki)")
        else:
            print("   Ставлю через winget (может спросить «Разрешить изменения?» — Да; можно отказаться)…")
            try:
                subprocess.run(["winget", "install", "-e", "--id", "UB-Mannheim.TesseractOCR",
                                "--accept-package-agreements", "--accept-source-agreements"], check=False)
            except Exception as e:
                print(f"   winget не запустился: {e}")
    path = find_tesseract()
    print(f"[{'ok ' if path else '-- '}] Tesseract: {path or 'нет (не страшно, работает RapidOCR)'}")
    if path:
        download_tessdata(("eng", "rus"))          # rus — чтобы бот читал русский текст на скринах
    ocr.reset()
    ocr._tess = None
    if ocr.available():
        print(f"\nГотово! OCR работает: {ocr.name()}. Перезапусти бота.")
    else:
        print("\nOCR пока не работает: " + ocr.reason)


def pythonw_path():
    """pythonw.exe рядом с текущим Python — запуск без чёрного окна."""
    d = os.path.dirname(sys.executable)
    for n in ("pythonw.exe", "pythonw"):
        p = os.path.join(d, n)
        if os.path.exists(p):
            return p
    return sys.executable


def make_shortcut():
    """Ярлык «ReplyBot» на рабочем столе (Windows). Пути передаём через переменные окружения —
    так не ломаются пробелы и русские буквы в имени папки."""
    if os.name != "nt":
        return False
    env = dict(os.environ, RB_PYW=pythonw_path(), RB_SCRIPT=os.path.join(BASE, "ReplyBot.pyw"), RB_DIR=BASE,
               RB_ICON=os.path.join(BASE, "ui", "replybot.ico"))
    ps = ("$ErrorActionPreference='Stop';"
          "$d=[Environment]::GetFolderPath('Desktop');"
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'ReplyBot.lnk'));"
          "$s.TargetPath=$env:RB_PYW; $s.Arguments=[char]34+$env:RB_SCRIPT+[char]34; $s.WorkingDirectory=$env:RB_DIR;"
          "if (Test-Path $env:RB_ICON) { $s.IconLocation=$env:RB_ICON };"
          "$s.Description='ReplyBot'; $s.Save()")
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()   # без кавычек в командной строке — ничего не ломается
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                           env=env, capture_output=True, text=True, timeout=60,
                           creationflags=0x08000000)    # без мигающего окна
        if r.returncode != 0:
            print(f"   ярлык не создан: {(r.stderr or r.stdout).strip()[:200]}")
        return r.returncode == 0
    except Exception as e:
        print(f"   ярлык не создан: {e}")
        return False


def install_all():
    """--install (из INSTALL.bat, после pip): config, OCR, ярлык на рабочем столе."""
    print(f"ReplyBot {APP_DISPLAY} — настройка")
    print("-" * 40)
    print(f"[ok ] config.json: {'есть' if os.path.exists(CFG_PATH) else 'НЕТ — скопируй config.example.json'}")
    if not rapid.installed():
        print("     ставлю RapidOCR…")
        subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "rapidocr",
                        "onnxruntime"], check=False)
        import importlib
        importlib.invalidate_caches()
    print(f"[{'ok ' if rapid.installed() else '!! '}] OCR (RapidOCR): "
          f"{'работает' if rapid.installed() else 'не встал — бот всё равно работает, читая снимок'}")
    try:
        import webview  # noqa: F401
        print("[ok ] окно на WebView")
    except Exception:
        print("[-- ] WebView не встал — будет обычное окно (тоже рабочее)")
    if os.name == "nt":
        print(f"[{'ok ' if make_shortcut() else '!! '}] ярлык «ReplyBot» на рабочем столе")
    cfg = load_cfg()
    keys = [pv["name"] for p, pv in PROVIDERS.items() if provider_key(cfg, p)]
    print(f"[{'ok ' if keys else '-- '}] ключ: " + (", ".join(keys) if keys else
          "пока нет — вставишь в окне бота: шестерёнка ⚙ → блок Venice → «Сохранить»"))


def launch_detached():
    """--launch: запустить бота без консоли и сразу выйти (для INSTALL.bat)."""
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0   # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen([pythonw_path(), os.path.join(BASE, "ReplyBot.pyw")], cwd=BASE, creationflags=flags,
                     close_fds=True)


def setup_check():
    """Запускается с --check: печатает диагностику окружения и выходит."""
    print("ReplyBot — проверка окружения")
    print("-" * 40)
    for mod in ("mss", "requests", "PIL", "pytesseract", "pynput"):
        try:
            __import__(mod)
            print(f"[ok ] модуль {mod}")
        except ImportError:
            print(f"[нет] модуль {mod}   -> pip install {'Pillow' if mod == 'PIL' else mod}")
    path = find_tesseract()
    if os.name == "nt":
        print(f"[{'ok ' if path else 'нет'}] tesseract.exe: {path or 'не найден (не установлен или не в PATH)'}")
    else:
        print(f"[ok ] tesseract: {path} ({'в PATH' if shutil.which('tesseract') else 'по умолчанию'})")
    if ocr.available():
        import pytesseract
        langs = ""
        try:
            langs = pytesseract.get_languages(config="")
        except Exception:
            pass
        have_eng = isinstance(langs, list) and "eng" in langs
        print(f"[{'ok ' if have_eng else '!! '}] язык eng: {'есть' if have_eng else 'НЕТ — запусти setup_ocr.bat'}")
    # ключи сервисов (сами ключи не печатаем)
    cfg = load_cfg()
    for prov, pv in PROVIDERS.items():
        k = provider_key(cfg, prov)
        print(f"[{'ok ' if k else 'нет'}] ключ {pv['name']}: " + (f"есть (…{k[-4:]}, {len(k)} симв.)" if k else "не вставлен"))
    for m in models_list(cfg):
        known = any(f"{p}:{b}" == m for p, pv in PROVIDERS.items() for b, *_ in pv["models"])
        print(f"[{'ok ' if known else '?? '}] модель {provider_label(m)}" + ("" if known else f" ({m} — нет в списке ⚙)"))
    if ocr.available():
        print("\nВсё в порядке — OCR активен, бот будет быстрым. 🚀")
    else:
        print("\n" + ocr_help_text())


def net_check():
    """Запускается с --net: проверяет связь с Venice и OpenRouter напрямую и через proxy из config.json."""
    cfg = load_cfg()

    def probe(name, url, px):
        try:
            t0 = time.perf_counter()
            r = requests.get(url, timeout=12, proxies={"http": px, "https": px} if px else None)
            print(f"[{name}] HTTP {r.status_code} за {time.perf_counter() - t0:.1f} с")
            return r.status_code
        except Exception as e:
            print(f"[{name}] ошибка: {type(e).__name__}: {str(e)[:120]}")
            return None

    px = cfg.get("proxy") or (vpn.proxy_url if getattr(vpn, "proxy_url", None) else None)
    for prov, pv in PROVIDERS.items():
        url = pv["base_url"] + "/models"
        print(f"Проверка связи с {pv['name']}:", url)
        direct = probe("напрямую", url, None)
        proxied = probe(f"через proxy {px}", url, px) if px else None
        if direct and direct < 500:
            print(f"Вывод: {pv['name']} доступен.")
        elif proxied and proxied < 500:
            print(f"Вывод: {pv['name']} напрямую недоступен, но через proxy работает — оставь \"proxy\" в config.json.")
        else:
            print(f"Вывод: {pv['name']} недостижим — проверь интернет и повтори --net.")
        print("-" * 40)


if __name__ == "__main__":
    import sys
    import applog
    applog.setup(BASE, header=f"ReplyBot {APP_DISPLAY} старт")   # все логи → ReplyBot_log.txt
    if "--setup-ocr" in sys.argv:
        setup_ocr()
        sys.exit(0)
    if "--install" in sys.argv:
        install_all()
        sys.exit(0)
    if "--launch" in sys.argv:
        launch_detached()
        sys.exit(0)
    if "--check" in sys.argv:
        setup_check()
        sys.exit(0)
    if "--net" in sys.argv:
        net_check()
        sys.exit(0)
    if load_cfg().get("hide_console", True) and applog.hide_console():
        print("[консоль] спрятана — логи пишутся в ReplyBot_log.txt (ПКМ по кружку → 📄 Открыть лог)")
    migrate_cfg()
    menu_migrate()
    prune_reply_logs()
    load_worn()
    start_vpn()
    start_hotkeys()
    print(f"ReplyBot {APP_DISPLAY} запущен. Кликни по кружку или нажми {hotkey_name()} два раза.")
    if not ocr.available():
        print("⚠ OCR не работает — модель читает чат только по снимку (чаще путает слова).")
        if load_cfg().get("auto_install_ocr", True):
            install_ocr_async()   # ставим RapidOCR через pip в фоне — без админа и winget
        else:
            print(ocr_help_text())
    else:
        print(f"OCR: {ocr.name()}")
        if ocr.engine == "tesseract" and not rapid.installed() and load_cfg().get("auto_install_ocr", True):
            # на скриншотах Chaturbate/StripChat/CamSoda RapidOCR читает заметно чище —
            # ставим его в фоне, по готовности бот переключится сам (Tesseract останется запасным)
            install_ocr_async()
    app = make_app()
    try:
        app.root.mainloop()
    finally:
        if hasattr(app, "shutdown"):
            app.shutdown()
