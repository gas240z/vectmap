"""Подробное наполнение демо-узлов: описания, формулы, факты, конспекты, задачи, карточки.

Формат основных сущностей: {key: (подробно, формула, "Метка: значение | Метка: значение")}.
Формула может быть пустой строкой. Факты разделяются « | », метка и значение — первым «: ».
"""
from .concepts import CONCEPTS
from .courses import COURSES
from .datasets import DATASETS
from .methods import METHODS
from .milestones import MILESTONES
from .notes import EXAM_ANSWERS, NOTES
from .people import PEOPLE
from .tools import TOOLS

DETAILS = {**METHODS, **CONCEPTS, **DATASETS, **TOOLS, **COURSES, **PEOPLE, **MILESTONES}


def parse_facts(s: str) -> list[list[str]]:
    out = []
    for part in s.split(" | "):
        part = part.strip()
        if not part:
            continue
        label, _, value = part.partition(": ")
        out.append([label.strip(), value.strip()] if value else ["", label.strip()])
    return out


def meta_for(key: str) -> dict:
    """meta для «ручной» сущности: {details, formula?, facts}. Пусто, если для ключа нет текста."""
    if key not in DETAILS:
        return {}
    details, formula, facts = DETAILS[key]
    m = {"details": details, "facts": parse_facts(facts)}
    if formula:
        m["formula"] = formula
    return m


__all__ = ["DETAILS", "NOTES", "EXAM_ANSWERS", "meta_for", "parse_facts"]
