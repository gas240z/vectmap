"""Тексты курса: азербайджанский + английский + русский.

Общие функции для эмбеддера, гибридного поиска и Notion-загрузчика:
  fold()    — нормализация регистра и диакритики (ə→e, ı→i, ö→o, ü→u, ğ→g, ş→s, ç→c, ё→е), чтобы «Dəyişənlər» == «deyisenler»;
  stem()    — грубая основа слова (азербайджанские падежные/множественные окончания, русские окончания);
  words()   — слова текста после fold();
  keywords()— ключевые термины по TF-IDF/BM25-весам.
"""
from __future__ import annotations

import math
import re
from collections import Counter

_AZ = str.maketrans({"ə": "e", "Ə": "e", "ı": "i", "İ": "i", "I": "i", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u",
                     "ğ": "g", "Ğ": "g", "ş": "s", "Ş": "s", "ç": "c", "Ç": "c", "ё": "е", "Ё": "е"})


def fold(text: str) -> str:
    """нижний регистр без диакритики азербайджанского; «İ» не превращается в «i̇»."""
    return (text or "").translate(_AZ).casefold().replace("̇", "")


WORD_RE = re.compile(r"[a-zа-я0-9][a-zа-я0-9+#_]*")

STOP = set("""
и в во на с со по из у к о об а но это что как для за от до не же или то при над под про без все всё его ее её они она оно так там тут
уже еще ещё более менее очень также такой такая такие может можно нужно между через после перед когда если чтобы чем тем которые который
которая которое каждый каждая другие другой свой своих этот эта эти того этой один одна одно есть быть будет были был была были
the and for with from that this are is of to in on a an as by or be it its into over per you your can will not but all any
ve bu bir ile ucun de da ki o her cox daha olan olur olaraq kimi ise ya yaxud ancaq lakin amma hem ne necə nece niye hansi hansı
lar ler sonra evvel once indi artiq bele elece yani yeni var yox idi imis olunur edir edilir etmek etmek olmaq olmasi
""".split())

# азербайджанские суффиксы (после fold), от длинных к коротким
_AZ_SUF = sorted("""
lerinden larindan lerinin larinin lerinde larinda lerine larina lerini larini lerden lardan lerde larda lerin larin leri lari
ler lar nin nun den dan de da in un si su ni ne na ya ye ci cu li lu siz suz liq luq lik luk e a i u
""".split(), key=len, reverse=True)
_RU_SUF = re.compile(r"(ами|ями|ого|его|ому|ему|ыми|ими|ов|ев|ей|ом|ем|ам|ям|ах|ях|ая|яя|ое|ее|ые|ие|ый|ий|ой|ть|ся|ет|ют|ут|ит|ат|ят|а|я|у|ю|ы|и|е|о|ь)$")
_EN_SUF = re.compile(r"(ing|ed|es|s)$")


def stem(w: str) -> str:
    """w — уже fold()-нное слово. Азербайджанский: срезаем одно (самое длинное) окончание и берём первые 6 букв —
    «dəyişənlər», «dəyişəni», «dəyişənə», «dəyişəndə» дают одну основу."""
    if re.search(r"[а-я]", w):
        if len(w) > 4:
            w = _RU_SUF.sub("", w)
        return w[:7]
    if w.isdigit() or len(w) <= 3:
        return w
    cut = False
    for suf in _AZ_SUF:
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            w, cut = w[: -len(suf)], True
            break
    if not cut and len(w) > 5:
        w = _EN_SUF.sub("", w)
    return w[:6]


def words(text: str) -> list[str]:
    return WORD_RE.findall(fold(text))


def tokens(text: str, min_len: int = 3) -> list[str]:
    """основы слов без стоп-слов и чисел."""
    return [stem(w) for w in words(text) if len(w) >= min_len and w not in STOP and not w.isdigit()]


def surface_map(text: str) -> dict[str, str]:
    """основа -> как слово выглядит в исходном тексте (для объяснений «общие термины»)."""
    out: dict[str, str] = {}
    for w in re.findall(r"[\w+#]+", (text or ""), flags=re.UNICODE):
        f = fold(w)
        if len(f) >= 3 and f not in STOP and not f.isdigit():
            out.setdefault(stem(f), w.strip("_"))
    return out


def keywords(texts: list[str], k: int = 12) -> list[list[tuple[str, float]]]:
    """Для списка текстов — топ-k терминов каждого по BM25/TF-IDF среди этого же набора."""
    docs = [Counter(tokens(t)) for t in texts]
    n = max(1, len(docs))
    df = Counter(t for d in docs for t in d)
    avg = sum(sum(d.values()) for d in docs) / n or 1.0
    out = []
    for d in docs:
        ln = sum(d.values()) or 1
        sc = {}
        for t, f in d.items():
            idf = math.log(1 + (n - df[t] + .5) / (df[t] + .5))
            sc[t] = idf * f * 2.4 / (f + 1.4 * (0.28 + 0.72 * ln / avg))
        out.append(sorted(sc.items(), key=lambda kv: -kv[1])[:k])
    return out


def first_sentences(text: str, max_chars: int = 320) -> str:
    t = " ".join((text or "").split())
    if len(t) <= max_chars:
        return t
    cut = t[:max_chars]
    m = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[: m + 1] if m > max_chars * 0.5 else cut.rsplit(" ", 1)[0] + "…").strip()
