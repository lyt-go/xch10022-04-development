"""地层记录领域服务：在通用动作之外核验探方相对顺序凭据。

层位员为一份地层提交复核时，必须把实际采用的顺序凭据关联到签收；
凭据是否仍可采用按提交当刻回查，校验失败不会改动记录或凭据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.feature_relation import FeatureRelationService
from app.services.ordering import (
    RECEIPT_SIGNED,
    RECEIPT_STALE,
    norm_text,
    norm_trench,
    now_text,
)
from app.store import store

SUBMIT_ACTION = "提交复核"


class StratumRecordService(BaseModuleService):
    MODULE = "stratum_record"
    ENTITY = "地层档案"
    OPERATION_TERM = "确认层位"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "所属探方", "层位编号", "土层描述", "包含物特征", "土质土色",
        "层厚数据", "记录人", "备注说明", "顺序凭据", "签收状态",
    ]
    REQUIRED_FIELDS = ["所属探方", "层位编号", "土层描述"]
    STATUS_ORDER = ["待记录", "已记录", "已复核", "需补充"]
    ACTION_RULES = {"确认层位": "已记录", "提交复核": "已复核", "补充信息": "需补充"}
    NEGATIVE_ACTIONS = []
    EXTRA_MODULES = ["feature_relation", "stratigraphic_credential", "locality_hold"]
    FEATURES = ["order", "receipt"]

    def __init__(self) -> None:
        self.relations = FeatureRelationService()

    # ------------------------------------------------------------------ 登记

    def _create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        entry, missing, message = super()._create_entry(values)
        if entry is None:
            return entry, missing, message
        credential_ref = norm_text(values.get("顺序凭据") or values.get("凭据编号"))
        if credential_ref:
            credential, note = self.relations.resolve_credential(
                {**values, "所属探方": entry.get("所属探方")}
            )
            if credential is None:
                return None, [], note
            entry["顺序凭据"] = credential.get("凭据编号", "")
            entry["顺序表述"] = credential.get("顺序表述", "")
            entry["依据关系"] = list(credential.get("依据关系", []))
            entry["签收状态"] = RECEIPT_SIGNED
            entry["签收时间"] = now_text()
        return entry, [], message

    # ------------------------------------------------------------------ 动作

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action != SUBMIT_ACTION:
            return super()._run_action(entry_id, action, values)

        with store.transaction(
            [self.MODULE, "feature_relation", "stratigraphic_credential", "locality_hold"]
        ):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") == "已复核":
                return None, "该地层已复核，不能重复签收"

            credential_ref = norm_text(
                values.get("顺序凭据")
                or values.get("凭据编号")
                or entry.get("顺序凭据")
            )
            if not credential_ref:
                return None, (
                    "提交复核前必须领取并关联探方相对顺序凭据"
                    "（可按「探方 + 起止遗迹」领取，或引用已签发凭据编号）"
                )

            credential, note = self.relations.resolve_credential(
                {**values, "顺序凭据": credential_ref, "所属探方": entry.get("所属探方")}
            )
            if credential is None:
                return None, f"{note}；本次复核未签收，记录与已签发凭据均保持不变"

            usable, check_message, detail = self.relations.check_credential(credential)
            if not usable:
                return None, f"{check_message}；本次复核未签收"

            # 凭据可用，才把实际使用的顺序凭据落到签收上。
            entry["顺序凭据"] = credential.get("凭据编号", "")
            entry["顺序表述"] = credential.get("顺序表述", "")
            entry["依据关系"] = list(credential.get("依据关系", []))
            entry["依据探方"] = norm_trench(credential.get("所属探方"))
            entry["签收状态"] = RECEIPT_SIGNED
            entry["签收时间"] = now_text()
            entry["凭据回查"] = check_message
            entry["status"] = "已复核"
            entry["pending"] = False
            entry["abnormal"] = False
            if detail.get("暂扣"):
                entry["待补材料"] = detail.get("待补材料", "")
            return entry, f"地层复核已签收，采用{credential.get('凭据编号')}；{check_message}"

    def revoke_receipt(self, entry_id: int, reason: str = "") -> tuple[dict[str, Any] | None, str]:
        """撤回签收时保留凭据编号与依据，只改签收状态，历史仍可回查。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("签收状态") != RECEIPT_SIGNED:
                return None, "该地层没有已签收的记录"
            entry["原有顺序凭据"] = entry.get("顺序凭据", "")
            entry["原有依据关系"] = list(entry.get("依据关系", []))
            entry["签收状态"] = RECEIPT_STALE
            entry["撤回时间"] = now_text()
            entry["撤回原因"] = reason
            entry["status"] = "需补充"
            entry["pending"] = True
            return entry, "签收已撤回，顺序凭据编号与依据关系保留供回查"

    # ------------------------------------------------------- 供前端 / 外部入口

    def trench_order(self, trench: str) -> dict[str, Any]:
        return self.relations.trench_order(trench)

    def check_receipt(self, entry_id: int) -> dict[str, Any]:
        """回查一份已签收地层当前还能否采用它的顺序凭据。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        code = norm_text(entry.get("顺序凭据") or entry.get("原有顺序凭据"))
        credential = None
        if code:
            from app.services.feature_relation import find_credential

            credential = find_credential(store.rows("stratigraphic_credential"), code)
        usable, message, detail = self.relations.check_credential(credential)
        return {
            "ok": usable,
            "message": message,
            "签收状态": entry.get("签收状态", ""),
            "顺序凭据": code,
            "凭据明细": detail,
        }
