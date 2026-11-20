"""Подключение к PostgreSQL и схема. Режим хранения векторов определяется один раз при старте."""
import logging

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

log = logging.getLogger("vectmap.db")

pool: ConnectionPool | None = None
vector_mode = "array"  # "pgvector" | "array"


def check_connection() -> None:
    """Пробное подключение. При ошибке говорит по-человечески, что чинить."""
    try:
        with psycopg.connect(settings.database_url, connect_timeout=5):
            return
    except Exception as e:  # noqa: BLE001 — нужен любой сбой, в т.ч. UnicodeDecodeError русской Windows
        raw = str(e)
        low = raw.lower()
        if "password authentication failed" in low or "пароль" in low:
            hint = "Login və ya parol yanlışdır. backend/.env faylında DATABASE_URL-i yoxlayın (postgres istifadəçisinin parolu)."
        elif "does not exist" in low or "не существует" in low:
            hint = "Belə baza yoxdur. pgAdmin-də (Databases → Create → Database) DATABASE_URL-dəki adla (ünvanın sonunda) yaradın."
        elif "refused" in low or "timeout" in low or "could not connect" in low or "10061" in low:
            hint = "PostgreSQL cavab vermir. Xidmətin işlədiyini (Win+R → services.msc → postgresql-x64-18 → Start) və portun düzgünlüyünü (adətən 5432) yoxlayın."
        elif isinstance(e, UnicodeDecodeError) or "codec" in low:
            hint = ("PostgreSQL rus dilində xəta qaytardı və oxunmur. Demək olar həmişə bu, DATABASE_URL-də "
                    "yanlış parol və ya baza/istifadəçi adıdır.")
        elif isinstance(e, ValueError) or "invalid" in low:
            hint = "DATABASE_URL formatı yanlışdır. Parolun xüsusi simvolları (@ # / : ? %) kodlaşdırılmalıdır və ya yalnız hərf və rəqəmdən ibarət parol seçin."
        else:
            hint = "backend/.env-də DATABASE_URL-i yoxlayın."
        shown = settings.database_url.split("@")[-1]
        raise RuntimeError(
            f"\n\nVERİLƏNLƏR BAZASINA QOŞULMAQ MÜMKÜN OLMADI ({shown}).\n{hint}\nTexniki xəta: {type(e).__name__}\n"
        ) from None


def drop_all() -> None:
    """Полный сброс таблиц проекта (нужно при смене режима векторов или модели эмбеддингов)."""
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        c.execute("DROP TABLE IF EXISTS relations, entities, app_kv CASCADE")


def open_pool() -> None:
    global pool
    pool = ConnectionPool(
        settings.database_url, min_size=1, max_size=8, kwargs={"row_factory": dict_row}, open=True
    )
    pool.wait(timeout=30)


def close_pool() -> None:
    global pool
    if pool is not None:
        pool.close()
        pool = None


def init_schema(dim: int) -> str:
    """Создаёт таблицы. Возвращает режим векторов: 'pgvector' или 'array'."""
    global vector_mode
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        mode = "array"
        if settings.vector_backend in ("auto", "pgvector"):
            try:
                c.execute("CREATE EXTENSION IF NOT EXISTS vector")
                mode = "pgvector"
            except psycopg.Error as e:
                if settings.vector_backend == "pgvector":
                    raise RuntimeError("pgvector əlavəsi bu bazada əlçatmazdır") from e
                log.warning("pgvector əlçatmazdır (%s) — vektorlar REAL[] kimi saxlanılır", str(e).splitlines()[0])

        col = f"vector({int(dim)})" if mode == "pgvector" else "REAL[]"
        c.execute(
            f"""
            CREATE TABLE IF NOT EXISTS entities (
                id         BIGSERIAL PRIMARY KEY,
                type       TEXT NOT NULL,
                name       TEXT NOT NULL,
                summary    TEXT NOT NULL DEFAULT '',
                meta       JSONB NOT NULL DEFAULT '{{}}',
                embedding  {col},
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )"""
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS relations (
                id     BIGSERIAL PRIMARY KEY,
                src    BIGINT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
                dst    BIGINT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
                kind   TEXT NOT NULL,
                label  TEXT NOT NULL DEFAULT '',   -- кем/чем dst приходится src
                rlabel TEXT NOT NULL DEFAULT '',   -- кем/чем src приходится dst
                weight REAL NOT NULL DEFAULT 1,
                UNIQUE (src, dst, kind)
            )"""
        )
        c.execute("ALTER TABLE relations ADD COLUMN IF NOT EXISTS manual BOOLEAN NOT NULL DEFAULT FALSE")   # müəllimin əl ilə yaratdığı əlaqə (yenidən hesablamada silinmir)
        c.execute("ALTER TABLE relations ADD COLUMN IF NOT EXISTS reason TEXT NOT NULL DEFAULT ''")   # почему узлы связаны (рус./az)
        c.execute("CREATE INDEX IF NOT EXISTS entities_lesson_idx ON entities ((meta->>'lesson_key'))")
        c.execute("CREATE INDEX IF NOT EXISTS relations_src_idx ON relations(src)")
        c.execute("CREATE INDEX IF NOT EXISTS relations_dst_idx ON relations(dst)")
        c.execute("CREATE INDEX IF NOT EXISTS entities_type_idx ON entities(type)")
        c.execute("CREATE TABLE IF NOT EXISTS app_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

        prev = c.execute("SELECT value FROM app_kv WHERE key='vector_mode'").fetchone()
        if prev and prev[0] != mode:
            raise RuntimeError(
                f"Baza '{prev[0]}' rejimində yaradılıb, indi '{mode}' əlçatandır. "
                "BD tomunu sıfırlayın (docker compose down -v) və ya VECTOR_BACKEND=" + prev[0] + " təyin edin"
            )
        prev_dim = c.execute("SELECT value FROM app_kv WHERE key='embed_dim'").fetchone()
        if prev_dim and int(prev_dim[0]) != int(dim):
            raise RuntimeError(
                f"Bazada embedding ölçüsü {prev_dim[0]}, cari modeldə {dim}. "
                "BD-ni yenidən yaradın (docker compose down -v) və ya əvvəlki modelə qayıdın."
            )
        for k, v in (("vector_mode", mode), ("embed_dim", str(int(dim)))):
            c.execute(
                "INSERT INTO app_kv(key,value) VALUES(%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                (k, v),
            )
        if mode == "pgvector":
            c.execute(
                "CREATE INDEX IF NOT EXISTS entities_embedding_hnsw ON entities USING hnsw (embedding vector_cosine_ops)"
            )
    vector_mode = mode
    return mode


def kv_get(key: str) -> str | None:
    with pool.connection() as c:
        row = c.execute("SELECT value FROM app_kv WHERE key=%s", (key,)).fetchone()
    return row["value"] if row else None


def kv_set(key: str, value: str) -> None:
    with pool.connection() as c:
        c.execute(
            "INSERT INTO app_kv(key,value) VALUES(%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
            (key, value),
        )


def vec_literal(v) -> str:
    """numpy-вектор -> '[0.1,0.2,...]' (формат pgvector; для REAL[] приводим через ::real[] ниже)."""
    return "[" + ",".join(f"{float(x):.6f}" for x in v) + "]"


def vec_param(v):
    """Параметр для INSERT/UPDATE: строка для pgvector, список float для REAL[]."""
    return vec_literal(v) if vector_mode == "pgvector" else [float(x) for x in v]
