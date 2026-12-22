"""Обновление ReplyBot с GitHub (Releases).

Как это работает:
  1. Бот спрашивает GitHub, какая версия последняя в твоём репозитории (owner/repo): последний релиз
     (Releases) и файл version.json в самом репозитории (так новые версии выкладываются без релиза) —
     берётся та, что новее.
  2. Если версия новее — скачивает zip из релиза (или исходники релиза, если zip не приложен),
     проверяет его и распаковывает в папку _update.
  3. Запускает этот файл отдельным процессом (--apply) и закрывается сам.
  4. Помощник ждёт, пока бот закроется, кладёт копию старых файлов в _update/backup-<версия>,
     заменяет файлы программы и запускает бота снова. Твои файлы (config.json, заметки о мемберах,
     ники, журналы, логи) не трогаются никогда. Что-то пошло не так — старые файлы возвращаются.

Отдельно: python updater.py --apply --new <папка> --base <папка бота> --pid <pid> [--no-restart]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

API = "https://api.github.com"
MAX_ZIP = 80 * 1024 * 1024
# твои файлы — обновление их не трогает (их и нет в архиве, но на всякий случай)
PROTECT = {"config.json", "config.json.tmp", "model_stats.json", "my_messages.json", "my_nicks.json", "members.json",
           "members.txt", "members.json.tmp", "broadcasts.json", "broadcasts.json.tmp", "ReplyBot_log.txt",
           "usage_log.json", "usage_log.json.tmp", "chats.db", "chats.db-journal", "chats.db-wal", "chats.db-shm", "chats.db.bad",
           "_update", "logs", ".git", "__pycache__"}
NEEDED = ("replybot.py", "ReplyBot.pyw")
# файлы, которых в программе больше нет: при обновлении убираются из папки бота (копия — в backup)
OBSOLETE = ("README.md", "README_FIRST.txt", os.path.join("model_lab", "photos", "README_photos.txt"))


def parse_ver(v):
    """«v6.4.3», «6.5», «ReplyBot 6.5.1» → (6, 4, 3)."""
    nums = re.findall(r"\d+", str(v or ""))[:4]
    return tuple(int(x) for x in nums) if nums else (0,)


def is_newer(a, b):
    """a новее b?"""
    pa, pb = parse_ver(a), parse_ver(b)
    n = max(len(pa), len(pb))
    return pa + (0,) * (n - len(pa)) > pb + (0,) * (n - len(pb))


def norm_repo(s):
    """«owner/repo», «https://github.com/owner/repo», «github.com/owner/repo/releases» → «owner/repo» или ""."""
    s = str(s or "").strip()
    s = re.sub(r"^(?:https?://)?(?:www\.)?github\.com/", "", s, flags=re.I)
    s = re.sub(r"\.git$", "", s.split("?")[0].split("#")[0])
    parts = [p for p in s.split("/") if p]
    if len(parts) < 2:
        return ""
    owner, repo = parts[0], parts[1]
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", owner) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}", repo):
        return ""
    return f"{owner}/{repo}"


def _headers(token="", raw=False):
    h = {"Accept": "application/octet-stream" if raw else "application/vnd.github+json",
         "User-Agent": "ReplyBot-updater", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _get(session, url, token, proxies, timeout):
    try:
        r = session.get(url, headers=_headers(token), timeout=timeout, proxies=proxies)
    except Exception as e:
        raise RuntimeError(f"нет связи с GitHub ({type(e).__name__})")
    if r.status_code in (401, 403):
        if "rate limit" in (r.text or "").lower():
            raise RuntimeError("GitHub временно ограничил проверки — попробуй через час")
        raise RuntimeError("GitHub не пустил (" + str(r.status_code) + ") — проверь токен")
    return r


def _branch_info(session, repo, current, token, proxies, api, timeout):
    """version.json в репозитории: {"version": "6.5.2", "notes": "…"} → версия из файлов репозитория."""
    import base64
    r = _get(session, f"{api}/repos/{repo}/contents/version.json", token, proxies, timeout)
    if r.status_code != 200:
        return None
    try:
        js = r.json()
        meta = json.loads(base64.b64decode(js.get("content") or "").decode("utf-8"))
        ver = str(meta.get("version") or "").strip()
    except Exception:
        return None
    if not ver:
        return None
    url = f"{api}/repos/{repo}/zipball"            # архив репозитория (ветка по умолчанию)
    return {"newer": is_newer(ver, current), "version": ".".join(map(str, parse_ver(ver))), "tag": "v" + ver,
            "notes": str(meta.get("notes") or "")[:4000], "title": str(meta.get("title") or ver),
            "name": f"{repo.split('/')[1]}-{ver}.zip", "url": url, "raw_url": url, "size": 0,
            "page": f"https://github.com/{repo}"}


def check(session, repo, current, token="", proxies=None, api=None, timeout=15):
    """Последняя версия: релиз или version.json в репозитории (что новее).
    → {"newer", "version", "tag", "notes", "name", "url", "raw_url", "size", "page"}.
    Ошибка — RuntimeError с понятной причиной."""
    repo = norm_repo(repo)
    if not repo:
        raise RuntimeError("не указан репозиторий GitHub (вида ник/название)")
    api = api or API
    r = _get(session, f"{api}/repos/{repo}/releases/latest", token, proxies, timeout)
    branch = _branch_info(session, repo, current, token, proxies, api, timeout)
    if r.status_code == 404:
        if branch:
            return branch
        raise RuntimeError(f"в {repo} нет опубликованных версий" + ("" if token else
                           " (или репозиторий приватный — тогда нужен токен)"))
    if r.status_code != 200:
        if branch:
            return branch
        raise RuntimeError(f"GitHub ответил {r.status_code}")
    js = r.json()
    tag = str(js.get("tag_name") or "")
    zips = [a for a in js.get("assets") or [] if str(a.get("name", "")).lower().endswith(".zip")]
    zips.sort(key=lambda a: ("share" not in a["name"].lower(), a["name"]))
    if zips:
        a = zips[0]
        name, url, raw_url, size = a["name"], a.get("browser_download_url"), a.get("url"), int(a.get("size") or 0)
    else:                                   # zip не приложен — берём исходники релиза
        name, url, raw_url, size = f"{repo.split('/')[1]}-{tag}.zip", js.get("zipball_url"), js.get("zipball_url"), 0
    if not url:
        raise RuntimeError("в релизе нет файла для скачивания")
    rel = {"newer": is_newer(tag, current), "version": ".".join(map(str, parse_ver(tag))), "tag": tag,
           "notes": str(js.get("body") or "")[:4000], "title": str(js.get("name") or tag), "name": name,
           "url": url, "raw_url": raw_url, "size": size, "page": js.get("html_url") or f"https://github.com/{repo}/releases"}
    return branch if branch and is_newer(branch["version"], rel["version"]) else rel


def download(session, info, dest, token="", proxies=None, progress=None, timeout=60):
    """Скачать zip релиза в dest. → путь к файлу."""
    os.makedirs(dest, exist_ok=True)
    path = os.path.join(dest, "release.zip")
    url, raw = (info.get("raw_url"), True) if token and info.get("raw_url") else (info["url"], False)
    if "zipball" in str(url):
        raw = False
    try:
        r = session.get(url, headers=_headers(token, raw=raw), stream=True, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise RuntimeError(f"не скачалось: нет связи ({type(e).__name__})")
    if r.status_code != 200:
        raise RuntimeError(f"не скачалось: GitHub ответил {r.status_code}")
    total = int(r.headers.get("Content-Length") or info.get("size") or 0)
    got = 0
    with open(path + ".part", "wb") as f:
        for chunk in r.iter_content(256 * 1024):
            if not chunk:
                continue
            got += len(chunk)
            if got > MAX_ZIP:
                raise RuntimeError("архив слишком большой — это точно ReplyBot?")
            f.write(chunk)
            if progress and total:
                progress(min(99, int(got * 100 / total)))
    os.replace(path + ".part", path)
    return path


def read_version(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
        return m.group(1) if m else ""
    except Exception:
        return ""


def prepare(zip_path, dest, current):
    """Проверить и распаковать архив. → (папка с новой версией, версия). Ошибка — RuntimeError."""
    new = os.path.join(dest, "new")
    shutil.rmtree(new, ignore_errors=True)
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise RuntimeError("скачался не zip-архив")
    with z:
        for n in z.namelist():
            p = n.replace("\\", "/")
            if p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/"):
                raise RuntimeError("в архиве странные пути — не ставлю")
        z.extractall(new)
    root = None
    for dirpath, dirs, files in os.walk(new):
        if all(x in files for x in NEEDED):
            root = dirpath
            break
        if dirpath.count(os.sep) - new.count(os.sep) >= 3:
            dirs[:] = []
    if not root:
        raise RuntimeError("в архиве нет ReplyBot (replybot.py и ReplyBot.pyw)")
    ver = read_version(os.path.join(root, "replybot.py"))
    if not ver:
        raise RuntimeError("в архиве не найдена версия программы")
    if not is_newer(ver, current):
        raise RuntimeError(f"в архиве версия {ver} — не новее твоей {current}. "
                           "Проверь, что в релиз приложен правильный zip")
    return root, ver


def _protected(rel):
    parts = rel.replace("\\", "/").split("/")
    if len(parts) == 1 and (parts[0].startswith(".") or parts[0].lower().endswith(".zip")):
        return True              # из репозитория: .gitignore, старые zip-архивы — в папку бота не кладём
    return parts[0] in PROTECT or parts[-1] in PROTECT or "__pycache__" in parts or parts[-1].endswith(".pyc")


def apply(new_root, base, backup, log=print):
    """Заменить файлы программы новыми. Старые — в backup. Ошибка — всё возвращается назад."""
    done = []
    os.makedirs(backup, exist_ok=True)
    try:
        for dirpath, dirs, files in os.walk(new_root):
            dirs[:] = [d for d in dirs if d not in PROTECT and d != "__pycache__"]
            for fn in files:
                src = os.path.join(dirpath, fn)
                rel = os.path.relpath(src, new_root)
                if _protected(rel):
                    continue
                dst = os.path.join(base, rel)
                had = os.path.isfile(dst)
                if had:
                    os.makedirs(os.path.dirname(os.path.join(backup, rel)), exist_ok=True)
                    shutil.copy2(dst, os.path.join(backup, rel))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = dst + ".upd-tmp"
                shutil.copy2(src, tmp)
                _replace(tmp, dst)
                done.append((rel, had))
        for rel in OBSOLETE:
            dst = os.path.join(base, rel)
            if os.path.isfile(dst) and not os.path.isfile(os.path.join(new_root, rel)):
                os.makedirs(os.path.dirname(os.path.join(backup, rel)) or backup, exist_ok=True)
                shutil.copy2(dst, os.path.join(backup, rel))
                os.remove(dst)
                done.append((rel, "removed"))
                log(f"убран лишний файл: {rel}")
        log(f"заменено файлов: {len([d for d in done if d[1] != 'removed'])}")
        return [r for r, _ in done]
    except Exception as e:
        log(f"ОШИБКА при замене: {type(e).__name__}: {e} — возвращаю прежние файлы")
        for rel, had in reversed(done):
            dst = os.path.join(base, rel)
            try:
                if had:                      # заменённый или убранный файл — возвращаем из копии
                    shutil.copy2(os.path.join(backup, rel), dst)
                else:
                    os.remove(dst)
            except Exception as e2:
                log(f"  не вернулся {rel}: {e2}")
        raise


def wait_pid(pid, timeout=90):
    """Ждём, пока бот закроется. → True, если закрылся."""
    if not pid:
        return True
    end = time.time() + timeout
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, int(pid))       # SYNCHRONIZE
        if not h:
            return True                                       # процесса уже нет
        try:
            return k.WaitForSingleObject(h, int(timeout * 1000)) == 0
        finally:
            k.CloseHandle(h)
    while time.time() < end:
        try:
            os.kill(int(pid), 0)
        except OSError:
            return True
        try:                                                  # Linux: завершившийся, но не прибранный (zombie)
            with open(f"/proc/{int(pid)}/stat") as f:
                if f.read().split(")")[-1].split()[0] == "Z":
                    return True
        except OSError:
            pass
        time.sleep(0.2)
    return False


def _flags():
    if os.name != "nt":
        return 0
    return 0x00000008 | 0x00000200 | 0x08000000             # DETACHED | NEW_GROUP | NO_WINDOW


def _console_python(exe):
    """pythonw.exe → python.exe рядом (для pip)."""
    d, n = os.path.split(exe or sys.executable)
    alt = os.path.join(d, n.lower().replace("pythonw", "python"))
    return alt if os.path.isfile(alt) else (exe or sys.executable)


def _gui_python(exe):
    """python.exe → pythonw.exe рядом (бот без чёрного окна)."""
    d, n = os.path.split(exe or sys.executable)
    alt = os.path.join(d, n.lower().replace("python.exe", "pythonw.exe"))
    return alt if n.lower() == "python.exe" and os.path.isfile(alt) else (exe or sys.executable)


def _replace(tmp, dst):
    """Windows: антивирус/индексатор иногда держит файл долю секунды — пробуем ещё пару раз."""
    for i in range(6):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.5)


def _read(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return None


def run_apply(args):
    base = os.path.abspath(args["base"])
    upd = os.path.join(base, "_update")
    os.makedirs(upd, exist_ok=True)
    logf = open(os.path.join(upd, "update_log.txt"), "a", encoding="utf-8")

    def log(t):
        logf.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(t) + "\n")
        logf.flush()

    res = {"from": args.get("from", ""), "to": args.get("to", ""), "time": time.strftime("%d.%m.%Y %H:%M"), "ok": False}
    restart = not args.get("no_restart")
    try:
        log(f"обновление {res['from']} → {res['to']}")
        if not wait_pid(args.get("pid"), 90):
            log("бот не закрылся за 90 с — обновляю всё равно, перезапуск не делаю")
            restart = False
            res["note"] = "старое окно не закрылось — закрой его и запусти ReplyBot снова"
        time.sleep(0.8)
        backup = os.path.join(upd, "backup-" + (res["from"] or "old"))
        shutil.rmtree(backup, ignore_errors=True)
        old_req = _read(os.path.join(base, "requirements.txt"))
        files = apply(args["new"], base, backup, log)
        res.update(ok=True, files=len(files))
        new_req = _read(os.path.join(base, "requirements.txt"))
        if new_req is not None and new_req != old_req and not args.get("no_pip"):
            log("новые библиотеки — pip install -r requirements.txt")
            try:
                p = subprocess.run([_console_python(args.get("python")), "-m", "pip", "install",
                                    "--disable-pip-version-check", "-r", os.path.join(base, "requirements.txt")],
                                   cwd=base, capture_output=True, text=True, timeout=900, creationflags=_flags() & 0x08000000)
                log((p.stdout or "")[-1500:] + (p.stderr or "")[-1500:])
                if p.returncode != 0:
                    res["note"] = "не все библиотеки поставились — если что-то не работает, запусти INSTALL.bat"
            except Exception as e:
                log(f"pip: {e}")
                res["note"] = "библиотеки не обновились — запусти INSTALL.bat"
        for d in os.listdir(upd):                       # старые копии — только последняя
            if d.startswith("backup-") and os.path.join(upd, d) != backup:
                shutil.rmtree(os.path.join(upd, d), ignore_errors=True)
        log("готово")
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        log("не удалось: " + res["error"])
    finally:
        shutil.rmtree(args["new"], ignore_errors=True)
        try:
            os.remove(os.path.join(upd, "release.zip"))
        except OSError:
            pass
        with open(os.path.join(upd, "result.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
    if restart:
        exe = _gui_python(args.get("python") or sys.executable)
        try:
            subprocess.Popen([exe, os.path.join(base, "ReplyBot.pyw")], cwd=base, close_fds=True,
                             creationflags=_flags())
            log("бот запущен снова")
        except Exception as e:
            log(f"не запустился: {e}")
    logf.close()
    return res


def _parse(argv):
    out, i = {}, 0
    while i < len(argv):
        a = argv[i]
        if a in ("--no-restart", "--no-pip", "--apply"):
            out[a[2:].replace("-", "_")] = True
        elif a.startswith("--") and i + 1 < len(argv):
            out[a[2:].replace("-", "_")] = argv[i + 1]
            i += 1
        i += 1
    if "pid" in out:
        out["pid"] = int(out["pid"])
    return out


if __name__ == "__main__":
    a = _parse(sys.argv[1:])
    if a.get("apply") and a.get("new") and a.get("base"):
        r = run_apply(a)
        sys.exit(0 if r.get("ok") else 1)
    print(__doc__)
