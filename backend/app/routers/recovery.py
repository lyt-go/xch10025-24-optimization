"""异常位置续办与回收交接工作台接口。

路由层只做 HTTP 适配和错误转换，所有幂等、回执归属、阻断与唯一签收规则
均在 app.services.recovery_workbench 中实现。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.recovery_workbench import RecoveryError, recovery_workbench_service

router = APIRouter(prefix="/api/recovery-workbench", tags=["异常续办与回收交接"])


def _call(func, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return func(*args, **kwargs)
    except RecoveryError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        ) from exc


@router.get("/overview")
def recovery_overview() -> dict[str, Any]:
    """三栏工作台：未受理、已受理未完成、已回收。"""
    return recovery_workbench_service.overview()


@router.get("/cases")
def list_recovery_cases(
    bucket: str | None = None,
    device_code: str | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    return recovery_workbench_service.list_cases(
        bucket=bucket, device_code=device_code, keyword=keyword
    )


@router.get("/devices/{device_code}/scope")
def device_recovery_scope(device_code: str) -> dict[str, Any]:
    """从原设备回查本次回收须核范围、A/B 状态及历史回收依据。"""
    return _call(recovery_workbench_service.device_scope, device_code)


@router.get("/cases/{case_key}")
def get_recovery_case(case_key: str) -> dict[str, Any]:
    return {"ok": True, "case": _call(recovery_workbench_service.get_case, case_key)}


@router.post("/cases")
def create_recovery_case(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.create_case, payload or {})


@router.post("/cases/{case_key}/accept")
def accept_recovery_case(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.accept_case, case_key, payload or {})


@router.post("/cases/{case_key}/reconcile")
def reconcile_recovery(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """网络恢复后核对中断回执与真实异常状态，不重复生成处置结果。"""
    return _call(recovery_workbench_service.reconcile, case_key, payload or {})


@router.post("/cases/{case_key}/positions")
def add_recovery_position(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.add_position, case_key, payload or {}, late=False)


@router.post("/cases/{case_key}/late-anomalies")
def report_late_anomaly(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """乙组从另一采集点补报迟到异常，并显式并入原回收申请。"""
    return _call(recovery_workbench_service.add_position, case_key, payload or {}, late=True)


@router.post("/cases/{case_key}/positions/{position_id}/evidence")
def submit_position_evidence(
    case_key: str, position_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    return _call(
        recovery_workbench_service.submit_evidence,
        case_key,
        position_id,
        payload or {},
    )


@router.post("/cases/{case_key}/positions/{position_id}/confirm")
def confirm_position(
    case_key: str, position_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    return _call(
        recovery_workbench_service.confirm_position,
        case_key,
        position_id,
        payload or {},
    )


@router.post("/cases/{case_key}/pickup/consents")
def record_pickup_consent(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.record_pickup_consent, case_key, payload or {})


@router.post("/cases/{case_key}/pickup/decide")
def decide_pickup_assignment(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.decide_pickup_assignment, case_key, payload or {})


@router.post("/cases/{case_key}/pickup/confirm")
def confirm_pickup(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.confirm_pickup, case_key, payload or {})


@router.post("/cases/{case_key}/pickup/return")
def return_pickup(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.return_pickup, case_key, payload or {})


@router.post("/cases/{case_key}/warehouse/submissions")
def submit_warehouse(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.submit_warehouse, case_key, payload or {})


@router.post("/cases/{case_key}/warehouse/sign")
def sign_warehouse(case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _call(recovery_workbench_service.sign_warehouse, case_key, payload or {})
