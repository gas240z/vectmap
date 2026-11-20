"""Инструменты агентов (Урок #29: Tool Calling). Все возвращают компактный JSON-текст и шлют события на 3D-сцену."""
from __future__ import annotations

import json

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langsmith import traceable

from . import data
from .events import emit, sonar
from .schemas import CameraPreset, SearchFilters, ViewMode, ViewportCommand


def _ui(config: RunnableConfig | None) -> dict:
    return ((config or {}).get("configurable") or {}).get("ui") or {}


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


@tool
@traceable(name="tool.semantic_vector_search", run_type="tool")
def semantic_vector_search(query: str, top_k: int = 8, filters: SearchFilters | None = None,
                           config: RunnableConfig = None) -> str:
    """Поиск записей в графе знаний по смыслу (pgvector). Возвращает id, тип, название, краткое описание и сходство.
    filters.lens — название среза, filters.entity_types — ключи типов. Если фильтры не заданы, берутся
    срез и режим, выбранные пользователем в интерфейсе."""
    f = filters or SearchFilters()
    lens = f.lens or _ui(config).get("lens")
    rows = data.search_nodes(query, max(1, min(int(top_k), 20)), lens, f.entity_types, f.min_similarity)
    sonar([r["id"] for r in rows], f"axtarış: {query}")
    return _dump([{k: r[k] for k in ("id", "type", "name", "summary", "score")} for r in rows])


@tool
@traceable(name="tool.traverse_graph_neighborhood", run_type="tool")
def traverse_graph_neighborhood(node_id: int, depth: int = 1, relation_types: list[str] | None = None,
                                target_id: int | None = None) -> str:
    """Связанные узлы вокруг node_id в радиусе depth (1–4) по видам связей relation_types (ключи из базы).
    Если задан target_id — вместо окрестности возвращает кратчайший смысловой путь между двумя понятиями
    (список id от node_id до target_id): так находят неочевидные мосты между темами."""
    if target_id is not None:
        path = data.shortest_path(node_id, target_id)
        nm = data.names(path)
        sonar(path, "ən qısa yol")
        return _dump({"path": [{"id": i, "name": nm.get(i, "?")} for i in path], "length": max(0, len(path) - 1)})
    res = data.neighborhood(node_id, depth, relation_types)
    sonar([n["id"] for n in res["nodes"]], f"{node_id} ətrafı")
    return _dump({
        "nodes": [{"id": n["id"], "type": n["type"], "name": n["name"], "hop": n["hop"]} for n in res["nodes"]],
        "edges": res["edges"],
    })


@tool
def control_3d_viewport(mode: ViewMode | None = None, focus_node_ids: list[int] | None = None,
                        highlight_edges: list[tuple[int, int]] | None = None,
                        camera_preset: CameraPreset = "focus") -> str:
    """Управляет 3D-сценой пользователя: переключает режим раскладки (network/orbit/clusters/flow/holdings/vectors),
    наводит камеру на узлы, подсвечивает рёбра парами (id, id). Вызывай, когда ответ нагляднее показать на карте."""
    cmd = ViewportCommand(mode=mode, focus_node_ids=focus_node_ids or [], highlight_edges=highlight_edges or [],
                          camera_preset=camera_preset)
    emit({"type": "viewport", **cmd.model_dump()})
    return "ok: səhnə yeniləndi"


TOOLS = [semantic_vector_search, traverse_graph_neighborhood, control_3d_viewport]
