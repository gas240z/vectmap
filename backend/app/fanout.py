"""Semantic 8-Branch Fan-Out: для ЛЮБОГО узла гарантированно возвращает 8 разнонаправленных смысловых веток.

    1 Фундамент / База          на чём основано понятие
    2 Методы и алгоритмы        какие алгоритмы использует, реализует или заменяет
    3 Инструменты и код         библиотеки, фреймворки, стек
    4 Применение и задачи       где применяется на практике (датасеты, задачи, курсы)
    5 Математика / Теория       формулы, метрики, оптимизация
    6 Конспекты и шпаргалки     связанные учебные заметки из базы
    7 История и вехи            учёные, статьи, ключевые открытия
    8 Семантический мост        ближайшие по смыслу узлы (pgvector k-NN) с процентом близости

Кандидаты собираются тремя слоями: прямые связи (relations) → соседи 2-го шага → k-NN по эмбеддингам.
Если у узла прямых связей меньше, чем веток, недостающие ветки добираются из 2 и 3 слоя — поэтому ветка есть всегда.
Каждая ветка = главный узел + до двух узлов-«подветок»; у каждого — русская подпись связи («требует →», «реализуется в →»,
«формула →», «конспект →», «по смыслу 92%»), чтобы с первого взгляда было понятно, почему узлы связаны.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from . import db, hybrid, services, vectorstore

PER_BRANCH = 3                                    # главный узел + до двух подветок

BRANCHES = [
    dict(key="foundation", title="Təməl / Baza", icon="🧱", hint="anlayış nəyə əsaslanır", c="#fbbf24", cl="#b45309"),
    dict(key="methods", title="Metodlar və alqoritmlər", icon="⚙️", hint="hansı alqoritmlərdən istifadə edir və ya həyata keçirir", c="#f472b6", cl="#be185d"),
    dict(key="tools", title="Alətlər və kod", icon="🧰", hint="kitabxanalar, freymvorklar, texnologiya", c="#60a5fa", cl="#1d4ed8"),
    dict(key="application", title="Tətbiq və tapşırıqlar", icon="🎯", hint="praktikada harada tətbiq olunur", c="#34d399", cl="#047857"),
    dict(key="math", title="Riyaziyyat / Nəzəriyyə", icon="📐", hint="düsturlar, metrikalar, optimallaşdırma", c="#a78bfa", cl="#6d28d9"),
    dict(key="notes", title="Konspektlər və şpargalkalar", icon="📝", hint="əlaqəli qeydlər və kartlar", c="#67e8f9", cl="#0e7490"),
    dict(key="history", title="Tarix və mərhələlər", icon="🏛", hint="alimlər, məqalələr, kəşflər", c="#fb923c", cl="#c2410c"),
    dict(key="bridge", title="Semantik körpü", icon="🌉", hint="digər kəsiklərdən mənaca ən yaxın qovşaqlar (pgvector k-NN)", c="#e879f9", cl="#a21caf"),
]
BR = {b["key"]: b for b in BRANCHES}

# --- насколько тип узла подходит ветке (0..1)
TYPE_FIT = {
    "foundation": {"concept": .7, "method": .55, "course": .25, "milestone": .1, "note": .05, "tool": .1},
    "methods": {"method": .8, "concept": .25, "tool": .05},
    "tools": {"tool": 1.0, "method": .02},
    "application": {"dataset": .8, "course": .45, "milestone": .25, "method": .3, "note": .1},
    "math": {"concept": .45, "method": .2, "note": .25, "course": .2},
    "notes": {"note": 1.0},
    "history": {"person": 1.0, "milestone": .95, "course": .05},
    "bridge": {"method": .5, "concept": .5, "tool": .5, "dataset": .5, "course": .5, "person": .4, "milestone": .5, "note": .3},
}
# типы, из которых добираем пустую ветку по смыслу (k-NN с фильтром по типу)
FALLBACK_TYPES = {
    "foundation": ["concept", "method"], "methods": ["method"], "tools": ["tool"],
    "application": ["dataset", "course", "milestone"], "math": ["concept", "method"],
    "notes": ["note"], "history": ["person", "milestone"], "bridge": None,
}

# --- бонус за вид связи с точки зрения центрального узла: (kind, направление) -> бонус; "*" — любое направление
KIND_BONUS = {
    "foundation": {("builds_on", "out"): .6, ("prerequisite", "out"): .6, ("part_of", "in"): .4, ("mentions", "out"): .1},
    "methods": {("builds_on", "in"): .4, ("alternative", "*"): .5, ("uses", "*"): .3, ("related", "*"): .25,
                ("part_of", "out"): .4, ("prerequisite", "in"): .25, ("mentions", "*"): .15},
    "tools": {("implemented_in", "out"): .5, ("uses", "out"): .4, ("uses", "in"): .3, ("mentions", "*"): .15},
    "application": {("evaluated_on", "out"): .5, ("for_exam", "*"): .3, ("taught_in", "*"): .2, ("builds_on", "in"): .3,
                    ("implemented_in", "in"): .3, ("uses", "in"): .25, ("prerequisite", "in"): .25},
    "math": {("prerequisite", "out"): .15, ("builds_on", "out"): .15, ("mentions", "*"): .1},
    "notes": {("note_on", "in"): .6, ("note_on", "out"): .4, ("for_exam", "*"): .2},
    "history": {("invented_by", "out"): .6, ("milestone_of", "*"): .6, ("mentor", "*"): .5, ("coauthor", "*"): .5, ("invented_by", "in"): .3},
    "bridge": {("semantic", "*"): .35, ("related", "*"): .15},
}

# --- как центральный узел называет цель связи: (kind, направление) -> подпись со стрелкой
VERB = {
    ("builds_on", "out"): "əsaslanır", ("builds_on", "in"): "əsasdır",
    ("prerequisite", "out"): "tələb edir", ("prerequisite", "in"): "üçün lazımdır",
    ("part_of", "out"): "daxil edir", ("part_of", "in"): "daxildir",
    ("uses", "out"): "istifadə edir", ("uses", "in"): "istifadə olunur",
    ("invented_by", "out"): "müəllif", ("invented_by", "in"): "yaradıb",
    ("mentor", "out"): "tələbə", ("mentor", "in"): "müəllim",
    ("coauthor", "*"): "həmmüəllif",
    ("implemented_in", "out"): "həyata keçirilir", ("implemented_in", "in"): "həyata keçirir",
    ("evaluated_on", "out"): "üzərində yoxlanılır", ("evaluated_on", "in"): "yoxlayır",
    ("taught_in", "out"): "mövzunu əhatə edir", ("taught_in", "in"): "daxilində öyrənilir",
    ("milestone_of", "out"): "mərhələ mövzusu", ("milestone_of", "in"): "mərhələ",
    ("note_on", "out"): "konspekt →", ("note_on", "in"): "konspekt",
    ("related", "*"): "əlaqəlidir", ("alternative", "*"): "alternativ",
    ("for_exam", "out"): "imtahan üçün", ("for_exam", "in"): "imtahana hazırlayır",
    ("mentions", "out"): "qeyd edir", ("mentions", "in"): "qeyd olunur",
    ("semantic", "*"): "məna yaxınlığı",
}
# подпись по умолчанию для ветки, когда цель найдена не прямой связью
BRANCH_VERB = {"foundation": "baza", "methods": "metod", "tools": "alət", "application": "tətbiq",
               "math": "nəzəriyyə", "notes": "konspekt", "history": "tarix", "bridge": "məna yaxınlığı"}

MATH_RE = re.compile(r"düstur|formul|metrik|itki funksiya|qradiyent|ehtimal|matris|törəmə|entropiya|optimalla|формул|метрик|функци[яи] потерь|градиент|вероятност|матриц|производн|энтропи|оптимиз|норм[аы]|"
                     r"дисперси|лосс|loss|softmax|регуляризац|ряд|интеграл|линейн\w+ алгебр|теорем|статистик", re.I)
TASK_RE = re.compile(r"^(tapşırıq|sual|keys|praktika|задача|задание|вопрос|кейс|практика)", re.I)
HUB_DEG = 60                                      # через узлы-хабы 2-й шаг не расходится: иначе он превращается во «всю карту»


@dataclass
class Cand:
    id: int
    type: str
    name: str
    summary: str = ""
    lens: str | None = None
    has_formula: bool = False
    kind: str | None = None
    dir: str | None = None                        # "out": центр → кандидат; "in": кандидат → центр
    via: str | None = None                        # имя промежуточного узла (2-й шаг)
    src: str = "knn"                              # direct | hop2 | knn
    sim: float | None = None
    rel_label: str | None = None                  # подпись из таблицы relations
    w: float = 0.5                                # вес связи
    scores: dict = field(default_factory=dict)
    strong: bool = False                          # гибридная близость подтверждена ≥2 независимыми семействами сигналов


# ------------------------------------------------------------------------------------------------ вспомогательное
def cos_to_pct(sim: float) -> int:
    """Косинус -> «процент близости». Порог шума эмбеддера (min_similarity) = 50%, 1.0 = 100%: у hash-эмбеддера
    косинусы заметно ниже, чем у fastembed, и без калибровки близкие узлы всегда выглядели бы как «20%»."""
    floor = max(0.05, min(0.6, services.min_similarity()))
    s = max(0.0, min(1.0, float(sim)))
    p = 50 + 50 * (s - floor) / (1 - floor) if s >= floor else 50 * s / floor
    return int(round(max(1, min(99, p))))


def sim_to_pct(sim: float) -> int:
    """Гибридная оценка близости (hybrid.py: эмбеддинг + BM25 + триграммы + термины + формулы + теги + граф) → проценты."""
    return hybrid.to_pct(sim)


def _vec_of(ids: list[int]) -> dict[int, np.ndarray]:
    if not ids:
        return {}
    with db.pool.connection() as c:
        rows = c.execute("SELECT id, embedding::text AS e FROM entities WHERE id = ANY(%s) AND embedding IS NOT NULL", (ids,)).fetchall()
    return {r["id"]: np.asarray(vectorstore.parse_vec(r["e"]), dtype=np.float32) for r in rows}


def _first_sentence(text: str, n: int = 170) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    s = m.group(1) if m else t
    return s if len(s) <= n else s[: n - 1].rstrip(" ,;:") + "…"


def _verb(kind: str | None, d: str | None) -> str | None:
    if not kind:
        return None
    return VERB.get((kind, d)) or VERB.get((kind, "*"))


# ------------------------------------------------------------------------------------------------ сбор кандидатов
def _direct(c, nid: int) -> dict[int, Cand]:
    rows = c.execute(
        """SELECT r.kind, r.weight, (r.src = %(id)s) AS is_out,
                  CASE WHEN r.src = %(id)s THEN r.label ELSE r.rlabel END AS lab,
                  o.id, o.type, o.name, o.summary, o.meta->>'lens' AS lens, (o.meta ? 'formula') AS fm
           FROM relations r JOIN entities o ON o.id = CASE WHEN r.src = %(id)s THEN r.dst ELSE r.src END
           WHERE (r.src = %(id)s OR r.dst = %(id)s) AND o.id <> %(id)s""", {"id": nid}).fetchall()
    out: dict[int, Cand] = {}
    for r in rows:
        cand = Cand(r["id"], r["type"], r["name"], r["summary"] or "", r["lens"], bool(r["fm"]), r["kind"],
                    "out" if r["is_out"] else "in", None, "direct", None, r["lab"], float(r["weight"] or .5))
        old = out.get(cand.id)
        if old is None or cand.w > old.w:                 # две связи с одним узлом: оставляем более «сильную»
            out[cand.id] = cand
    return out


def _hop2(c, nid: int, hop1: dict[int, Cand]) -> dict[int, Cand]:
    ids = [i for i, cd in hop1.items() if cd.src == "direct"]
    if not ids:
        return {}
    deg = {r["id"]: r["n"] for r in c.execute(
        "SELECT id, count(*) n FROM (SELECT src id FROM relations WHERE src = ANY(%(i)s) UNION ALL SELECT dst FROM relations WHERE dst = ANY(%(i)s)) x "
        "WHERE id = ANY(%(i)s) GROUP BY id", {"i": ids}).fetchall()}
    mids = [i for i in ids if deg.get(i, 0) <= HUB_DEG]
    if not mids:
        return {}
    rows = c.execute(
        """SELECT r.kind, r.weight, r.src AS s, r.dst AS d, o.id, o.type, o.name, o.summary, o.meta->>'lens' AS lens, (o.meta ? 'formula') AS fm
           FROM relations r JOIN entities o ON o.id = CASE WHEN r.src = ANY(%(m)s) THEN r.dst ELSE r.src END
           WHERE (r.src = ANY(%(m)s) OR r.dst = ANY(%(m)s)) AND o.id <> %(c)s AND NOT (o.id = ANY(%(m)s))""",
        {"m": mids, "c": nid}).fetchall()
    out: dict[int, Cand] = {}
    for r in rows:
        mid = r["s"] if r["s"] in hop1 else r["d"]
        cand = Cand(r["id"], r["type"], r["name"], r["summary"] or "", r["lens"], bool(r["fm"]), r["kind"],
                    "out" if r["s"] == mid else "in", hop1[mid].name, "hop2", None, None, float(r["weight"] or .5) * .6)
        old = out.get(cand.id)
        if old is None or cand.w > old.w:
            out[cand.id] = cand
    return out


def _knn(c, vec, nid: int, k: int = 70) -> dict[int, Cand]:
    hits = [(i, s) for i, s in vectorstore.search(vec, k + 1) if i != nid]
    if not hits:
        return {}
    rows = {r["id"]: r for r in c.execute(
        "SELECT id, type, name, summary, meta->>'lens' AS lens, (meta ? 'formula') AS fm FROM entities WHERE id = ANY(%s)",
        ([i for i, _ in hits],)).fetchall()}
    return {i: Cand(i, rows[i]["type"], rows[i]["name"], rows[i]["summary"] or "", rows[i]["lens"], bool(rows[i]["fm"]),
                    src="knn", sim=float(s)) for i, s in hits if i in rows}


def _score(branch: str, cd: Cand, center_type: str) -> float:
    """Пригодность кандидата для ветки. 0 = не годится (ветка добирается по смыслу)."""
    t = TYPE_FIT[branch].get(cd.type, 0.0)
    if branch == "notes" and cd.type == "note" and TASK_RE.match(cd.name):
        t = .15                                           # «Задача …» — это про применение, а не конспект
    if branch == "application" and cd.type == "note":
        t = .85 if TASK_RE.match(cd.name) else .08
    if branch == "math":
        hay = f"{cd.name} {cd.summary}"
        t += .4 * bool(MATH_RE.search(hay)) + .2 * cd.has_formula + (.15 if cd.type == "concept" else 0)
        if cd.type in ("person", "tool", "dataset"):
            t = 0.0
    if branch == "bridge":
        if cd.src == "direct":
            return 0.0                                    # мост — «по смыслу» без прямой связи: 2-й шаг и дальние по смыслу
        t = .5 if cd.type != "note" else .3
        t += .35 if cd.strong else -.25                   # «точный по смыслу» — только при согласии нескольких сигналов
        if not cd.strong and (cd.sim or 0.0) < .18:
            return 0.0                                    # слабое совпадение одного канала — шум, мостом не берём
    kb = 0.0
    if cd.kind:
        kb = max(KIND_BONUS[branch].get((cd.kind, cd.dir), 0), KIND_BONUS[branch].get((cd.kind, "*"), 0))
    if t < .2 and kb < .3:
        return 0.0                                        # и тип не тот, и связь не про эту ветку
    src = {"direct": .5, "hop2": .2, "knn": .08}[cd.src]
    sim = (cd.sim or 0.0) * .6
    if branch == "bridge":                                # мост — это «издалека»: прямых соседей не любим, другой срез/тип ценим
        src = {"direct": -.45, "hop2": .1, "knn": .3}[cd.src]
        sim = (cd.sim or 0.0) * 1.2
        if cd.type != center_type:
            src += .08
    return round(t + kb + src + sim + .05 * cd.w, 4)


def _label(branch: str, cd: Cand) -> tuple[str, int | None]:
    """Подпись на ребре и (для семантической близости) процент."""
    pct = sim_to_pct(cd.sim) if cd.sim is not None else None
    if branch == "bridge":
        return (f"məna yaxınlığı {pct}%" if pct is not None else "məna yaxınlığı"), pct
    if branch == "math" and (cd.has_formula or cd.type == "concept"):
        return ("düstur →" if cd.has_formula else "nəzəriyyə →"), pct
    if branch == "notes" and cd.type == "note":
        return "konspekt →", pct
    if cd.src == "direct":
        v = _verb(cd.kind, cd.dir)
        return (f"{v} →" if v else f"{BRANCH_VERB[branch]} →"), pct
    if cd.src == "hop2":
        via = cd.via if len(cd.via or "") <= 22 else (cd.via or "")[:21] + "…"
        return f"{via} vasitəsilə →", pct
    return (f"məna yaxınlığı {pct}%" if pct is not None else f"{BRANCH_VERB[branch]} →"), pct



# ------------------------------------------------------------------------------------------------ курс: веер урока / поднода
LESSON_BRANCHES = [
    dict(key="subs", title="Dərsin alt mövzuları", icon="🧩", hint="dərsin bölmələri və əsas anlayışları", c="#f5f500", cl="#a16207"),
    dict(key="inner", title="Daxili əlaqələr", icon="🔗", hint="dərs daxilində nə nəyə söykənir", c="#6ee7a0", cl="#047857"),
    dict(key="cross", title="Dərslər arası əlaqələr", icon="🌉", hint="digər dərslərin mövzularına körpülər", c="#ff6bd6", cl="#a21caf"),
    dict(key="course", title="Kurs üzrə yol", icon="🧭", hint="əvvəlki və növbəti dərslər", c="#ff8a1c", cl="#c2410c"),
    dict(key="bridge", title="Semantik körpü", icon="✨", hint="kursun mənaca yaxın mövzuları", c="#60a5fa", cl="#1d4ed8"),
]


def _lesson_fan(c, center) -> dict:
    """Для Main-узла: подноды, внутренние связи, меж-урочные мосты, путь курса. Для Sub-узла: родитель, соседние разделы, мосты."""
    nid = center["id"]
    meta = center["meta"] or {}
    key = meta.get("lesson_key")
    rows = c.execute(
        """SELECT r.kind, r.reason, r.src, r.dst, o.id, o.type, o.name, o.summary, o.meta->>'lens' AS lens,
                  CASE WHEN r.src = %(id)s THEN r.label ELSE r.rlabel END AS label, (r.src = %(id)s) AS out
           FROM relations r JOIN entities o ON o.id = CASE WHEN r.src = %(id)s THEN r.dst ELSE r.src END
           WHERE r.src = %(id)s OR r.dst = %(id)s""", {"id": nid}).fetchall()
    inner = []
    if meta.get("node_level") == "main":                     # связи между поднодами этого урока
        inner = c.execute(
            """SELECT r.reason, r.label, a.id AS aid, a.name AS an, b.id AS bid, b.name AS bn
               FROM relations r JOIN entities a ON a.id = r.src JOIN entities b ON b.id = r.dst
               WHERE r.kind = 'sub_link' AND a.meta->>'lesson_key' = %s""", (key,)).fetchall()
    chosen: dict[str, list[dict]] = {b["key"]: [] for b in LESSON_BRANCHES}

    def item(r, label, src="direct", pct=None, ev=""):
        return {"id": r["id"], "name": r["name"], "type": r["type"], "summary": _first_sentence(r["summary"] or ""), "label": label,
                "pct": pct, "src": src, "via": None, "kind": r.get("kind"), "dir": None, "lens": r.get("lens"), "formula": False,
                "strong": True, "ev": ev or (r.get("reason") or "")}

    for r in rows:
        k = r["kind"]
        if k == "contains":
            chosen["subs" if r["out"] else "course"].append(item(r, "mövzunu əhatə edir →" if r["out"] else "← dərsə daxildir"))
        elif k == "sub_link":
            chosen["inner"].append(item(r, (("istifadə olunur →" if r["out"] else "← istifadə edir") if r["label"] in ("istifadə olunur", "istifadə edir", "используется в", "использует") else r["label"])))
        elif k == "cross_lesson":
            chosen["cross"].append(item(r, "dərslərarası əlaqə →"))
        elif k == "next_lesson":
            chosen["course"].append(item(r, "kursun davamı →" if r["out"] else "← əvvəlki dərs"))
    seen = {i["id"] for v in chosen.values() for i in v}
    for r in inner[:6]:                                      # внутренние связи урока: пара «откуда → куда»
        if r["bid"] not in seen:
            chosen["inner"].append({"id": r["bid"], "name": f"{r['an']} → {r['bn']}", "type": "topic", "summary": "", "label": r["label"],
                                    "pct": None, "src": "direct", "via": r["aid"], "kind": "sub_link", "dir": None, "lens": None,
                                    "formula": False, "strong": True, "ev": r["reason"] or ""})
    try:
        H = hybrid.get()
        extra = [i for i in H.candidates(nid, 12) if i not in seen][:3]
        if extra:
            ents = {e["id"]: e for e in c.execute("SELECT id, type, name, summary, meta->>'lens' AS lens FROM entities WHERE id = ANY(%s)", (extra,)).fetchall()}
            for i in extra:
                if i in ents:
                    pct = to_pct_safe(H.score(nid, i)["total"])
                    chosen["bridge"].append(item(ents[i], f"məna yaxınlığı {pct}%", "knn", pct, H.evidence(nid, i)))
    except Exception:                                        # noqa: BLE001 — мост — бонус
        pass
    branches = []
    for n, b in enumerate(LESSON_BRANCHES, 1):
        branches.append({"key": b["key"], "n": n, "title": b["title"], "icon": b["icon"], "hint": b["hint"], "c": b["c"], "cl": b["cl"],
                         "items": chosen[b["key"]][:PER_BRANCH * 3]})
    return {"node": {"id": center["id"], "name": center["name"], "type": center["type"], "summary": center["summary"], "meta": meta,
                     "lens": center["lens"]},
            "branches": branches,
            "stats": {"branches": sum(1 for b in branches if b["items"]), "direct": len(rows), "hop2": 0,
                      "semantic": len(chosen["bridge"]), "candidates": len(rows)}}


def to_pct_safe(x: float) -> int:
    return hybrid.to_pct(x)

# ------------------------------------------------------------------------------------------------ главная функция
def compute(node_id: int, per: int = PER_BRANCH, vec=None, exclude: set[int] | None = None) -> dict:
    """Возвращает {node, branches:[{key,n,title,icon,hint,c,cl,items:[{id,name,type,summary,label,pct,src,via,kind,dir}]}], stats}.
    Ветки всегда 8; в каждой минимум один узел (если в базе вообще есть что добирать)."""
    exclude = set(exclude or ())
    with db.pool.connection() as c:
        center = c.execute("SELECT id, type, name, summary, meta, meta->>'lens' AS lens FROM entities WHERE id = %s", (node_id,)).fetchone()
        if not center:
            raise KeyError(node_id)
        if (center["meta"] or {}).get("node_level") in ("main", "sub"):    # курс LTC Lab: веер по структуре урока, а не по старым типам
            return _lesson_fan(c, center)
        direct = _direct(c, node_id)
        hop2 = {i: cd for i, cd in _hop2(c, node_id, direct).items() if i not in direct}
        if vec is None:
            v = _vec_of([node_id]).get(node_id)
            vec = v if v is not None else services.embed_query(f"{center['name']}. {center['summary']}")
        knn = _knn(c, vec, node_id)

    # единый пул кандидатов: прямой слой важнее; для остальных добавляем косинус из k-NN или считаем сами
    pool: dict[int, Cand] = {**knn, **hop2, **direct}
    for i, cd in pool.items():
        if i in knn and cd.sim is None:
            cd.sim = knn[i].sim
    H = hybrid.get()
    for i in exclude | {node_id}:
        pool.pop(i, None)
    extra_ids = [i for i in H.candidates(node_id, 45, exclude=exclude) if i not in pool]
    if extra_ids:                                         # кандидаты из лексического/графового каналов (то, что эмбеддер не увидел)
        with db.pool.connection() as c:
            rows = c.execute("SELECT id, type, name, summary, meta->>'lens' AS lens, (meta ? 'formula') AS fm FROM entities WHERE id = ANY(%s)",
                             (extra_ids,)).fetchall()
        for r in rows:
            pool[r["id"]] = Cand(r["id"], r["type"], r["name"], r["summary"] or "", r["lens"], bool(r["fm"]), src="knn")
    for i, cd in pool.items():                            # единая гибридная оценка вместо чистого косинуса
        sc = H.score(node_id, i)
        cd.sim, cd.strong = sc["total"], sc["strong"]

    for b in BRANCHES:
        for cd in pool.values():
            cd.scores[b["key"]] = _score(b["key"], cd, center["type"])

    chosen: dict[str, list[Cand]] = {b["key"]: [] for b in BRANCHES}
    used: set[int] = set()

    def best(branch: str, min_score: float = .0001, within: list[Cand] | None = None) -> Cand | None:
        pick, top = None, min_score
        for cd in (within if within is not None else pool.values()):
            if cd.id in used:
                continue
            s = cd.scores.get(branch, 0.0)
            if s > top:
                pick, top = cd, s
        return pick

    # 0) «Семантический мост» резервируется первым: иначе остальные ветки разбирают все сильные узлы, и мосту достаются остатки.
    #    Берём только подтверждённых (strong) кандидатов не из прямых соседей: именно они «близки по смыслу, хотя прямой связи нет».
    bridge_first = best("bridge", min_score=.5)
    if bridge_first and bridge_first.strong:
        chosen["bridge"].append(bridge_first); used.add(bridge_first.id)
    # 1) главные узлы. Порядок — от самых «капризных» веток: с наименьшим числом подходящих кандидатов
    order = sorted((b["key"] for b in BRANCHES if b["key"] != "bridge"),
                   key=lambda k: sum(1 for cd in pool.values() if cd.scores[k] > 0))
    for key in order:
        cd = best(key)
        if cd:
            chosen[key].append(cd); used.add(cd.id)
    # 2) мост — из того, что осталось (дальние по смыслу, не соседи)
    cd = None if chosen["bridge"] else best("bridge")
    if cd:
        chosen["bridge"].append(cd); used.add(cd.id)
    # 3) пустые ветки добираются по смыслу: k-NN с фильтром по типу (так ветка есть даже у узла без единой связи)
    for b in BRANCHES:
        key = b["key"]
        if chosen[key]:
            continue
        types = FALLBACK_TYPES[key]
        extra = [(i, s) for i, s in vectorstore.search(np.asarray(vec, dtype=np.float32), 40, types)
                 if i not in used and i != node_id and i not in exclude]
        if not extra and types:                           # в базе нет узлов такого типа — берём ближайшее что есть
            extra = [(i, s) for i, s in vectorstore.search(np.asarray(vec, dtype=np.float32), 40)
                     if i not in used and i != node_id and i not in exclude]
        if extra:
            extra = sorted(((i, H.score(node_id, i)["total"]) for i, _ in extra), key=lambda x: -x[1])
            i, s = extra[0]
            with db.pool.connection() as c:
                r = c.execute("SELECT id, type, name, summary, meta->>'lens' AS lens, (meta ? 'formula') AS fm FROM entities WHERE id=%s", (i,)).fetchone()
            cd = Cand(i, r["type"], r["name"], r["summary"] or "", r["lens"], bool(r["fm"]), src="knn", sim=float(s))
            cd.scores[key] = .01
            chosen[key].append(cd); used.add(i)
    # 4) подветки: по кругу, пока есть достаточно подходящие кандидаты
    for _ in range(max(0, per - 1)):
        for b in BRANCHES:
            key = b["key"]
            if not chosen[key]:
                continue
            cd = best(key, min_score=.45 if key != "bridge" else .3,
                      within=[c for c in pool.values() if c.strong] if key == "bridge" else None)
            if cd:
                chosen[key].append(cd); used.add(cd.id)

    branches = []
    for n, b in enumerate(BRANCHES, 1):
        items = []
        for cd in chosen[b["key"]]:
            label, pct = _label(b["key"], cd)
            items.append({"id": cd.id, "name": cd.name, "type": cd.type, "summary": _first_sentence(cd.summary),
                          "label": label, "pct": pct, "src": cd.src, "via": cd.via, "kind": cd.kind, "dir": cd.dir,
                          "lens": cd.lens, "formula": cd.has_formula, "strong": cd.strong,
                          "ev": H.evidence(node_id, cd.id) if cd.src == "knn" or b["key"] == "bridge" else ""})
        branches.append({"key": b["key"], "n": n, "title": b["title"], "icon": b["icon"], "hint": b["hint"], "c": b["c"], "cl": b["cl"],
                         "items": items})
    filled = sum(1 for b in branches if b["items"])
    return {
        "node": {"id": center["id"], "name": center["name"], "type": center["type"], "summary": center["summary"],
                 "meta": center["meta"] or {}, "lens": center["lens"]},
        "branches": branches,
        "stats": {"branches": filled, "direct": len(direct), "hop2": sum(1 for b in branches for i in b["items"] if i["src"] == "hop2"),
                  "semantic": sum(1 for b in branches for i in b["items"] if i["src"] == "knn"), "candidates": len(pool)},
    }


def compact(fan: dict) -> dict:
    """Лёгкая версия для SSE/истории чата и канваса: без длинных описаний центра."""
    return {"center": {k: fan["node"][k] for k in ("id", "name", "type")},
            "branches": [{"key": b["key"], "n": b["n"], "title": b["title"], "icon": b["icon"], "c": b["c"], "cl": b["cl"],
                          "items": [{k: it[k] for k in ("id", "name", "type", "label", "pct", "src", "ev")} for it in b["items"]]}
                         for b in fan["branches"] if b["items"]],
            "stats": fan["stats"]}


def for_text(text: str, per: int = PER_BRANCH) -> dict | None:
    """Веер вокруг самого подходящего по смыслу узла для произвольного запроса."""
    vec = services.embed_query(text)
    hits = vectorstore.search(vec, 6)
    if not hits:
        return None
    return compute(hits[0][0], per)
