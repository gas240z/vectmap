"""Настройки: переменные окружения и файл .env (см. backend/.env.example)."""
import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    """Читает backend/.env, затем <проект>/.env. Настоящие переменные окружения важнее файла."""
    here = Path(__file__).resolve()
    for path in (here.parents[1] / ".env", here.parents[2] / ".env"):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.split(" #")[0].strip().strip('"').strip("'")
            os.environ.setdefault(key.strip(), value)


_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://vectmap:vectmap@localhost:5432/vectmap")
    # hash      — быстрый детерминированный эмбеддер без скачиваний (для разработки и тестов)
    # fastembed — настоящая многоязычная модель (ONNX), даёт смысловой поиск
    embedder: str = os.getenv("EMBEDDER", "hash")
    fastembed_model: str = os.getenv(
        "FASTEMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    )
    embed_dim: int = int(os.getenv("EMBED_DIM", "768"))  # только для hash; у fastembed берётся из модели
    # auto — pgvector, если расширение доступно, иначе массивы; pgvector / array — жёстко
    vector_backend: str = os.getenv("VECTOR_BACKEND", "auto")
    seed_on_start: bool = _bool("SEED_ON_START", False)   # устарело: старый демо-контент не заливается; оставлено для совместимости с .env
    legacy_seed: bool = _bool("ALLOW_LEGACY_SEED", False)   # только для ручного запуска python -m app.seed / app.enrich
    seed_extra: int = int(os.getenv("SEED_EXTRA", "0"))  # сколько синтетических людей добавить (для нагрузки UI)
    # Порог отсечения шума; пусто = значение по умолчанию эмбеддера
    min_similarity: float | None = float(os.environ["MIN_SIMILARITY"]) if os.getenv("MIN_SIMILARITY") else None
    # LLM: yalnız açarlar (.env) — ANTHROPIC_API_KEY / OPENAI_API_KEY. Provayder və model HƏMİŞƏ sorğudan gəlir.
    llm_timeout: float = float(os.getenv("LLM_TIMEOUT", "30"))


settings = Settings()
