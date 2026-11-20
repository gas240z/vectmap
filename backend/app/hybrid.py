"""Гибридная семантическая близость узлов — работает и без внешнего API эмбеддингов.

Одна оценка близости (0…1) складывается из независимых сигналов:
  emb      косинус эмбеддинга из БД (hash/fastembed — что настроено);
  bm25     косинус BM25-взвешенных векторов по основам слов (название, описание, подробности, факты, пункты, вопрос/ответ);
  ngram    коэффициент Дайса по символьным триграммам (ловит словоформы, опечатки, «градиент» ~ «градиентный»);
  term     пересечение терминов названий (название одного узла встречается в тексте другого);
  formula  пересечение символов/команд формул;
  tag      общий срез (lens) и «вид» (meta.kind);
  graph    Adamic–Adar и Жаккар по общим соседям в графе (ребра «по смыслу» не считаются, чтобы не было петли обратной связи).

Для «Семантического моста» нужно согласие хотя бы двух независимых семейств сигналов (лексика / эмбеддинг / граф-теги),
поэтому случайный шум одного канала на мост не попадает. Для каждой пары собирается человекочитаемое объяснение (evidence).
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

from . import db, services, textutil, vectorstore

W = {"emb": .28, "bm25": .24, "ngram": .08, "term": .12, "formula": .05, "tag": .05, "graph": .18}
K1, B = 1.4, 0.72
SKIP_KINDS = {"semantic"}                         # эти ребра создаёт сам обогатитель — в граф-сигнал не берём
BRIDGE_MIN = 0.26                                 # «точный по смыслу»: общая оценка не ниже
BRIDGE_FAMILIES = 2                               # …и не меньше стольких согласных семейств сигналов

STOP = set("""это как что или для при над под про без все всё его ее её они она оно так там тут уже еще ещё
более менее очень также такой такая такие может можно нужно между через после перед когда если чтобы чем тем
которые который которая которое каждый каждая другие другой свой своих этот эта эти того этой один одна одно
the and for with from that this are is of to in on a an as by or be it its into over per""".split())
STOP |= textutil.STOP


def stem(w: str) -> str:
    return textutil.stem(textutil.fold(w))


def tokens(text: str) -> list[str]:
    """основы слов: русский, английский и азербайджанский (с диакритикой и без неё)."""
    return textutil.tokens(text)


def trigrams(text: str) -> set[str]:
    t = re.sub(r"[^a-zа-я0-9 ]+", " ", textutil.fold(text))
    t = re.sub(r"\s+", " ", t).strip()
    return {t[i:i + 3] for i in range(len(t) - 2)} if len(t) >= 3 else set()


def formula_tokens(m: dict) -> set[str]:
    f = m.get("formula")
    if not isinstance(f, str):
        return set()
    return set(re.findall(r"\\[a-zA-Z]+|[A-Za-z]{2,}|[∑∇∂∫√≈→←σλθμαβγ]", f))


def to_pct(h: float) -> int:
    """Общая оценка → «процент близости» для подписей на дугах."""
    h = max(0.0, min(1.0, float(h)))
    return int(max(1, min(99, round(100 * (h / 0.7) ** 0.85)))) if h > 0 else 1


@dataclass
class Doc:
    id: int
    type: str
    name: str
    tf: Counter
    length: int
    name_st: set
    tri: set
    form: set
    kind: str | None
    lens: str | None
    surface: dict = field(default_factory=dict)     # основа -> как слово выглядит в тексте (для объяснения)


class Index:
    def __init__(self, sig):
        self.sig = sig
        with db.pool.connection() as c:
            rows = c.execute("SELECT id, type, name, summary, meta, embedding::text AS e FROM entities ORDER BY id").fetchall()
            rels = c.execute("SELECT src, dst, kind FROM relations").fetchall()
        self.docs: dict[int, Doc] = {}
        self.tx: dict[int, dict] = {}                      # нормализованные поля для префиксного/подстрочного поиска
        vecs = {}
        for r in rows:
            m = r["meta"] or {}
            facts = " ".join(str(v) for kv in (m.get("facts") or []) for v in (kv if isinstance(kv, (list, tuple)) else [kv]))
            body = " ".join(str(x) for x in (r["summary"], m.get("details", ""), facts, " ".join(m.get("points") or []),
                                             m.get("question", ""), m.get("answer", ""), " ".join(m.get("keywords") or []),
                                             m.get("topics", "")))
            name_tok = tokens(r["name"])
            tf = Counter(tokens(body))
            for t in name_tok:
                tf[t] += 3                                       # слова названия весят втрое
            surface = textutil.surface_map(f"{r['name']} {body}")
            full = " ".join(str(x) for x in (m.get("source_text"), m.get("content"), m.get("topics"), body) if x)
            self.tx[r["id"]] = {"name": textutil.fold(r["name"]), "sum": textutil.fold(r["summary"] or ""),
                                "body": textutil.fold(full[:60000]), "lkey": m.get("lesson_key"), "level": m.get("node_level"),
                                "title": m.get("title")}
            self.docs[r["id"]] = Doc(r["id"], r["type"], r["name"], tf, sum(tf.values()), set(name_tok),
                                     trigrams(f"{r['name']} {r['summary'] or ''}"[:420]), formula_tokens(m),
                                     (m.get("kind") if isinstance(m.get("kind"), str) else None), m.get("lens"), surface)
            if r["e"]:
                vecs[r["id"]] = np.asarray(vectorstore.parse_vec(r["e"]), dtype=np.float32)
        n = max(1, len(self.docs))
        df = Counter(t for d in self.docs.values() for t in d.tf)
        self.idf = {t: math.log(1 + (n - c + .5) / (c + .5)) for t, c in df.items()}
        self.avg = sum(d.length for d in self.docs.values()) / n or 1.0
        self.vec: dict[int, np.ndarray] = {}
        for i, v in vecs.items():
            nv = float(np.linalg.norm(v)) or 1.0
            self.vec[i] = v / nv
        self.w: dict[int, dict[str, float]] = {i: self._bm25(d) for i, d in self.docs.items()}
        self.norm = {i: math.sqrt(sum(x * x for x in w.values())) or 1.0 for i, w in self.w.items()}
        self.post: dict[str, list[int]] = defaultdict(list)
        for i, w in self.w.items():
            for t in w:
                self.post[t].append(i)
        self.nb: dict[int, set[int]] = defaultdict(set)
        for r in rels:
            if r["kind"] in SKIP_KINDS:
                continue
            self.nb[r["src"]].add(r["dst"]); self.nb[r["dst"]].add(r["src"])
        self.floor = max(0.05, min(0.6, services.min_similarity()))
        self.lesson_of: dict[str, str] = {}                # lesson_key -> название урока (для подузлов/заметок)
        for i, t in self.tx.items():
            if t["lkey"] and t["level"] in (None, "main") and self.docs[i].type == "lesson":
                self.lesson_of[t["lkey"]] = self.docs[i].name

    def _bm25(self, d: Doc) -> dict[str, float]:
        out = {}
        for t, f in d.tf.items():
            out[t] = self.idf.get(t, 0.0) * f * (K1 + 1) / (f + K1 * (1 - B + B * d.length / self.avg))
        return out

    # -------------------------------------------------------------------------------------------- признаки пары
    def features(self, a: int, b: int) -> dict[str, float]:
        da, db_ = self.docs.get(a), self.docs.get(b)
        if not da or not db_:
            return {k: 0.0 for k in W}
        va, vb = self.vec.get(a), self.vec.get(b)
        emb = 0.0
        if va is not None and vb is not None:
            emb = max(0.0, min(1.0, (float(va @ vb) - self.floor) / max(0.2, 0.85 - self.floor)))
        wa, wb = self.w[a], self.w[b]
        if len(wa) > len(wb):
            wa, wb = wb, wa
        dot = sum(x * wb.get(t, 0.0) for t, x in wa.items())
        bm = min(1.0, dot / (self.norm[a] * self.norm[b]) / 0.45)
        tri = 0.0
        if da.tri and db_.tri:
            tri = min(1.0, 2 * len(da.tri & db_.tri) / (len(da.tri) + len(db_.tri)) / 0.4)
        term = 0.0
        if da.name_st and db_.name_st:
            inter = da.name_st & db_.name_st
            jac = len(inter) / len(da.name_st | db_.name_st)
            ca = len(da.name_st & set(db_.tf)) / len(da.name_st)           # слова названия A встречаются в тексте B
            cb = len(db_.name_st & set(da.tf)) / len(db_.name_st)
            term = min(1.0, max(jac * 1.4, .75 * max(ca, cb) if min(len(da.name_st), len(db_.name_st)) >= 1 else 0.0))
        form = 0.0
        if da.form and db_.form:
            form = min(1.0, len(da.form & db_.form) / len(da.form | db_.form) * 2.5)
        tag = (.5 if da.lens and da.lens == db_.lens else 0.0) + (.5 if da.kind and da.kind == db_.kind else 0.0)
        na, nb = self.nb.get(a, set()), self.nb.get(b, set())
        common = (na & nb) - {a, b}
        aa = sum(1.0 / math.log(len(self.nb.get(z, ())) + 1.5) for z in common)
        jac = len(common) / len(na | nb) if (na or nb) else 0.0
        graph = min(1.0, .6 * min(1.0, aa / 1.2) + .4 * min(1.0, jac * 3))
        return {"emb": emb, "bm25": bm, "ngram": tri, "term": term, "formula": form, "tag": tag, "graph": graph}

    def score(self, a: int, b: int) -> dict:
        f = self.features(a, b)
        total = sum(W[k] * v for k, v in f.items())
        fam = sum([f["emb"] >= .25, max(f["bm25"], f["term"], f["ngram"]) >= .3, max(f["graph"], f["tag"], f["formula"]) >= .25])
        return {"total": round(total, 4), "f": f, "families": fam,
                "strong": total >= BRIDGE_MIN and fam >= BRIDGE_FAMILIES}

    # -------------------------------------------------------------------------------------------- кандидаты и объяснение
    def candidates(self, a: int, n: int = 40, exclude: set[int] | None = None) -> list[int]:
        """Кандидаты из трёх независимых каналов (лексика по инвертированному индексу, эмбеддинг, 2-й шаг по графу),
        затем точное ранжирование гибридной оценкой."""
        exclude = (exclude or set()) | {a}
        pool: set[int] = set()
        wa = self.w.get(a, {})
        for t, _ in sorted(wa.items(), key=lambda kv: -kv[1])[:14]:
            if len(self.post[t]) <= max(40, len(self.docs) // 6):          # слишком частые термины кандидатов не дают
                pool.update(self.post[t])
        va = self.vec.get(a)
        if va is not None and self.vec:
            ids = list(self.vec)
            mat = np.stack([self.vec[i] for i in ids])
            order = np.argsort(-(mat @ va))[:60]
            pool.update(ids[i] for i in order)
        for z in self.nb.get(a, ()):
            if len(self.nb.get(z, ())) <= 60:
                pool.update(self.nb[z])
        pool -= exclude
        ranked = sorted(pool, key=lambda i: -self.score(a, i)["total"])
        return ranked[:n]

    def lexical(self, q: str, k: int = 10, types: set[str] | None = None) -> list[tuple[int, float]]:
        """Лексический поиск по BM25-индексу (понимает азербайджанские формы и ввод без диакритики): [(id, 0..1)]."""
        qt = [t for t in tokens(q)]
        if not qt:
            return []
        acc: dict[int, float] = defaultdict(float)
        for t in set(qt):
            for i in self.post.get(t, ()):
                acc[i] += self.w[i].get(t, 0.0)
        if not acc:
            return []
        scored = []
        for i, v in acc.items():
            d = self.docs[i]
            if types and d.type not in types:
                continue
            cover = len({t for t in set(qt) if t in self.w[i]}) / len(set(qt))     # доля слов запроса, найденных в документе
            name_hit = len(d.name_st & set(qt)) / max(1, len(set(qt)))
            scored.append((i, v * (0.5 + 0.5 * cover) * (1.0 + 0.6 * name_hit)))
        if not scored:
            return []
        top = max(v for _, v in scored) or 1.0
        scored.sort(key=lambda x: -x[1])
        return [(i, round(min(1.0, v / top) * 0.95, 4)) for i, v in scored[:k]]

    def text_search(self, q: str, k: int = 50, types: set[str] | None = None) -> list[tuple[int, float, str]]:
        """Прямой префиксный/подстрочный поиск без регистра и диакритики (ə→e, ı→i, ö→o, ü→u, ğ→g, ş→s, ç→c).
        Баллы: 0.98 — начало названия или любого слова названия; 0.85 — подстрока в названии; 0.70 — в описании/тексте/примечаниях.
        Возвращает [(id, балл, где_найдено)]. Не зависит от порога векторного сходства."""
        qf = " ".join(textutil.fold(q).split())
        if len(qf) < 2:
            return []
        words = qf.split()
        out: list[tuple[int, float, str]] = []
        for i, t in self.tx.items():
            d = self.docs[i]
            if types and d.type not in types:
                continue
            name, nw = t["name"], re.split(r"[^a-zа-я0-9+#_]+", t["name"])
            nw = [w for w in nw if w]
            if name.startswith(qf) or any(w.startswith(qf) for w in nw) or (len(words) > 1 and all(any(w.startswith(x) for w in nw) for x in words)):
                s, where = 0.98, "name"
            elif qf in name or all(x in name for x in words):
                s, where = 0.85, "name"
            elif qf in t["sum"]:
                s, where = 0.72, "summary"
            elif qf in t["body"] or all(x in t["body"] for x in words):
                s, where = 0.70, "text"
            else:
                continue
            if t["level"] == "main" or d.type == "lesson":
                s += 0.01                                   # при равенстве урок выше подтемы
            out.append((i, round(min(s, 0.99), 4), where))
        out.sort(key=lambda x: (-x[1], len(self.tx[x[0]]["name"])))
        return out[:k]

    def evidence(self, a: int, b: int) -> str:
        da, db_ = self.docs.get(a), self.docs.get(b)
        if not da or not db_:
            return ""
        parts = []
        shared = sorted(set(da.tf) & set(db_.tf), key=lambda t: -self.idf.get(t, 0) * min(da.tf[t], db_.tf[t]))[:3]
        if shared:
            parts.append("ortaq terminlər: " + ", ".join(db_.surface.get(t) or da.surface.get(t) or t for t in shared))
        common = (self.nb.get(a, set()) & self.nb.get(b, set())) - {a, b}
        if common:
            names = [self.docs[z].name for z in sorted(common, key=lambda z: len(self.nb.get(z, ())))[:2] if z in self.docs]
            parts.append(f"ortaq qonşular: {len(common)}" + (f" ({', '.join(names)})" if names else ""))
        if da.form & db_.form:
            parts.append("oxşar düsturlar")
        if da.lens and da.lens == db_.lens:
            parts.append("eyni kəsik")
        return "; ".join(parts)


_lock = threading.Lock()
_cache: dict = {"sig": None, "idx": None}


def _sig():
    with db.pool.connection() as c:
        r = c.execute("SELECT (SELECT count(*) FROM entities) AS e, (SELECT coalesce(max(id),0) FROM entities) AS m, "
                      "(SELECT count(*) FROM relations WHERE kind <> 'semantic') AS r").fetchone()
    return (r["e"], r["m"], r["r"], db.kv_get("content_rev"))


def get() -> Index:
    """Индекс строится один раз и пересоздаётся, когда меняется состав узлов/связей (живая вставка узла из чата тоже учитывается)."""
    s = _sig()
    with _lock:
        if _cache["sig"] != s:
            _cache["idx"] = Index(s)
            _cache["sig"] = s
        return _cache["idx"]


def invalidate() -> None:
    with _lock:
        _cache["sig"] = None
