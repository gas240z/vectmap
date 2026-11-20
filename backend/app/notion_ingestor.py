"""Загрузчик уроков из Notion: урок → Главный узел (node_level=main) → Подноды (node_level=sub) → связи.

Работает в двух режимах:
  * offline  — детерминированный парсер структуры + семантика (BM25 по основам слов, эмбеддинги, гибридная близость из hybrid.py).
               Никакого внешнего API не нужно, понимает азербайджанский (ə ö ü ğ ş ç ı), английский и русский;
  * llm      — если в окружении есть ключ (ANTHROPIC_API_KEY / OPENAI_API_KEY) и стоит langchain, поверх офлайн-разбора
               ИИ пишет краткие описания разделов и объясняет связи. Любой сбой LLM → тихо остаётся offline.

Этапы одного урока (ingest_lesson):
  A. Разбор: заголовки (#, ##, ###, «1. Dəyişənlər — …», «Вопрос?», **жирная строка**), блоки кода, определения → Main + Sub-nodes,
     эмбеддинги и ключевые термины (BM25) для каждого узла;
  B. Внутри урока: Main → Sub («содержит тему»), Sub → Sub («используется в»: термины раздела i встречаются в разделе j);
  C. Между уроками: последовательность курса (#1 → #2 …), смысловые мосты Sub ↔ Sub других уроков (гибридная оценка + общие термины),
     обобщённая связь Main ↔ Main для несмежных уроков.

Входы: одиночный текст (copy-paste из Notion), файлы .md/.txt/.html/.csv и .zip (Export → Markdown & CSV; вложенные zip тоже).
"""
from __future__ import annotations

import contextvars
import csv
import html as htmllib
import io
import json
import logging
import re
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

from . import db, services, textutil, vectorstore
from .config import settings
from .embeddings import get_embedder

log = logging.getLogger("vectmap.notion")

MONTHS = ["1st month", "2nd Month", "3rd Month", "4th month", "5th month"]
LESSON_TYPES = ("Main", "Mentor")
LENS_BY_TYPE = {"Main": "Main Lessons", "Mentor": "Mentor Lessons"}

MAX_SOURCE = 80_000            # символов исходного текста урока в meta
MAX_SUBS = 24                  # защита от «взрыва»: больше поднод на урок не создаём (хвост склеивается)
MAX_CONCEPTS = 6               # ключевых понятий-поднод на урок (только в слабо структурированных уроках)
CROSS_PER_SUB = 2              # меж-урочных связей на одну поднод
CROSS_PER_LESSON = 12          # …и на один загружаемый урок
CROSS_MIN = 0.22               # минимальная гибридная оценка моста (если нет общих терминов названия)
INTERNAL_PER_SUB = 2

# ============================================================================================================ модели
def theme_from_topics(topics: str) -> str:
    """«Python-a Giriş: Dəyişənlər, …» → «Python-a Giriş» (iki nöqtədən əvvəlki hissə)."""
    t = (topics or "").strip()
    return t.split(":", 1)[0].strip()[:80] if ":" in t else ""


@dataclass
class LessonDoc:
    title: str = ""                      # «#1 Lesson»
    number: int | None = None
    month: str = ""
    ltype: str = "Main"
    date: str = ""
    date_iso: str = ""
    url: str = ""
    topics: str = ""
    theme: str = ""                      # «Mövzu» — ayın daxilində qrup (4–5 mövzu / ay)
    body: str = ""
    source: str = ""                     # имя файла
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        if self.number is not None:
            return f"{self.ltype.lower()}-{self.number}"
        slug = re.sub(r"[^a-z0-9]+", "-", textutil.fold(self.title)).strip("-") or "lesson"
        return f"{self.ltype.lower()}-{slug}-{(self.month or 'm0')[:1]}"

    @property
    def short(self) -> str:
        """«#1 Lesson» — короткая подпись для связей."""
        return self.title.strip() or (f"#{self.number} Lesson" if self.number is not None else "Lesson")

    @property
    def name(self) -> str:
        """Название главного узла: «#1 Lesson — Python-a Giriş: Dəyişənlər, Input/Output və Sadə Məntiq»."""
        t = self.short
        if self.topics and self.topics.strip().casefold() not in t.casefold():
            return f"{t} — {self.topics.strip()}"[:200]
        return t[:200]

    @property
    def label(self) -> str:
        """Подпись на сфере: «#1 Lesson · Python-a Giriş»."""
        head = re.split(r"[:,;(]", self.topics.strip(), 1)[0].strip() if self.topics else ""
        if len(head) > 26:
            head = head[:25].rstrip() + "…"
        return f"{self.short} · {head}" if head else self.short


@dataclass
class Section:
    title: str
    level: int = 2
    lines: list[str] = field(default_factory=list)
    kind: str = "section"                # section | concept

    @property
    def content(self) -> str:
        return "\n".join(self.lines).strip()


# ============================================================================================================ свойства Notion
PROP_KEYS = {
    "lesson type": "ltype", "type": "ltype", "тип": "ltype", "тип урока": "ltype",
    "month": "month", "месяц": "month", "ay": "month",
    "date": "date", "дата": "date", "tarix": "date",
    "topics": "topics", "topic": "topics", "темы": "topics", "mövzular": "topics",
    "theme": "theme", "тема": "theme", "mövzu": "theme", "movzu": "theme",
    "link": "url", "url": "url", "youtube": "url", "ссылка": "url", "video": "url",
    "files & media": None, "files and media": None, "link 1": None, "link 2": None, "properties": None, "calendar": None,
    "created": None, "last edited": None, "tags": None,
}
_PROP_LINE = re.compile(r"^\s*(?:[-*]\s*)?\**([^:：\n]{2,24}?)\**\s*[:：]\s*(.*?)\s*$")


def _norm_key(k: str) -> str:
    return re.sub(r"\s+", " ", k.strip().strip("*_").casefold())


def parse_date(s: str) -> tuple[str, str]:
    """('07/07/2026', '2026-07-07'); неразобранное возвращается как есть без ISO."""
    s = (s or "").strip()
    if not s:
        return "", ""
    t = re.sub(r"\s*(→|—|-)\s*.*$", "", s) if re.search(r"\d\s*→", s) else s
    fmts = ["%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d"]
    m = re.match(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{4})$", t)
    if m and int(m.group(1)) > 12:                    # 25/07/2026 — день первым
        fmts = ["%d/%m/%Y", "%d.%m.%Y"] + fmts
    for f in fmts:
        try:
            d = datetime.strptime(t, f)
            return d.strftime("%d/%m/%Y"), d.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s, ""


def norm_month(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    for m in MONTHS:
        if s.casefold() == m.casefold():
            return m
    d = re.search(r"\d", s)
    if d and 1 <= int(d.group()) <= len(MONTHS):
        return MONTHS[int(d.group()) - 1]
    return s


def norm_ltype(s: str) -> str:
    return "Mentor" if "mentor" in textutil.fold(s or "") else "Main"


def norm_url(s: str) -> str:
    s = (s or "").strip()
    m = re.search(r"(https?://\S+|(?:www\.)?(?:youtu\.be|youtube\.com)/\S+)", s)
    if not m:
        return ""
    u = m.group(1).rstrip(").,;]")
    return u if u.startswith("http") else "https://" + u


def lesson_number(title: str) -> int | None:
    m = re.search(r"#\s*(\d+)", title) or re.search(r"(\d+)\s*(?:-?(?:ci|cu|cü|cı|st|nd|rd|th))?\s*(?:lesson|dərs|ders|урок)", title, re.I) \
        or re.search(r"(?:lesson|dərs|ders|урок)\s*#?\s*(\d+)", title, re.I)
    return int(m.group(1)) if m else None


def _strip_title_md(t: str) -> str:
    return t.strip()


def parse_notion_text(text: str, source: str = "", **over) -> LessonDoc:
    """Текст страницы Notion (экспорт .md/.txt или копия со страницы) → LessonDoc. over — значения из формы (имеют приоритет)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    lines = text.split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    title = ""
    if i < len(lines) and re.match(r"^#\s+\S", lines[i]):          # «# #1 Lesson»
        title = lines[i][2:].strip()
        i += 1
    elif i < len(lines) and len(lines[i].strip()) <= 80 and re.search(r"(lesson|dərs|ders|урок|mentor)", lines[i], re.I) and not title:
        title = lines[i].strip()                                   # копия со страницы: первая строка — заголовок
        i += 1
    props: dict[str, str] = {}
    j = i
    seen = 0
    while j < len(lines) and j < i + 40:                            # блок свойств в шапке
        ln = lines[j].strip()
        if not ln:
            if seen and j + 1 < len(lines) and not _is_prop_start(lines[j + 1]):
                break
            j += 1
            continue
        m = _PROP_LINE.match(ln)
        if m and _norm_key(m.group(1)) in PROP_KEYS:
            key = PROP_KEYS[_norm_key(m.group(1))]
            if key and m.group(2) and key not in props:
                props[key] = m.group(2).strip()
            seen += 1
            j += 1
            continue
        bare = _norm_key(ln)
        if bare in PROP_KEYS:                                       # «Month\n1st month» (копия страницы построчно)
            key = PROP_KEYS[bare]
            k = j + 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            mk = _PROP_LINE.match(lines[k].strip() or "x") if k < len(lines) else None
            if k < len(lines) and _norm_key(lines[k]) not in PROP_KEYS and not (mk and _norm_key(mk.group(1)) in PROP_KEYS):
                if key and key not in props:
                    props[key] = lines[k].strip()
                j = k + 1
            else:
                j += 1
            seen += 1
            continue
        break
    body = "\n".join(lines[j:]).strip()
    d = LessonDoc(title=_strip_title_md(title), body=body, source=source)
    d.ltype = norm_ltype(over.get("ltype") or props.get("ltype") or "")
    d.month = norm_month(over.get("month") or props.get("month") or "")
    d.date, d.date_iso = parse_date(over.get("date") or props.get("date") or "")
    d.topics = (over.get("topics") or props.get("topics") or "").strip()
    d.theme = (over.get("theme") or props.get("theme") or "").strip()[:80] or theme_from_topics(d.topics)
    d.url = norm_url(over.get("url") or props.get("url") or "")
    if over.get("title"):
        d.title = over["title"].strip()
    if not d.title:
        d.title = re.sub(r"\s+[0-9a-f]{20,}\.(md|txt|html?)$", "", source.rsplit("/", 1)[-1]).rsplit(".", 1)[0].strip() or "Lesson"
    d.number = over.get("number") if over.get("number") is not None else lesson_number(d.title)
    if d.number is None and source:
        d.number = lesson_number(source.rsplit("/", 1)[-1])
    return d


def _is_prop_start(line: str) -> bool:
    m = _PROP_LINE.match(line.strip())
    return bool(m and _norm_key(m.group(1)) in PROP_KEYS) or _norm_key(line) in PROP_KEYS


# ------------------------------------------------------------------------------------------------ HTML → markdown
class _Html2Md(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.buf: list[str] = []
        self.pre = False
        self.props = False
        self.cells: list[str] = []
        self.cell_buf: list[str] | None = None
        self.skip = 0
        self.li = 0

    def _flush(self, prefix=""):
        t = "".join(self.buf).strip()
        self.buf = []
        if t:
            self.out.append(prefix + t)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "p", "div", "ul", "ol", "br", "tr"):
            if self.cell_buf is None:
                self._flush()
        elif tag == "li":
            self._flush()
            self.li += 1
        elif tag == "pre":
            self._flush()
            self.pre = True
            self.out.append("```")
        elif tag == "table" and "properties" in (a.get("class") or ""):
            self._flush()
            self.props = True
        elif tag in ("th", "td"):
            self.cell_buf = []
        if tag in ("strong", "b") and not self.pre and self.cell_buf is None:
            self.buf.append("**")
        if tag == "code" and not self.pre and self.cell_buf is None:
            self.buf.append("`")
        self._cur = tag

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("h1", "h2", "h3", "h4"):
            self._flush("#" * int(tag[1]) + " ")
        elif tag in ("p", "div"):
            if self.cell_buf is None:
                self._flush()
        elif tag == "li":
            self._flush("- ")
            self.li = max(0, self.li - 1)
        elif tag == "pre":
            self._flush()
            self.out.append("```")
            self.pre = False
        elif tag in ("th", "td"):
            self.cells.append(" ".join("".join(self.cell_buf or []).split()))
            self.cell_buf = None
        elif tag == "tr":
            if self.props and len(self.cells) >= 2:
                self.out.append(f"{self.cells[0]}: {self.cells[1]}")
            self.cells = []
        elif tag == "table":
            self.props = False
            self.out.append("")
        if tag in ("strong", "b") and not self.pre and self.cell_buf is None:
            self.buf.append("**")
        if tag == "code" and not self.pre and self.cell_buf is None:
            self.buf.append("`")

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell_buf is not None:
            self.cell_buf.append(data)
        elif self.pre:
            self.out.append(data.rstrip("\n"))
        else:
            self.buf.append(data)

    def result(self) -> str:
        self._flush()
        return "\n".join(self.out)


def html_to_md(src: str) -> str:
    p = _Html2Md()
    p.feed(src)
    t = p.result()
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t


# ------------------------------------------------------------------------------------------------ файлы и архивы
TEXT_EXT = (".md", ".markdown", ".txt", ".html", ".htm")


def _decode(b: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1251", "cp1254", "latin-1"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return b.decode("utf-8", "replace")


def _walk_zip(data: bytes, prefix: str, out: list[tuple[str, bytes]], depth: int = 0) -> None:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"«{prefix or 'zip'}» arxivi zədəlidir və ya .zip deyil") from e
    total = 0
    for info in z.infolist():
        if info.is_dir() or "__MACOSX" in info.filename or info.filename.rsplit("/", 1)[-1].startswith("."):
            continue
        total += info.file_size
        if total > 300 * 1024 * 1024 or info.file_size > 60 * 1024 * 1024:      # защита от zip-бомб
            raise ValueError("Arxiv çox böyükdür (açıldıqdan sonra limit 300 MB)")
        name = f"{prefix}{info.filename}"
        raw = z.read(info)
        if info.filename.lower().endswith(".zip") and depth < 2:                  # Notion кладёт «ExportBlock-…-Part-1.zip» внутрь
            _walk_zip(raw, name + "/", out, depth + 1)
        else:
            out.append((name, raw))


def docs_from_files(files: list[dict]) -> tuple[list[LessonDoc], list[dict]]:
    """files: [{name, text? | b64?}] → (уроки, пропущенные [{name, reason}])."""
    import base64
    raw: list[tuple[str, bytes]] = []
    skipped: list[dict] = []
    for f in files:
        name = str(f.get("name") or "file")
        try:
            data = base64.b64decode(f["b64"]) if f.get("b64") else str(f.get("text") or "").encode("utf-8")
            if name.lower().endswith(".zip") or (data[:4] == b"PK\x03\x04" and not name.lower().endswith(TEXT_EXT)):
                _walk_zip(data, "", raw)
            else:
                raw.append((name, data))
        except ValueError as e:
            skipped.append({"name": name, "reason": str(e)})
    docs: list[LessonDoc] = []
    csv_rows: list[dict] = []
    for name, data in raw:
        low = name.lower()
        if low.endswith(".csv"):
            try:
                csv_rows += list(csv.DictReader(io.StringIO(_decode(data))))
            except csv.Error:
                skipped.append({"name": name, "reason": "csv təhlil olunmadı"})
            continue
        if not low.endswith(TEXT_EXT):
            if not low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".mp4")):
                skipped.append({"name": name, "reason": "dəstəklənməyən format"})
            continue
        text = _decode(data)
        if low.endswith((".html", ".htm")):
            text = html_to_md(text)
        d = parse_notion_text(text, source=name)
        if not d.title and not d.body.strip():
            skipped.append({"name": name, "reason": "boş fayl"})
            continue
        docs.append(d)
    # свойства из CSV-выгрузки базы: дополняют md-страницы и создают уроки, у которых нет файла
    by_title = {textutil.fold(d.title): d for d in docs}
    for row in csv_rows:
        row = {_norm_key(k or ""): (v or "").strip() for k, v in row.items()}
        title = row.get("name") or row.get("title") or row.get("название") or ""
        if not title:
            continue
        d = by_title.get(textutil.fold(title))
        isnew = d is None
        if isnew:
            d = LessonDoc(title=title, source="csv")
            d.number = lesson_number(title)
        if not d.month and row.get("month"):
            d.month = norm_month(row["month"])
        if not d.date and row.get("date"):
            d.date, d.date_iso = parse_date(row["date"])
        if not d.topics and row.get("topics"):
            d.topics = row["topics"]
        if not d.url and row.get("link"):
            d.url = norm_url(row["link"])
        if row.get("lesson type"):
            d.ltype = norm_ltype(row["lesson type"])
        if isnew:
            docs.append(d)
    uniq: dict[str, LessonDoc] = {}
    for d in docs:                                                  # одинаковые уроки — берём более полный
        k = d.key
        if k not in uniq or len(d.body) > len(uniq[k].body):
            uniq[k] = d
    return sorted(uniq.values(), key=_order), skipped


def _order(d: LessonDoc):
    mi = MONTHS.index(d.month) if d.month in MONTHS else 99
    return (d.ltype != "Main", mi, d.number if d.number is not None else 9999, d.title)


# ============================================================================================================ этап А: разбор урока
_MD_HEAD = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BOLD_LINE = re.compile(r"^\s*\*\*([^*].{1,100}?)\*\*\s*:?\s*$")
_NUMBERED = re.compile(r"^\s*(\d{1,2})[.)]\s+\S")
_BULLET = re.compile(r"^\s*([-*•▪◦])\s+(.*)$")
_DEF_BOLD = re.compile(r"^\s*(?:[-*•]\s*)?\*\*(.{2,60}?)\*\*\s*[—–:\-]+\s*(.{8,})$")
_DEF_CODE = re.compile(r"^\s*(?:[-*•]\s*)?`([^`]{1,40})`\s*[—–:\-]+\s*(.{8,})$")
_OVERVIEW = re.compile(r"(haqq[ıi]nda|about|overview|intro|giriş|giris|введение|о чём|о чем|məqsəd|nə haqq)", re.I)

# Разделы урока, которые НЕ становятся узлами сферы (текст остаётся в полном тексте урока и в окне чтения):
# домашнее задание, итоги/повторение, «Bu dərs nə haqqındadır?». Лишние ноды — только шум; нужное добавляется вручную.
_NOISE_TITLE = re.compile(
    r"^(?:ev tapsirigi\w*|ev isi|tapsiriq(?:lar)?|praktiki tapsiriq(?:lar)?|mesqler?|homework|assignment|exercises?|"
    r"hamisini birlikde\b.*|birlikde (?:isledek|isle)\b.*|yekun|xulase|netice(?:ler)?|recap|summary|conclusion|"
    r"домашн\w*(?: задани\w*)?|задани\w*|итог\w*|резюме|вывод\w*)\s*[:?!.]*$")
_OVERVIEW_DROP = re.compile(r"(nə haqq|haqq[ıi]ndad[ıi]r\??$|^about\b|overview|о чём|о чем)", re.I)


def _is_noise(title: str) -> bool:
    t = re.sub(r"^\s*\d{1,2}[.)]\s*", "", textutil.fold(title or "")).strip()
    return bool(t) and bool(_NOISE_TITLE.match(t))


_GENERIC = {textutil.stem(textutil.fold(w)) for w in (
    "dərs dərsin nə haqqında haqqındadır giriş ümumi məqsəd nəticə xülasə qısa sadə nümunə tapşırıq overview summary intro "
    "introduction about lesson topic part basics example examples task homework урок тема раздел пример задание "
    "bunlar hər bir çox daha əsas əsasları nədir necə niyə hansı").split()}


PY_WORDS = set("int float str bool list tuple dict set range print input type len append remove sort for while if else elif break continue "
               "def return import class try except lambda zip map filter sum min max open".split())


def clean_title(t: str) -> str:
    t = re.sub(r"[*_`]+", "", t).strip().rstrip(":").strip()
    return re.sub(r"\s+", " ", t)[:140]


def strip_md(text: str) -> str:
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•▪◦]\s+", "", t, flags=re.M)
    t = re.sub(r"[*_`>|]+", "", t)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n{2,}", "\n", t)).strip()


def _plain_heading(lines: list[str], i: int, mask: list[bool]) -> bool:
    """Заголовок без разметки (копия со страницы Notion): «1. Dəyişənlər — …», «Bu dərs nə haqqındadır?», короткая строка перед абзацем."""
    t = lines[i].strip()
    if mask[i] or not t or len(t) < 3 or len(t) > 110 or t[0] in "-*•▪◦>|`#" or re.match(r"^(def|for|if|while|print|import|class|return)\b", t):
        return False
    nxt = next((x.strip() for x in lines[i + 1:i + 3] if x.strip()), "")
    if not nxt:
        return False
    prev = lines[i - 1].strip() if i > 0 else ""
    prev_ok = (not prev) or prev.endswith((".", "?", "!", ":", "```")) or bool(_NUMBERED.match(prev) is None and len(prev) > 120)
    if _NUMBERED.match(t):
        loose_prev = prev_ok or bool(_BULLET.match(prev)) or len(prev) <= 60
        return not t.endswith(".") and not _NUMBERED.match(nxt) and not nxt.startswith(("-", "*", "•")) and loose_prev
    if t.endswith("?") and len(t) <= 90:
        return True
    words = t.split()
    if (len(words) <= 9 and t[0].isupper() and not t.endswith((".", ",", ";", ":", "!", "…")) and prev_ok
            and len(nxt) >= max(60, 1.8 * len(t)) and not _BULLET.match(nxt) and not _NUMBERED.match(nxt)):
        return True
    return False


def parse_sections(body: str) -> tuple[str, list[Section]]:
    """body → (вступление до первого заголовка, разделы верхнего уровня)."""
    lines = body.replace("\r\n", "\n").split("\n")
    n = len(lines)
    mask, inc = [False] * n, False
    for i, ln in enumerate(lines):
        if ln.strip().startswith("```"):
            inc = not inc
            mask[i] = True
            continue
        mask[i] = inc
    marks: list[tuple[int, int, str]] = []
    for i, ln in enumerate(lines):
        if mask[i]:
            continue
        m = _MD_HEAD.match(ln)
        if m:
            marks.append((i, len(m.group(1)), clean_title(m.group(2))))
    if len(marks) < 2:                                              # документ без разметки: ищем заголовки по виду строк
        plain = []
        for i, ln in enumerate(lines):
            if mask[i]:
                continue
            bm = _BOLD_LINE.match(ln)
            if bm:
                plain.append((i, 2, clean_title(bm.group(1))))
            elif _plain_heading(lines, i, mask):
                plain.append((i, 2, clean_title(ln)))
        if len(plain) >= len(marks) and plain:
            marks = sorted({m[0]: m for m in marks + plain}.values())
    marks = [m for m in marks if m[2]]
    if not marks:
        return body.strip(), []
    levels = sorted({m[1] for m in marks})
    lim = levels[0]
    if sum(1 for m in marks if m[1] == lim) < 3 and len(levels) > 1:    # мало крупных разделов — подразделы тоже подноды
        lim = levels[1]
    starts = [m for m in marks if m[1] <= lim]
    intro = "\n".join(lines[: starts[0][0]]).strip()
    sections: list[Section] = []
    for k, (i, lv, title) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else n
        sections.append(Section(title=title, level=lv, lines=lines[i + 1:end]))
    return intro, sections


def chunk_unstructured(text: str) -> list[Section]:
    """Нет заголовков: делим на смысловые куски по абзацам (≈700 символов), названия — по первым словам."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[-*•]\s)", text) if p.strip()]
    if len(paras) < 2:
        paras = [p.strip() for p in text.split("\n") if p.strip()]
    out: list[Section] = []
    cur: list[str] = []
    size = 0
    for p in paras:
        cur.append(p)
        size += len(p)
        if size >= 650:
            out.append(Section(title="", lines=["\n\n".join(cur)]))
            cur, size = [], 0
    if cur:
        if out and size < 200:
            out[-1].lines[0] += "\n\n" + "\n\n".join(cur)
        else:
            out.append(Section(title="", lines=["\n\n".join(cur)]))
    for k, s in enumerate(out, 1):
        first = strip_md(s.content).split("\n", 1)[0]
        w = first.split()
        s.title = clean_title(" ".join(w[:7]) + ("…" if len(w) > 7 else "")) or f"Hissə {k}"
    return out


def concepts_from(text: str, taken: set[str]) -> list[Section]:
    """Ключевые понятия-определения («**Term** — определение», «`input()` — …») как отдельные подноды."""
    out: list[Section] = []
    for ln in text.split("\n"):
        m = _DEF_BOLD.match(ln) or _DEF_CODE.match(ln)
        if not m:
            continue
        term = clean_title(m.group(1))
        if not term or textutil.fold(term) in taken:
            continue
        taken.add(textutil.fold(term))
        out.append(Section(title=term, level=3, lines=[m.group(2).strip()], kind="concept"))
        if len(out) >= MAX_CONCEPTS:
            break
    return out


def topics_to_sections(topics: str) -> list[Section]:
    """Страница без текста: подноды из свойства Topics («Python-a Giriş: Dəyişənlər, Input/Output və Sadə Məntiq»)."""
    t = topics.strip()
    if not t:
        return []
    if ":" in t:
        t = t.split(":", 1)[1]
    parts = [p.strip(" .") for p in re.split(r"\s*(?:,|;|\bvə\b|\band\b|\bи\b|&|\+)\s*", t) if p.strip(" .")]
    if len(parts) < 2:
        return []
    return [Section(title=p[:100], level=2, lines=[], kind="concept") for p in parts[:MAX_SUBS]]


@dataclass
class SubDraft:
    title: str
    kind: str
    content: str
    plain: str
    summary: str
    points: list[str]
    code: list[str]
    terms: list[dict]
    index: int
    overview: bool = False
    keywords: list[str] = field(default_factory=list)
    stems: set = field(default_factory=set)        # термины-«ярлыки» раздела для связывания
    tokens: set = field(default_factory=set)       # все основы текста раздела


def build_subs(doc: LessonDoc) -> tuple[str, list[SubDraft]]:
    """LessonDoc → (вводный текст, подноды)."""
    body = doc.body.strip()
    intro, secs = parse_sections(body) if body else ("", [])
    if body and not secs:
        secs = chunk_unstructured(body) if len(body) >= 160 else []
        intro = "" if secs else body
    if not secs and not body:
        secs = topics_to_sections(doc.topics)
    if len(secs) >= 2:                                               # убираем шум: обзор «Bu dərs nə haqqındadır?», Ev tapşırığı, итоги
        if _OVERVIEW_DROP.search(secs[0].title or ""):
            intro = (intro + "\n\n" + secs[0].content).strip()      # обзор уходит во вступление (summary урока), а не в отдельный узел
            secs = secs[1:]
        keep = [s for s in secs if not _is_noise(s.title)]
        if keep:
            secs = keep
    taken = {textutil.fold(s.title) for s in secs}
    if body and len(secs) < 3:                                       # слабо структурированный урок: добавим понятия
        secs += concepts_from(body, taken)
    if len(secs) > MAX_SUBS:                                         # хвост склеиваем в последний раздел
        head, tail = secs[:MAX_SUBS - 1], secs[MAX_SUBS - 1:]
        merged = Section(title=f"{tail[0].title} və sonrakılar", level=tail[0].level, lines=[])
        for t in tail:
            merged.lines += [f"### {t.title}"] + t.lines
        secs = head + [merged]
    subs: list[SubDraft] = []
    for k, s in enumerate(secs):
        content = s.content
        plain = strip_md(content)
        code = [c.strip("\n") for c in re.findall(r"```[^\n]*\n(.*?)```", content, flags=re.S)][:3]
        code = [c[:700] for c in code if c.strip()]
        points = [clean_title(m.group(2)) for ln in s.lines if (m := _BULLET.match(ln))][:8]
        terms = []
        for ln in s.lines:
            m = _DEF_BOLD.match(ln) or _DEF_CODE.match(ln)
            if m:
                terms.append({"term": clean_title(m.group(1)), "def": m.group(2).strip()[:200]})
        for c in re.findall(r"`([A-Za-z_][\w.]*(?:\(\))?)`", content)[:8]:
            if (c.endswith("()") or c.rstrip("()") in PY_WORDS) and not any(t["term"] == c for t in terms):
                terms.append({"term": c, "def": ""})
        summary_src = re.sub(r"\n+", " ", plain)
        sub = SubDraft(title=s.title or f"Hissə {k + 1}", kind=s.kind, content=content, plain=plain,
                       summary=textutil.first_sentences(summary_src, 300) or (code[0].split("\n")[0][:200] if code else (s.title or "")), points=points, code=code, terms=terms[:8], index=k,
                       overview=(k == 0 and bool(_OVERVIEW.search(s.title or ""))))
        subs.append(sub)
    kw = textutil.keywords([f"{s.title} {s.title} {s.plain}" for s in subs], 12) if subs else []
    for s, ks in zip(subs, kw):
        s.keywords = [k for k, _ in ks]
        title_st = {t for t in textutil.tokens(re.sub(r"^\d+[.)]\s*", "", s.title)) if len(t) >= 4 and t not in _GENERIC}
        term_st = {t for tm in s.terms for t in textutil.tokens(tm["term"]) if len(t) >= 4 and t not in _GENERIC}
        s.stems = title_st | term_st
        s.tokens = set(textutil.tokens(f"{s.title} {s.plain} {' '.join(s.code)}"))
    return intro, subs


# ============================================================================================================ LLM (необязательно)
_SEL: contextvars.ContextVar = contextvars.ContextVar("lesson_ai", default=None)   # «провайдер:модель», выбранные пользователем для этой загрузки


_USE: contextvars.ContextVar = contextvars.ContextVar("lesson_usage", default=None)   # sayğac: token / çağırış sayı


def _llm():
    """Yalnız sorğuda seçilmiş «provayder:model»; seçim yoxdursa — daxili parser (gizli .env əvəzetməsi yoxdur)."""
    spec = _SEL.get()
    if not spec:
        return None
    from .llm import get_llm
    return get_llm(spec)                                 # açar/limit xətalarını udmuruq: AIError → interfeys


def _json_from(text: str):
    m = re.search(r"\{.*\}|\[.*\]", text or "", flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _ask(llm, prompt: str):
    try:
        t0 = time.perf_counter()
        resp = llm.invoke([("system", "Sən proqramlaşdırma/AI kursunun bilik qrafını qurmağa kömək edirsən. Yalnız düzgün JSON ilə cavab ver, izahatsız. Bütün mətnlər Azərbaycan dilində olsun."),
                           ("user", prompt)])
        u = _USE.get()
        if u is not None:
            from .llm import usage_of
            ti, to = usage_of(resp)
            u["in"] += ti; u["out"] += to; u["calls"] += 1; u["ms"] += int((time.perf_counter() - t0) * 1000)
    except Exception as e:                               # noqa: BLE001
        from .llm import classify
        ae = classify(e, _SEL.get())
        if ae is not None and _SEL.get():                # ключ/квота/лимит выбранного ИИ: останавливаемся и объясняем
            raise ae from e
        log.warning("LLM təhlili ötürüldü (%s): %s", type(e).__name__, str(e)[:160])
        return None
    txt = getattr(resp, "content", resp)
    if isinstance(txt, list):
        txt = " ".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in txt)
    return _json_from(str(txt))


def llm_enrich_lesson(doc: LessonDoc, subs: list[SubDraft]) -> dict | None:
    llm = _llm()
    if not llm or not subs:
        return None
    listing = "\n".join(f"[{s.index}] {s.title}: {s.plain[:350]}" for s in subs)
    out = _ask(llm, f"«{doc.name}» dərsi (dil: Azərbaycan/ingilis). Bölmələr:\n{listing}\n\n"
                    'JSON qaytar: {"lesson_summary": "2 cümlə Azərbaycan dilində", "subs": [{"index": 0, "summary": "1-2 cümlə Azərbaycan dilində"}], '
                    '"links": [{"from": 0, "to": 1, "reason": "from bölməsi to bölməsində nə üçün lazımdır (Azərbaycan dilində)"}]}. '
                    "links — yalnız bölmələr arasında real məna asılılıqları (6-dan çox olmasın).")
    return out if isinstance(out, dict) else None


def llm_explain_pairs(pairs: list[dict]) -> dict[int, str]:
    llm = _llm()
    if not llm or not pairs:
        return {}
    listing = "\n".join(f"[{i}] {p['a_lesson']} «{p['a']}» ↔ {p['b_lesson']} «{p['b']}»: {p['a_txt'][:160]} || {p['b_txt'][:160]}" for i, p in enumerate(pairs))
    out = _ask(llm, f"Müxtəlif dərslərin mövzularının nə ilə əlaqəli olduğunu Azərbaycan dilində bir qısa cümlə ilə izah et:\n{listing}\n\n"
                    'JSON qaytar: {"reasons": [{"i": 0, "reason": "..."}]}')
    res = {}
    if isinstance(out, dict):
        for r in out.get("reasons") or []:
            try:
                res[int(r["i"])] = str(r["reason"])[:300]
            except (KeyError, ValueError, TypeError):
                continue
    return res


# ============================================================================================================ запись в БД
def _vec_cast() -> str:
    return "vector" if db.vector_mode == "pgvector" else "real[]"


def _insert_entity(c, type_: str, name: str, summary: str, meta: dict, vec) -> int:
    return c.execute(
        f"INSERT INTO entities(type,name,summary,meta,embedding) VALUES(%s,%s,%s,%s::jsonb,%s::{_vec_cast()}) RETURNING id",
        (type_, name, summary, json.dumps(meta, ensure_ascii=False), db.vec_param(vec)),
    ).fetchone()["id"]


def _link(c, src: int, dst: int, kind: str, label: str | None = None, rlabel: str | None = None, reason: str = "") -> dict | None:
    if src == dst:
        return None
    if c.execute("SELECT 1 FROM relations WHERE kind=%s AND ((src=%s AND dst=%s) OR (src=%s AND dst=%s))", (kind, src, dst, dst, src)).fetchone():
        return None
    k = services.DOMAIN["kinds"][kind]
    lab, rlab = label or k["label"], rlabel or k["rlabel"]
    row = c.execute(
        "INSERT INTO relations(src,dst,kind,label,rlabel,weight,reason) VALUES(%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (src,dst,kind) DO NOTHING RETURNING id",
        (src, dst, kind, lab, rlab, k["weight"], reason[:600])).fetchone()
    return {"a": src, "b": dst, "kind": kind, "label": lab, "rlabel": rlab, "reason": reason[:600]} if row else None


def delete_lesson_by_key(key: str) -> int:
    with db.pool.connection() as c:
        n = c.execute("DELETE FROM entities WHERE meta->>'lesson_key' = %s", (key,)).rowcount
    vectorstore.invalidate()
    return n


def _lesson_meta_row(r) -> dict:
    m = r["meta"] or {}
    return {"id": r["id"], "key": m.get("lesson_key"), "number": m.get("lesson_number"), "month": m.get("month"),
            "type": m.get("lesson_type"), "name": r["name"], "label": m.get("label"), "date": m.get("date"), "date_iso": m.get("date_iso") or ""}


def _all_lessons(c) -> list[dict]:
    rows = c.execute("SELECT id, name, meta FROM entities WHERE type='lesson' ORDER BY id").fetchall()
    return [_lesson_meta_row(r) for r in rows]


def _seq_key(l: dict):
    mi = MONTHS.index(l["month"]) if l.get("month") in MONTHS else 99
    return (l["number"] if l.get("number") is not None else 9999, mi, l["date_iso"] or "9999", l["id"])


def relink_sequence(c) -> list[dict]:
    """Пересобирает «продолжение курса»: #1 → #2 → #3 … отдельно для Main и Mentor; Mentor ↔ Main с тем же номером."""
    lessons = _all_lessons(c)
    before = {(r["src"], r["dst"]) for r in c.execute("SELECT src, dst FROM relations WHERE kind='next_lesson'").fetchall()}
    c.execute("DELETE FROM relations WHERE kind='next_lesson'")
    new: list[dict] = []
    for track in LESSON_TYPES:
        seq = sorted([l for l in lessons if l["type"] == track], key=_seq_key)
        for a, b in zip(seq, seq[1:]):
            e = _link(c, a["id"], b["id"], "next_lesson", reason=f"Kursun növbəti addımı: {a['label'] or a['name']} → {b['label'] or b['name']}")
            if e and (a["id"], b["id"]) not in before:
                new.append(e)
    return new


def recompute_main_cross(c) -> list[dict]:
    """Обобщённые связи Main ↔ Main для несмежных уроков, между которыми есть мосты Sub ↔ Sub."""
    mains = {l["key"]: l for l in _all_lessons(c)}
    ids = [l["id"] for l in mains.values()]
    if not ids:
        return []
    c.execute("DELETE FROM relations WHERE kind='cross_lesson' AND NOT manual AND src = ANY(%s) AND dst = ANY(%s)", (ids, ids))
    rows = c.execute(
        """SELECT s.meta->>'lesson_key' AS ka, t.meta->>'lesson_key' AS kb, s.name AS na, t.name AS nb
           FROM relations r JOIN entities s ON s.id = r.src JOIN entities t ON t.id = r.dst
           WHERE r.kind='cross_lesson' AND s.type='topic' AND t.type='topic'""").fetchall()
    adj = {(r["src"], r["dst"]) for r in c.execute("SELECT src, dst FROM relations WHERE kind='next_lesson'").fetchall()}
    adj |= {(b, a) for a, b in adj}
    pairs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for r in rows:
        if r["ka"] in mains and r["kb"] in mains and r["ka"] != r["kb"]:
            pairs.setdefault(tuple(sorted((r["ka"], r["kb"]), key=lambda k: _seq_key(mains[k]))), []).append((r["na"], r["nb"]))
    new = []
    for (ka, kb), items in pairs.items():
        a, b = mains[ka], mains[kb]
        if (a["id"], b["id"]) in adj:
            continue                                             # соседние уроки уже связаны «продолжением курса»
        ex = "; ".join(f"«{x}» ↔ «{y}»" for x, y in items[:3])
        e = _link(c, a["id"], b["id"], "cross_lesson",
                  reason=f"Mövzular kəsişir ({len(items)}): {ex}")
        if e:
            new.append(e)
    return new


# ============================================================================================================ ingest
def ai_spec(provider: str | None, model: str | None) -> str | None:
    """Выбор интерфейса → спецификация «провайдер:модель»; None — встроенный парсер (без токенов)."""
    from .llm import OFFLINE, make_spec, resolve_provider
    p = (provider or "").strip().lower()
    if not p or p in (OFFLINE, "local", "builtin"):
        return None
    return resolve_provider(make_spec(p, model))


def ingest_lesson(doc: LessonDoc, use_llm: bool = True, provider: str | None = None, model: str | None = None) -> dict:
    """Урок с выбором ИИ. provider: anthropic | openai | offline(None); без provider работает прежняя авто-логика (use_llm).
    Если у выбранного ИИ нет ключа / кончились токены / ключ недействителен — AIError ещё до записи в БД (транзакция откатывается)."""
    spec = ai_spec(provider, model) if provider else None
    explicit = bool(provider)
    if explicit and spec:
        from .llm import get_llm
        get_llm(spec)                                    # быстрый отказ: KEY_MISSING
    token = _SEL.set(spec if explicit else None)
    acc = {"in": 0, "out": 0, "calls": 0, "ms": 0}
    tok_u = _USE.set(acc)
    t0 = time.perf_counter()
    try:
        res = _ingest_lesson(doc, use_llm and spec is not None)
    finally:
        _SEL.reset(token)
        _USE.reset(tok_u)
    res["model"] = spec if (spec and res.get("engine") == "llm") else "builtin"
    from .llm import make_usage, split_spec
    if spec and res.get("engine") == "llm":
        p, m = split_spec(spec)
        res["usage"] = make_usage(p, m, acc["in"], acc["out"], acc["ms"] or int((time.perf_counter() - t0) * 1000), acc["calls"])
    else:
        res["usage"] = {"provider": "offline", "model": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                        "latency_ms": int((time.perf_counter() - t0) * 1000), "calls": 0, "local": True}
    return res


def _ingest_lesson(doc: LessonDoc, use_llm: bool = True) -> dict:
    """Полный цикл одного урока. Идемпотентно: повторная загрузка того же урока (тот же ключ) заменяет его."""
    t0 = time.time()
    intro, subs = build_subs(doc)
    engine = "offline"
    llm_out = llm_enrich_lesson(doc, subs) if use_llm else None
    if llm_out:
        engine = "llm"
        for it in llm_out.get("subs") or []:
            try:
                if it.get("summary"):
                    subs[int(it["index"])].summary = str(it["summary"])[:400]
            except (IndexError, ValueError, TypeError, KeyError):
                continue
    key = doc.key
    existed = bool(delete_lesson_by_key(key))
    emb = get_embedder()
    lens = LENS_BY_TYPE[doc.ltype]
    topics_blob = doc.topics
    lesson_kw = textutil.keywords([f"{doc.name} {intro} {' '.join(s.title + ' ' + s.plain for s in subs)}"], 14)[0] if (subs or intro) else []
    main_summary = (str(llm_out.get("lesson_summary")) if llm_out and llm_out.get("lesson_summary") else
                    (f"{doc.topics}. " if doc.topics else "") + textutil.first_sentences(strip_md(intro or (subs[0].plain if subs else "")), 260)).strip()
    main_meta = {
        "node_level": "main", "lesson_key": key, "lesson_number": doc.number, "month": doc.month, "lesson_type": doc.ltype,
        "date": doc.date, "date_iso": doc.date_iso, "youtube_url": doc.url, "topics": topics_blob, "theme": doc.theme,
        "source_text": doc.body[:MAX_SOURCE], "source_file": doc.source, "lens": lens, "label": doc.label, "title": doc.short,
        "keywords": [k for k, _ in lesson_kw], "sub_count": len(subs), "engine": engine,
        "points": [s.title for s in subs][:12],
    }
    texts = [f"{doc.name}. {main_summary} {' '.join(s.title for s in subs)}"] + [f"{s.title}. {s.summary} {s.plain[:500]}" for s in subs]
    vecs = emb.embed(texts)
    new_nodes: list[dict] = []
    new_edges: list[dict] = []
    sub_ids: list[int] = []
    with db.pool.connection() as c:
        main_id = _insert_entity(c, "lesson", doc.name, main_summary, main_meta, vecs[0])
        new_nodes.append(_node_json(main_id, "lesson", doc.name, main_summary, main_meta))
        for s, v in zip(subs, vecs[1:]):
            meta = {
                "node_level": "sub", "parent_lesson_id": main_id, "lesson_key": key, "lesson_number": doc.number, "month": doc.month,
                "lesson_type": doc.ltype, "lens": lens, "section_index": s.index, "kind": s.kind, "content": s.content[:20000],
                "details": s.plain[:2500], "points": s.points, "code": s.code, "terms": s.terms, "keywords": s.keywords,
                "lesson_label": doc.short, "overview": s.overview,
            }
            sid = _insert_entity(c, "topic", s.title, s.summary, meta, v)
            sub_ids.append(sid)
            new_nodes.append(_node_json(sid, "topic", s.title, s.summary, meta))
            e = _link(c, main_id, sid, "contains", reason=f"{doc.short} dərsinin bölməsi")
            if e:
                new_edges.append(e)
        # ---- этап Б: связи между подузлами урока
        new_edges += _internal_links(c, doc, subs, sub_ids, llm_out)
        # ---- этап В (часть 1): последовательность курса
        new_edges += relink_sequence(c)
    vectorstore.invalidate()
    # ---- этап В (часть 2): смысловые мосты между поднодами разных уроков (индекс гибридной близости видит уже сохранённые узлы)
    with db.pool.connection() as c:
        new_edges += _internal_fallback(c, subs, sub_ids, new_edges)
        cross = _cross_links(c, doc, subs, sub_ids, main_id, use_llm)
        new_edges += cross
        new_edges += recompute_main_cross(c)
        # рёбра «продолжения курса» могли появиться между старыми уроками: отдаём клиенту актуальные
    from . import hybrid
    hybrid.invalidate()
    return {
        "lesson_key": key, "main_id": main_id, "replaced": existed, "engine": engine, "name": doc.name, "label": doc.label,
        "subs": len(subs), "nodes": new_nodes, "edges": _dedupe(new_edges), "ms": int((time.time() - t0) * 1000),
    }


def _dedupe(edges: list[dict]) -> list[dict]:
    seen, out = set(), []
    for e in edges:
        k = (e["a"], e["b"], e["kind"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def _node_json(i: int, type_: str, name: str, summary: str, meta: dict) -> dict:
    return {"id": i, "type": type_, "name": name, "summary": summary, "lens": meta.get("lens"), "lvl": meta.get("node_level"),
            "parent": meta.get("parent_lesson_id"), "month": meta.get("month"), "ltype": meta.get("lesson_type"),
            "num": meta.get("lesson_number"), "label": meta.get("label") or name, "lkey": meta.get("lesson_key")}


# ------------------------------------------------------------------------------------------------ Б: внутри урока
def _internal_links(c, doc: LessonDoc, subs: list[SubDraft], ids: list[int], llm_out: dict | None) -> list[dict]:
    out: list[dict] = []
    n = len(subs)
    if n < 2:
        return out
    # термины, которые есть почти в каждом разделе, ничего не различают
    df: dict[str, int] = {}
    for s in subs:
        for t in s.tokens:
            df[t] = df.get(t, 0) + 1
    common = {t for t, k in df.items() if n >= 4 and k >= n}      # термин есть в КАЖДОМ разделе — ничего не различает
    per: dict[int, int] = {}
    surf = [textutil.surface_map(f"{s.title} {s.plain}") for s in subs]
    cand = []
    for i, a in enumerate(subs):
        if a.overview:
            continue
        keys = a.stems - common
        if not keys:
            continue
        for j in range(i + 1, n):
            b = subs[j]
            hit = [t for t in keys if t in b.tokens]
            if not hit:
                continue
            strong = len([t for t in hit if t in {x for x in textutil.tokens(b.title)}])   # термин попал в название раздела — сильнее
            cand.append((len(hit) + 1.5 * strong, i, j, hit))
    for score, i, j, hit in sorted(cand, key=lambda x: -x[0]):
        if per.get(i, 0) >= INTERNAL_PER_SUB or per.get(j, 0) >= INTERNAL_PER_SUB + 1:
            continue
        terms = ", ".join(sorted({surf[i].get(t) or surf[j].get(t) or t for t in hit})[:3])
        reason = f"«{subs[j].title}» bölməsində «{subs[i].title}» bölməsindən «{terms}» anlayışı istifadə olunur"
        e = _link(c, ids[i], ids[j], "sub_link", reason=reason)
        if e:
            out.append(e)
            per[i] = per.get(i, 0) + 1
            per[j] = per.get(j, 0) + 1
    # связи от LLM (разделы → зависимости)
    if llm_out:
        for it in llm_out.get("links") or []:
            try:
                a, b = int(it["from"]), int(it["to"])
                if a != b and 0 <= a < n and 0 <= b < n and it.get("reason"):
                    e = _link(c, ids[min(a, b)], ids[max(a, b)], "sub_link", reason=str(it["reason"])[:400])
                    if e:
                        out.append(e)
            except (KeyError, ValueError, TypeError):
                continue
    return out


def _internal_fallback(c, subs: list[SubDraft], ids: list[int], made: list[dict]) -> list[dict]:
    """Разделы без единой внутренней связи тянем к ближайшему по гибридной близости соседу (после коммита: индекс видит новые узлы)."""
    out: list[dict] = []
    n = len(subs)
    linked = {x for e in made if e["kind"] == "sub_link" for x in (e["a"], e["b"])}
    lone = [i for i in range(n) if ids[i] not in linked and not subs[i].overview]
    if not lone or n < 3:
        return out
    try:
        from . import hybrid
        hybrid.invalidate()
        H = hybrid.get()
        for i in lone:
            best = max((j for j in range(n) if j != i), key=lambda j: H.score(ids[i], ids[j])["total"], default=None)
            if best is None:
                continue
            sc = H.score(ids[i], ids[best])
            if sc["total"] < 0.14:
                continue
            a, b = sorted((i, best))
            ev = H.evidence(ids[a], ids[b])
            e = _link(c, ids[a], ids[b], "sub_link", "inkişaf edir", "inkişaf etdirir",
                      reason=f"Dərsin yaxın mövzuları: «{subs[a].title}» və «{subs[b].title}»" + (f" ({ev})" if ev else ""))
            if e:
                out.append(e)
    except Exception:                                        # noqa: BLE001 — это бонус, не обязательное условие
        log.exception("hybrid fallback links")
    return out


# ------------------------------------------------------------------------------------------------ В: между уроками
def _cross_links(c, doc: LessonDoc, subs: list[SubDraft], ids: list[int], main_id: int, use_llm: bool) -> list[dict]:
    if not subs:
        return []
    rows = c.execute(
        "SELECT id, name, summary, meta FROM entities WHERE type='topic' AND meta->>'lesson_key' <> %s "
        "AND COALESCE(meta->>'overview', 'false') <> 'true'", (doc.key,)).fetchall()
    if not rows:
        return []
    from . import hybrid
    hybrid.invalidate()
    H = hybrid.get()
    others = {r["id"]: r for r in rows}
    # DF терминов-ярлыков по урокам: «python», «программа» есть почти в каждом уроке — мостом не считаются
    all_tok: dict[int, set] = {}
    per_lesson: dict[str, set] = {doc.key: set().union(*(s.tokens for s in subs))}
    for oid, r in others.items():
        m = r["meta"] or {}
        all_tok[oid] = set(textutil.tokens(f"{r['name']} {m.get('details', '')} {' '.join(m.get('keywords') or [])}"))
        per_lesson.setdefault(m.get("lesson_key") or "?", set()).update(all_tok[oid])
    nl = len(per_lesson)
    dfc: dict[str, int] = {}
    for toks in per_lesson.values():
        for t in toks:
            dfc[t] = dfc.get(t, 0) + 1
    generic = {t for t, k in dfc.items() if nl >= 4 and k > 0.6 * nl}

    def okey(r):
        m = r["meta"] or {}
        return (m.get("lesson_number") if m.get("lesson_number") is not None else 9999, r["id"])

    scored: list[tuple[float, int, int, str]] = []
    for s, sid in zip(subs, ids):
        if s.overview:
            continue
        pool = set(H.candidates(sid, 30, exclude=set(ids)))
        for oid, r in others.items():                               # + прямое пересечение терминов (даже если эмбеддер не заметил)
            if oid in pool:
                continue
            ot = _ok_stems(r)
            if (s.stems - generic) & all_tok[oid] or (ot - generic) & s.tokens:
                pool.add(oid)
        for oid in pool:
            r = others.get(oid)
            if not r:
                continue
            sc = H.score(sid, oid)
            ostems = _ok_stems(r)
            hit_a = (s.stems - generic) & all_tok[oid]                # термины названия новой темы встречаются в старой
            hit_b = (ostems - generic) & s.tokens                      # и наоборот
            term = len(hit_a) + len(hit_b)
            if sc["strong"] or term >= 1 or sc["total"] >= CROSS_MIN + 0.1:
                total = sc["total"] + 0.18 * min(3, term)
                terms = sorted({textutil.surface_map(f"{s.title} {s.plain}").get(t) or textutil.surface_map(f"{r['name']} {(r['meta'] or {}).get('details', '')}").get(t) or t
                                for t in (hit_a | hit_b)})[:3]
                why = (f"ortaq terminlər: {', '.join(terms)}" if terms else H.evidence(sid, oid)) or "mənaca yaxındır"
                scored.append((total, sid, oid, why))
    scored.sort(key=lambda x: -x[0])
    per: dict[int, int] = {}
    chosen: list[tuple[float, int, int, str]] = []
    for total, sid, oid, why in scored:
        if len(chosen) >= CROSS_PER_LESSON:
            break
        if per.get(sid, 0) >= CROSS_PER_SUB or per.get(oid, 0) >= CROSS_PER_SUB + 1:
            continue
        per[sid] = per.get(sid, 0) + 1
        per[oid] = per.get(oid, 0) + 1
        chosen.append((total, sid, oid, why))
    sub_by_id = dict(zip(ids, subs))
    pairs = [{"a": sub_by_id[sid].title, "b": others[oid]["name"], "a_lesson": doc.short,
              "b_lesson": (others[oid]["meta"] or {}).get("lesson_label") or "?", "a_txt": sub_by_id[sid].summary,
              "b_txt": others[oid]["summary"] or ""} for _, sid, oid, _ in chosen]
    llm_reasons = llm_explain_pairs(pairs) if use_llm and pairs else {}
    out: list[dict] = []
    for k, (total, sid, oid, why) in enumerate(chosen):
        r = others[oid]
        om = r["meta"] or {}
        s = sub_by_id[sid]
        new_first = (doc.number if doc.number is not None else 9999, main_id) < okey(r)    # кто раньше по курсу — тот источник
        a, b = (sid, oid) if new_first else (oid, sid)
        ol = om.get("lesson_label") or "?"
        la, lb = (doc.short, ol) if new_first else (ol, doc.short)
        reason = llm_reasons.get(k) or (f"«{s.title}» mövzusu ({doc.short}) «{r['name']}» ({ol}) ilə kəsişir: {why}")
        e = _link(c, a, b, "cross_lesson", reason=reason)
        if e:
            out.append(e)
    return out


def _ok_stems(r) -> set:
    m = r["meta"] or {}
    st = {t for t in textutil.tokens(re.sub(r"^\d+[.)]\s*", "", r["name"])) if len(t) >= 4 and t not in _GENERIC}
    st |= {t for tm in (m.get("terms") or []) for t in textutil.tokens(tm.get("term", "")) if len(t) >= 4 and t not in _GENERIC}
    return st


# ============================================================================================================ пакетная обработка
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def start_batch(files: list[dict], use_llm: bool = True, provider: str | None = None, model: str | None = None) -> dict:
    """Распаковывает/разбирает файлы и запускает последовательную обработку в фоне. Возвращает job (см. job_state)."""
    docs, skipped = docs_from_files(files)
    if not docs:
        raise ValueError("Yüklənmiş fayllarda dərs tapılmadı (.md / .txt / .html / Notion Export → Markdown & CSV-dən .zip)")
    ai = {"provider": (provider or "").strip().lower() or None, "model": model, "use_llm": use_llm}
    spec = ai_spec(provider, model) if provider else None
    if provider and spec:
        from .llm import get_llm
        get_llm(spec)                                    # нет ключа — отказ сразу, до разбора файлов
    jid = uuid.uuid4().hex[:10]
    job = {
        "id": jid, "status": "running", "done": 0, "total": len(docs), "current": "", "error": None, "skipped": skipped, "pause": None,
        "ai": {"provider": ai["provider"], "model": model, "spec": spec},
        "items": [{"title": d.name, "key": d.key, "status": "queued", "error": None, "subs": None} for d in docs],
        "results": [], "created": time.time(), "_docs": docs, "_use_llm": use_llm,
        "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0, "unpriced": False},
    }
    with _JOBS_LOCK:
        for k in [k for k, v in _JOBS.items() if time.time() - v["created"] > 3600]:
            _JOBS.pop(k, None)
        _JOBS[jid] = job
    _spawn(job)
    return job_state(jid, 0)


def _spawn(job: dict) -> None:
    threading.Thread(target=_run_job, args=(job,), daemon=True, name=f"notion-batch-{job['id']}").start()


def _run_job(job: dict) -> None:
    from .llm import AIError
    docs, ai = job["_docs"], job["ai"]
    for i in range(job["done"], len(docs)):
        d, item = docs[i], job["items"][i]
        job["current"] = d.name
        item["status"] = "running"
        try:
            res = ingest_lesson(d, job["_use_llm"], ai["provider"], ai["model"])
            item.update(status="done", subs=res["subs"], main_id=res["main_id"], engine=res["engine"], error=None, usage=res.get("usage"))
            job["results"].append(res)
            u, tot = res.get("usage") or {}, job["usage"]
            tot["input_tokens"] += u.get("input_tokens", 0); tot["output_tokens"] += u.get("output_tokens", 0); tot["calls"] += u.get("calls", 0)
            if u.get("cost_usd") is None and (u.get("input_tokens") or u.get("output_tokens")):
                tot["unpriced"] = True
            tot["cost_usd"] = round(tot["cost_usd"] + (u.get("cost_usd") or 0.0), 6)
        except AIError as e:                             # ключ/квота/лимит: очередь стоит на этом уроке, уже загруженные остаются
            log.warning("Paket %s «%s» dərsində dayandırıldı: %s", job["id"], d.name, e.code)
            item.update(status="paused", error=e.message)
            job["pause"] = {**e.as_dict(), "index": i, "title": d.name, "remaining": len(docs) - i}
            job["status"] = "paused"
            job["current"] = d.name
            return
        except Exception as e:                           # noqa: BLE001 — один плохой файл не должен останавливать пачку
            log.exception("%s dərsi yüklənmədi", d.name)
            item.update(status="error", error=str(e)[:300])
        job["done"] = i + 1
    job["current"] = ""
    job["status"] = "done"


def resume_batch(jid: str, provider: str | None = None, model: str | None = None, local: bool = False) -> dict | None:
    """Продолжить остановленную очередь с того же урока: другим ИИ/моделью или встроенным парсером. Загруженное не трогаем."""
    job = _JOBS.get(jid)
    if not job:
        return None
    with _JOBS_LOCK:
        if job["status"] != "paused":
            raise ValueError("Növbə dayandırılmayıb")
        if local:
            job["ai"] = {"provider": "offline", "model": None, "spec": None}
            job["_use_llm"] = False
        else:
            p = (provider or job["ai"].get("provider") or "").lower()
            spec = ai_spec(p, model)                    # проверка пары и модели
            if spec:
                from .llm import get_llm
                get_llm(spec)
            job["ai"] = {"provider": p, "model": model, "spec": spec}
            job["_use_llm"] = bool(spec)
        job["pause"], job["error"], job["status"] = None, None, "running"
        job["items"][job["done"]]["status"] = "queued"
        job["items"][job["done"]]["error"] = None
    _spawn(job)
    return job_state(jid, len(job["results"]))


def job_state(jid: str, since: int = 0) -> dict | None:
    job = _JOBS.get(jid)
    if not job:
        return None
    return {k: job[k] for k in ("id", "status", "done", "total", "current", "error", "skipped", "items", "pause", "ai", "usage")} | {
        "results": job["results"][since:], "next": len(job["results"])}


# ============================================================================================================ списки и удаление
def list_lessons() -> list[dict]:
    with db.pool.connection() as c:
        rows = c.execute(
            """SELECT e.id, e.name, e.meta, (SELECT count(*) FROM entities s WHERE s.type='topic' AND s.meta->>'lesson_key' = e.meta->>'lesson_key') AS subs
               FROM entities e WHERE e.type='lesson'""").fetchall()
    out = []
    for r in rows:
        m = r["meta"] or {}
        out.append({"id": r["id"], "name": r["name"], "label": m.get("label"), "number": m.get("lesson_number"), "month": m.get("month"), "theme": m.get("theme") or theme_from_topics(m.get("topics") or ""),
                    "type": m.get("lesson_type"), "date": m.get("date"), "youtube_url": m.get("youtube_url"), "subs": r["subs"],
                    "key": m.get("lesson_key"), "engine": m.get("engine")})
    return sorted(out, key=lambda l: _seq_key({"number": l["number"], "month": l["month"], "date_iso": "", "id": l["id"]}))


def delete_lesson(main_id: int) -> int:
    """Удаляет урок вместе с поднодами; пересобирает последовательность и меж-урочные связи."""
    with db.pool.connection() as c:
        row = c.execute("SELECT meta->>'lesson_key' AS k FROM entities WHERE id=%s AND type='lesson'", (main_id,)).fetchone()
        if not row:
            return 0
        n = c.execute("DELETE FROM entities WHERE meta->>'lesson_key' = %s", (row["k"],)).rowcount
        relink_sequence(c)
        recompute_main_cross(c)
    vectorstore.invalidate()
    from . import hybrid
    hybrid.invalidate()
    return n


def clear_course() -> int:
    with db.pool.connection() as c:
        n = c.execute("DELETE FROM entities").rowcount
    vectorstore.invalidate()
    from . import hybrid
    hybrid.invalidate()
    return n
