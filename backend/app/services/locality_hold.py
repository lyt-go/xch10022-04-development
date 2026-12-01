"""遗迹局部暂扣：只冻结某探方的遗迹先后办理，不影响已签发凭据的回查。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.ordering import (
    HOLD_ACTIVE,
    HOLD_RELEASED,
    norm_text,
    norm_trench,
    now_text,
)
from app.store import store


class LocalityHoldService(BaseModuleService):
    MODULE = "locality_hold"
    ENTITY = "遗迹局部暂扣"
    OPERATION_TERM = "暂扣局部"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "所属探方", "暂扣范围", "暂扣原因", "待补材料", "经办人", "暂扣时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["所属探方", "暂扣原因"]
    STATUS_ORDER = [HOLD_ACTIVE, HOLD_RELEASED]
    ACTION_RULES = {"解除暂扣": HOLD_RELEASED}
    NEGATIVE_ACTIONS = []
    FEATURES = ["order"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str], str]:
        entry, missing, message = super()._create_entry(values)
        if entry is None:
            return entry, missing, message
        entry["所属探方"] = norm_trench(entry.get("所属探方"))
        rows = store.rows(self.MODULE)
        existing = next(
            (
                row for row in rows
                if row.get("status") == HOLD_ACTIVE
                and row.get("id") != entry.get("id")
                and norm_trench(row.get("所属探方")) == entry["所属探方"]
            ),
            None,
        )
        if existing is not None:
            # 同一探方只保留一条生效暂扣，重复登记沿用原记录，避免各说各的“还缺什么”。
            rows.remove(entry)
            return existing, [], "该探方已在暂扣中，沿用现有暂扣登记"
        entry["暂扣范围"] = norm_text(values.get("暂扣范围")) or "遗迹先后关系"
        entry["待补材料"] = norm_text(values.get("待补材料")) or "待补材料未登记"
        entry["经办人"] = norm_text(values.get("经办人"))
        entry["暂扣时间"] = now_text()
        entry["pending"] = True
        return entry, [], message

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry, message = super()._run_action(entry_id, action, values)
        if entry is None:
            return entry, message
        if entry.get("status") == HOLD_RELEASED:
            entry["解除时间"] = now_text()
            entry["pending"] = False
        return entry, message

    def trench_order(self, trench: str) -> dict[str, Any]:
        """暂扣模块也提供同一个顺序查询，便于只读回查。

        暂扣期间已核验关系的清单照常返回，只是标记为不可继续办理；
        需要人工判断时，看“待补材料”即可知道场地还缺什么。
        """
        from app.services.feature_relation import FeatureRelationService

        order = FeatureRelationService().trench_order(trench)
        order["仍可回查"] = [item["关系"] for item in order["已核验关系"]]
        return order
