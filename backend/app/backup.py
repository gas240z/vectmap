"""Резервная копия БД через pg_dump (простой SQL-файл) — делается автоматически перед `python -m app.seed --reset`.

    python -m app.backup            # сделать копию вручную -> <проект>/backups/vectmap_ГГГГММДД_ЧЧММСС.sql

Восстановление (подставьте свой файл и пароль; psql лежит рядом с pg_dump):
    "C:\\Program Files\\PostgreSQL\\18\\bin\\psql.exe" "postgresql://postgres:ПАРОЛЬ@localhost:5432/vectmap" -f backups\\vectmap_....sql
Файл создан с --clean --if-exists, поэтому он сам удалит текущие таблицы и вернёт сохранённые.
"""
import glob
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .config import settings

BACKUP_DIR = Path(__file__).resolve().parents[2] / "backups"


def find_pg_dump() -> str | None:
    """pg_dump из PATH, а на Windows — из C:\\Program Files\\PostgreSQL\\<версия>\\bin (самая новая версия)."""
    found = shutil.which("pg_dump")
    if found:
        return found
    cands = glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe") + glob.glob("/usr/lib/postgresql/*/bin/pg_dump")
    cands.sort(key=lambda p: [int(x) if x.isdigit() else 0 for x in p.replace("\\", "/").split("/") if x.isdigit()] or [0])
    return cands[-1] if cands else None


def make_backup(url: str | None = None) -> Path:
    """Создаёт копию и возвращает путь. При любой проблеме бросает RuntimeError с понятным текстом."""
    url = url or settings.database_url
    exe = find_pg_dump()
    if not exe:
        raise RuntimeError(
            "Не найден pg_dump (программа резервного копирования PostgreSQL).\n"
            "Обычно он лежит в C:\\Program Files\\PostgreSQL\\18\\bin. Добавьте эту папку в PATH или сделайте копию в pgAdmin: "
            "правый клик по базе vectmap -> Backup...\n"
            "Если копия не нужна, запустите с ключом --no-backup."
        )
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    out = BACKUP_DIR / f"vectmap_{datetime.now():%Y%m%d_%H%M%S}.sql"
    cmd = [exe, "--clean", "--if-exists", "--no-owner", "--format=plain", "--file", str(out), url]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise RuntimeError("pg_dump не уложился в 5 минут и был остановлен.") from None
    if res.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        err = res.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise RuntimeError("pg_dump завершился ошибкой: " + (err[-1] if err else f"код {res.returncode}"))
    return out


if __name__ == "__main__":
    try:
        print("Копия сохранена:", make_backup())
    except RuntimeError as e:
        print(e)
        sys.exit(1)
