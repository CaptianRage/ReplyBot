"""
Окно ReplyBot на WebView (pywebview → Edge WebView2 в Windows 10/11).

Запускается ОТДЕЛЬНЫМ процессом: у pywebview и tkinter свои циклы окон, и оба
хотят главный поток. Основной процесс (OCR, модели, печать, шар) шлёт сюда
команды через очередь, а клики/клавиши из окна приходят обратно другой очередью.
Если WebView2 не запустился — основной процесс сам вернётся к окну на tkinter.
"""
import json
import os
import threading
import time


def _dpi_scale():
    try:
        import ctypes
        return max(ctypes.windll.user32.GetDpiForSystem() / 96.0, 1.0)
    except Exception:
        return 1.0


def _app_id():
    """Своя группа на панели задач (иначе окно сливается с «Python» и показывает его значок)."""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ReplyBot.ReplyBot")
    except Exception:
        pass


# ВАЖНО (v5.9.1): окно трогаем только через Win32 (ctypes отпускает GIL), а не через свойства формы
# pywebview/pythonnet (w.on_top, w.native…). Свойство из чужого потока держит GIL и ждёт поток окна,
# а поток окна в это время ждёт GIL (сообщение о фокусе из JS) — окно «не отвечает».
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_ASYNC = 0x1, 0x2, 0x4, 0x10, 0x20, 0x4000


def _find_hwnd(title="ReplyBot"):
    """Главное окно этого процесса — по заголовку, через EnumWindows (без pythonnet)."""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        pid, found = os.getpid(), []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(h, _):
            p = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            if p.value == pid:
                buf = ctypes.create_unicode_buffer(64)
                u.GetWindowTextW(h, buf, 64)
                if buf.value == title:
                    found.append(h)
                    return False
            return True
        u.EnumWindows(cb, 0)
        return found[0] if found else None
    except Exception:
        return None


def _visible(hwnd):
    """Окно показано? None — не узнать."""
    try:
        return bool(_user32().IsWindowVisible(hwnd))
    except Exception:
        return None


def _iconic(hwnd):
    """Окно на самом деле свёрнуто? (спрашиваем Windows, а не флаг pywebview)."""
    try:
        import ctypes
        return bool(ctypes.windll.user32.IsIconic(hwnd))
    except Exception:
        return False


def _showcmd(hwnd, cmd):
    """ShowWindow: 6 — свернуть, 9 — развернуть из свёрнутого. Синхронно, но через ctypes (GIL отпущен)."""
    try:
        import ctypes
        ctypes.windll.user32.ShowWindow(hwnd, cmd)
        return True
    except Exception as e:
        print(f"[web] ShowWindow({cmd}): {e}")
        return False


def _to_front(hwnd):
    """Вывести окно на передний план (раньше называлась _foreground — и её затёрла проверка ниже с тем же
    именем: окно после ответа не получало фокус, и цифры 1–5 не срабатывали без клика)."""
    try:
        import ctypes
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


_U32 = {}


def _user32():
    """user32 с описанными типами. Без argtypes ctypes передавал HWND_TOPMOST (-1) как 32-битное число,
    и на 64-битной Windows «поверх всех окон» молча не включалось и не выключалось — окно оставалось
    таким, каким его создали при запуске (поэтому закреп «совсем не работал»)."""
    if "u" not in _U32:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)   # свой экземпляр — не трогаем общий windll
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = wintypes.LONG
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        _U32["u"] = u
    return _U32["u"]


HWND_TOPMOST, HWND_NOTOPMOST, WS_EX_TOPMOST = -1, -2, 0x8


def _foreground(hwnd):
    """Окно бота сейчас активное (в фокусе)? None — не узнать."""
    try:
        u = _user32()
        fg = u.GetForegroundWindow()
        if not fg:
            return False
        root = u.GetAncestor(fg, 2) or fg                     # GA_ROOT: WebView2 внутри формы — та же форма
        return int(root) == int(hwnd) or int(fg) == int(hwnd)
    except Exception:
        return None


def _cursor_in(hwnd):
    """Курсор над окном (окно видно)? Для «бледнее без фокуса»: мышка над окном — оно обычное, без клика."""
    try:
        import ctypes
        from ctypes import wintypes
        u = _user32()
        if not u.IsWindowVisible(hwnd):
            return False
        pt, rc = wintypes.POINT(), wintypes.RECT()
        if not u.GetCursorPos(ctypes.byref(pt)) or not u.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        return rc.left <= pt.x < rc.right and rc.top <= pt.y < rc.bottom
    except Exception:
        return None


def _win_rect(hwnd):
    """Окно в НАСТОЯЩИХ пикселях Windows: (x, y, ширина, высота) или None."""
    try:
        import ctypes
        from ctypes import wintypes
        rc = wintypes.RECT()
        if not hwnd or not _user32().GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
    except Exception:
        return None


def _work_area(hwnd):
    """Рабочая область монитора, на котором окно (без панели задач): (верх, низ) или None."""
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        u = _user32()
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
            return None
        return mi.rcWork.top, mi.rcWork.bottom
    except Exception:
        return None


def _place(hwnd, x, y, w, h):
    """Размер и место — напрямую в пикселях Windows, без пересчёта масштаба туда-обратно."""
    try:
        return bool(_user32().SetWindowPos(hwnd, None, int(x), int(y), int(w), int(h), 0x4 | 0x10))  # NOZORDER|NOACTIVATE
    except Exception as e:
        print(f"[web] размер окна: {e}")
        return False


COMPACT_MIN = (300, 140)


def plan_fit(st, msg, rect, scale, work=None):
    """Минималистичный вид. Всё — в пикселях Windows: rect = (x, y, w, h), work = (верх, низ) экрана.
    mode=compact — высота по ответам; ширину меняем ТОЛЬКО при входе (есть «w»), дальше она не трогается:
    раньше её пересчитывали через масштаб экрана, она «уползала», строки переносились, и окно дрожало.
    mode=normal — вернуть прежний размер. → (x, y, w, h) или None (менять нечего)."""
    if not rect:
        return None
    x, y, cw, ch = rect
    try:
        k = float(msg.get("dpr") or scale)
        k = k if 0.5 <= k <= 5 else float(scale)
        mode = msg.get("mode")
        if mode == "normal":
            n = st.pop("normal", None)
            if not n:
                return None
            w, h = int(n[0]), int(n[1])
        elif mode == "compact":
            w = round(min(900, max(COMPACT_MIN[0], int(msg["w"]))) * k) if msg.get("w") else cw
            h = round(max(COMPACT_MIN[1], int(msg.get("h") or 300)) * k)
            if st.get("normal") is None:
                st["normal"] = (cw, ch)
        else:
            return None
    except (TypeError, ValueError):
        return None
    if work:
        top, bottom = work
        h = min(h, bottom - top - 8)
        if y + h > bottom and y + ch <= bottom + 4:      # выросло за низ экрана — поднять, чтобы кнопки были видны
            y = max(top, bottom - h)
    return None if (abs(w - cw) <= 1 and abs(h - ch) <= 1) else (x, y, w, h)


def _is_topmost(hwnd):
    try:
        return bool(_user32().GetWindowLongW(hwnd, -20) & WS_EX_TOPMOST)
    except Exception:
        return None


def _topmost(hwnd, on):
    """Поверх всех окон / обычное окно. ASYNC — не ждём поток окна."""
    try:
        ok = _user32().SetWindowPos(hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNC)
        if not ok:
            import ctypes
            print(f"[web] поверх окон: Windows отказала (код {ctypes.get_last_error()})")
        return bool(ok)
    except Exception as e:
        print(f"[web] поверх окон: {e}")
        return False


def _taskbar_style(hwnd):
    """Окно без рамки → добавляем «кнопку свернуть» и системное меню (их не видно, рамки нет):
    тогда клик по значку на панели задач сворачивает / разворачивает окно, как у обычной программы.
    WS_EX_APPWINDOW — окно всегда со значком на панели задач."""
    try:
        import ctypes
        u = ctypes.windll.user32
        GWL_STYLE, GWL_EXSTYLE = -16, -20
        u.SetWindowLongW(hwnd, GWL_STYLE, u.GetWindowLongW(hwnd, GWL_STYLE) | 0x00020000 | 0x00080000)
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, (u.GetWindowLongW(hwnd, GWL_EXSTYLE) | 0x00040000) & ~0x00000080)
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                       SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_ASYNC)
        return True
    except Exception as e:
        print(f"[web] панель задач: {e}")
        return False


def _set_alpha(hwnd, a, keep_layer=False):
    """Прозрачность всего окна (0.2–1.0). 1.0 без keep_layer — обычное окно без «слоя».
    keep_layer: «слой» оставляем и на 100 % — когда прозрачность включена (бледнее без фокуса, ползунок),
    иначе каждое снятие/возврат слоя перерисовывает окно рывком."""
    try:
        import ctypes
        u = ctypes.windll.user32
        GWL_EXSTYLE, WS_EX_LAYERED = -20, 0x00080000
        ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if a >= 0.995 and not keep_layer:
            if ex & WS_EX_LAYERED:
                u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_LAYERED)
                u.RedrawWindow(hwnd, None, None, 0x0001 | 0x0080 | 0x0100)  # INVALIDATE|ALLCHILDREN|FRAME
            return True
        if not ex & WS_EX_LAYERED:
            u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        u.SetLayeredWindowAttributes(hwnd, 0, max(40, min(255, int(round(a * 255)))), 0x2)   # LWA_ALPHA
        return True
    except Exception as e:
        print(f"[web] прозрачность: {e}")
        return False


def child_main(cmd_q, evt_q, opts):
    try:
        import applog
        applog.setup(opts.get("base") or os.path.dirname(os.path.abspath(__file__)), tag="[web] ", rotate=False)
    except Exception:
        pass
    try:
        import webview
    except Exception as e:  # pywebview не установлен
        evt_q.put({"op": "fatal", "error": f"pywebview не установлен: {e}"})
        return

    class Api:
        """То, что JS вызывает как window.pywebview.api.send({...})."""

        def send(self, msg):
            op = msg.get("op") if isinstance(msg, dict) else None
            if op == "winfocus":
                st["focused"] = bool(msg.get("value"))   # фокус окна — прозрачность меняем прямо здесь, без бота
                apply_alpha(instant=True)                # фокус/мышка — моментально (ползунок — плавно)
                return True
            if op == "winpreview":
                # ползунок тянут: меняем окно сразу и плавно, в config.json не пишем (запишет «winset» в конце)
                upd = {k: max(0.2, min(1.0, float(msg[k]))) for k in ("opacity", "fade_opacity") if k in msg}
                st["win"].update(upd)
                if "preview" in msg:
                    st["preview"] = bool(msg.get("preview"))   # показать «как без фокуса», пока тянут ползунок
                apply_alpha()
                return True
            if op == "fit":
                # минималистичный вид: размер окна меняем прямо здесь (без бота) — сразу, без задержки
                h = hwnd()
                pos = plan_fit(st, msg, _win_rect(h), scale, _work_area(h)) if h else None
                if pos and _place(h, *pos):
                    opts["width"], opts["height"] = int(pos[2] / scale), int(pos[3] / scale)
                return True
            if op == "winset":
                # переключатели окна действуют мгновенно; бот только сохраняет их в config.json
                if msg.get("reset"):
                    st["win"].update({"on_top": True, "opacity": 1.0, "fade": False})
                for k in ("on_top", "fade"):
                    if k in msg:
                        st["win"][k] = bool(msg[k])
                for k in ("opacity", "fade_opacity"):
                    if k in msg:
                        st["win"][k] = max(0.2, min(1.0, float(msg[k])))
                st["preview"] = False
                apply_top()
                apply_alpha()
            if op:
                evt_q.put(msg)
            return True

    st = {"ready": False, "pending": [], "quitting": False, "lock": threading.Lock(), "min": False, "styled": False,
          "focused": False, "hovered": False, "alpha": 1.0, "target": 1.0, "layered": False, "preview": False,
          "alock": threading.Lock(), "anim": threading.Event(),
          "win": dict({"on_top": True, "opacity": 1.0, "fade": False, "fade_opacity": 0.6}, **(opts.get("win") or {}))}

    def on_top_now():
        # «поверх всех окон» решает только переключатель «закрепить» (5.9: полупрозрачность тоже держала
        # окно поверх — а выключенное «закрепить» ожидают как «не поверх»)
        return bool(st["win"].get("on_top", True))

    def hwnd():
        if not st.get("hwnd"):
            st["hwnd"] = _find_hwnd()
        return st.get("hwnd")

    def apply_top():
        """«Поверх всех окон» — каждый раз заново, без запоминания «уже стоит». Раньше окно, созданное скрытым,
        иногда не становилось «поверх» (Windows не применяла это до показа), а бот считал, что уже применил,
        — помогало только выключить и включить переключатель. Вызов дешёвый (асинхронный)."""
        h = hwnd()
        if h:
            _topmost(h, on_top_now())

    def layer_needed():
        wo = st["win"]
        return float(wo.get("opacity", 1.0)) < 0.995 or bool(wo.get("fade")) or st["preview"]

    def target_alpha():
        wo = st["win"]
        a = float(wo.get("opacity", 1.0))
        if (wo.get("fade") and not st["focused"] and not st["hovered"]) or st["preview"]:
            a = min(a, float(wo.get("fade_opacity", 0.6)))
        return max(0.2, min(1.0, a))

    def set_now(h, a):
        keep = layer_needed() or a < 0.995
        if _set_alpha(h, a, keep_layer=keep):
            st["alpha"], st["layered"] = a, keep
            return True
        return False

    def apply_alpha(instant=False):
        """Ползунок прозрачности — ПЛАВНО (~0.2 с). Фокус и мышка над окном — instant=True, моментально."""
        st["target"] = target_alpha()
        h = hwnd() if st.get("shown_once") else None
        if not h:
            return
        if instant:
            with st["alock"]:
                set_now(h, st["target"])
            return
        st["anim"].set()

    def animator():
        while True:
            st["anim"].wait()
            st["anim"].clear()
            while not st["quitting"]:
                h = hwnd()
                if not h:
                    break
                with st["alock"]:
                    cur, tgt = st["alpha"], st["target"]
                    d = tgt - cur
                    if abs(d) <= 0.006:
                        if abs(d) > 0 or st["layered"] != (layer_needed() or tgt < 0.995):
                            set_now(h, tgt)     # точно в цель (и снять «слой», если он больше не нужен)
                        break
                    step = max(abs(d) * 0.25, 0.01)          # плавное замедление к концу
                    if not set_now(h, cur + (step if d > 0 else -step) if step < abs(d) else tgt):
                        break                                # Windows не дала — не крутимся впустую
                time.sleep(1 / 60)
    threading.Thread(target=animator, daemon=True, name="alpha").start()

    def top_guard():
        """Раз в секунду: окно на экране и «поверх» не совпадает с переключателем — ставим заново.
        (WinForms/WebView2 могут вернуть своё значение после показа/разворота.) Только чтение стиля — дёшево."""
        said = False
        while not st["quitting"]:
            time.sleep(1.0)
            h = hwnd() if st.get("shown_once") else None
            if not h or st["min"] or _iconic(h):
                continue
            try:
                if not _user32().IsWindowVisible(h):
                    continue
            except Exception:
                continue
            cur, want = _is_topmost(h), on_top_now()
            if cur is not None and cur != want:
                if not said:
                    print(f"[web] «поверх всех окон» сбилось ({cur} → {want}) — ставлю заново")
                    said = True
                _topmost(h, want)
    threading.Thread(target=top_guard, daemon=True, name="topguard").start()

    def hover_watch():
        """«Бледнее без фокуса»: мышка над окном или окно в фокусе — оно обычное, ушла — бледное. МОМЕНТАЛЬНО:
        курсор и активное окно смотрим сами ~60 раз в секунду (только когда настройка включена) и меняем
        прозрачность сразу, без анимации. События WebView2 в неактивном окне приходят не всегда и с задержкой."""
        last_in = 0.0
        while not st["quitting"]:
            if not st["win"].get("fade") or not st.get("shown_once") or st["min"]:
                if st["hovered"]:
                    st["hovered"] = False
                    apply_alpha(instant=True)
                time.sleep(0.2)
                continue
            h = hwnd()
            inside = bool(h) and _cursor_in(h) is True
            fg = _foreground(h) if h else None
            now = time.time()
            if inside:
                last_in = now
            hov = inside or now - last_in < 0.06        # совсем короткая задержка — не мигает на самом краю
            changed = hov != st["hovered"]
            if fg is not None and fg != st["focused"]:
                st["focused"], changed = fg, True
            if changed:
                st["hovered"] = hov
                apply_alpha(instant=True)
            time.sleep(0.016)
    threading.Thread(target=hover_watch, daemon=True, name="hover").start()
    _app_id()
    scale = _dpi_scale()
    # 5 вариантов: окно повыше (800), но не выше экрана (ноутбуки 1366×768)
    H = int(opts.get("height", 800))
    try:
        scr = webview.screens
        if scr and int(scr[0].height) > 300:
            # высота экрана — в пикселях Windows, а окно задаём в «логических» (pywebview умножит на
            # масштаб): при 150 % окно 800 было выше экрана 1080, и кнопки уходили под панель задач
            H = min(H, int(int(scr[0].height) / scale) - 70)
    except Exception:
        pass
    opts["height"] = H
    W = int(opts.get("width", 540))
    if opts.get("compact"):
        # минималистичный вид с самого запуска: окно сразу маленькое, обычный размер — на потом
        st["normal"] = (int(W * scale), int(H * scale))
        W, H = int(opts.get("compact_width", 400)), min(H, 320)
        opts["width"], opts["height"] = W, H

    w = webview.create_window(
        "ReplyBot", url=os.path.join(opts["base"], "ui", "index.html"), js_api=Api(),
        width=W, height=H,
        frameless=True, easy_drag=False, on_top=on_top_now(), hidden=True, resizable=True,
        min_size=COMPACT_MIN, background_color="#111113", shadow=True)

    def push(msg):
        js = "window.RB && RB.apply(%s)" % json.dumps(msg)
        with st["lock"]:
            if not st["ready"]:
                st["pending"].append(js)
                return
        try:
            w.evaluate_js(js)
        except Exception as e:
            print(f"[web] js: {e}")

    def on_loaded():
        with st["lock"]:
            st["ready"] = True
            pending, st["pending"] = st["pending"], []
        for js in pending:
            try:
                w.evaluate_js(js)
            except Exception:
                pass
        try:
            # без Edge WebView2 pywebview молча открывает страницу старым движком IE: скрипт окна там
            # не запускается, и окно «есть», но не работает. Проверяем и просим бота перейти на обычное окно.
            if w.evaluate_js("typeof window.RB === 'object' && typeof window.RB.apply === 'function'") is False:
                evt_q.put({"op": "fatal", "error": "окно не работает без Edge WebView2 (старый движок IE)"})
                return
        except Exception:
            pass
        evt_q.put({"op": "ready"})

    def on_closing():
        if st["quitting"]:
            return True
        evt_q.put({"op": "close"})
        threading.Thread(target=w.hide, daemon=True).start()
        return False  # крестик окна только прячет его — следующий снимок покажет снова

    def on_shown():
        h = hwnd()
        if h and not st["styled"]:
            st["styled"] = _taskbar_style(h)
        st["shown_once"] = True
        apply_top()
        apply_alpha(instant=True)

    def on_min():
        st["min"] = True
        evt_q.put({"op": "win", "state": "min"})

    def on_restored():
        st["min"] = False
        apply_top()          # развернули с панели задач — «поверх» снова в силе
        evt_q.put({"op": "win", "state": "normal"})

    w.events.loaded += on_loaded
    w.events.closing += on_closing
    for name, fn in (("shown", on_shown), ("minimized", on_min), ("restored", on_restored)):
        try:    # в старых pywebview этих событий нет — окно просто работает как раньше
            ev = getattr(w.events, name)
            ev += fn
        except Exception as e:
            print(f"[web] нет события {name}: {e}")

    def unminimize():
        """v6.1: окно после «—» больше не появлялось — pywebview считал его развёрнутым, а Windows
        держала свёрнутым, и Show() показывал его свёрнутым (только на панели задач). Теперь
        спрашиваем Windows (IsIconic) и разворачиваем командой Windows."""
        h = hwnd()
        if h and _iconic(h):
            _showcmd(h, 9)            # SW_RESTORE
        elif not h and st["min"]:
            w.restore()
        st["min"] = False

    def parent_alive():
        try:
            import multiprocessing as mp
            pp = mp.parent_process()
            return pp is None or pp.is_alive()
        except Exception:
            return True

    def reader():
        import queue as _q
        while True:
            try:
                m = cmd_q.get(timeout=2)
            except _q.Empty:
                # бота закрыли через диспетчер задач — окно не должно остаться висеть «мёртвым»
                if not parent_alive():
                    st["quitting"] = True
                    try:
                        w.destroy()
                    finally:
                        os._exit(0)
                continue
            op = m.get("op")
            try:
                if op == "quit":
                    st["quitting"] = True
                    w.destroy()
                    return
                if op == "show":
                    w.show()         # показать (скрытое окно)…
                    unminimize()     # …и развернуть, если оно было свёрнуто в панель задач
                    if m.get("x") is not None:
                        x, y = int(m["x"] / scale), int(m["y"] / scale)
                        sw, sh = m.get("sw"), m.get("sh")
                        if sw and sh:  # не вылезать за экран
                            x = max(0, min(x, int(sw / scale) - int(opts.get("width", 540)) - 10))
                            y = max(0, min(y, int(sh / scale) - int(opts.get("height", H)) - 40))
                        w.move(x, y)
                    apply_top()
                    apply_alpha()
                elif op == "hide":
                    w.hide()
                elif op == "hide_shot":
                    # перед снимком чата: видимое окно прячем, свёрнутое оставляем на панели задач
                    h = hwnd()
                    # окно в трее (уже спрятано) — тоже не трогаем: раньше отмена выделения вытаскивала его из трея
                    st["shot_hidden"] = not (h and (_iconic(h) or _visible(h) is False))
                    if st["shot_hidden"]:
                        w.hide()
                elif op == "unhide_shot":
                    # выделение отменили — вернуть окно, только если его прятали для снимка
                    if st.pop("shot_hidden", False):
                        w.show()
                        apply_top()
                        apply_alpha()
                elif op == "winopts":
                    st["win"].update({k: m[k] for k in ("on_top", "opacity", "fade", "fade_opacity") if k in m})
                    st["preview"] = False
                    apply_top()
                    apply_alpha()
                    push(m)          # и в настройки окна (переключатели, ползунки)
                elif op == "ping":
                    push({"op": "ping"})        # выполняется потоком окна — если он завис, ответа не будет
                    evt_q.put({"op": "pong", "t": m.get("t")})
                elif op == "minimize":
                    h = hwnd()       # «—»: в панель задач, оттуда разворачивается обратно
                    if not (h and _showcmd(h, 6)):
                        w.minimize()
                    st["min"] = True
                elif op == "focus":
                    w.show()
                    unminimize()
                    apply_top()
                    if hwnd():
                        _to_front(hwnd())
                    push({"op": "focus"})
                else:
                    push(m)
            except Exception as e:
                print(f"[web] {op}: {e}")

    try:
        icon = opts.get("icon")
        kw = {"icon": icon} if icon and os.path.isfile(icon) else {}
        try:
            webview.start(reader, debug=bool(opts.get("debug")), private_mode=True, **kw)
        except TypeError:   # старый pywebview без icon=
            webview.start(reader, debug=bool(opts.get("debug")), private_mode=True)
    except Exception as e:
        evt_q.put({"op": "fatal", "error": f"WebView не запустился: {e}"})
        return
    evt_q.put({"op": "exited"})
