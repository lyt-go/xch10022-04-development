"""遗迹先后顺序的纯计算工具。

遗迹的身份由「所属探方 + 遗迹编号」共同确定，绝不只用遗迹编号做键。
H17 的 A 与 H18 的 A 是两处不同遗迹，不能被自动连在一起。
“A 打破 B”表示 A 晚于 B，规范化后的边是 B -> A（较早 -> 较晚）。
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
import re
from typing import Any, Iterable

REL_PENDING = "待核验"
REL_VERIFIED = "已核验"
REL_CONFLICT = "顺序冲突"
REL_WITHDRAWN = "已撤回"

CRED_ISSUED = "已签发"
CRED_INVALID = "已失效"

HOLD_ACTIVE = "生效"
HOLD_RELEASED = "已解除"

RECEIPT_SIGNED = "已签收"
RECEIPT_STALE = "依据失效"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm_text(value: Any) -> str:
    return str(value or "").strip()


def norm_trench(value: Any) -> str:
    return norm_text(value).upper().replace(" ", "")


def norm_feature(value: Any) -> str:
    """遗迹编号统一成大写、去掉空白，避免 A / A / A 被当成不同遗迹。"""
    return norm_text(value).upper().replace(" ", "")


def feature_identity(row: dict[str, Any]) -> tuple[str, str]:
    return (norm_trench(row.get("所属探方")), norm_feature(row.get("遗迹编号")))


def feature_label(trench: Any, feature_no: Any) -> str:
    return f"{norm_trench(trench)}/{norm_feature(feature_no)}"


def find_features(
    rows: Iterable[dict[str, Any]], trench: Any, feature_no: Any
) -> list[dict[str, Any]]:
    """只在指定探方内查遗迹，重名遗迹不会被跨探方串联。"""
    key = (norm_trench(trench), norm_feature(feature_no))
    return [row for row in rows if feature_identity(row) == key]


def find_feature(
    rows: Iterable[dict[str, Any]], trench: Any, feature_no: Any
) -> dict[str, Any] | None:
    matches = find_features(rows, trench, feature_no)
    return matches[0] if matches else None


def relation_code(relation: dict[str, Any]) -> str:
    return norm_text(relation.get("关系编号"))


def relation_label(relation: dict[str, Any]) -> str:
    later = norm_feature(relation.get("后序遗迹"))
    earlier = norm_feature(relation.get("前序遗迹"))
    return f"{later} 打破 {earlier}"


def effective_relations(
    relations: Iterable[dict[str, Any]], trench: Any
) -> list[dict[str, Any]]:
    key = norm_trench(trench)
    return [
        relation
        for relation in relations
        if relation.get("status") == REL_VERIFIED
        and norm_trench(relation.get("所属探方")) == key
    ]


def effective_edges(
    relations: Iterable[dict[str, Any]], trench: Any
) -> list[tuple[str, str, dict[str, Any]]]:
    edges = []
    for relation in effective_relations(relations, trench):
        earlier = norm_feature(relation.get("前序遗迹"))
        later = norm_feature(relation.get("后序遗迹"))
        if earlier and later and earlier != later:
            edges.append((earlier, later, relation))
    return edges


def path_between(
    edges: Iterable[tuple[str, str, dict[str, Any]]],
    start: Any,
    end: Any,
) -> list[dict[str, Any]] | None:
    """返回从较早遗迹到较晚遗迹的一条最短依据链，找不到返回 None。"""
    start_no = norm_feature(start)
    end_no = norm_feature(end)
    if not start_no or not end_no:
        return None
    if start_no == end_no:
        return []
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for earlier, later, relation in edges:
        adjacency.setdefault(earlier, []).append((later, relation))
    queue: deque[str] = deque([start_no])
    visited = {start_no}
    parent: dict[str, tuple[str, dict[str, Any]]] = {}
    while queue:
        current = queue.popleft()
        for nxt, relation in adjacency.get(current, []):
            if nxt in visited:
                continue
            visited.add(nxt)
            parent[nxt] = (current, relation)
            if nxt == end_no:
                chain: list[dict[str, Any]] = []
                cursor = end_no
                while cursor != start_no:
                    cursor, edge_relation = parent[cursor]
                    chain.append(edge_relation)
                chain.reverse()
                return chain
            queue.append(nxt)
    return None


def would_cycle(
    relations: Iterable[dict[str, Any]],
    trench: Any,
    earlier: Any,
    later: Any,
    *,
    ignore_relation_id: int | None = None,
) -> bool:
    """新增边「较早 -> 较晚」后，若较晚已能到较早，则生效顺序会成环。"""
    edges = [
        (edge_earlier, edge_later, relation)
        for edge_earlier, edge_later, relation in effective_edges(relations, trench)
        if relation.get("id") != ignore_relation_id
    ]
    return path_between(edges, later, earlier) is not None


def cycle_explanation(
    relations: Iterable[dict[str, Any]],
    trench: Any,
    earlier: Any,
    later: Any,
) -> str:
    """用现成的已核验关系说明为什么会成环。"""
    chain = path_between(effective_edges(relations, trench), later, earlier)
    if not chain:
        return ""
    return "、".join(relation_label(relation) for relation in chain)


def topological_order(
    relations: Iterable[dict[str, Any]],
    trench: Any,
    features: Iterable[dict[str, Any]],
) -> list[str]:
    """按生效关系给探方内遗迹排一个从早到晚的拓扑顺序。

    只有进入过某条已核验关系的遗迹才谈得上「先后」；完全没关系的遗迹
    不参与比较，由调用方另行列为「先后未定」。
    """
    key = norm_trench(trench)
    nodes = {
        norm_feature(row.get("遗迹编号"))
        for row in features
        if norm_trench(row.get("所属探方")) == key and norm_feature(row.get("遗迹编号"))
    }
    incoming: dict[str, int] = {}
    adjacency: dict[str, list[str]] = {}
    for earlier, later, _relation in effective_edges(relations, trench):
        for node in (earlier, later):
            if node not in nodes:
                continue
            incoming.setdefault(node, 0)
            adjacency.setdefault(node, [])
        if earlier in nodes and later in nodes:
            adjacency[earlier].append(later)
            incoming[later] += 1
    queue: deque[str] = deque(sorted(node for node, count in incoming.items() if count == 0))
    order: list[str] = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for nxt in sorted(adjacency.get(node, [])):
            incoming[nxt] -= 1
            if incoming[nxt] == 0:
                queue.append(nxt)
    order.extend(sorted(set(incoming) - set(order)))
    return order


def undetermined_features(
    relations: Iterable[dict[str, Any]],
    trench: Any,
    features: Iterable[dict[str, Any]],
) -> list[str]:
    """没有任何已核验关系的遗迹：先后未定，不能拿顺序凭据去套。"""
    key = norm_trench(trench)
    ordered = set(topological_order(relations, trench, features))
    return sorted(
        norm_feature(row.get("遗迹编号"))
        for row in features
        if norm_trench(row.get("所属探方")) == key
        and norm_feature(row.get("遗迹编号"))
        and norm_feature(row.get("遗迹编号")) not in ordered
    )


_RELATION_PATTERN = re.compile(
    r"^\s*(?P<later>[^\s,，;；:：、]+)\s*(?:打破|切破|打破关系[:：]?|cuts?|cut)\s*(?P<earlier>[^\s,，;；:：、]+)\s*$",
    re.IGNORECASE,
)
_SPLIT_PATTERN = re.compile(r"[;；,，、\n]+")


def parse_relation_text(text: Any) -> tuple[str, str] | None:
    """解析“A 打破 B”这类现场写法，返回 (较晚/打破者, 较早/被打破者)。"""
    match = _RELATION_PATTERN.match(norm_text(text))
    if not match:
        return None
    later = norm_feature(match.group("later"))
    earlier = norm_feature(match.group("earlier"))
    if not later or not earlier or later == earlier:
        return None
    return later, earlier


def parse_relation_statements(text: Any) -> list[tuple[str, str]]:
    """支持“A 打破 B；B 打破 C”这类多段写法，忽略无法识别的自由文本。"""
    statements = []
    for chunk in _SPLIT_PATTERN.split(norm_text(text)):
        parsed = parse_relation_text(chunk)
        if parsed:
            statements.append(parsed)
    return statements


def _first(values: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in values and norm_text(values.get(key)):
            return values.get(key)
    return None


def _truthy(value: Any) -> bool:
    if value is True:
        return True
    return norm_text(value).lower() in {"1", "true", "yes", "是", "已核验", "已签", "核验"}


def parse_relation_values(values: dict[str, Any]) -> dict[str, Any]:
    """兼容中文表单、英文键和“A 打破 B”单字段写法。"""
    trench = _first(values, ["所属探方", "探方", "探方编号", "trench"])
    later = _first(values, ["后序遗迹", "打破遗迹", "打破者", "较晚遗迹", "later"])
    earlier = _first(values, ["前序遗迹", "被打破遗迹", "被打破者", "较早遗迹", "earlier"])
    text = _first(values, ["关系描述", "打破关系", "关系", "description"])
    if text and (not later or not earlier):
        parsed = parse_relation_text(text)
        if parsed:
            later, earlier = parsed
    evidence = _first(values, ["依据说明", "证据说明", "证据", "evidence"])
    operator = _first(values, ["核验人", "记录人", "经办人", "operator", "actor"])
    verify = _truthy(values.get("核验", values.get("verify", False))) or _truthy(
        values.get("核验状态")
    )
    return {
        "trench": norm_text(trench),
        "later": norm_feature(later),
        "earlier": norm_feature(earlier),
        "description": norm_text(text),
        "evidence": norm_text(evidence),
        "operator": norm_text(operator),
        "verify": verify,
    }
