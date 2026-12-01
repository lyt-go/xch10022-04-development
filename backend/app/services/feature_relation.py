"""遗迹先后关系领域服务。

现场登记“哪一处遗迹打破哪一处遗迹”。只有同探方、已核验的关系才进入
相对先后判断；新增关系若使生效顺序成环就被拒绝并留下冲突证据。
地层复核用的相对顺序凭据由本服务签发与回查。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.ordering import (
    CRED_INVALID,
    CRED_ISSUED,
    HOLD_RELEASED,
    REL_CONFLICT,
    REL_PENDING,
    REL_VERIFIED,
    REL_WITHDRAWN,
    cycle_explanation,
    effective_edges,
    find_feature,
    norm_feature,
    norm_text,
    norm_trench,
    now_text,
    parse_relation_statements,
    parse_relation_values,
    path_between,
    relation_code,
    relation_label,
    topological_order,
    undetermined_features,
    would_cycle,
)
from app.store import store


class _AbortRelation(Exception):
    """在跨模块事务里中止登记；store.transaction 会放弃本次改动。"""


RELATION_MODULE = "feature_relation"
CREDENTIAL_MODULE = "stratigraphic_credential"
LOCALITY_HOLD_MODULE = "locality_hold"
FEATURE_MODULE = "feature_record"
STRATUM_MODULE = "stratum_record"

REL_STATUS_ORDER = [REL_PENDING, REL_VERIFIED, REL_CONFLICT, REL_WITHDRAWN]
REL_ACTIONS = {"核验关系": REL_VERIFIED, "标记冲突": REL_CONFLICT, "撤回关系": REL_WITHDRAWN}



def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def active_holds(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        norm_trench(row.get("所属探方")): row
        for row in rows
        if row.get("status") != HOLD_RELEASED and norm_trench(row.get("所属探方"))
    }


def hold_hint(hold: dict[str, Any] | None) -> str:
    if not hold:
        return ""
    reason = norm_text(hold.get("暂扣原因")) or "原因未填"
    missing = norm_text(hold.get("待补材料")) or "待补材料未登记"
    return f"（暂扣原因：{reason}；场地还缺：{missing}）"


def credential_code(row: dict[str, Any]) -> str:
    return norm_text(row.get("凭据编号"))


def find_credential(rows: list[dict[str, Any]], code: Any) -> dict[str, Any] | None:
    key = norm_text(code).upper()
    return next((row for row in rows if credential_code(row).upper() == key), None)


def credential_matches(
    row: dict[str, Any], trench: str, earlier: str, later: str
) -> bool:
    return (
        norm_trench(row.get("所属探方")) == norm_trench(trench)
        and norm_feature(row.get("前序遗迹")) == norm_feature(earlier)
        and norm_feature(row.get("后序遗迹")) == norm_feature(later)
    )


def issue_credential(
    credentials: list[dict[str, Any]],
    *,
    trench: str,
    earlier: str,
    later: str,
    chain: list[dict[str, Any]],
    operator: str,
    note: str = "",
) -> tuple[dict[str, Any], bool]:
    """签发（或复用）一条相对顺序凭据。新提交不会覆盖同一端点的已签发凭据。"""
    for row in credentials:
        if row.get("status") == CRED_ISSUED and credential_matches(row, trench, earlier, later):
            return row, False
    entry = {
        "id": next_id(credentials),
        "status": CRED_ISSUED,
        "pending": False,
        "abnormal": False,
        "凭据编号": f"CRED-{next_id(credentials):04d}",
        "所属探方": norm_trench(trench),
        "前序遗迹": norm_feature(earlier),
        "后序遗迹": norm_feature(later),
        "顺序表述": f"{norm_feature(later)} 晚于 {norm_feature(earlier)}",
        "依据关系": [relation_code(relation) for relation in chain],
        "依据描述": [relation_label(relation) for relation in chain],
        "签发人": norm_text(operator),
        "签发时间": now_text(),
        "可回查": True,
        "备注说明": note,
    }
    credentials.append(entry)
    return entry, True


def invalidate_dependent_credentials(
    credentials: list[dict[str, Any]], relation_codes: list[str], reason: str
) -> list[dict[str, Any]]:
    """依赖被撤回关系的凭据全部失效，但记录仍在，历史签收可以回查。"""
    wanted = {str(item).upper() for item in relation_codes}
    invalidated = []
    for row in credentials:
        if row.get("status") != CRED_ISSUED:
            continue
        if wanted & {str(item).upper() for item in row.get("依据关系", [])}:
            row["status"] = CRED_INVALID
            row["失效时间"] = now_text()
            row["失效原因"] = reason
            row["可回查"] = True
            invalidated.append(row)
    return invalidated


class FeatureRelationService(BaseModuleService):
    MODULE = RELATION_MODULE
    ENTITY = "遗迹先后关系"
    OPERATION_TERM = "核验关系"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "关系编号", "所属探方", "关系描述", "前序遗迹", "后序遗迹",
        "依据说明", "核验人", "核验时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["所属探方", "关系描述"]
    STATUS_ORDER = REL_STATUS_ORDER
    ACTION_RULES = REL_ACTIONS
    NEGATIVE_ACTIONS = [REL_CONFLICT]
    EXTRA_MODULES = [
        FEATURE_MODULE, CREDENTIAL_MODULE, LOCALITY_HOLD_MODULE, STRATUM_MODULE,
    ]
    FEATURES = ["order", "credentials"]

    # ------------------------------------------------------------------ 查询

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    # ------------------------------------------------------------------ 登记

    def create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        """登记一条遗迹先后关系。

        只接受能唯一定位到同探方遗迹的写法；重名遗迹（如 H17 的 A 与 H18 的 A）
        必须靠探方区分，不能自动串在一起。
        """
        parsed = parse_relation_values(values)
        trench = norm_text(parsed["trench"])
        statements = (
            [(parsed["earlier"], parsed["later"])]
            if parsed["earlier"] and parsed["later"]
            else [(earlier, later) for later, earlier in parse_relation_statements(parsed["description"])]
        )
        if not trench:
            return None, ["所属探方"], ""
        if not statements:
            return None, ["关系描述"], "无法识别打破关系，请按「A 打破 B」填写"

        # 一次请求内的多条关系要么全部成立，要么一条也不落库。
        problem: list = [None, [], ""]
        entries: list[dict[str, Any]] = []
        messages: list[str] = []
        try:
            with store.transaction(self.write_modules()):
                for earlier, later in statements:
                    entry, missing, message = self._create_one(
                        trench, earlier, later, parsed, values
                    )
                    if missing or entry is None:
                        problem = [None, missing, message]
                        raise _AbortRelation
                    entries.append(entry)
                    messages.append(message)
        except _AbortRelation:
            return problem[0], problem[1], problem[2]
        return entries[0], [], "；".join(messages)

    def _create_one(
        self,
        trench: str,
        earlier: str,
        later: str,
        parsed: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        with store.transaction(
            [self.MODULE, FEATURE_MODULE, CREDENTIAL_MODULE, LOCALITY_HOLD_MODULE, STRATUM_MODULE]
        ):
            holds = active_holds(store.rows(LOCALITY_HOLD_MODULE))
            trench_key = norm_trench(trench)
            if trench_key in holds:
                return None, [], (
                    f"探方 {trench_key} 的遗迹局部已被暂扣，暂不能新增先后关系"
                    + hold_hint(holds[trench_key])
                )
            if norm_feature(earlier) == norm_feature(later):
                return None, [], "同一处遗迹不能打破自身"

            features = store.rows(FEATURE_MODULE)
            for feature_no in (earlier, later):
                if find_feature(features, trench, feature_no) is None:
                    return None, [], (
                        f"探方 {norm_trench(trench)} 内没有遗迹 {norm_feature(feature_no)}；"
                        "重名遗迹必须按探方分别登记，不能被自动连在一起"
                    )

            verify_requested = parsed["verify"]
            relations = store.rows(self.MODULE)
            duplicate = next(
                (
                    row
                    for row in relations
                    if row.get("status") in (REL_PENDING, REL_VERIFIED)
                    and credential_matches(row, trench, earlier, later)
                ),
                None,
            )
            if duplicate is not None:
                if duplicate.get("status") == REL_VERIFIED or not verify_requested:
                    return duplicate, [], (
                        f"探方 {norm_trench(trench)} 内已经登记过 {norm_feature(later)} 打破 "
                        f"{norm_feature(earlier)}（{duplicate.get('关系编号')}，{duplicate.get('status')}）"
                    )
                # 已有待核验记录：本次要求核验就直接核验它，不另起一条关系。
                if not would_cycle(
                    relations, trench, earlier, later, ignore_relation_id=duplicate.get("id")
                ):
                    duplicate["status"] = REL_VERIFIED
                    duplicate["pending"] = False
                    duplicate["abnormal"] = False
                    duplicate["核验人"] = parsed["operator"]
                    duplicate["核验时间"] = now_text()
                    return duplicate, [], (
                        f"遗迹先后关系已核验：{duplicate.get('关系描述')}"
                    )
                return duplicate, [], (
                    f"顺序冲突：{norm_feature(later)} 打破 {norm_feature(earlier)} 与已核验关系构成环，"
                    f"保留原记录 {duplicate.get('关系编号')} 待处理，生效顺序不变"
                )

            entry = {
                "id": next_id(relations),
                "status": REL_PENDING,
                "pending": True,
                "abnormal": False,
                "关系编号": f"REL-{next_id(relations):04d}",
                "所属探方": norm_trench(trench),
                "关系描述": f"{norm_feature(later)} 打破 {norm_feature(earlier)}",
                "前序遗迹": norm_feature(earlier),
                "后序遗迹": norm_feature(later),
                "依据说明": parsed["evidence"],
                "核验人": "",
                "核验时间": "",
                "备注说明": norm_text(values.get("备注说明")),
            }
            if verify_requested:
                # 核验即参与生效顺序；成环时记冲突而不是硬写一条环。
                if would_cycle(relations, trench, earlier, later):
                    explanation = cycle_explanation(relations, trench, earlier, later)
                    entry["status"] = REL_CONFLICT
                    entry["pending"] = True
                    entry["abnormal"] = True
                    entry["核验人"] = parsed["operator"]
                    entry["冲突说明"] = (
                        "新增关系会使生效顺序成环，现场证据未采用"
                        + ("；现有依据：" + explanation if explanation else "")
                    )
                    relations.append(entry)
                    return entry, [], (
                        f"顺序冲突：{norm_feature(later)} 打破 {norm_feature(earlier)} 与已核验关系构成环，"
                        f"已登记为冲突证据 {entry['关系编号']}，生效顺序保持不变"
                    )
                entry["status"] = REL_VERIFIED
                entry["pending"] = False
                entry["核验人"] = parsed["operator"]
                entry["核验时间"] = now_text()
            relations.append(entry)
            message = (
                f"遗迹先后关系已核验：{entry['关系描述']}"
                if entry["status"] == REL_VERIFIED
                else f"遗迹先后关系已登记：{entry['关系描述']}，待核验"
            )
            return entry, [], message

    def register_verified(
        self, trench: str, earlier: str, later: str, operator: str = "", evidence: str = ""
    ) -> dict[str, Any] | None:
        """把遗迹记录里已通过校验的打破关系落成已核验关系；已存在则沿用。"""
        relations = store.rows(self.MODULE)
        for row in relations:
            if (
                row.get("status") == REL_VERIFIED
                and credential_matches(row, trench, earlier, later)
            ):
                return row
        if would_cycle(relations, trench, earlier, later):
            return None
        entry = {
            "id": next_id(relations),
            "status": REL_VERIFIED,
            "pending": False,
            "abnormal": False,
            "关系编号": f"REL-{next_id(relations):04d}",
            "所属探方": norm_trench(trench),
            "关系描述": f"{norm_feature(later)} 打破 {norm_feature(earlier)}",
            "前序遗迹": norm_feature(earlier),
            "后序遗迹": norm_feature(later),
            "依据说明": norm_text(evidence) or "遗迹记录确认时一并核验",
            "核验人": norm_text(operator),
            "核验时间": now_text(),
            "备注说明": "",
        }
        relations.append(entry)
        return entry

    # ------------------------------------------------------------------ 动作

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于该模块可执行范围"
        if entry.get("status") == REL_WITHDRAWN:
            return None, "该关系已撤回，不能再流转"
        trench = entry.get("所属探方")
        holds = active_holds(store.rows(LOCALITY_HOLD_MODULE))
        if norm_trench(trench) in holds:
            return (
                None,
                f"探方 {norm_trench(trench)} 的遗迹局部已被暂扣，该关系暂不能流转"
                + hold_hint(holds[norm_trench(trench)]),
            )
        if target == REL_VERIFIED:
            relations = store.rows(self.MODULE)
            if would_cycle(
                relations,
                trench,
                entry.get("前序遗迹"),
                entry.get("后序遗迹"),
                ignore_relation_id=entry.get("id"),
            ):
                entry["status"] = REL_CONFLICT
                entry["pending"] = True
                entry["abnormal"] = True
                entry["冲突说明"] = "核验后会使生效顺序成环，未采用"
                return entry, "顺序冲突：核验这条关系会使生效顺序成环，未改变生效顺序"
        if target == REL_VERIFIED:
            entry["核验人"] = norm_text((values or {}).get("核验人")) or entry.get("核验人", "")
        entry["status"] = target
        entry["pending"] = target != REL_VERIFIED
        entry["abnormal"] = target == REL_CONFLICT
        if target == REL_VERIFIED and not entry.get("核验时间"):
            entry["核验时间"] = now_text()
        if target == REL_WITHDRAWN:
            entry["撤回时间"] = now_text()
            invalidated = invalidate_dependent_credentials(
                store.rows(CREDENTIAL_MODULE),
                [str(entry.get("关系编号", ""))],
                f"依据关系 {entry.get('关系编号')} 已撤回",
            )
            if invalidated:
                return entry, (
                    f"{self.ENTITY}已撤回；依赖它的 {len(invalidated)} 张相对顺序凭据已失效，"
                    "历史签收仍可回查"
                )
        return entry, f"{self.ENTITY}已{action}"

    # ------------------------------------------------ 地层记录 / 层位员使用的接口

    def resolve_credential(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """领取或复核一条相对顺序凭据。

        可传现成凭据编号，也可传「探方 + 起点遗迹 + 终点遗迹」由系统签发。
        已签发的同一端点凭据会被复用，失败提交不会覆盖它。
        """
        code = norm_text(
            values.get("顺序凭据") or values.get("凭据编号") or values.get("credential")
        )
        operator = norm_text(values.get("记录人") or values.get("经办人"))
        credentials = store.rows(CREDENTIAL_MODULE)
        credential = find_credential(credentials, code) if code else None
        if code and credential is None:
            return None, f"顺序凭据 {norm_text(code)} 不存在"

        if credential is not None:
            trench = norm_trench(credential.get("所属探方"))
            earlier = norm_feature(credential.get("前序遗迹"))
            later = norm_feature(credential.get("后序遗迹"))
        else:
            trench = norm_trench(values.get("所属探方") or values.get("探方"))
            earlier = norm_feature(
                values.get("前序遗迹") or values.get("起点遗迹") or values.get("较早遗迹")
            )
            later = norm_feature(
                values.get("后序遗迹") or values.get("终点遗迹") or values.get("较晚遗迹")
            )
            if not (trench and earlier and later):
                return None, "缺少所属探方或起止遗迹，无法领取相对顺序凭据"

        # 暂扣只冻结新签发与关系流转；已签发的凭据本就要能回查，所以这里先查凭据。
        holds = active_holds(store.rows(LOCALITY_HOLD_MODULE))
        if credential is not None:
            reason = norm_text(credential.get("失效原因")) or "已失效"
            if credential.get("status") != CRED_ISSUED:
                return None, (
                    f"顺序凭据 {credential_code(credential)} 已失效（{reason}），本次不能采用"
                    + hold_hint(holds.get(trench))
                )
            relations = [
                row for row in store.rows(self.MODULE)
                if norm_trench(row.get("所属探方")) == trench
            ]
            if path_between(effective_edges(relations, trench), earlier, later) is None:
                return None, (
                    f"顺序凭据 {credential_code(credential)} 的依据关系已不再生效，"
                    "本次不能采用，需回遗迹记录重新确认先后"
                )
            return credential, f"顺序凭据 {credential_code(credential)} 当前仍可采用"

        # 没有现成凭据时才需要新签发，暂扣期间不允许。
        if trench in holds:
            return None, (
                f"探方 {trench} 的遗迹局部已被暂扣，暂不能新签发顺序凭据"
                + hold_hint(holds.get(trench))
            )

        # 凭据能否采用，取决于依据关系此刻是否仍全部生效。
        relations = [row for row in store.rows(self.MODULE) if norm_trench(row.get("所属探方")) == trench]
        chain = path_between(effective_edges(relations, trench), earlier, later)
        if not chain:
            return None, (
                f"探方 {trench} 内没有从 {earlier} 到 {later} 的已核验先后依据，"
                "请回遗迹记录先核验同探方关系"
            )

        with store.transaction([CREDENTIAL_MODULE]):
            live = store.rows(CREDENTIAL_MODULE)
            entry, created = issue_credential(
                live,
                trench=trench,
                earlier=earlier,
                later=later,
                chain=chain,
                operator=operator,
                note=norm_text(values.get("备注说明")),
            )
        if created:
            return entry, f"已领取相对顺序凭据 {credential_code(entry)}"
        return entry, f"顺序凭据 {credential_code(entry)} 已签发，直接复用"

    def check_credential(
        self, credential: dict[str, Any] | None
    ) -> tuple[bool, str, dict[str, Any]]:
        """回查一张凭据此刻是否仍可被本次复核采用。"""
        if credential is None:
            return False, "没有关联顺序凭据，本次复核无法采用探方相对顺序", {}
        code = credential_code(credential)
        trench = norm_trench(credential.get("所属探方"))
        holds = active_holds(store.rows(LOCALITY_HOLD_MODULE))
        rows = store.rows(CREDENTIAL_MODULE)
        live = find_credential(rows, code)
        detail = {
            "凭据编号": code,
            "所属探方": trench,
            "顺序表述": credential.get("顺序表述", ""),
            "依据关系": list(credential.get("依据关系", [])),
            "凭据状态": (live or credential).get("status", ""),
            "可回查": True,
        }
        if live is not None and live.get("status") != CRED_ISSUED:
            reason = norm_text(live.get("失效原因")) or "已失效"
            detail["失效原因"] = reason
            return False, f"顺序凭据 {code} 已失效（{reason}），本次复核不能采用", detail
        if hold := holds.get(trench):
            detail["暂扣"] = True
            detail["待补材料"] = norm_text(hold.get("待补材料"))
            return (
                True,
                f"探方 {trench} 局部暂扣中，已签发凭据仍可回查；场地还缺："
                f"{norm_text(hold.get('待补材料')) or '待补材料未登记'}，补件后即可继续办理",
                detail,
            )
        relations = [row for row in store.rows(self.MODULE) if norm_trench(row.get("所属探方")) == trench]
        chain = path_between(
            effective_edges(relations, trench),
            credential.get("前序遗迹"),
            credential.get("后序遗迹"),
        )
        if not chain:
            return False, f"顺序凭据 {code} 的依据关系已不再生效，本次复核不能采用", detail
        if not set(str(relation_code(row)) for row in chain).issubset(
            {str(item) for item in credential.get("依据关系", [])}
        ):
            detail["当前依据"] = [relation_code(row) for row in chain]
        return True, f"顺序凭据 {code} 当前仍可采用", detail

    def trench_order(self, trench: Any) -> dict[str, Any]:
        """给地层记录一份探方顺序和未解决证据，供复核时引用。"""
        key = norm_trench(trench)
        relations = [row for row in store.rows(self.MODULE) if norm_trench(row.get("所属探方")) == key]
        features = [
            row for row in store.rows(FEATURE_MODULE) if norm_trench(row.get("所属探方")) == key
        ]
        holds = active_holds(store.rows(LOCALITY_HOLD_MODULE))
        hold = holds.get(key)
        return {
            "探方": key,
            "暂扣": hold is not None,
            "暂扣说明": norm_text((hold or {}).get("暂扣原因")),
            "待补材料": norm_text((hold or {}).get("待补材料")),
            "顺序": topological_order(relations, key, features),
            "先后未定": undetermined_features(relations, key, features),
            "已核验关系": [
                {"关系编号": relation_code(row), "关系": relation_label(row)}
                for row in relations
                if row.get("status") == REL_VERIFIED
            ],
            "未解决证据": [
                {
                    "关系编号": relation_code(row),
                    "关系": relation_label(row),
                    "状态": row.get("status"),
                    "说明": norm_text(row.get("冲突说明") or row.get("依据说明")),
                }
                for row in relations
                if row.get("status") in (REL_PENDING, REL_CONFLICT)
            ],
        }

    def all_credentials(self) -> list[dict[str, Any]]:
        return store.rows(CREDENTIAL_MODULE)
