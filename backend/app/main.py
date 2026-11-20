import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import api, db, reset_course_db, services
from .config import settings
from .embeddings import get_embedder

log = logging.getLogger("vectmap")
logging.basicConfig(level=logging.INFO)

# backend/app/main.py -> корень проекта -> frontend
FRONTEND_DIR = Path(os.getenv("FRONTEND_DIR", Path(__file__).resolve().parents[2] / "frontend"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.check_connection()  # быстрый и понятный отказ, если БД недоступна
    emb = get_embedder()  # fastembed скачает модель при первом запуске
    db.open_pool()
    try:
        mode = db.init_schema(emb.dim)
        log.info("Векторы: %s · эмбеддер: %s", mode, emb.signature)

        stored = db.kv_get("embed_sig")
        if stored and stored != emb.signature:
            log.warning("Эмбеддер сменился (%s -> %s), пересчитываю векторы…", stored, emb.signature)
            services.reindex_all()

        # Старые демо-данные (seed_data / enrich / срез «Агенты и LangGraph») больше НЕ заливаются при старте.
        # Миграция под LTC Lab · AI - Synapse: один раз очищает старую базу и кладёт #1 Lesson; дальше сфера растёт из загрузок.
        log.info("Курс LTC Lab: %s", reset_course_db.ensure_course_db())
        if db.kv_get("embed_sig") != emb.signature:
            db.kv_set("embed_sig", emb.signature)
        await _agents_start()
        yield
    finally:
        await _agents_stop()
        db.close_pool()


async def _agents_start() -> None:
    """Мультиагентный граф (LangGraph): чекпоинтер Postgres/память, store, скомпилированный граф. Без библиотек — просто выключен."""
    try:
        from .agents import runtime
        rt = await runtime.start()
        log.info("Агенты запущены: чекпоинтер=%s", rt.kind)
    except ImportError as e:
        log.warning("Агенты отключены (pip install -r requirements-agents.txt): %s", e)
    except Exception:  # noqa: BLE001
        log.exception("Агенты не запустились — остальной сервер работает")


async def _agents_stop() -> None:
    try:
        from .agents import runtime
        await runtime.stop()
    except Exception:  # noqa: BLE001
        pass


class NoCacheStatic(StaticFiles):
    """Фронтенд отдаётся с revalidate: после правки файлов браузер не держит старые JS/CSS (ETag → 304, если не менялось)."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app = FastAPI(title="VECT.MAP API", version="0.1.0", lifespan=lifespan)
app.include_router(api.router)


from .llm import AIError as _AIError


@app.exception_handler(_AIError)
@app.exception_handler(Exception)
async def _ai_errors(request, exc):
    """Ошибки ключей и лимитов ИИ → точный русский ответ (402 токены · 401 ключ · 429 rate limit · 409 нет ключа) вместо сухого 500/503."""
    from fastapi.responses import JSONResponse
    from .llm import HTTP_OF, AIError, classify
    ae = exc if isinstance(exc, AIError) else classify(exc)
    if ae is not None:
        return JSONResponse({"detail": ae.message, **ae.as_dict()}, status_code=HTTP_OF[ae.code])
    from .llm import LLMUnavailable
    if isinstance(exc, LLMUnavailable):            # неизвестная модель / нет пакета: понятный текст без «500»
        from .llm import AIValidationError
        return JSONResponse({"detail": str(exc)}, status_code=422 if isinstance(exc, AIValidationError) else 503)
    log.exception("Необработанная ошибка %s %s", request.method, request.url.path)
    return JSONResponse({"detail": f"Daxili server xətası: {type(exc).__name__}"}, status_code=500)
try:   # API агентов: /api/agent/*  (нужны langgraph и ключ LLM; без них остальная карта работает как раньше)
    from .agents.router import router as agents_router
    app.include_router(agents_router)
except ImportError as _e:
    log.warning("API агентов отключён: %s", _e)
if FRONTEND_DIR.is_dir():
    app.mount("/", NoCacheStatic(directory=FRONTEND_DIR, html=True), name="ui")
