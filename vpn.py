"""Минимальный VPN-обёртка для ReplyBot.

Если в config.json есть "vpn_subscription" (ссылка на подписку v2rayNG/Shadowsocks),
этот модуль поднимает локальный SOCKS/HTTP-прокси и выставляет vpn.proxy_url.

Здесь — простая реализация «на доверии»: если прокси уже запущен где-то локально
(например, v2rayN/NekoRay с HTTP-портом 10808), мы его просто подхватываем.
При желании замени на полноценный клиент (pysocks + распаковка подписки).
"""
import os
import threading
import time

ready = threading.Event()
status = "не запущен"
proxy_url = os.environ.get("REPLYBOT_PROXY", "") or ""


def _probe(url: str) -> bool:
    """Быстрая проверка: отвечает ли локальный прокси."""
    try:
        import socket
        hostport = url.split("//")[-1]
        host, _, port = hostport.partition(":")
        with socket.create_connection((host, int(port or 1080)), timeout=1.5):
            return True
    except Exception:
        return False


def start(subscription: str = "", prefer: str = ""):
    """Пытаемся поднять/подхватить VPN; ставим ready=True при успехе."""
    global status, proxy_url

    def work():
        global status, proxy_url
        # 1) явный прокси через переменную окружения
        for cand in filter(None, [os.environ.get("REPLYBOT_PROXY"),
                                  "http://127.0.0.1:10808",   # v2rayN по умолчанию
                                  "http://127.0.0.1:7890"]):  # Clash по умолчанию
            if _probe(cand):
                proxy_url = cand
                status = f"подхвачен {cand}"
                ready.set()
                return
        status = "локальный прокси не найден — работаем напрямую"
        proxy_url = ""
        ready.set()  # не блокируем скрипт: лучше без VPN, чем ждать вечно

    threading.Thread(target=work, daemon=True).start()
