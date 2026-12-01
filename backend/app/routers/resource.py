"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

除通用 CRUD 外，这里挂了几条只读/专用入口：
- GET  /api/{module}/schema                     模块字段、状态、动作
- GET  /api/feature_relation/order              探方先后顺序与未解决证据
- GET  /api/stratum_record/order                同上，供地层复核引用
- GET  /api/locality_hold/order                 同上，供暂扣期间回查
- POST /api/feature_relation/credentials        领取相对顺序凭据
- GET  /api/feature_relation/credentials/{code} 回查凭据是否仍可采用
- GET  /api/stratum_record/{id}/receipt         回查一份地层的签收凭据
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.services.ordering import REL_CONFLICT

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}/schema", response_model=dict)
def module_schema(module: str) -> dict[str, Any]:
    service = require_service(module)
    return {
        "key": module,
        "entity": service.ENTITY,
        "fields": service.LIST_FIELDS,
        "required_fields": service.REQUIRED_FIELDS,
        "statuses": service.STATUS_ORDER,
        "actions": list(service.ACTION_RULES),
        "features": getattr(service, "FEATURES", []),
    }


@router.get("/{module}/order", response_model=dict)
def trench_order(module: str, trench: str = Query(default="")) -> dict[str, Any]:
    """探方内的遗迹先后顺序、已核验关系和未解决证据。"""
    service = require_service(module)
    if not hasattr(service, "trench_order"):
        raise HTTPException(status_code=404, detail=f"{module} 不使用探方先后顺序")
    if not trench.strip():
        raise HTTPException(status_code=422, detail="需要 trench 参数，例如 ?trench=H17")
    return service.trench_order(trench.strip())


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.post("/feature_relation/credentials", response_model=ActionResult)
def claim_credential(payload: EntryPayload) -> ActionResult:
    """为一份地层领取（或复用）相对顺序凭据。"""
    service = require_service("feature_relation")
    credential, message = service.resolve_credential(payload.values)
    return ActionResult(ok=credential is not None, message=message, entry=credential)


@router.get("/feature_relation/credentials", response_model=PageResult[dict])
def list_credentials(
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
) -> PageResult[dict]:
    """凭据台账：已签发与已失效的都保留，供签收回查。"""
    service = require_service("feature_relation")
    items = service.all_credentials()
    if status:
        items = [item for item in items if item.get("status") == status]
    total = len(items)
    start = (page - 1) * size
    return PageResult(items=items[start:start + size], total=total, page=page, size=size)


@router.get("/feature_relation/credentials/{code}", response_model=ActionResult)
def check_credential(code: str) -> ActionResult:
    """回查凭据：返回凭据本身、是否仍可采用，以及暂扣时缺什么材料。"""
    service = require_service("feature_relation")
    from app.services.feature_relation import find_credential

    credential = find_credential(service.all_credentials(), code)
    if credential is None:
        return ActionResult(ok=False, message=f"顺序凭据 {code} 不存在", entry=None)
    usable, message, detail = service.check_credential(credential)
    entry = dict(credential)
    entry["本次可采用"] = usable
    entry["回查说明"] = message
    entry["回查明细"] = detail
    return ActionResult(ok=usable, message=message, entry=entry)


@router.get("/feature_record/{entry_id}/relations", response_model=ActionResult)
def feature_relations(entry_id: int) -> ActionResult:
    service = require_service("feature_record")
    result = service.relations_for(entry_id)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=f"遗迹 {result.get('遗迹', '')} 的先后关系",
        entry=result,
    )


@router.get("/stratum_record/{entry_id}/receipt", response_model=ActionResult)
def stratum_receipt(entry_id: int) -> ActionResult:
    service = require_service("stratum_record")
    result = service.check_receipt(entry_id)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=str(result.get("message", "")),
        entry=result,
    )


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing, message = service.create_entry(payload.values)
    if missing:
        return ActionResult(
            ok=False, message=message or f"缺少必填字段：{'、'.join(missing)}", entry=entry)
    if entry is None:
        return ActionResult(ok=False, message=message or f"{service.ENTITY}未登记", entry=None)
    ok = entry.get("status") != REL_CONFLICT
    return ActionResult(ok=ok, message=message or f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id, payload.action.strip(), payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
