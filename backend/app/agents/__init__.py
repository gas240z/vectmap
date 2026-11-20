"""Мультиагентная система VECT.MAP на LangGraph (уроки #29–#34).

Пакет не импортируется основным приложением, пока нет langgraph: см. main.py (ленивый импорт в try/except).

    supervisor ─► navigator (Self-Reflective RAG + ReAct) ─► judge ─► END
               ├► curator   (извлечение сущностей ─► HITL ─► запись в БД)
               └► examiner  (экзамен / шпаргалка, обновляет память)
"""
