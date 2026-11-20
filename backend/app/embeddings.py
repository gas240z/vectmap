"""Эмбеддеры. Интерфейс: .dim, .signature, .embed(list[str]) -> np.ndarray (n, dim), L2-нормированный."""
import os
import re
import zlib
from functools import lru_cache

import numpy as np

from .config import settings
from .textutil import STOP as _TSTOP, fold, stem as _stem

_STOP = {
    "и", "в", "во", "на", "с", "со", "по", "из", "у", "к", "о", "об", "а", "но", "это", "что", "как",
    "для", "за", "от", "до", "не", "же", "или", "the", "a", "an", "of", "and", "to", "in", "is",
}


class HashEmbedder:
    """Хешированные символьные n-граммы. НЕ понимает смысл («мама» ≠ «мать»), зато ловит
    словоформы и опечатки и не требует скачивать модель. Для настоящей семантики — FastEmbed."""

    def __init__(self, dim: int):
        self.dim = dim
        self.signature = f"hash:{dim}:v2"   # v2: азербайджанская нормализация (ə→e …) и суффиксная основа
        self.min_similarity = 0.12

    @staticmethod
    def _features(text: str):
        for w in re.findall(r"\w+", fold(text)):
            if w in _STOP or w in _TSTOP:
                continue
            yield "w:" + w, 1.0
            st = _stem(w)                         # «dəyişənlər» и «dəyişənə» дают общий признак
            if st != w:
                yield "s:" + st, 0.8
            p = f"<{w}>"
            for n in (3, 4, 5):
                for j in range(len(p) - n + 1):
                    yield p[j : j + n], 0.4

    def embed(self, texts):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for feat, w in self._features(t):
                h = zlib.crc32(feat.encode("utf-8"))
                out[i, h % self.dim] += w if (h >> 16) & 1 else -w
            norm = np.linalg.norm(out[i])
            if norm:
                out[i] /= norm
        return out


class FastEmbedEmbedder:
    def __init__(self, model_name: str):
        from fastembed import TextEmbedding  # импорт лениво: пакет нужен только в этом режиме

        self.model = TextEmbedding(model_name=model_name, cache_dir=os.getenv("MODELS_DIR") or None)
        self.dim = len(next(iter(self.model.embed(["тест"]))))
        self.signature = f"fastembed:{model_name}:{self.dim}"
        self.min_similarity = 0.2  # подберите под свои данные: MIN_SIMILARITY=0.3

    def embed(self, texts):
        arr = np.array(list(self.model.embed(list(texts))), dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return arr / norms


@lru_cache(maxsize=1)
def get_embedder():
    if settings.embedder == "fastembed":
        return FastEmbedEmbedder(settings.fastembed_model)
    if settings.embedder == "hash":
        return HashEmbedder(settings.embed_dim)
    raise RuntimeError(f"Неизвестный EMBEDDER={settings.embedder!r} (hash | fastembed)")
