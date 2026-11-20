"""Полная очистка старой демо-базы («Основы ML», «Нейросети», «Агенты и LangGraph» … — 624+ узлов) под курс LTC Lab · AI - Synapse.

Что удаляется из PostgreSQL:
  * все сущности (entities) и связи (relations) — старые срезы и их узлы;
  * история старых демо-чатов (chat_sessions / chat_messages) и контрольные точки/память агентов LangGraph (если таблицы есть);
  * служебные отпечатки старых данных (content_rev, enrich_rev …) — чтобы seed/enrich не «узнали» базу и ничего не залили заново.

Запускается:
  * автоматически при старте сервера (миграция): один раз, пока в app_kv нет отметки course_schema = COURSE_SCHEMA;
    после очистки загружается #1 Lesson как первый живой урок (backend/app/course_data/lesson_01.md);
  * вручную:  python -m app.reset_course_db            # спросит подтверждение
              python -m app.reset_course_db --yes      # без вопросов
              python -m app.reset_course_db --no-seed  # очистить и оставить сферу пустой (уроки грузить из интерфейса)
              python -m app.reset_course_db --no-backup
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from . import db, vectorstore

log = logging.getLogger("vectmap.reset")

COURSE_SCHEMA = "ltc-synapse-1"
KEEP_KV = ("vector_mode", "embed_dim", "embed_sig")
AGENT_TABLES = ("chat_messages", "chat_sessions", "checkpoints", "checkpoint_blobs", "checkpoint_writes", "store", "store_vectors")
FIRST_LESSON = Path(__file__).resolve().parent / "course_data" / "lesson_01.md"


def _exists(c, table: str) -> bool:
    return bool(c.execute("SELECT to_regclass(%s) AS t", (f"public.{table}",)).fetchone()["t"])


def wipe() -> dict:
    """Удаляет ВСЕ узлы, связи, историю чатов и память агентов. Структура таблиц остаётся."""
    with db.pool.connection() as c:
        n_e = c.execute("SELECT count(*) AS n FROM entities").fetchone()["n"]
        n_r = c.execute("SELECT count(*) AS n FROM relations").fetchone()["n"]
        c.execute("TRUNCATE relations, entities RESTART IDENTITY CASCADE")
        cleared = []
        for t in AGENT_TABLES:
            if _exists(c, t):
                c.execute(f'TRUNCATE "{t}" RESTART IDENTITY CASCADE')
                cleared.append(t)
        c.execute("DELETE FROM app_kv WHERE key <> ALL(%s)", (list(KEEP_KV),))
    vectorstore.invalidate()
    try:
        from . import hybrid
        hybrid.invalidate()
    except Exception:  # noqa: BLE001
        pass
    res = {"entities_deleted": n_e, "relations_deleted": n_r, "tables_cleared": cleared}
    log.info("Köhnə baza təmizləndi: %s", res)
    return res


def seed_first_lesson() -> dict | None:
    """#1 Lesson — первый живой урок (Month: 1st month, Type: Main, Date: 07/07/2026, Link: https://youtu.be/N6OMojALmH4)."""
    from . import notion_ingestor as ni
    if not FIRST_LESSON.is_file():
        log.warning("Birinci dərs faylı yoxdur: %s", FIRST_LESSON)
        return None
    doc = ni.parse_notion_text(FIRST_LESSON.read_text(encoding="utf-8"), source=FIRST_LESSON.name)
    res = ni.ingest_lesson(doc, use_llm=False)          # детерминированный разбор: результат одинаков на любой машине
    log.info("Birinci dərs yükləndi: %s (alt mövzu: %s, əlaqə: %s)", res["name"], res["subs"], len(res["edges"]))
    return {"lesson": res["name"], "subs": res["subs"], "edges": len(res["edges"])}


def reset(seed: bool = True, backup: bool = False) -> dict:
    out: dict = {}
    if backup:
        try:
            from . import backup as bk
            out["backup"] = str(bk.make_backup())
        except Exception as e:  # noqa: BLE001 — копия желательна, но не обязательна
            log.warning("Резервная копия не сделана (%s). Продолжаю очистку.", str(e).strip().splitlines()[0] if str(e).strip() else e)
            out["backup"] = None
    out.update(wipe())
    if seed:
        out["first_lesson"] = seed_first_lesson()
    db.kv_set("course_schema", COURSE_SCHEMA)
    return out


_AZ_REASONS = (   # köhnə (rusca) səbəb mətnləri → Azərbaycan dili; yüklənmiş dərslər silinmədən təkrar adlandırılır
    (r"^Раздел урока (.+)$", r"\1 dərsinin bölməsi"),
    (r"^Следующий шаг курса: (.+)$", r"Kursun növbəti addımı: \1"),
    (r"^Темы пересекаются \((\d+)\): (.+)$", r"Mövzular kəsişir (\1): \2"),
    (r"^В разделе «(.+?)» используется понятие «(.+?)» из раздела «(.+?)»$", r"«\1» bölməsində «\3» bölməsindən «\2» anlayışı istifadə olunur"),
    (r"^Близкие темы урока: «(.+?)» и «(.+?)»(.*)$", r"Dərsin yaxın mövzuları: «\1» və «\2»\3"),
    (r"^Тема «(.+?)» \((.+?)\) пересекается с «(.+?)» \((.+?)\): (.*)$", r"«\1» mövzusu (\2) «\3» (\4) ilə kəsişir: \5"),
    (r"общие термины: ", "ortaq terminlər: "),
    (r"близки по смыслу", "mənaca yaxındır"),
)


def relabel_az() -> dict:
    """Bir dəfəlik: saxlanılmış əlaqə etiketlərini/səbəblərini Azərbaycan dilinə çevirir (məlumat itmir). Rus etiketi qalıbsa işləyir."""
    from . import services
    kinds = services.DOMAIN["kinds"]
    n = 0
    with db.pool.connection() as c:
        old = c.execute("SELECT count(*) AS n FROM relations WHERE label ~ '[А-Яа-яЁё]' OR rlabel ~ '[А-Яа-яЁё]' OR reason ~ '[А-Яа-яЁё]'").fetchone()["n"]
        if old:
            for kind, k in kinds.items():
                n += c.execute("UPDATE relations SET label=%s, rlabel=%s WHERE kind=%s AND (label ~ '[А-Яа-яЁё]' OR rlabel ~ '[А-Яа-яЁё]')",
                               (k["label"], k["rlabel"], kind)).rowcount
            for pat, rep in _AZ_REASONS:
                c.execute("UPDATE relations SET reason = regexp_replace(reason, %s, %s) WHERE reason ~ '[А-Яа-яЁё]'", (pat, rep))
            c.execute("UPDATE relations SET label = regexp_replace(label, '^по смыслу', 'məna yaxınlığı'), "
                      "rlabel = regexp_replace(rlabel, '^по смыслу', 'məna yaxınlığı') WHERE label LIKE 'по смыслу%'")
        try:
            c.execute("UPDATE chat_sessions SET title='Yeni çat' WHERE title='Новый чат'")
        except Exception:  # noqa: BLE001 — cədvəl yoxdursa
            pass
    return {"relabeled": n, "had_russian": old}


def ensure_course_db() -> dict:
    """Миграция при старте: один раз очищает старые демо-данные и кладёт #1 Lesson. Дальше база принадлежит курсу и не трогается."""
    if db.kv_get("course_schema") == COURSE_SCHEMA:
        return {"migrated": False, "az": relabel_az()}
    log.warning("LTC Lab · AI - Synapse üçün miqrasiya: köhnə demo bazası silinir…")
    return {"migrated": True, **reset(seed=True, backup=True)}


if __name__ == "__main__":
    from .embeddings import get_embedder

    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="не спрашивать подтверждение")
    ap.add_argument("--no-seed", action="store_true", help="не загружать #1 Lesson после очистки")
    ap.add_argument("--no-backup", action="store_true", help="не делать копию pg_dump перед очисткой")
    args = ap.parse_args()
    if not args.yes and input("Bazadakı BÜTÜN qovşaqları, əlaqələri və çat tarixçəsini silmək? YES yazın: ").strip() != "YES":
        raise SystemExit("Ləğv edildi.")
    db.check_connection()
    emb = get_embedder()
    db.open_pool()
    try:
        db.init_schema(emb.dim)
        print(reset(seed=not args.no_seed, backup=not args.no_backup))
    finally:
        db.close_pool()
