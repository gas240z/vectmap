"""LLM fabriki: yalnız iki AI (Anthropic Claude və OpenAI GPT).

Provayder və model HƏMİŞƏ sorğu parametrlərindən gəlir (spesifikasiya `anthropic:claude-haiku-4-5-20251001`).
`.env` faylında yalnız API açarları saxlanılır: model orada yoxdur və gizli əvəzetmə də yoxdur.
Model göstərilməyibsə — aydın doğrulama xətası (422). Hazır siyahıdan başqa istənilən model adı (sərbəst mətn) qəbul edilir.
Kitabxanalar tənbəl import olunur: requirements-llm.txt olmadan server əvvəlki kimi işləyir.

API xətaları (token bitib, açar etibarsızdır, rate limit, açar yoxdur) AIError-a çevrilir və dəqiq Azərbaycan mətni ilə göstərilir.
Eyni zamanda burada qiymət cədvəli və token istifadəsinin (usage) hesablanması saxlanılır.
"""
import json
import os
import re
from functools import lru_cache

from .config import settings

PROVIDERS = ("anthropic", "openai")
VENDOR = {"anthropic": "Anthropic", "openai": "OpenAI"}
LABEL = {"anthropic": "Claude", "openai": "GPT"}
KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
MODELS = {   # yalnız təkliflər: istənilən başqa model adı sərbəst yazıla bilər
    "anthropic": ("claude-sonnet-4-6", "claude-haiku-4-5-20251001", "claude-opus-4-6"),
    "openai": ("gpt-4o", "gpt-4o-mini", "o3-mini"),
}
OFFLINE = "offline"
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{1,99}$")


class LLMUnavailable(RuntimeError):
    """LLM qurulmayıb: paket və ya açar yoxdur. API bunu başa düşülən cavaba çevirir."""


class AIValidationError(LLMUnavailable):
    """Sorğu parametrləri yanlışdır (model göstərilməyib, naməlum provayder) → HTTP 422."""


# ------------------------------------------------------------------------------------------------ qiymətlər (USD / 1M token)
_PRICES: tuple[tuple[str, float, float], ...] = (       # (alt sətir, giriş, çıxış) — daha dəqiq ad əvvəldə
    ("gpt-4o-mini", 0.15, 0.60), ("gpt-4o", 2.50, 10.00), ("o3-mini", 1.10, 4.40),
    ("haiku", 1.00, 5.00), ("sonnet", 3.00, 15.00), ("opus", 5.00, 25.00),
)
# Tipik bir sorğunun ölçüsü (token) — göndərməzdən əvvəl göstərilən təxmini qiymət üçün
TYPICAL = {"chat": (700, 130), "ingest": (2300, 650), "exam": (700, 200)}


def price_of(model: str | None) -> tuple[float, float] | None:
    """(giriş $, çıxış $) / 1M token; model naməlumdursa None. AGENT_PRICES='{"sonnet":[3,15]}' ilə üstündən yazmaq olar."""
    name = (model or "").lower().split(":")[-1]
    extra = {}
    if os.getenv("AGENT_PRICES"):
        try:
            extra = {k.lower(): tuple(v) for k, v in json.loads(os.environ["AGENT_PRICES"]).items() if k != "default"}
        except Exception:  # noqa: BLE001
            extra = {}
    for k, v in extra.items():
        if k in name:
            return v
    for key, pin, pout in _PRICES:
        if key in name:
            return pin, pout
    return None


def cost_of(model: str | None, tokens_in: int, tokens_out: int) -> float | None:
    p = price_of(model)
    return None if p is None else (tokens_in * p[0] + tokens_out * p[1]) / 1_000_000


def estimate(provider: str | None, model: str | None, task: str = "chat") -> dict:
    """Göndərməzdən əvvəl: 1 sorğunun təxmini qiyməti. Daxili parser — pulsuz (lokal)."""
    if not provider or provider in (OFFLINE, "local", "builtin"):
        return {"local": True, "cost_usd": 0.0, "label": "1 sorğu = $0.00 (lokal)"}
    tin, tout = TYPICAL.get(task, TYPICAL["chat"])
    c = cost_of(model, tin, tout)
    if c is None:
        return {"local": False, "cost_usd": None, "input_tokens": tin, "output_tokens": tout, "label": "1 sorğu ≈ qiymət naməlumdur (sərbəst model)"}
    return {"local": False, "cost_usd": round(c, 6), "input_tokens": tin, "output_tokens": tout, "label": f"1 sorğu ≈ {fmt_usd(c)}"}


def fmt_usd(v: float | None) -> str:
    if v is None:
        return "—"
    return f"${v:.4f}" if v >= 0.001 or v == 0 else f"${v:.5f}".rstrip("0")


def usage_of(message) -> tuple[int, int]:
    """Cavab obyektindən (AIMessage) real input/output token sayı: Anthropic və OpenAI üçün eyni `usage_metadata`."""
    um = getattr(message, "usage_metadata", None) or {}
    tin, tout = um.get("input_tokens", 0) or 0, um.get("output_tokens", 0) or 0
    if not (tin or tout):
        meta = getattr(message, "response_metadata", None) or {}
        u = meta.get("usage") or meta.get("token_usage") or {}
        tin = u.get("input_tokens") or u.get("prompt_tokens") or 0
        tout = u.get("output_tokens") or u.get("completion_tokens") or 0
    return int(tin), int(tout)


def make_usage(provider: str | None, model: str | None, tokens_in: int, tokens_out: int, latency_ms: int = 0, calls: int = 1) -> dict:
    c = cost_of(model, tokens_in, tokens_out)
    return {"provider": provider, "model": model, "input_tokens": int(tokens_in), "output_tokens": int(tokens_out),
            "cost_usd": None if c is None else round(c, 6), "latency_ms": int(latency_ms), "calls": calls}


# ------------------------------------------------------------------------------------------------ provayder xətaları
TOKENS_EXHAUSTED, KEY_INVALID, RATE_LIMIT, KEY_MISSING = "TOKENS_EXHAUSTED", "KEY_EXPIRED_OR_INVALID", "RATE_LIMIT", "KEY_MISSING"
HTTP_OF = {TOKENS_EXHAUSTED: 402, KEY_INVALID: 401, RATE_LIMIT: 429, KEY_MISSING: 409}


def ai_message(code: str, provider: str) -> str:
    v = VENDOR.get(provider, provider or "AI")
    return {
        TOKENS_EXHAUSTED: f"⚠️ {v} açarında tokenlər bitib (balans və ya kvota limiti dolub). Digər AI-a keçin və ya balansı artırın.",
        KEY_INVALID: f"🔑 {v} API açarı etibarsızdır və ya vaxtı bitib. backend/.env faylını yoxlayın.",
        RATE_LIMIT: f"⏳ {v} sorğu limiti (Rate Limit) aşılıb. 15–30 saniyə gözləyin və ya daha yüngül model seçin.",
        KEY_MISSING: f"⚙️ {v} üçün API açarı backend/.env faylında təyin edilməyib.",
    }[code]


class AIError(LLMUnavailable):
    """Açar/limit xətasının təsnifatı. code — yuxarıdakı sabitlərdən biri, message — istifadəçi üçün hazır mətn."""

    def __init__(self, code: str, provider: str, detail: str = ""):
        self.code, self.provider, self.detail = code, provider, detail
        self.message = ai_message(code, provider)
        super().__init__(self.message)

    def as_dict(self) -> dict:
        other = next((p for p in PROVIDERS if p != self.provider), None)
        return {"code": self.code, "provider": self.provider, "message": self.message,
                "other": other, "other_ready": bool(other and has_key(other))}


def _status(e: BaseException):
    s = getattr(e, "status_code", None)
    if s is None:
        s = getattr(getattr(e, "response", None), "status_code", None)
    return s if isinstance(s, int) else None


def classify(e: BaseException, provider: str | None = None) -> "AIError | None":
    """Ошибку SDK (Anthropic/OpenAI/langchain) → AIError, либо None, если это что-то другое (сеть, таймаут, разбор ответа)."""
    if isinstance(e, AIError):
        return e
    mod = (type(e).__module__ or "").lower()
    prov = "anthropic" if "anthropic" in mod else "openai" if "openai" in mod else (provider or "").split(":")[0] or None
    if prov not in PROVIDERS:
        prov = "anthropic"
    name = type(e).__name__.lower()
    st = _status(e)
    body = getattr(e, "body", None)
    txt = (str(e) + " " + (str(body) if body else "")).lower()
    if (st == 402 or "insufficient_quota" in txt or "credit balance is too low" in txt or "billing_hard_limit" in txt
            or "exceeded your current quota" in txt or "plans & billing" in txt or "usage limits" in txt and "reached" in txt
            or ("quota" in txt and st in (429, 400, None) and ("exceed" in txt or "exhaust" in txt or "insufficient" in txt))):
        return AIError(TOKENS_EXHAUSTED, prov, str(e)[:300])
    if (st in (401, 403) or "authenticationerror" in name or "permissiondenied" in name or "invalid_api_key" in txt or "invalid x-api-key" in txt
            or "authentication_error" in txt or "permission_error" in txt or "incorrect api key" in txt or "api key expired" in txt
            or ("expired" in txt and "key" in txt)):
        return AIError(KEY_INVALID, prov, str(e)[:300])
    if st == 429 or "ratelimit" in name or "rate_limit" in txt or "rate limit" in txt:
        return AIError(RATE_LIMIT, prov, str(e)[:300])
    return None


# ------------------------------------------------------------------------------------------------ спецификации и ключи
def split_spec(spec: str | None) -> tuple[str | None, str | None]:
    if not spec:
        return None, None
    p, _, m = str(spec).strip().partition(":")
    return (p.strip().lower() or None), (m.strip() or None)


def make_spec(provider: str | None, model: str | None = None) -> str | None:
    p = (provider or "").strip().lower()
    if not p:
        return None
    return f"{p}:{model}" if model else p


def resolve_provider(provider: str | None = None) -> str:
    """`provider:model` spesifikasiyasını yoxlayır. Model məcburidir (gizli əvəzetmə yoxdur); model adı sərbəstdir."""
    p, m = split_spec(provider)
    if p not in PROVIDERS:
        raise AIValidationError(f"Provayder göstərilməyib və ya naməlumdur ({p!r}): icazə verilənlər — {', '.join(PROVIDERS)}")
    if not m:
        raise AIValidationError(f"{VENDOR[p]} üçün model göstərilməyib: sorğuda `model` parametri məcburidir "
                                f"(backend/.env faylında model saxlanılmır). Siyahıdan seçin və ya «✏️ Öz modelini yaz...» ilə daxil edin.")
    if not _MODEL_RE.match(m):
        raise AIValidationError(f"Model adı yanlışdır: {m!r}. Yalnız hərf, rəqəm, nöqtə, tire və iki nöqtə istifadə edin.")
    return f"{p}:{m}"


def has_key(provider: str) -> bool:
    return bool((os.getenv(KEY_ENV[provider]) or "").strip())


def available_providers() -> list[str]:
    """Провайдеры, у которых есть ключ в окружении (сам пакет здесь не проверяется)."""
    return [p for p in PROVIDERS if has_key(p)]


def ai_status() -> dict:
    """İnterfeys üçün: iki AI, təklif olunan modellər və açarın mövcudluğu (açarların özü açıqlanmır). Defolt model yoxdur."""
    return {"providers": [{"id": p, "label": LABEL[p], "vendor": VENDOR[p], "key": has_key(p), "models": list(MODELS[p])}
                          for p in PROVIDERS]}


@lru_cache(maxsize=12)
def _build(provider: str, model: str):
    if provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as e:
            raise LLMUnavailable("langchain-anthropic paketi yoxdur: pip install -r requirements-llm.txt") from e
        return ChatAnthropic(model=model, timeout=settings.llm_timeout, max_retries=1)
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as e:
        raise LLMUnavailable("langchain-openai paketi yoxdur: pip install -r requirements-llm.txt") from e
    kw = {} if model.startswith("o") else {"temperature": 0}          # o-seriyası temperature qəbul etmir
    return ChatOpenAI(model=model, timeout=settings.llm_timeout, max_retries=1, **kw)


def get_llm(spec: str, model: str | None = None):
    """Dəqiq seçilmiş cütün çat-modeli. Model məcburidir; açar yoxdur → AIError(KEY_MISSING)."""
    if model and ":" not in (spec or ""):
        spec = f"{spec}:{model}"
    spec = resolve_provider(spec)
    p, m = split_spec(spec)
    if not has_key(p):
        raise AIError(KEY_MISSING, p)
    return _build(p, m)
