"""遗迹记录领域服务。

除了登记遗迹本身，遗迹的「打破关系」在确认时也要过一遍相对先后校验：
只有同探方、已核验的关系参与判断，形成环的新增关系会被拒绝并留下证据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.feature_relation import FeatureRelationService, active_holds, hold_hint
from app.services.ordering import (
    REL_VERIFIED,
    cycle_explanation,
    find_feature,
    norm_feature,
    norm_text,
    norm_trench,
    parse_relation_statements,
    relation_label,
    would_cycle,
)
from app.store import store

FEATURE_MODULE = "feature_record"
RELATION_MODULE = "feature_relation"
HOLD_MODULE = "locality_hold"


class FeatureRecordService(BaseModuleService):
    MODULE = FEATURE_MODULE
    ENTITY = "遗迹档案"
    OPERATION_TERM = "确认遗迹"
    ACTION_HOLD = None
    LIST_FIELDS = ["遗迹编号", "所属探方", "遗迹类型", "开口层位", "打破关系", "记录人", "记录日期", "备注说明"]
    REQUIRED_FIELDS = ["遗迹编号", "所属探方", "遗迹类型"]
    STATUS_ORDER = ["待记录", "已记录", "已绘图", "已发表"]
    ACTION_RULES = {"确认遗迹": "已记录", "完成绘图": "已绘图", "发表记录": "已发表"}
    NEGATIVE_ACTIONS = []
    EXTRA_MODULES = [RELATION_MODULE, "stratigraphic_credential", HOLD_MODULE]
    FEATURES = ["order"]

    def __init__(self) -> None:
        self.relations = FeatureRelationService()

    def _create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        trench = norm_text(values.get("所属探方"))
        feature_no = norm_feature(values.get("遗迹编号"))
        if trench and feature_no:
            clash = find_feature(store.rows(FEATURE_MODULE), trench, feature_no)
            if clash is not None:
                # 同一探方内编号已经用过：沿用既有记录，不重复造一条同号遗迹；
                # 其他探方的同号遗迹各按自己所属探方登记，从不互相合并。
                return clash, [], (
                    f"探方 {norm_trench(trench)} 内已有遗迹 {feature_no}（{clash.get('status')}），"
                    "沿用既有记录，不重复登记"
                )
        return super()._create_entry(values)

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action != "确认遗迹":
            return super()._run_action(entry_id, action, values)

        trench = entry.get("所属探方")
        holds = active_holds(store.rows(HOLD_MODULE))
        if norm_trench(trench) in holds:
            return None, (
                f"探方 {norm_trench(trench)} 的遗迹局部已被暂扣，暂不能确认遗迹"
                + hold_hint(holds[norm_trench(trench)])
            )

        statements = parse_relation_statements(entry.get("打破关系"))
        if not statements:
            # 没填打破关系就按普通确认办理；是否核验由「遗迹先后关系」单独负责。
            return super()._run_action(entry_id, action, values)

        features = store.rows(FEATURE_MODULE)
        relations = store.rows(RELATION_MODULE)
        simulated = list(relations)
        for later, earlier in statements:
            for feature_no in (earlier, later):
                if find_feature(features, trench, feature_no) is None:
                    return None, (
                        f"探方 {norm_trench(trench)} 内没有遗迹 {norm_feature(feature_no)}，"
                        "重名遗迹不能被跨探方自动关联，无法确认这条打破关系"
                    )
            if would_cycle(simulated, trench, earlier, later):
                explanation = cycle_explanation(simulated, trench, earlier, later)
                return None, (
                    f"顺序冲突：{norm_feature(later)} 打破 {norm_feature(earlier)} 会使生效顺序成环"
                    + (f"（现有依据：{explanation}）" if explanation else "")
                    + "；确认未通过，生效顺序保持不变"
                )
            simulated.append(
                {
                    "所属探方": norm_trench(trench),
                    "前序遗迹": norm_feature(earlier),
                    "后序遗迹": norm_feature(later),
                    "status": REL_VERIFIED,
                    "关系编号": "本次待登记",
                }
            )
        confirmed, message = super()._run_action(entry_id, action, values)
        if confirmed is None:
            return confirmed, message
        # 校验通过才落成已核验关系，遗迹记录里的打破关系这才真正进入顺序判断。
        for later, earlier in statements:
            self.relations.register_verified(
                trench, earlier, later,
                operator=norm_text(entry.get("记录人")),
                evidence=norm_text(entry.get("备注说明")),
            )
        return confirmed, message

    def relations_for(self, entry_id: int) -> dict[str, Any]:
        """遗迹自己的先后关系视图：同探方顺序 + 本遗迹相关的关系。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        trench = norm_trench(entry.get("所属探方"))
        feature_no = norm_feature(entry.get("遗迹编号"))
        order = self.relations.trench_order(trench)
        related = [
            relation
            for relation in store.rows(RELATION_MODULE)
            if norm_trench(relation.get("所属探方")) == trench
            and feature_no in (norm_feature(relation.get("前序遗迹")), norm_feature(relation.get("后序遗迹")))
        ]
        return {
            "ok": True,
            "遗迹": f"{trench}/{feature_no}",
            "所属探方": trench,
            "暂扣": order.get("暂扣", False),
            "顺序": order.get("顺序", []),
            "先后未定": order.get("先后未定", []),
            "相关关系": [
                {"关系编号": relation.get("关系编号"),
                 "关系": relation_label(relation),
                 "状态": relation.get("status")}
                for relation in related
            ],
            "未解决证据": order.get("未解决证据", []),
        }
