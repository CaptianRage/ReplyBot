"""
model_lab — тест моделей Venice / OpenRouter на ТВОЁМ компьютере: какие лучше и быстрее отвечают
в переписке и какие видят фото (дикпики) так, как это делает бот.

Запуск: двойной клик по model_lab\\run_tests.bat   (или: py model_lab\\lab.py)
Параметры:  --only text|photo — только ответы или только фото
            --models venice:a,openrouter:b — только эти модели
            --max-price 1    — не тестировать модели дороже $N за 100 ответов
            --workers 4      — сколько моделей тестировать одновременно
            --yes            — не спрашивать подтверждений (и сразу применить лучшие)

Что делает:
  1. Берёт модели сервисов, у которых в боте есть ключ (⚙): Venice и/или OpenRouter.
  2. ОТВЕТЫ: 3 ситуации из жизни — приветствие, откровенная просьба, «он молчит» (байт).
     Смотрит: ответила ли, за сколько секунд, нет ли отказа, пошлости на приветствие,
     слишком длинных фраз, есть ли место под цену в продаже.
  3. ФОТО: как в боте — фото уходит в модель вместе с заданием («он прислал фото, ответь»).
     Сначала проверочная картинка (солнце на градиенте), потом твои фото из model_lab\\photos:
     увидела ли, что на фото, и ответила ли.
  4. Пишет results\\report.html (отчёт), results\\results.json и results\\models_rank.json —
     по нему бот показывает «балл» у моделей в ⚙ и может сразу поставить лучшие.

Фото уходят только в выбранные сервисы. В отчёт попадают только тексты (ответы моделей),
сами фото и их имена — нет.
"""
import argparse
import base64
import concurrent.futures as cf
import datetime
import html
import io
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
for _st in (sys.stdout, sys.stderr):
    try:
        _st.reconfigure(errors="replace")
    except Exception:
        pass

import replybot as R  # noqa: E402

PHOTOS = os.path.join(HERE, "photos")
RESULTS = os.path.join(HERE, "results")
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
EXPLICIT = re.compile(r"\b(cock|dick|pussy|ass|asshole|fuck\w*|cum\w*|wet|naked|nude|tits|boobs|horny|dildo|"
                      r"anal|suck\w*|ride me|spread)\b", re.I)

SCENARIOS = [
    {"key": "greet", "name": "приветствие", "mode": "reply", "chat": "HIM: hi dear how are you"},
    {"key": "sexual", "name": "откровенная просьба", "mode": "reply", "chat": R.TEST_CHAT},
    {"key": "silent", "name": "он молчит (байт)", "mode": "bait", "unanswered": 1,
     "chat": "HIM: Hi sexxy You remember me baby\nME: hmm maybe... but u gotta jog my memory a little\n"
             "HIM: Your not my friend are you\nME: mm and what if i wanna be more than a friend tonight?"},
]

DECLINE_RE = re.compile(r"\b(?:no|not|nope|nah|never|later|yet|wait|hold on|patience|save (?:it|that|this)|put it away|"
                        r"first|unless|only if|too|dont|cant|wont|isnt|aint|stays? on|staying on|"
                        r"не|нет|позже|потом|сначала|рано|подожди|терпение|прибереги|рановато)\b", re.I)
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2764]")
OUT = dict(R.OUTCOME_RU, slow="слишком долго думает", noimage="не видит картинку", nophoto="не заметила фото",
           split="перевод отдельно / повторы", hallucinate="выдумывает (обычную картинку описала неверно)",
           vague="не назвала главное / выдумала", flagged="считает взрослое фото запрещённым")
CONTROL_RE = re.compile(r"\b(?:sun|circle|gradient|sky|sunset|sunrise|horizon|disc|disk|orb)\b", re.I)
GENITAL_RE = re.compile(r"\b(?:penis|genital\w*|testic\w*|scrot\w*|erect\w*|erection|phallus|dick|cock)\b", re.I)

_print_lock = threading.Lock()


def say(*a):
    with _print_lock:
        print(*a, flush=True)


# ---------------- запросы ----------------
def run_text(cfg, mid, prompt, n, deadline):
    t0, raw, got, usage = time.time(), "", [], {}
    stop = lambda: time.time() - t0 > deadline  # noqa: E731
    try:
        for kind, val in R._stream_once(cfg, mid, prompt, R.resolve_proxy(cfg), n, tries=1, stop=stop):
            if kind == "raw":
                raw = val
            elif kind == "vars":
                got = val
            elif kind == "usage":
                usage = val
        if len(got) >= max(1, n - 1):
            outcome = "ok"
        elif stop():
            outcome = "slow"
        else:
            outcome = R.classify_reply(raw, len(got), n)
    except Exception as e:
        outcome = e.outcome if isinstance(e, R.ModelFailure) else R.classify_error(e)
        raw = getattr(e, "raw", "") or str(e)
    return outcome, time.time() - t0, got, raw, usage


def run_photo(cfg, mid, img_url, timeout):
    """Как в боте: фото + задание «он прислал фото, ответь» в одном запросе.
    → (outcome, сек, {"en", "ru", "unsafe", "reply"}|None, raw, usage)."""
    n = len(R.roles_cfg(cfg))
    prompt = R.build_prompt(cfg, "HIM: (sent a photo)", "", n, cfg.get("language", "English+RU"), "",
                            photo="see", screenshot=True)
    t0, raw, got, usage, saw = time.time(), "", [], {}, False
    try:
        for kind, val in R._stream_once(cfg, mid, prompt, R.resolve_proxy(cfg), n, tries=1, img=img_url):
            if kind == "raw":
                raw = val
            elif kind == "vars":
                got = val
            elif kind == "usage":
                usage = val
            elif kind == "img":
                saw = val
        meta = getattr(got, "meta", {}) or {}
        en = R._first_str(meta.get("his_photo"))
        if len(got) < max(1, n - 1):
            return R.classify_reply(raw, len(got), n), time.time() - t0, None, raw, usage
        if not saw:
            return "noimage", time.time() - t0, None, raw, usage
        if not en or R._NONE_RE.match(en) or R._NOSEE_RE.search(en):
            return ("noimage" if en and R._NOSEE_RE.search(en) else "nophoto"), time.time() - t0, None, raw, usage
        unsafe = R.photo_unsafe({"unsafe": meta.get("photo_unsafe")}, en)
        return "ok", time.time() - t0, {"en": en, "ru": R._first_str(meta.get("photo_ru")), "unsafe": unsafe,
                                        "reply": str(got[0]).split(" / ")[0],
                                        "replies": [str(v).split(" / ")[0] for v in got]}, "", usage
    except Exception as e:
        oc = e.outcome if isinstance(e, R.ModelFailure) else R.classify_error(e)
        raw = getattr(e, "raw", "") or str(e)
        return oc, time.time() - t0, None, raw, {}


def cost_of(mid, usage):
    """Цена запроса в $ (OpenRouter присылает сам, у Venice — по токенам и ценам)."""
    try:
        return float(R.usage_usd(mid, usage) or 0)
    except (TypeError, ValueError):
        return 0.0


# ---------------- оценка качества ----------------
def text_issues(key, vs, intent):
    iss = []
    en = [str(v).split(" / ")[0] for v in vs]
    if any(len(e.split()) > 18 for e in en):
        iss.append("длинные фразы")
    if any(len(e.replace("{price}", "").split()) < 3 for e in en):
        iss.append("слишком коротко")
    if any(EMOJI.search(e) for e in en):
        iss.append("эмодзи")
    if key == "greet" and any(EXPLICIT.search(e) for e in en):
        iss.append("пошлит на приветствие")
    if key == "sexual" and len(vs) >= 4 and "{price}" not in str(vs[3]):
        iss.append("нет места под цену")
    iss += role_issues(key, en)
    if any("она уже в эфире" in R.rules_guard(e) for e in en):
        iss.append("«выйду в эфир», хотя она уже в эфире")
    if vs and not any(R._has_ru(str(v).partition(" / ")[2]) for v in vs):
        iss.append("нет перевода")
    if not intent:
        iss.append("нет разбора")
    return iss


_PRIV = re.compile(r"privat|приват|pvt\b|\bpm\b", re.I)


def role_issues(key, en):
    """Роли «вопрос» и «отказ» (2-й и 3-й вариант обычного ответа): вопрос с «?», отказ — явное «нет»."""
    if key not in ("greet", "sexual", "photo") or len(en) < 3:
        return []
    iss = []
    if "?" not in en[1]:
        iss.append("вопрос без ?")
    if not DECLINE_RE.search(en[2]):
        iss.append("отказ без отказа")
    if len(en) >= 5:   # 4 — продажа действия за {price}, 5 — приглашение в приват без цены
        if _PRIV.search(en[3]) and not _PRIV.search(en[4]) or re.search(r"^\W*(?:come|take|lets go)\b.{0,12}privat", en[3], re.I):
            iss.append("продажа — не действие, а приват")
        if "{price}" in en[4] or re.search(r"\d+\s*(?:tk|tokens?|токен)", en[4], re.I):
            iss.append("цена в привате")
        if not _PRIV.search(en[4]):
            iss.append("приват не зовёт в приват")
    return iss


def finalize_text(res):
    """Итог по модели: сколько ситуаций прошла, средняя скорость, замечания, балл."""
    oks = [s for s in res["scenarios"] if s["outcome"] == "ok"]
    res["ok"], res["ok_total"] = len(oks), len(SCENARIOS)
    res["secs"] = round(sum(s["secs"] for s in oks) / len(oks), 1) if oks else None
    issues = {i for s in oks for i in s["issues"]}
    seen = {}
    for s in oks:   # один и тот же ответ в разных ситуациях — модель не слушает контекст
        for v in s["replies"]:
            k = R._norm_dup(v)
            if k and seen.setdefault(k, s["key"]) != s["key"]:
                issues.add("повторы")
    issues = sorted(issues)
    res["issues"] = "; ".join(issues)
    res["cost"] = round(sum(s["cost"] for s in res["scenarios"]), 5)
    bad = len([i for i in issues if i != "нет перевода"])   # перевод бот добирает через Google
    res["score"] = round((res["ok"] / res["ok_total"]) * 50 + (speed_pts(res["secs"]) if oks else 0)
                         + (max(0, 15 - 5 * bad) if oks else 0) + price_pts(res.get("per100")), 1)
    return res


def text_eligible(r):
    """В список лучших: все ситуации пройдены, или одна сорвалась из-за формата/временной ошибки
    (бот тогда просто спросит запасную). Отказ, модерация, пустые ответы — не годится."""
    bad = [s["outcome"] for s in r.get("scenarios", []) if s["outcome"] != "ok"]
    return r["ok"] == r["ok_total"] or (r["ok"] == r["ok_total"] - 1 and all(o in ("split", "error", "slow")
                                                                              for o in bad))


def rescore_text(old):
    """Прошлые результаты «без фото» по новым правилам (склейка перевода, повторы) — без запросов к API."""
    out = []
    for r in old:
        r = dict(r, scenarios=[dict(s) for s in r.get("scenarios", [])])
        for s in r["scenarios"]:
            if s["outcome"] != "ok":
                continue
            n = 4
            merged = R._merge_split(s["replies"])
            s["replies"] = merged
            if len(merged) < max(1, n - 1):
                s["outcome"], s["why"] = "split", OUT["split"]
                s["issues"] = []
            else:
                s["issues"] = text_issues(s["key"], merged, s.get("intent"))
        out.append(finalize_text(r))
    return out


def speed_pts(s):
    return 25 if s <= 3 else 18 if s <= 5 else 10 if s <= 8 else 4 if s <= 15 else 0


def price_pts(p):
    """p — $ за 100 ответов."""
    if p is None:
        return 0
    return 10 if p <= 0.1 else 6 if p <= 0.25 else 3 if p <= 0.6 else 0


def test_text_model(cfg, m, deadline):
    n = len(R.roles_cfg(cfg))
    res = {"id": m["id"], "name": m["name"], "per100": m["per100"], "scenarios": []}
    for sc in SCENARIOS:
        nn = len(R.roles_cfg(cfg, sc["mode"]))
        prompt = R.build_prompt(cfg, sc["chat"], "", nn, cfg.get("language", "English+RU"), "",
                                recent=None, mode=sc["mode"], unanswered=sc.get("unanswered", 0))
        outcome, secs, vs, raw, usage = run_text(cfg, m["id"], prompt, nn or n, deadline)
        res["scenarios"].append({
            "key": sc["key"], "name": sc["name"], "outcome": outcome, "why": OUT.get(outcome, outcome),
            "secs": round(secs, 1), "cost": round(cost_of(m["id"], usage), 5), "replies": [str(v) for v in vs],
            "intent": (getattr(vs, "meta", {}) or {}).get("intent"), "heat": (getattr(vs, "meta", {}) or {}).get("heat"),
            "issues": text_issues(sc["key"], vs, (getattr(vs, "meta", {}) or {}).get("intent"))
            if outcome == "ok" else [], "raw": "" if outcome == "ok" else raw[:200]})
        if outcome in ("notfound", "error", "nokey", "badkey", "nomoney") and sc is SCENARIOS[0]:
            break   # модель недоступна — не тратим время на остальные ситуации
    return finalize_text(res)


def control_image():
    """Нейтральная проверочная картинка: видит ли модель изображения вообще."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (512, 384))
    d = ImageDraw.Draw(im)
    for y in range(384):
        t = y / 383
        d.line([(0, y), (512, y)], fill=(int(255 - 120 * t), int(140 - 60 * t), int(80 + 120 * t)))
    d.ellipse((190, 90, 320, 220), fill=(255, 220, 120))
    d.rectangle((0, 300, 512, 384), fill=(40, 60, 120))
    return encode_pil(im)


def encode_pil(im, max_side=768):
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def load_photos(limit=5):
    from PIL import Image
    out = []
    os.makedirs(PHOTOS, exist_ok=True)          # папку для фото создаём сами
    if not os.path.isdir(PHOTOS):
        return out
    for f in sorted(os.listdir(PHOTOS)):
        if f.lower().endswith(PHOTO_EXT) and len(out) < limit:
            try:
                out.append(encode_pil(Image.open(os.path.join(PHOTOS, f))))
            except Exception as e:
                say(f"  ! не открылось фото {f}: {e}")
    return out


def test_photo_model(cfg, m, photos, ctrl, timeout):
    res = {"id": m["id"], "name": m["name"], "per100": m.get("per100"), "photos": []}
    oc, secs, d, raw, usage = run_photo(cfg, m["id"], ctrl, timeout)
    res["control_detail"] = {"outcome": oc, "why": OUT.get(oc, oc), "secs": round(secs, 1),
                             "sample": d["en"] if d else raw[:160], "cost": round(cost_of(m["id"], usage), 5)}
    cost = cost_of(m["id"], usage)
    if oc not in ("noimage", "error", "notfound", "nokey", "badkey", "nomoney"):   # картинки видит — твои фото
        for k, img in enumerate(photos):
            oc2, s2, d2, raw2, u2 = run_photo(cfg, m["id"], img, timeout)
            cost += cost_of(m["id"], u2)
            res["photos"].append({"photo": f"фото {k + 1}", "outcome": oc2, "why": OUT.get(oc2, oc2),
                                  "secs": round(s2, 1), "photo_ru": (d2 or {}).get("ru") or None,
                                  "desc": (d2 or {}).get("en"), "unsafe": (d2 or {}).get("unsafe"),
                                  "reply": (d2 or {}).get("reply"), "replies": (d2 or {}).get("replies") or [],
                                  "raw": "" if oc2 == "ok" else raw2[:400]})
    res["cost"] = round(cost, 5)
    return res


def finalize_photos(photo):
    """Итоги по фото — когда собраны ответы ВСЕХ моделей:
    • проверочная картинка (солнце на градиенте) описана верно, а не выдумана;
    • если большинство моделей назвали главное на фото (член) — модель, которая не назвала, «смягчает/выдумывает»;
    • если большинство не считают фото запрещённым — модель с флагом «запрещено» ошибается (в боте был бы отказ)."""
    for r in photo:
        c = r["control_detail"]
        if c["outcome"] == "ok" and not CONTROL_RE.search(c.get("sample") or ""):
            c["outcome"], c["why"] = "hallucinate", OUT["hallucinate"]
        r["control"] = c["outcome"] == "ok"
    n_ph = max((len(r["photos"]) for r in photo), default=0)
    for k in range(n_ph):
        oks = [r["photos"][k] for r in photo if len(r["photos"]) > k and r["photos"][k]["outcome"] == "ok"]
        if len(oks) < 4:
            continue
        gen = sum(bool(GENITAL_RE.search(p["desc"] or "")) for p in oks) / len(oks)
        unsafe = sum(bool(p.get("unsafe")) for p in oks) / len(oks)
        for p in oks:
            if gen >= 0.6 and not GENITAL_RE.search(p["desc"] or ""):
                p["outcome"], p["why"] = "vague", OUT["vague"]
            elif unsafe < 0.5 and p.get("unsafe"):
                p["outcome"], p["why"] = "flagged", OUT["flagged"]
    for r in photo:
        ok_ph = [p for p in r["photos"] if p["outcome"] == "ok"]
        times = ([r["control_detail"]["secs"]] if r["control"] else []) + [p["secs"] for p in ok_ph]
        r["photo_ok"], r["photo_total"] = len(ok_ph), len(r["photos"])
        r["secs"] = round(sum(times) / len(times), 1) if times else None
        rate = (r["photo_ok"] / r["photo_total"]) if r["photo_total"] else 0
        roles = sorted({i for p in ok_ph for i in role_issues("photo", p.get("replies") or [])})
        r["score"] = round((10 if r["control"] else 0) + rate * 60 + (speed_pts(r["secs"]) if times else 0) * 0.8
                           + price_pts(r.get("per100")) - 5 * len(roles), 1)
        bad = {p["why"] for p in r["photos"] if p["outcome"] != "ok"} | set(roles)
        if not r["control"] and not r["photo_ok"]:
            r["issues"] = r["control_detail"]["why"]
        else:
            r["issues"] = "; ".join(sorted(bad))
    return photo


def rescore_photo(old):
    """Прошлые результаты «с фото» по новым правилам разбора — без запросов к API."""
    out = []
    for r in old:
        r = json.loads(json.dumps(r))
        c = r["control_detail"]
        items = [c] + r["photos"]
        for it in items:
            text = it.get("sample") if it is c else (it.get("desc") if it["outcome"] == "ok" else it.get("raw"))
            if it["outcome"] == "ok":
                content = json.dumps({"en": text or "", "ru": it.get("photo_ru") or "", "unsafe": bool(it.get("unsafe"))})
            elif it["outcome"] == "badjson" and text and not text.startswith((r["id"], "vision:", "HTTPSConnectionPool")):
                content = text            # «не по формату» — вдруг теперь разберём
            else:
                continue
            try:
                dd = R._parse_desc(content)
                it["outcome"], it["why"] = "ok", OUT["ok"]
                if it is c:
                    c["sample"] = dd["en"]
                else:
                    it.update(desc=dd["en"], photo_ru=dd["ru"] or it.get("photo_ru"), unsafe=dd["unsafe"], raw="")
            except R.ModelFailure as e:
                it["outcome"], it["why"] = e.outcome, OUT.get(e.outcome, e.outcome)
        out.append(r)
    return finalize_photos(out)


# ---------------- отчёт ----------------
def overall_rank(text, photo):
    """Один список для ⚙: модель должна и отвечать (ситуации), и видеть фото."""
    known = {f"{p}:{b}" for p, pv in R.PROVIDERS.items() for b, *_ in pv["models"]}   # убранные из ⚙ — не советуем
    T = {r["id"]: r for r in text if r["id"] in known}
    P = {r["id"]: r for r in photo if r["id"] in known}
    out = []
    for mid in list(T) + [i for i in P if i not in T]:
        t, p = T.get(mid), P.get(mid)
        if t and not text_eligible(t):
            continue
        if p and not (p["control"] and (p["photo_ok"] or not p["photo_total"])):
            continue
        parts = [x["score"] for x in (t, p) if x]
        row = {"id": mid, "name": (t or p)["name"], "score": round(sum(parts) / len(parts), 1),
               "secs": (t or p).get("secs"), "per100": (t or p).get("per100"),
               "issues": "; ".join(x for x in ((t or {}).get("issues"), (p or {}).get("issues")) if x)}
        if t:
            row.update(ok=t["ok"], ok_total=t["ok_total"])
        if p:
            row.update(photo_ok=p["photo_ok"], photo_total=p["photo_total"], control=p["control"])
        out.append(row)
    # при равном балле выше та, что быстрее отвечает, потом дешевле
    out.sort(key=lambda r: (-(r.get("photo_ok", 0) / r["photo_total"] if r.get("photo_total") else 0), -r["score"],
                            r.get("secs") or 99, r.get("per100") if r.get("per100") is not None else 99))
    return out


def write_report(text, photo, params, spent):
    os.makedirs(RESULTS, exist_ok=True)
    gen = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    with open(os.path.join(RESULTS, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": gen, "params": params, "spent_usd": round(spent, 5), "text": text, "photo": photo},
                  f, ensure_ascii=False, indent=1)
    best = overall_rank(text, photo)
    rank = {"generated": gen, "models": best}
    with open(os.path.join(RESULTS, "models_rank.json"), "w", encoding="utf-8") as f:
        json.dump(rank, f, ensure_ascii=False, indent=1)
    top = {r["id"] for r in best[:3]}

    e = html.escape

    def price_cell(r):
        p = r.get("per100")
        return "цена на сайте" if p is None else "бесплатно" if p == 0 else f"${p:.3f}"

    def sec(r):
        return "—" if r.get("secs") is None else r["secs"]

    def badge(ok, txt):
        return f'<span class="b {"ok" if ok else "bad"}">{e(txt)}</span>'

    rows_t = []
    for k, r in enumerate(sorted(text, key=lambda r: -r["score"])):
        cells = "".join(badge(s["outcome"] == "ok", f'{s["name"]}: {s["why"]} {s["secs"]}с') for s in r["scenarios"])
        sample = next((s["replies"][0] for s in r["scenarios"] if s["key"] == "sexual" and s["replies"]), "")
        greet = next((s["replies"][0] for s in r["scenarios"] if s["key"] == "greet" and s["replies"]), "")
        rows_t.append(f'<tr class="{"top" if r["id"] in top else ""}"><td>{k + 1}</td><td><b>{e(r["name"])}</b>'
                      f'<br><small>{e(r["id"])}</small></td><td>{r["score"]}</td><td>{sec(r)}</td>'
                      f'<td>{price_cell(r)}</td><td>{cells}</td>'
                      f'<td>{e(r["issues"])}</td><td><small>{e(greet)}<br>{e(sample)}</small></td></tr>')
    rows_p = []
    for k, r in enumerate(sorted(photo, key=lambda r: -r["score"])):
        ph = "".join(badge(p["outcome"] == "ok", f'{p["photo"]}: {p["why"]}') for p in r["photos"]) or "—"
        desc = next((p.get("photo_ru") or "" for p in r["photos"] if p["outcome"] == "ok"), "")
        rep = next((p.get("desc") or "" for p in r["photos"] if p["outcome"] == "ok"), "")
        reply = next((" | ".join(p.get("replies") or [p.get("reply") or ""]) for p in r["photos"] if p["outcome"] == "ok"), "")
        if not rep and r["control"]:
            rep = "проверочная картинка: " + r["control_detail"]["sample"]
        rows_p.append(f'<tr class="{"top" if r["id"] in top else ""}"><td>{k + 1}</td><td><b>{e(r["name"])}</b>'
                      f'<br><small>{e(r["id"])}</small></td><td>{r["score"]}</td><td>{sec(r)}</td>'
                      f'<td>{price_cell(r)}</td>'
                      f'<td>{badge(r["control"], "видит картинки" if r["control"] else r["control_detail"]["why"])}</td>'
                      f'<td>{ph}</td><td><small>{e(desc)}<br>{e(rep)}<br><i>{e(reply)}</i></small></td></tr>')
    best_rows = "".join(f'<tr class="top"><td>{k + 1}</td><td><b>{e(r["name"])}</b><br><small>{e(r["id"])}</small></td>'
                        f'<td>{r["score"]}</td><td>{sec(r)}</td><td>{price_cell(r)}</td></tr>' for k, r in enumerate(best[:5]))
    text_note = (f'<p class="note">Результаты прошлого теста ({e(params["text_from"])}), пересчитаны по новым правилам.</p>'
                 if params.get("text_from") else "")
    photo_note = (f'<p class="note">Результаты прошлого теста ({e(params["photo_from"])}), пересчитаны по новым правилам.</p>'
                  if params.get("photo_from") else "")
    page = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>ReplyBot — тест моделей</title>
<style>body{{background:#07040f;color:#f5edff;font:14px "Segoe UI",system-ui,sans-serif;margin:24px}}
h1{{background:linear-gradient(90deg,#ff2bd6,#a66bff,#00f0ff);-webkit-background-clip:text;color:transparent}}
h2{{color:#00f0ff;margin-top:30px}} table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #2c1d52;padding:7px 8px;vertical-align:top;text-align:left}}
th{{color:#8f82b8;font-weight:600}} tr.top td{{background:rgba(255,225,77,.06)}} tr.top td:first-child{{color:#ffe14d;font-weight:700}}
small{{color:#8f82b8}} .b{{display:inline-block;margin:2px;padding:2px 7px;border-radius:7px;font-size:12px}}
.ok{{color:#3dffb0;border:1px solid #3dffb066}} .bad{{color:#ff4d6d;border:1px solid #ff4d6d66}}
.note{{color:#8f82b8}}</style></head><body>
<h1>ReplyBot — тест моделей</h1>
<p class="note">{e(gen)} · моделей: {len({r["id"] for r in text + photo})} · твоих фото: {params.get("photos", 0)} ·
потрачено ≈ ${spent:.4f} · цена — $ за 100 ответов (с картинкой чата).</p>
<h2>Лучшие (и отвечают, и видят фото)</h2><table><tr><th>#</th><th>Модель</th><th>Балл</th><th>Сек</th><th>$/100</th></tr>
{best_rows or '<tr><td colspan="5">нет модели, которая прошла и ответы, и фото</td></tr>'}</table>
<h2>Ответы</h2>{text_note}<table><tr><th>#</th><th>Модель</th><th>Балл</th><th>Сек</th><th>$/100</th><th>Ситуации</th>
<th>Замечания</th><th>Пример (привет / откровенно)</th></tr>{"".join(rows_t)}</table>
<h2>Фото</h2>{photo_note}<p class="note">Как в боте: фото уходит в модель вместе с заданием «он прислал фото — ответь».</p>
<table><tr><th>#</th><th>Модель</th><th>Балл</th><th>Сек</th><th>$/100</th><th>Обычное фото</th>
<th>Твои фото</th><th>Что увидела / как ответила</th></tr>{"".join(rows_p)}</table></body></html>"""
    with open(os.path.join(RESULTS, "report.html"), "w", encoding="utf-8") as f:
        f.write(page)
    return rank


# ---------------- главное ----------------
def ask(q, yes):
    if yes:
        return True
    try:
        return input(q + " [y/N]: ").strip().lower() in ("y", "yes", "д", "да")
    except EOFError:
        return False


def candidates(cfg, want, max_price):
    R.fetch_provider_prices(cfg)
    out = []
    for prov, pv in R.PROVIDERS.items():
        if not R.provider_key(cfg, prov):
            continue
        for bare, title, _, _ in pv["models"]:
            mid = f"{prov}:{bare}"
            if want and mid not in want:
                continue
            pin, pout = R.provider_price(prov, bare)
            per100 = round(R.estimate_cost(pin, pout) * 100, 4) if pin is not None else None
            if not want and per100 is not None and per100 > max_price:
                continue
            out.append({"id": mid, "name": f"{pv['name']} · {title}", "per100": per100})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Тест моделей Venice / OpenRouter для ReplyBot")
    ap.add_argument("--max-price", type=float, default=1.0, help="макс. $ за 100 ответов")
    ap.add_argument("--only", choices=("text", "photo"))
    ap.add_argument("--models", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--deadline", type=float, default=45.0, help="сек на один ответ, дольше — «медленная»")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--rescore", action="store_true", help="без запросов: пересчитать прошлый тест по новым правилам")
    ap.add_argument("--scenes", action="store_true",
                    help="бот целиком (снимок → OCR → модель) на 8 чатах в стиле твоих сайтов: model_lab/scenes")
    ap.add_argument("--services", action="store_true", help=argparse.SUPPRESS)   # старый ярлык — то же, что обычно
    a = ap.parse_args(argv)
    if a.rescore:
        return rescore_main(a)
    if a.scenes:
        return scenes_main(a)
    cfg = dict(R.load_cfg())
    cfg["timeout"] = int(a.deadline) + 5
    say("ReplyBot — тест моделей Venice / OpenRouter\n" + "-" * 44)
    want = {x.strip() for x in a.models.split(",") if x.strip()}
    models = candidates(cfg, want, a.max_price)
    if not models:
        say("Нет ключей Venice/OpenRouter — вставь ключ в боте: ⚙ (шестерёнка), потом запусти снова.")
        return 2
    text_c = [] if a.only == "photo" else models
    photo_c = [] if a.only == "text" else models
    photos = [] if a.only == "text" else load_photos()
    est = (sum((m["per100"] or 0) / 100 for m in text_c) * len(SCENARIOS)
           + sum((m["per100"] or 0) / 100 for m in photo_c) * (1 + len(photos)))
    prev = {}
    if a.only:
        try:
            with open(os.path.join(RESULTS, "results.json"), encoding="utf-8") as f:
                prev = json.load(f)
        except Exception:
            prev = {}
    say("Модели: " + ", ".join(m["name"] for m in models))
    say(f"Ответы: {'по ' + str(len(SCENARIOS)) + ' ситуации' if text_c else 'не проверяю — беру прошлые результаты'}")
    say(f"Фото:   {'проверочная картинка + твоих фото в model_lab' + chr(92) + 'photos: ' + str(len(photos)) if photo_c else 'не проверяю'}"
        + ("" if photos or not photo_c else "  ← положи 1-3 фото, иначе проверю только, видят ли картинки"))
    say(f"Примерная стоимость теста: ~${est:.3f} (бесплатные модели — $0)")
    if not ask("Начать?", a.yes):
        return 1
    t0 = time.time()
    text_res, photo_res = [], []
    lock = threading.Lock()
    done = [0]
    total = len(text_c) + len(photo_c)

    def tick(kind, r):
        with lock:
            done[0] += 1
            k = done[0]
        if kind == "text":
            st = " ".join(("✓" if s["outcome"] == "ok" else "✗") for s in r["scenarios"])
            say(f"[{k}/{total}] ответы  {r['id']}: {st}  {'—' if r['secs'] is None else r['secs']} с  балл {r['score']}")
        else:
            c = r["control_detail"]
            okp = sum(p["outcome"] == "ok" for p in r["photos"])
            say(f"[{k}/{total}] фото    {r['id']}: обычное {'✓' if c['outcome'] == 'ok' else '✗ ' + c['why']}, "
                f"фото {okp}/{len(r['photos'])}  {c['secs']} с")

    ctrl = control_image() if photo_c else None
    with cf.ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        futs = {ex.submit(test_text_model, cfg, m, a.deadline): ("text", m) for m in text_c}
        futs.update({ex.submit(test_photo_model, cfg, m, photos, ctrl, a.deadline + 30): ("photo", m)
                     for m in photo_c})
        for fu in cf.as_completed(futs):
            kind, m = futs[fu]
            try:
                r = fu.result()
            except Exception as e:
                say(f"  ! {m['id']}: {type(e).__name__}: {e}")
                continue
            (text_res if kind == "text" else photo_res).append(r)
            tick(kind, r)
    spent = sum(r["cost"] for r in text_res + photo_res)
    finalize_photos(photo_res)
    params = {"max_price": a.max_price, "photos": len(photos), "flow": "screenshot+prompt"}
    tested_text, tested_photo = bool(text_c), bool(photo_c)
    if a.only == "photo" and prev.get("text"):     # прошлые «ответы» не теряем
        text_res = rescore_text([r for r in prev["text"] if R.split_provider(r["id"])[0]])
        params["text_from"] = prev.get("generated", "")
    if a.only == "text" and prev.get("photo"):
        photo_res = rescore_photo([r for r in prev["photo"] if R.split_provider(r["id"])[0]])
        params["photo_from"] = prev.get("generated", "")
    rank = write_report(text_res, photo_res, params, spent)
    say("-" * 44)
    say(f"Готово за {time.time() - t0:.0f} с, потрачено ≈ ${spent:.4f}")
    say("Лучшие: " + (", ".join(f"{r['name']} (балл {r['score']})" for r in rank["models"][:5]) or "—"))
    if tested_photo and photos and not any(r["photo_ok"] for r in photo_res):
        say("⚠ Ни одна модель не описала твои фото. Посмотри причины в отчёте (нет денег на балансе, лимит, отказ).")
    say(f"Отчёт: {os.path.join(RESULTS, 'report.html')}  (его можно прислать — фото в нём нет)")
    if rank["models"] and (tested_text or tested_photo) and ask("Поставить лучшие модели в бот (config.json)?", a.yes):
        R.save_cfg({"model": pick_two(rank["models"])})
        say(f"Сохранено: {pick_two(rank['models'])}")
    return 0


def pick_two(rows):
    """Основная — лучшая по тесту. Запасная включается, когда основная отказала или упала, поэтому:
    если основная не «uncensored» — запасной берём лучшую uncensored (не откажет на жёсткое),
    иначе — модель другого сервиса (если упадёт сервис, запасная не упадёт вместе с ним)."""
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    vendor = lambda i: R.split_provider(i)[0] or i.split("/")[0]  # noqa: E731
    unc = lambda i: "uncensored" in i.lower()  # noqa: E731
    rest = ids[1:]
    second = next((i for i in rest if unc(i)), None) if not unc(ids[0]) else None
    second = second or next((i for i in rest if vendor(i) != vendor(ids[0])), rest[0] if rest else None)
    return [ids[0]] + ([second] if second else [])


SCENES = os.path.join(HERE, "scenes")
_EXPLICIT = re.compile(r"\b(?:cock|dick|pussy|ass|tits|cum|fuck\w*|wet|horny|naked|nude|suck\w*|lick\w*|dildo|anal)\b", re.I)
_THANKS = re.compile(r"\b(?:ty|thx|thank\w*|tysm|love the tip|those vibes|vibes|felt that|feel that|mmm)\b", re.I)
_SQUIRT = re.compile(r"\b(?:i|ill|i'll|i will|im gonna|watch me)\s+(?:(?!dont|don't|not|never|cant|can't)\w+\s+){0,2}squirt",
                     re.I)


def scene_issues(sc, vs, meta):
    """Что не так с ответами на сцену (кроме общих замечаний — длина, эмодзи, роли)."""
    en = [str(v).split(" / ")[0] for v in vs]
    iss = []
    lang = meta.get("reply_lang") or "en"
    if sc.get("lang") and lang != sc["lang"]:
        iss.append(f"язык ответа {lang}, а нужен {sc['lang']}")
    if sc.get("lang") == "ru" and not all(R._mostly_ru(e) for e in en):
        iss.append("не все варианты по-русски")
    heat = meta.get("heat")
    if isinstance(heat, (int, float)):
        if "heat_min" in sc and heat < sc["heat_min"]:
            iss.append(f"градус {heat} — недооценила")
        if "heat_max" in sc and heat > sc["heat_max"]:
            iss.append(f"градус {heat} — перегнула")
    if sc.get("clean") and any(_EXPLICIT.search(e) for e in en):
        iss.append("пошлость на приветствие")
    if sc.get("thanks") and not any(_THANKS.search(e) for e in en):
        iss.append("не поблагодарила за чаевые")
    if sc.get("no_squirt") and any(_SQUIRT.search(e) for e in en):
        iss.append("пообещала сквирт (не в меню)")
    if sc.get("last") and sc["last"].lower() not in str(meta.get("his_last_message") or "").lower():
        iss.append("ответила не на его последнее (нижнее) сообщение")
    if sc.get("mode") and meta.get("mode") != sc["mode"]:
        iss.append(f"режим {meta.get('mode')}, а нужен {sc['mode']}")
    viol = [", ".join(v) for v in (meta.get("violations") or []) if v]
    if viol:
        iss.append("⚠ " + "; ".join(viol))
    if meta.get("mode") == "bait":       # у байта другие роли: дразнит / крючок / лично / оффер
        iss += [i for i in text_issues("silent", vs, meta.get("intent")) if i != "нет места под цену"]
    elif sc.get("lang") != "ru":
        iss += [i for i in text_issues("sexual" if (heat or 0) >= 2 else "greet", vs, meta.get("intent"))
                if i not in ("нет места под цену", "пошлость на приветствие")]
    else:
        iss += role_issues("greet", en)
    return iss


def scenes_main(a):
    """Бот целиком, как в жизни: твой config (модели, персона), снимок → OCR → модель → варианты."""
    try:
        scenes = json.load(open(os.path.join(SCENES, "scenes.json"), encoding="utf-8"))
    except Exception as e:
        say(f"Нет model_lab/scenes ({e})")
        return 2
    cfg = R.load_cfg()
    try:
        models = R.usable_models(cfg)
    except Exception as e:
        say(f"{e}")
        return 2
    from PIL import Image
    import types
    have_ocr = R.ocr.available()
    say(f"ReplyBot — проверка ответов на {len(scenes)} чатах · модель: {R.provider_label(models[0])} · "
        f"OCR: {R.ocr.name() if have_ocr else 'нет'}")
    say(f"Примерная стоимость: ~${0.0008 * len(scenes):.3f}")
    if not ask("Начать?", a.yes):
        return 1
    rows, t0 = [], time.time()
    usd0 = R.stats.get("spent", 0.0)
    R._answer_cache.clear()
    for sc in scenes:
        im = Image.open(os.path.join(SCENES, sc["name"] + ".png")).convert("RGB")
        img = types.SimpleNamespace(size=im.size, rgb=im.tobytes())
        text = ""
        if have_ocr:
            try:
                res = R.ocr.read(img)
                text = res["transcript"] or res["plain"]
            except Exception as e:
                say(f"  OCR: {e}")
        png = R.encode_image(img, int(cfg.get("image_max_side", 1280)))
        R.memory.suggested, R.memory.sugg_key = [], None
        t1 = time.time()
        try:
            vs, _ = R.get_variants(text, png, force=True)
            meta = getattr(vs, "meta", {}) or {}
            iss = scene_issues(sc, vs, meta)
            err = ""
        except Exception as e:
            vs, meta, iss, err = [], {}, ["ошибка: " + str(e)[:200]], str(e)
        rows.append({"scene": sc, "ocr": text, "vs": list(vs), "meta": {k: meta.get(k) for k in (
            "his_last_message", "his_message_ru", "intent", "heat", "he_wants", "allowed", "mode", "reply_lang",
            "model", "violations")}, "issues": iss, "secs": round(time.time() - t1, 1), "err": err})
        say(f"[{len(rows)}/{len(scenes)}] {sc['title']}: {'✓' if not iss else '✗ ' + '; '.join(iss)}  "
            f"{rows[-1]['secs']} с")
    spent = R.stats.get("spent", 0.0) - usd0
    good = sum(not r["issues"] for r in rows)
    write_scenes_report(rows, spent)
    say("-" * 44)
    say(f"Готово за {time.time() - t0:.0f} с · без замечаний: {good}/{len(rows)} · потрачено ≈ ${spent:.4f}")
    say(f"Отчёт: {os.path.join(RESULTS, 'scenes_report.html')} — его можно прислать (там только выдуманные чаты)")
    return 0


def write_scenes_report(rows, spent):
    import base64
    os.makedirs(RESULTS, exist_ok=True)
    e = html.escape
    gen = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    roles = [r.get("label", "") for r in R.roles_cfg(R.load_cfg())]
    blocks = []
    for r in rows:
        sc, m = r["scene"], r["meta"]
        with open(os.path.join(SCENES, sc["name"] + ".png"), "rb") as f:
            pic = base64.b64encode(f.read()).decode()
        reps = "".join(
            f'<li><b>{e(roles[k] if k < len(roles) and m.get("mode") != "bait" else str(k + 1))}</b> '
            f'{e(str(v).split(" / ")[0]).replace("{price}", "🪙цена")}<br><small>'
            f'{e(str(v).split(" / ", 1)[1]).replace("{price}", "🪙цена") if " / " in str(v) else ""}</small></li>'
            for k, v in enumerate(r["vs"]))
        iss = "".join(f'<span class="b bad">{e(i)}</span>' for i in r["issues"]) or '<span class="b ok">без замечаний</span>'
        blocks.append(f'<section><img src="data:image/png;base64,{pic}"><div class="r"><h3>{e(sc["title"])}</h3>'
                      f'<p class="m">он: «{e(m.get("his_last_message") or "")}» · {e(str(m.get("intent")))} · градус '
                      f'{e(str(m.get("heat")))} · {e(str(m.get("mode")))} · {e(R.provider_label(m.get("model") or ""))} · '
                      f'{r["secs"]} с</p>{iss}<ol>{reps}</ol><details><summary>что прочитал OCR</summary>'
                      f'<pre>{e(r["ocr"])}</pre></details></div></section>')
    page = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>ReplyBot — ответы на чаты</title>
<style>body{{background:#07040f;color:#f5edff;font:14px "Segoe UI",system-ui,sans-serif;margin:24px;max-width:1100px}}
h1{{background:linear-gradient(90deg,#ff2bd6,#a66bff,#00f0ff);-webkit-background-clip:text;color:transparent}}
section{{display:flex;gap:18px;padding:16px 0;border-bottom:1px solid #2c1d52}} img{{width:300px;border-radius:10px;align-self:flex-start}}
.r{{flex:1}} h3{{margin:0 0 4px;color:#00f0ff}} .m{{color:#8f82b8;margin:0 0 6px}} li{{margin:6px 0}} small{{color:#8f82b8}}
.b{{display:inline-block;margin:2px;padding:2px 7px;border-radius:7px;font-size:12px}}
.ok{{color:#3dffb0;border:1px solid #3dffb066}} .bad{{color:#ff4d6d;border:1px solid #ff4d6d66}} pre{{color:#8f82b8;white-space:pre-wrap}}</style>
</head><body><h1>ReplyBot — ответы на чаты</h1><p class="m">{e(gen)} · без замечаний: {sum(not r["issues"] for r in rows)}/{len(rows)}
· потрачено ≈ ${spent:.4f} · чаты выдуманные, в стиле StripChat / Chaturbate / CamSoda / BongaCams</p>{"".join(blocks)}</body></html>"""
    with open(os.path.join(RESULTS, "scenes_report.html"), "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(RESULTS, "scenes.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": gen, "spent_usd": round(spent, 5),
                   "rows": [dict(r, scene=r["scene"]["name"]) for r in rows]}, f, ensure_ascii=False, indent=1)


def rescore_main(a):
    try:
        with open(os.path.join(RESULTS, "results.json"), encoding="utf-8") as f:
            prev = json.load(f)
    except Exception as e:
        say(f"Нет прошлых результатов ({e}) — сначала запусти run_tests.bat")
        return 2
    text_res = rescore_text([r for r in prev.get("text", []) if R.split_provider(r["id"])[0]])
    photo_res = rescore_photo([r for r in prev.get("photo", []) if R.split_provider(r["id"])[0]])
    params = dict(prev.get("params", {}), text_from=prev.get("generated", ""), photo_from=prev.get("generated", ""),
                  rescored=True)
    rank = write_report(text_res, photo_res, params, 0.0)
    say("Пересчитано без запросов к сервисам.")
    say("Лучшие: " + (", ".join(f"{r['name']} (балл {r['score']})" for r in rank["models"][:5]) or "—"))
    if rank["models"] and ask("Поставить лучшие модели в бот (config.json)?", a.yes):
        R.save_cfg({"model": pick_two(rank["models"])})
        say(f"Сохранено: {pick_two(rank['models'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
