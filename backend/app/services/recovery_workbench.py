"""异常位置续办与设备回收交接领域服务。

核心约束：
1. 网络中断只影响响应送达，不允许客户端重复提交生成第二份处置结果；
2. 回收范围以原申请冻结的异常位置为准，迟到 B 必须显式并入同一申请；
3. 取件回执记录“同一次取件由谁持有”，交回后旧回执失效，库岗只认当前回执；
4. 库岗签收幂等且全单只能实际入库一次，响应丢失后重入只找回原签收；
5. 未办结的异常位置（包括范围外新发现位置）阻断回收；已完成回收的依据快照不随后续发现变化。
"""
from __future__ import annotations

import copy
import hashlib
import secrets
from datetime import datetime
from typing import Any

from app.store import store

MODULE = "recovery_workbench"

STATUS_NOT_ACCEPTED = "未受理"
STATUS_ACCEPTED = "已受理"
STATUS_RECOVERED = "已回收"

BUCKET_LABELS = {
    "not_accepted": "未受理",
    "accepted": "已受理但未完成",
    "recovered": "已回收",
}

DECISION_LABELS = {
    "keep_a": "继续由甲组等候",
    "reassign_to_b": "先确认甲组交回，再由乙组在原申请接续",
}


class RecoveryError(Exception):
    """可预期的业务冲突；路由层转换为 HTTP 错误响应。"""

    def __init__(
        self,
        message: str,
        status_code: int = 409,
        code: str = "recovery_conflict",
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details or {}


class RecoveryWorkbenchService:
    MODULE = MODULE

    # ── 基础读取与展示 ──────────────────────────────────────────────
    def _now(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _rid(self, prefix: str) -> str:
        return f"{prefix}-{datetime.now():%Y%m%d%H%M%S}-{secrets.token_hex(3).upper()}"

    def _cases(self) -> list[dict[str, Any]]:
        return store.rows(MODULE)

    def _find_case(self, cases: list[dict[str, Any]], case_key: str) -> dict[str, Any] | None:
        key = str(case_key)
        return next(
            (
                case
                for case in cases
                if str(case.get("case_no")) == key or str(case.get("id")) == key
            ),
            None,
        )

    def get_case(self, case_key: str) -> dict[str, Any]:
        case = self._find_case(self._cases(), case_key)
        if case is None:
            raise RecoveryError(f"回收单 {case_key} 不存在", 404, "case_not_found")
        return self.public_case(case)

    def list_cases(
        self,
        *,
        bucket: str | None = None,
        device_code: str | None = None,
        keyword: str | None = None,
    ) -> dict[str, Any]:
        cases = [self.public_case(case) for case in self._cases()]
        if bucket:
            wanted = BUCKET_LABELS.get(bucket, bucket)
            cases = [case for case in cases if case.get("bucket") == bucket or case.get("status") == wanted]
        if device_code:
            code = device_code.strip()
            cases = [case for case in cases if case.get("device", {}).get("code") == code]
        if keyword:
            term = keyword.strip().casefold()
            cases = [
                case
                for case in cases
                if term
                in " ".join(
                    [
                        str(case.get("case_no", "")),
                        str(case.get("title", "")),
                        str(case.get("device", {}).get("code", "")),
                        str(case.get("device", {}).get("owner", "")),
                    ]
                ).casefold()
            ]
        return {"items": cases, "total": len(cases)}

    def overview(self) -> dict[str, Any]:
        cases = [self.public_case(case) for case in self._cases()]
        buckets: dict[str, list[dict[str, Any]]] = {key: [] for key in BUCKET_LABELS}
        for case in cases:
            buckets.setdefault(case["bucket"], []).append(
                {
                    "case_no": case["case_no"],
                    "title": case["title"],
                    "status": case["status"],
                    "bucket": case["bucket"],
                    "device_code": case["device"]["code"],
                    "owner": case["device"].get("owner"),
                    "current_holder": case.get("current_holder"),
                    "progress": case["progress"],
                    "blocker_count": len(case.get("blocking_positions", [])),
                    "updated_at": case.get("updated_at"),
                }
            )
        return {
            "counts": {key: len(items) for key, items in buckets.items()},
            "bucket_labels": BUCKET_LABELS,
            "buckets": [
                {"key": key, "label": BUCKET_LABELS[key], "items": buckets.get(key, [])}
                for key in BUCKET_LABELS
            ],
            "cases": cases,
        }

    def device_scope(self, device_code: str) -> dict[str, Any]:
        code = device_code.strip()
        device = next(
            (row for row in store.rows("tracking_device") if str(row.get("设备编号", "")) == code),
            None,
        )
        if device is None:
            raise RecoveryError(f"追踪设备 {code} 不存在", 404, "device_not_found")
        cases = [
            self.public_case(case)
            for case in self._cases()
            if case.get("device", {}).get("code") == code
        ]
        location_records = [
            row for row in store.rows("location_record") if str(row.get("设备编号", "")) == code
        ]
        return {
            "device": device,
            "cases": cases,
            "location_records": location_records,
            "unresolved_location_count": sum(
                1
                for row in location_records
                if row.get("status") == "异常数据" or bool(row.get("abnormal"))
            ),
        }

    # ── 序列化与阻断计算 ────────────────────────────────────────────
    @staticmethod
    def _fingerprint(source: dict[str, Any] | str) -> str:
        if isinstance(source, str):
            payload = {"source_name": source}
        else:
            payload = {key: value for key, value in source.items() if value not in (None, "")}
        canonical = json_dumps(payload)
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _receipt_fingerprint(receipt: dict[str, Any]) -> str:
        return str(receipt.get("source_fingerprint") or RecoveryWorkbenchService._fingerprint(
            receipt.get("source") or {}
        ))

    @staticmethod
    def _current_pickup(case: dict[str, Any]) -> dict[str, Any] | None:
        pickup = case.get("pickup") or {}
        current_id = pickup.get("current_receipt_id")
        receipts = pickup.get("receipts") or []
        for receipt in receipts:
            if receipt.get("receipt_id") == current_id and receipt.get("status") == "valid":
                return receipt
        for receipt in reversed(receipts):
            if receipt.get("is_current") and receipt.get("status") == "valid":
                return receipt
        return None

    def _position_reason(self, position: dict[str, Any]) -> str:
        if position.get("status") == "closed":
            return "已办结"
        if not position.get("adopted_receipt_id"):
            return position.get("source_requirement") or "真实来源缺失，异常位置保持异常"
        return "补证回执已保留，尚待核验办结"

    def _blockers(
        self, case: dict[str, Any], location_rows: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        if case.get("status") == STATUS_RECOVERED:
            return []
        blockers: list[dict[str, Any]] = []
        closed_location_ids = {
            position.get("location_record_id")
            for position in case.get("positions", [])
            if position.get("status") == "closed"
        }
        open_linked_location_ids = {
            position.get("location_record_id")
            for position in case.get("positions", [])
            if position.get("status") != "closed" and position.get("location_record_id") is not None
        }
        for position in case.get("positions", []):
            if position.get("status") != "closed":
                blockers.append(
                    {
                        "type": "anomaly_position",
                        "position_id": position.get("id"),
                        "location_record_id": position.get("location_record_id"),
                        "label": position.get("label") or position.get("id"),
                        "reason": self._position_reason(position),
                    }
                )
        code = str(case.get("device", {}).get("code", ""))
        for location in location_rows or store.rows("location_record"):
            if str(location.get("设备编号", "")) != code:
                continue
            if location.get("status") != "异常数据" and not bool(location.get("abnormal")):
                continue
            if location.get("id") in closed_location_ids or location.get("id") in open_linked_location_ids:
                continue
            blockers.append(
                {
                    "type": "location_record",
                    "position_id": None,
                    "location_record_id": location.get("id"),
                    "label": str(location.get("备注说明") or location.get("数据来源") or f"位置记录{location.get('id')}"),
                    "reason": f"真实位置记录状态为「{location.get('status')}」，仍有异常未办完",
                }
            )
        return blockers

    def _later_discovered_positions(
        self, case: dict[str, Any], location_rows: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        if case.get("status") != STATUS_RECOVERED:
            return []
        frozen_ids = set(case.get("scope", {}).get("frozen_position_ids", []))
        linked_location_ids = {
            position.get("location_record_id")
            for position in case.get("positions", [])
            if position.get("id") in frozen_ids
        }
        completed_at = str(case.get("completed_at") or "")
        code = str(case.get("device", {}).get("code", ""))
        result = []
        for location in location_rows or store.rows("location_record"):
            if str(location.get("设备编号", "")) != code:
                continue
            if location.get("id") in linked_location_ids:
                continue
            recorded_at = str(location.get("记录时间", ""))
            if completed_at and recorded_at and recorded_at >= completed_at:
                result.append(
                    {
                        "location_record_id": location.get("id"),
                        "recorded_at": recorded_at,
                        "status": location.get("status"),
                        "note": "回收完成后发现的位置，不列入本次实际已核回收依据",
                        "included_in_this_recovery": False,
                    }
                )
        return result

    def _receipt_timeline(self, case: dict[str, Any]) -> list[dict[str, Any]]:
        timeline: list[dict[str, Any]] = []

        def add(at: Any, kind: str, title: str, receipt_id: str | None = None, actor: str | None = None, detail: Any = None):
            timeline.append(
                {
                    "at": str(at or ""),
                    "kind": kind,
                    "title": title,
                    "receipt_id": receipt_id,
                    "actor": actor,
                    "detail": detail,
                }
            )

        add(case.get("created_at"), "application", "回收申请发起", actor=case.get("application", {}).get("initiator"))
        add(case.get("accepted_at"), "acceptance", "回收申请受理", actor="回收工作台")
        for position in case.get("positions", []):
            add(position.get("reported_at"), "position_reported", f"{position.get('id')} 异常位置上报", actor=position.get("reported_by"), detail={"position_id": position.get("id")})
            verification = position.get("field_verification")
            if verification:
                add(
                    verification.get("verified_at"),
                    "field_verification",
                    f"{position.get('id')} 现场核验回执",
                    verification.get("receipt_id"),
                    verification.get("actor"),
                    verification.get("result"),
                )
            for receipt in position.get("evidence_receipts", []):
                add(
                    receipt.get("submitted_at"),
                    "evidence_receipt",
                    f"{position.get('id')} 补点来源处置回执",
                    receipt.get("receipt_id"),
                    receipt.get("actor"),
                    {
                        "source": receipt.get("source"),
                        "response_delivery": receipt.get("response_delivery"),
                        "duplicate": receipt.get("duplicate", False),
                    },
                )
            disposition = next(
                (item for item in case.get("disposition_receipts", []) if item.get("position_id") == position.get("id")),
                None,
            )
            if disposition:
                add(
                    disposition.get("created_at"),
                    "disposition_receipt",
                    f"{position.get('id')} 办结处置回执",
                    disposition.get("receipt_id"),
                    disposition.get("actor"),
                    disposition.get("handling_note"),
                )
        pickup = case.get("pickup") or {}
        for consent in pickup.get("consents", []):
            add(consent.get("at"), "pickup_consent", f"{consent.get('group')}交接选择同意", consent.get("receipt_id"), consent.get("actor"), consent.get("agreement"))
        for receipt in pickup.get("receipts", []):
            add(receipt.get("confirmed_at"), "pickup_receipt", f"{receipt.get('group')}确认取件", receipt.get("receipt_id"), receipt.get("actor"), receipt.get("location"))
        for receipt in pickup.get("return_receipts", []):
            add(receipt.get("returned_at") or receipt.get("at"), "pickup_return", f"{receipt.get('group')}交回设备/回执", receipt.get("receipt_id"), receipt.get("actor"), receipt.get("note"))
        for receipt in pickup.get("decision_receipts", []):
            add(receipt.get("decided_at") or receipt.get("at"), "pickup_decision", DECISION_LABELS.get(receipt.get("decision"), receipt.get("decision")), receipt.get("receipt_id"), receipt.get("decided_by"), receipt.get("note"))
        warehouse = case.get("warehouse") or {}
        for submission in warehouse.get("submissions", []):
            add(submission.get("submitted_at"), "warehouse_submission", f"{submission.get('group')}终端提交收库", submission.get("submission_id"), submission.get("actor"))
        signoff = warehouse.get("signoff")
        if signoff:
            add(signoff.get("signed_at"), "warehouse_signoff", "库岗签收并登记实际入库", signoff.get("receipt_id"), signoff.get("clerk"), f"实际取件人：{signoff.get('actual_pickup_actor')}")
        for event in case.get("events", []):
            add(event.get("at"), f"event_{event.get('kind')}", event.get("message"), event.get("receipt_id"), event.get("actor"))
        timeline.sort(key=lambda item: item["at"])
        return timeline

    def public_case(self, case: dict[str, Any], location_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        data = copy.deepcopy(case)
        status = data.get("status")
        data["bucket"] = {
            STATUS_NOT_ACCEPTED: "not_accepted",
            STATUS_ACCEPTED: "accepted",
            STATUS_RECOVERED: "recovered",
        }.get(status, "accepted")
        positions = data.get("positions", [])
        frozen = list(data.get("scope", {}).get("frozen_position_ids", []))
        closed_ids = {p.get("id") for p in positions if p.get("status") == "closed"}
        data["progress"] = {
            "position_total": len(positions),
            "position_closed": len(closed_ids),
            "scope_total": len(frozen),
            "scope_closed": sum(1 for position_id in frozen if position_id in closed_ids),
            "all_scope_closed": all(position_id in closed_ids for position_id in frozen) and bool(frozen),
            "a_closed": any(p.get("id") == "A" and p.get("status") == "closed" for p in positions),
            "b_included": "B" in data.get("scope", {}).get("added_position_ids", []) or any(p.get("id") == "B" for p in positions),
            "b_closed": any(p.get("id") == "B" and p.get("status") == "closed" for p in positions),
        }
        current = self._current_pickup(data)
        data["current_holder"] = (
            {
                "receipt_id": current.get("receipt_id"),
                "actor": current.get("actor"),
                "group": current.get("group"),
                "terminal_id": current.get("terminal_id"),
                "confirmed_at": current.get("confirmed_at"),
                "location": current.get("location"),
            }
            if current
            else None
        )
        blockers = self._blockers(data, location_rows)
        data["blocking_positions"] = blockers
        data["can_sign_warehouse"] = (
            status == STATUS_ACCEPTED
            and data["progress"]["all_scope_closed"]
            and not blockers
            and current is not None
            and any(
                submission.get("pickup_receipt_id") == current["receipt_id"]
                for submission in (data.get("warehouse", {}).get("submissions") or [])
            )
        )
        data["later_discovered_positions"] = self._later_discovered_positions(data, location_rows)
        data["receipt_timeline"] = self._receipt_timeline(data)
        signoff = (data.get("warehouse") or {}).get("signoff")
        if signoff and not signoff.get("adopted_dispositions"):
            scope_ids = set(signoff.get("scope_position_ids") or data.get("scope", {}).get("frozen_position_ids") or [])
            signoff["adopted_dispositions"] = [
                {
                    "position_id": disposition.get("position_id"),
                    "disposition_receipt_id": disposition.get("receipt_id"),
                    "evidence_receipt_id": disposition.get("based_on_evidence_receipt_id"),
                    "adopted_source": disposition.get("adopted_source"),
                    "handling_note": disposition.get("handling_note"),
                    "actor": disposition.get("actor"),
                    "created_at": disposition.get("created_at"),
                }
                for disposition in data.get("disposition_receipts", [])
                if disposition.get("position_id") in scope_ids
            ]
        if signoff:
            data["actual_warehouse_receiver"] = {
                "clerk": signoff.get("clerk"),
                "actual_pickup_actor": signoff.get("actual_pickup_actor"),
                "actual_pickup_group": signoff.get("actual_pickup_group"),
                "pickup_receipt_id": signoff.get("pickup_receipt_id"),
                "signed_at": signoff.get("signed_at"),
                "signoff_receipt_id": signoff.get("receipt_id"),
            }
        return data

    # ── 事务辅助 ────────────────────────────────────────────────────
    def _mutate(self, case_key: str, operation):
        with store.edit_modules([MODULE, "tracking_device", "location_record"]) as docs:
            cases = docs[MODULE]
            case = self._find_case(cases, case_key)
            if case is None:
                raise RecoveryError(f"回收单 {case_key} 不存在", 404, "case_not_found")
            result = operation(case, docs) or {}
            public = self.public_case(case, docs["location_record"])
            result["case"] = public
            return result

    @staticmethod
    def _event(case: dict[str, Any], kind: str, actor: str, message: str, **extra: Any) -> None:
        events = case.setdefault("events", [])
        event = {
            "id": max((int(item.get("id", 0)) for item in events), default=0) + 1,
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "actor": actor,
            "message": message,
        }
        event.update(extra)
        events.append(event)
        case["updated_at"] = event["at"]

    @staticmethod
    def _find_position(case: dict[str, Any], position_id: str) -> dict[str, Any]:
        position = next((p for p in case.get("positions", []) if str(p.get("id")) == str(position_id)), None)
        if position is None:
            raise RecoveryError(f"异常位置 {position_id} 不在回收单 {case.get('case_no')} 中", 404, "position_not_found")
        return position

    @staticmethod
    def _find_location(docs: dict[str, list[dict[str, Any]]], location_id: Any) -> dict[str, Any] | None:
        if location_id is None:
            return None
        return next(
            (row for row in docs["location_record"] if str(row.get("id")) == str(location_id)),
            None,
        )

    # ── 申请受理与网络恢复核对 ─────────────────────────────────────
    def accept_case(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                raise RecoveryError("回收单已完成，不能重复受理", 409, "case_completed")
            if case.get("status") == STATUS_ACCEPTED:
                return {"ok": True, "message": "回收单已受理，返回当前进度", "replayed": True}
            actor = str(payload.get("actor") or "回收工作台值班员").strip()
            now = self._now()
            receipt = {
                "receipt_id": self._rid("ACPT"),
                "kind": "application_acceptance_receipt",
                "case_no": case["case_no"],
                "actor": actor,
                "at": now,
                "note": payload.get("note") or "回收工作台已受理并冻结本次核对范围",
            }
            case["status"] = STATUS_ACCEPTED
            case["accepted_at"] = now
            case.setdefault("acceptance_receipts", []).append(receipt)
            self._event(case, "application_accepted", actor, "回收工作台已受理该回收申请", receipt_id=receipt["receipt_id"])
            return {"ok": True, "message": "回收申请已受理", "receipt": receipt}

        return self._mutate(case_key, operation)

    def reconcile(self, case_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}

        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                signoff = (case.get("warehouse") or {}).get("signoff")
                return {
                    "ok": True,
                    "message": "回收已完成，仅找回原签收与处置回执",
                    "replayed": True,
                    "recovered_receipt_ids": [],
                    "signoff": signoff,
                }
            if payload.get("network_restored", True):
                case["network_state"] = "recovered"
            recovered_ids: list[str] = []
            for position in case.get("positions", []):
                for receipt in position.get("evidence_receipts", []):
                    if receipt.get("response_delivery") == "lost":
                        receipt["response_delivery"] = "confirmed"
                        receipt["reconciled_at"] = self._now()
                        recovered_ids.append(receipt["receipt_id"])
                        self._event(
                            case,
                            "interrupted_receipt_recovered",
                            receipt.get("actor", "终端"),
                            f"网络恢复后核对到中断回执 {receipt['receipt_id']} 已真实落库，采用来源：{receipt.get('source', {}).get('source_name', '')}",
                            receipt_id=receipt["receipt_id"],
                        )
                if not position.get("adopted_receipt_id"):
                    accepted = [
                        receipt
                        for receipt in position.get("evidence_receipts", [])
                        if receipt.get("result_status") == "accepted" and receipt.get("committed")
                    ]
                    if accepted:
                        position["adopted_receipt_id"] = accepted[-1]["receipt_id"]
                location = self._find_location(docs, position.get("location_record_id"))
                if location is not None:
                    position["linked_location_state"] = {
                        "location_record_id": location.get("id"),
                        "status": location.get("status"),
                        "abnormal": bool(location.get("abnormal")),
                        "data_source": location.get("数据来源"),
                    }
                if position.get("status") in {"reported", "supplementing", "evidence_received", "field_verified"} and position.get("adopted_receipt_id"):
                    position["status"] = "evidence_received"
            case["last_reconciled_at"] = self._now()
            self._event(
                case,
                "network_reconciled",
                payload.get("actor") or "值班员",
                f"已核对真实补证结果；找回中断回执 {len(recovered_ids)} 份",
                recovered_receipt_ids=recovered_ids,
            )
            return {
                "ok": True,
                "message": f"网络恢复核对完成，找回 {len(recovered_ids)} 份中断回执",
                "recovered_receipt_ids": recovered_ids,
            }

        return self._mutate(case_key, operation)

    # ── 异常位置补证与办结 ─────────────────────────────────────────
    def submit_evidence(self, case_key: str, position_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                raise RecoveryError("回收单已完成，不能再改变本次已冻结的处置依据", 409, "case_completed")
            position = self._find_position(case, position_id)
            if position.get("status") == "closed":
                adopted = next(
                    (r for r in position.get("evidence_receipts", []) if r.get("receipt_id") == position.get("adopted_receipt_id")),
                    None,
                )
                disposition = next(
                    (d for d in case.get("disposition_receipts", []) if d.get("position_id") == position_id),
                    None,
                )
                if adopted:
                    return {
                        "ok": True,
                        "message": "该异常位置已办结；重复来源仅返回原处置结果",
                        "duplicate": True,
                        "replay": True,
                        "receipt": adopted,
                        "disposition": disposition,
                    }
                raise RecoveryError("异常位置已办结且缺少原回执，不能重复提交", 409)

            idempotency_key = str(payload.get("idempotency_key") or "").strip()
            if idempotency_key:
                for other_position in case.get("positions", []):
                    for receipt in other_position.get("evidence_receipts", []):
                        if receipt.get("idempotency_key") == idempotency_key:
                            return {
                                "ok": True,
                                "message": "同一提交键已受理，返回原有补证回执",
                                "duplicate": False,
                                "replay": True,
                                "receipt": receipt,
                                "position_id": other_position.get("id"),
                            }

            raw_source = payload.get("source")
            if isinstance(raw_source, str):
                source: dict[str, Any] = {"source_name": raw_source.strip()}
            elif isinstance(raw_source, dict):
                source = dict(raw_source)
            else:
                source = {
                    key: payload.get(key)
                    for key in ("source_type", "source_name", "collection_point", "coordinates", "evidence_ref", "note")
                    if payload.get(key) is not None
                }
            for key, value in list(source.items()):
                if value is not None and not isinstance(value, (str, int, float, bool)):
                    source[key] = str(value)
            source_name = str(source.get("source_name") or payload.get("source_name") or "").strip()
            if not source_name:
                raise RecoveryError("请填写真实补证来源名称；来源缺失的异常点不能核销", 400, "source_required")
            source["source_name"] = source_name
            fingerprint = self._fingerprint(source)

            same_source = next(
                (
                    receipt
                    for receipt in position.get("evidence_receipts", [])
                    if self._receipt_fingerprint(receipt) == fingerprint
                ),
                None,
            )
            if same_source is not None:
                return {
                    "ok": True,
                    "message": "同一份来源已生成处置结果，未生成第二份回执",
                    "duplicate": True,
                    "replay": False,
                    "receipt": same_source,
                }

            actor = str(payload.get("actor") or payload.get("operator") or "现场人员").strip()
            group = str(payload.get("group") or payload.get("team") or "").strip()
            terminal_id = str(payload.get("terminal_id") or payload.get("device_terminal") or "").strip()
            now = self._now()
            suffix = str(case.get("case_no", "")).split("-")[-1]
            receipt = {
                "receipt_id": payload.get("receipt_id") or f"EVR-{suffix}-{position_id}-{datetime.now():%H%M%S}-{secrets.token_hex(2).upper()}",
                "kind": "source_supplement_receipt",
                "case_no": case["case_no"],
                "position_id": position_id,
                "actor": actor,
                "group": group,
                "terminal_id": terminal_id,
                "submitted_at": now,
                "idempotency_key": idempotency_key or None,
                "source": source,
                "source_fingerprint": fingerprint,
                "committed": True,
                "response_delivery": "confirmed",
                "result_status": "accepted",
                "adopted": True,
                "duplicate": False,
                "message": "补点来源已持久化，恢复后可按回执号和来源指纹核对",
            }
            position.setdefault("evidence_receipts", []).append(receipt)
            position["adopted_receipt_id"] = receipt["receipt_id"]
            position["status"] = "evidence_received"
            position["missing_source"] = False
            position["source_status"] = "已送达待核验"
            position["last_submitted_at"] = now
            self._event(
                case,
                "evidence_submitted",
                f"{actor}/{group}".strip("/"),
                f"{position_id} 已提交补证来源并生成回执 {receipt['receipt_id']}，实际采用来源：{source_name}",
                receipt_id=receipt["receipt_id"],
                position_id=position_id,
            )
            return {"ok": True, "message": "补证来源已受理并保留处置回执", "receipt": receipt, "duplicate": False, "replay": False}

        return self._mutate(case_key, operation)

    def confirm_position(self, case_key: str, position_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            position = self._find_position(case, position_id)
            note = str(payload.get("handling_note") or payload.get("note") or "").strip()
            if not note:
                raise RecoveryError("办结异常位置时必须填写办理说明", 400, "handling_note_required")
            if position.get("status") == "closed":
                disposition = next(
                    (d for d in case.get("disposition_receipts", []) if d.get("position_id") == position_id),
                    None,
                )
                return {"ok": True, "message": "该异常位置已办结，返回原办理回执", "replay": True, "disposition": disposition}
            adopted_id = position.get("adopted_receipt_id")
            evidence = next(
                (r for r in position.get("evidence_receipts", []) if r.get("receipt_id") == adopted_id),
                None,
            )
            if evidence is None and position.get("evidence_receipts"):
                evidence = position["evidence_receipts"][-1]
                adopted_id = evidence["receipt_id"]
            if evidence is None:
                raise RecoveryError(f"异常位置 {position_id} 来源仍缺失，不能确认办结", 409, "source_missing")

            actor = str(payload.get("actor") or payload.get("verifier") or "值班员").strip()
            now = self._now()
            disposition = {
                "receipt_id": self._rid(f"DSP-{position_id}"),
                "kind": "anomaly_disposition_receipt",
                "case_no": case["case_no"],
                "position_id": position_id,
                "based_on_evidence_receipt_id": evidence["receipt_id"],
                "source_fingerprint": self._receipt_fingerprint(evidence),
                "adopted_source": evidence.get("source"),
                "actor": actor,
                "verifier_role": str(payload.get("verifier_role") or "值班员"),
                "handling_note": note,
                "result": "补证结果核对通过，异常位置已办结",
                "created_at": now,
                "idempotency_key": payload.get("idempotency_key"),
            }
            case.setdefault("disposition_receipts", []).append(disposition)
            position["status"] = "closed"
            position["closed_at"] = now
            position["verified_by"] = actor
            position["handling_note"] = note
            position["disposition_receipt_id"] = disposition["receipt_id"]
            position["adopted_receipt_id"] = evidence["receipt_id"]

            location = self._find_location(docs, position.get("location_record_id"))
            if location is not None:
                source_name = str((evidence.get("source") or {}).get("source_name") or "")
                location["status"] = "已标注"
                location["pending"] = False
                location["abnormal"] = False
                location["补证状态"] = "已办结"
                location["实际采用来源"] = source_name
                location["补证来源回执号"] = evidence["receipt_id"]
                location["补证处置回执号"] = disposition["receipt_id"]
                location["回收单号"] = case["case_no"]
                location["办理说明"] = note
                location["核验人"] = actor

            self._event(
                case,
                "position_closed",
                actor,
                f"{position_id} 已办结；采用来源「{(evidence.get('source') or {}).get('source_name', '')}」；处置回执 {disposition['receipt_id']}",
                receipt_id=disposition["receipt_id"],
                position_id=position_id,
            )
            return {"ok": True, "message": f"异常位置 {position_id} 已确认办结并保留处置回执", "disposition": disposition}

        return self._mutate(case_key, operation)

    def add_position(self, case_key: str, payload: dict[str, Any], *, late: bool = False) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                raise RecoveryError("回收单已完成，新发现位置不能改写本次回收范围", 409, "case_completed")
            position_id = str(payload.get("position_id") or (f"B" if late and not any(p.get("id") == "B" for p in case["positions"]) else f"P{len(case['positions']) + 1}")).strip()
            if any(str(p.get("id")) == position_id for p in case["positions"]):
                raise RecoveryError(f"异常位置编号 {position_id} 已存在", 409, "position_exists")
            code = case["device"]["code"]
            now = self._now()
            location_id = payload.get("location_record_id")
            if location_id is None and payload.get("create_location_record", True):
                location_rows = docs["location_record"]
                location_id = max((int(row.get("id", 0)) for row in location_rows), default=0) + 1
                location_row = {
                    "id": location_id,
                    "status": "异常数据",
                    "pending": True,
                    "abnormal": True,
                    "设备编号": code,
                    "经纬度": str(payload.get("coordinates") or payload.get("经纬度") or ""),
                    "海拔高度": str(payload.get("altitude") or payload.get("海拔高度") or ""),
                    "移动速度": str(payload.get("speed") or payload.get("移动速度") or "0.0km/h"),
                    "温度读数": str(payload.get("temperature") or payload.get("温度读数") or ""),
                    "记录时间": str(payload.get("reported_at") or now),
                    "数据来源": str(payload.get("source_name") or payload.get("data_source") or "现场补报来源待核验"),
                    "备注说明": str(payload.get("anomaly_summary") or payload.get("summary") or payload.get("label") or "新补报异常位置"),
                }
                location_rows.append(location_row)

            include_in_scope = payload.get("include_in_original_scope")
            scope_role = (
                "late_original_application"
                if late or include_in_scope is True
                else "additional_blocking"
            )
            position: dict[str, Any] = {
                "id": position_id,
                "label": str(payload.get("label") or f"异常位置 {position_id}"),
                "location_record_id": location_id,
                "location_module": "location_record",
                "collection_point": str(payload.get("collection_point") or payload.get("采集点") or ""),
                "reported_at": str(payload.get("reported_at") or now),
                "reported_by": str(payload.get("reported_by") or payload.get("actor") or ("乙组" if late else "")),
                "anomaly_summary": str(payload.get("anomaly_summary") or payload.get("summary") or ""),
                "status": "reported",
                "source_requirement": str(payload.get("source_requirement") or "需补交真实来源并核验"),
                "missing_source": True,
                "scope_role": scope_role,
                "evidence_receipts": [],
                "adopted_receipt_id": None,
                "disposition_receipt_id": None,
                "handling_note": None,
                "verified_by": None,
                "closed_at": None,
            }
            verification = None
            if payload.get("field_verified"):
                verification = {
                    "receipt_id": payload.get("verification_receipt_id") or self._rid(f"VER-{position_id}"),
                    "kind": "field_verification_receipt",
                    "actor": str(payload.get("actor") or "现场人员"),
                    "group": str(payload.get("group") or ""),
                    "terminal_id": str(payload.get("terminal_id") or ""),
                    "verified_at": now,
                    "location": position["collection_point"],
                    "result": str(payload.get("verification_note") or "现场核验通过"),
                    "authorized_pickup": bool(payload.get("authorized_pickup", True)),
                    "note": payload.get("verification_note") or "",
                }
                position["field_verification"] = verification
                position["status"] = "field_verified"

            case["positions"].append(position)
            scope = case.setdefault("scope", {})
            if scope_role == "late_original_application":
                scope.setdefault("added_position_ids", []).append(position_id)
                scope.setdefault("frozen_position_ids", []).append(position_id)
                scope["scope_version"] = int(scope.get("scope_version", 1)) + 1
            else:
                scope.setdefault("additional_blocking_position_ids", []).append(position_id)
            report_receipt = {
                "receipt_id": self._rid(f"RPT-{position_id}"),
                "kind": "position_report_receipt",
                "case_no": case["case_no"],
                "position_id": position_id,
                "at": now,
                "actor": position["reported_by"],
                "scope_role": scope_role,
            }
            self._event(
                case,
                "late_position_reported" if late else "extra_position_reported",
                position["reported_by"],
                f"已补报异常位置 {position_id}；{'并入原回收申请范围' if scope_role == 'late_original_application' else '作为范围外未办结点阻断回收'}；回执 {report_receipt['receipt_id']}",
                receipt_id=report_receipt["receipt_id"],
                position_id=position_id,
            )
            return {"ok": True, "message": f"异常位置 {position_id} 已登记", "position": position, "report_receipt": report_receipt, "field_verification": verification}

        return self._mutate(case_key, operation)

    # ── 取件回执、同意与归属切换 ────────────────────────────────────
    def record_pickup_consent(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            pickup = case.setdefault("pickup", {})
            group = str(payload.get("group") or "").strip()
            if not group:
                raise RecoveryError("必须填写同意交接选择的组别", 400, "group_required")
            receipt = {
                "receipt_id": payload.get("receipt_id") or self._rid("CONSENT"),
                "kind": "pickup_consent_receipt",
                "case_no": case["case_no"],
                "group": group,
                "actor": str(payload.get("actor") or group),
                "terminal_id": str(payload.get("terminal_id") or ""),
                "at": self._now(),
                "agreement": str(payload.get("agreement") or "同意交回重派或保留接领"),
                "note": payload.get("note") or "",
            }
            consents = pickup.setdefault("consents", [])
            consents[:] = [item for item in consents if item.get("group") != group]
            consents.append(receipt)
            self._event(case, "pickup_consent_recorded", f"{receipt['actor']}/{group}", f"{group}已记录交接选择同意：{receipt['agreement']}", receipt_id=receipt["receipt_id"])
            return {"ok": True, "message": f"{group}的交接同意已写入可查回执", "receipt": receipt}

        return self._mutate(case_key, operation)

    def decide_pickup_assignment(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            raw_decision = str(payload.get("decision") or "").strip()
            aliases = {
                "keep_a": "keep_a",
                "继续由甲等候": "keep_a",
                "保留接领": "keep_a",
                "甲组继续": "keep_a",
                "reassign_to_b": "reassign_to_b",
                "交回重派": "reassign_to_b",
                "甲交回后由乙接续": "reassign_to_b",
                "乙接续": "reassign_to_b",
            }
            decision = aliases.get(raw_decision)
            if decision is None:
                raise RecoveryError("decision 必须是 keep_a 或 reassign_to_b", 400, "invalid_decision")
            pickup = case.setdefault("pickup", {})
            consented_groups = {item.get("group") for item in pickup.get("consents", [])}
            payload_groups = set(payload.get("consent_groups") or [])
            if not payload.get("consent_confirmed", False) and not {"甲组", "乙组"}.issubset(consented_groups | payload_groups):
                raise RecoveryError("需甲、乙两组均同意交回重派或保留接领后，工作台才能裁决归属", 409, "consent_required")
            current = self._current_pickup(case)
            if decision == "keep_a" and current is None:
                raise RecoveryError("选择继续由甲组等候，但当前没有甲组有效取件回执", 409, "no_current_pickup")
            now = self._now()
            receipt = {
                "receipt_id": self._rid("DEC"),
                "kind": "pickup_assignment_decision",
                "case_no": case["case_no"],
                "decision": decision,
                "decision_label": DECISION_LABELS[decision],
                "decided_by": str(payload.get("actor") or payload.get("decided_by") or "回收工作台值班员"),
                "decided_at": now,
                "consent_groups": sorted(consented_groups | payload_groups | {"甲组", "乙组"} if payload.get("consent_confirmed") else consented_groups | payload_groups),
                "current_holder_before": current.get("actor") if current else None,
                "current_pickup_receipt_id_before": current.get("receipt_id") if current else None,
                "note": payload.get("note") or (
                    "继续由甲组持有效取件回执等候" if decision == "keep_a"
                    else "先确认甲组交回并使旧回执失效，再由乙组在同一原回收申请下确认接续取件"
                ),
            }
            pickup["decision"] = decision
            pickup["decision_receipt"] = receipt
            pickup.setdefault("decision_receipts", []).append(receipt)
            self._event(
                case,
                "pickup_assignment_decided",
                receipt["decided_by"],
                f"回收工作台裁决：{receipt['decision_label']}；回执 {receipt['receipt_id']}",
                receipt_id=receipt["receipt_id"],
            )
            return {"ok": True, "message": receipt["decision_label"], "receipt": receipt}

        return self._mutate(case_key, operation)

    def confirm_pickup(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                raise RecoveryError("回收单已完成，不能再确认取件", 409, "case_completed")
            pickup = case.setdefault("pickup", {})
            actor = str(payload.get("actor") or payload.get("holder") or "").strip()
            group = str(payload.get("group") or "").strip()
            terminal_id = str(payload.get("terminal_id") or "").strip()
            if not actor or not group or not terminal_id:
                raise RecoveryError("确认取件必须提供取件人、组别和手持终端编号", 400, "pickup_identity_required")
            idempotency_key = str(payload.get("idempotency_key") or "").strip()
            if idempotency_key:
                existing = next((r for r in pickup.get("receipts", []) if r.get("idempotency_key") == idempotency_key), None)
                if existing:
                    return {"ok": True, "message": "同一取件确认键已受理，返回原取件回执", "replay": True, "receipt": existing}
            for receipt in pickup.get("receipts", []):
                if receipt.get("terminal_id") == terminal_id and receipt.get("status") == "valid" and receipt.get("is_current"):
                    return {"ok": True, "message": "该终端已有当前有效取件回执", "replay": True, "receipt": receipt}
            current = self._current_pickup(case)
            if current is not None:
                raise RecoveryError(
                    f"本次取件已有当前持有人 {current.get('actor')}（{current.get('receipt_id')}）；"
                    "切换持有人须先由原组确认交回并完成工作台重派决定",
                    409,
                    "pickup_already_held",
                    {"current_receipt_id": current.get("receipt_id"), "current_holder": current.get("actor")},
                )
            now = self._now()
            receipt = {
                "receipt_id": payload.get("receipt_id") or self._rid("PICK"),
                "kind": "pickup_receipt",
                "case_no": case["case_no"],
                "device_code": case["device"]["code"],
                "pickup_no": payload.get("pickup_no") or f"PICK-{datetime.now():%Y%m%d}-{case['device']['code']}",
                "actor": actor,
                "group": group,
                "holder": payload.get("holder") or actor,
                "terminal_id": terminal_id,
                "confirmed_at": now,
                "location": str(payload.get("location") or case["device"].get("handoff_point") or ""),
                "status": "valid",
                "is_current": True,
                "idempotency_key": idempotency_key or None,
                "note": payload.get("note") or "手持终端确认接领本次取件",
                "returned_at": None,
                "return_receipt_id": None,
                "superseded_by": None,
            }
            pickup.setdefault("receipts", []).append(receipt)
            pickup["current_receipt_id"] = receipt["receipt_id"]
            self._event(case, "pickup_confirmed", f"{actor}/{group}", f"{group}终端确认接领，当前持有人写入回执 {receipt['receipt_id']}", receipt_id=receipt["receipt_id"])
            return {"ok": True, "message": f"{group}已成为本次取件当前持有人", "receipt": receipt}

        return self._mutate(case_key, operation)

    def return_pickup(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            pickup = case.setdefault("pickup", {})
            target_id = str(payload.get("pickup_receipt_id") or payload.get("receipt_id") or "").strip()
            target = next((r for r in pickup.get("receipts", []) if r.get("receipt_id") == target_id), None) if target_id else self._current_pickup(case)
            if target is None:
                raise RecoveryError("未找到要交回的有效取件回执", 404, "pickup_receipt_not_found")
            if target.get("status") == "returned":
                existing_return = next(
                    (r for r in pickup.get("return_receipts", []) if r.get("original_pickup_receipt_id") == target["receipt_id"]),
                    None,
                )
                return {"ok": True, "message": "该取件回执已交回，返回原交回回执", "replay": True, "return_receipt": existing_return, "pickup_receipt": target}
            if target.get("status") != "valid":
                raise RecoveryError(f"取件回执 {target.get('receipt_id')} 状态为 {target.get('status')}，不能交回", 409, "pickup_receipt_invalid")
            if pickup.get("decision") != "reassign_to_b" and not payload.get("directed_by_workbench", False):
                raise RecoveryError("请先由回收工作台作出“甲交回后由乙接续”的重派决定，再确认交回", 409, "decision_required")
            now = self._now()
            target["status"] = "returned"
            target["is_current"] = False
            target["returned_at"] = now
            return_receipt = {
                "receipt_id": self._rid("RET"),
                "kind": "pickup_return_receipt",
                "case_no": case["case_no"],
                "device_code": case["device"]["code"],
                "original_pickup_receipt_id": target["receipt_id"],
                "actor": target.get("actor"),
                "group": target.get("group"),
                "terminal_id": target.get("terminal_id"),
                "returned_at": now,
                "location": str(payload.get("location") or target.get("location") or case["device"].get("handoff_point") or ""),
                "note": payload.get("note") or "原取件组在交接点确认交回；旧取件回执随即失效，不能用于库岗签收。",
            }
            target["return_receipt_id"] = return_receipt["receipt_id"]
            pickup.setdefault("return_receipts", []).append(return_receipt)
            pickup["current_receipt_id"] = None
            self._event(
                case,
                "pickup_returned",
                f"{target.get('actor')}/{target.get('group')}",
                f"原组已确认交回，旧回执 {target['receipt_id']} 失效；交回回执 {return_receipt['receipt_id']}",
                receipt_id=return_receipt["receipt_id"],
            )
            return {"ok": True, "message": "甲组交回已确认，旧取件回执不能再用于签收", "return_receipt": return_receipt, "pickup_receipt": target}

        return self._mutate(case_key, operation)

    # ── 终端收库提交与库岗唯一签收 ─────────────────────────────────
    def submit_warehouse(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            if case.get("status") == STATUS_RECOVERED:
                signoff = (case.get("warehouse") or {}).get("signoff")
                return {"ok": True, "message": "设备已签收入库，重复提交只找回原签收", "replay": True, "signoff": signoff}
            scope_ids = list(case.get("scope", {}).get("frozen_position_ids", []))
            open_scope = [pid for pid in scope_ids if not any(p.get("id") == pid and p.get("status") == "closed" for p in case.get("positions", []))]
            if open_scope:
                raise RecoveryError(f"回收范围内异常位置尚未全部办结：{'、'.join(open_scope)}", 409, "scope_not_closed")
            warehouse = case.setdefault("warehouse", {})
            submissions = warehouse.setdefault("submissions", [])
            idempotency_key = str(payload.get("idempotency_key") or "").strip()
            if idempotency_key:
                existing = next((s for s in submissions if s.get("idempotency_key") == idempotency_key), None)
                if existing:
                    return {"ok": True, "message": "同一收库提交键已受理，返回原终端收库回执", "replay": True, "submission": existing}

            actor = str(payload.get("actor") or payload.get("holder") or "").strip()
            group = str(payload.get("group") or "").strip()
            terminal_id = str(payload.get("terminal_id") or "").strip()
            pickup = case.get("pickup") or {}
            pickup_receipt = None
            pickup_receipt_id = str(payload.get("pickup_receipt_id") or "").strip()
            if pickup_receipt_id:
                pickup_receipt = next((r for r in pickup.get("receipts", []) if r.get("receipt_id") == pickup_receipt_id), None)
                if pickup_receipt is None:
                    raise RecoveryError(f"取件回执 {pickup_receipt_id} 不存在", 404, "pickup_receipt_not_found")
            elif actor or group or terminal_id:
                pickup_receipt = next(
                    (
                        r
                        for r in pickup.get("receipts", [])
                        if (not actor or r.get("actor") == actor or r.get("holder") == actor)
                        and (not group or r.get("group") == group)
                        and (not terminal_id or r.get("terminal_id") == terminal_id)
                    ),
                    None,
                )
            if pickup_receipt is None and terminal_id:
                # 乙组在保留甲持件分支下可能只有现场核验回执；仍记录终端提交，但不能作为当前取件签收依据。
                verification = next(
                    (
                        p.get("field_verification")
                        for p in case.get("positions", [])
                        if p.get("field_verification", {}).get("terminal_id") == terminal_id
                        or (group and p.get("field_verification", {}).get("group") == group)
                    ),
                    None,
                )
            else:
                verification = None

            now = self._now()
            submission = {
                "submission_id": payload.get("submission_id") or self._rid("WH-SUB"),
                "kind": "warehouse_intake_submission",
                "case_no": case["case_no"],
                "actor": actor or (pickup_receipt or {}).get("actor", ""),
                "group": group or (pickup_receipt or {}).get("group", ""),
                "terminal_id": terminal_id or (pickup_receipt or {}).get("terminal_id", ""),
                "pickup_receipt_id": (pickup_receipt or {}).get("receipt_id"),
                "terminal_verification_receipt_id": (verification or {}).get("receipt_id"),
                "submitted_at": now,
                "idempotency_key": idempotency_key or None,
                "note": payload.get("note") or "终端提交收库核对",
                "status": "submitted",
                "signoff_receipt_id": None,
                "pickup_receipt_status": (pickup_receipt or {}).get("status"),
                "pickup_is_current": bool(pickup_receipt and pickup_receipt.get("is_current") and pickup_receipt.get("status") == "valid"),
                "signable": bool(pickup_receipt and self._current_pickup(case) and pickup_receipt["receipt_id"] == self._current_pickup(case)["receipt_id"]),
            }
            duplicate = next(
                (
                    s
                    for s in submissions
                    if s.get("pickup_receipt_id") == submission["pickup_receipt_id"]
                    and s.get("actor") == submission["actor"]
                    and s.get("terminal_id") == submission["terminal_id"]
                    and submission["pickup_receipt_id"] is not None
                ),
                None,
            )
            if duplicate is not None:
                return {"ok": True, "message": "该取件终端已提交过收库，未重复登记", "duplicate": True, "replay": True, "submission": duplicate}
            submissions.append(submission)
            self._event(
                case,
                "warehouse_submitted",
                f"{submission['actor']}/{submission['group']}",
                f"终端提交收库 {submission['submission_id']}，关联取件回执 {submission['pickup_receipt_id'] or '无当前取件回执'}",
                receipt_id=submission["submission_id"],
            )
            message = "收库提交已保留"
            if not submission["signable"]:
                message += "；但关联回执不是当前有效取件回执，库岗签收时将核对拦截"
            return {"ok": True, "message": message, "submission": submission}

        return self._mutate(case_key, operation)

    def sign_warehouse(self, case_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        def operation(case: dict[str, Any], docs):
            warehouse = case.setdefault("warehouse", {})
            existing_signoff = warehouse.get("signoff")
            if existing_signoff is not None or case.get("status") == STATUS_RECOVERED:
                return {
                    "ok": True,
                    "message": "库岗已签收；重新进入原回收只找回本次签收，不要求另一组重复送交设备",
                    "replayed": True,
                    "signoff": existing_signoff,
                }

            blockers = self._blockers(case, docs["location_record"])
            if blockers:
                raise RecoveryError(
                    "仍有异常位置未办完，追踪设备不能回收通过",
                    409,
                    "unresolved_anomaly",
                    {"blockers": blockers},
                )
            scope_ids = list(case.get("scope", {}).get("frozen_position_ids", []))
            if not scope_ids or not all(
                any(p.get("id") == pid and p.get("status") == "closed" for p in case.get("positions", []))
                for pid in scope_ids
            ):
                raise RecoveryError("本次回收范围内 A/B 等异常尚未全部确认办结", 409, "scope_not_closed")

            submissions = warehouse.get("submissions", [])
            submission_id = str(payload.get("submission_id") or "").strip()
            pickup_receipt_id = str(payload.get("pickup_receipt_id") or "").strip()
            submission = next((s for s in submissions if s.get("submission_id") == submission_id), None) if submission_id else None
            if submission is None and pickup_receipt_id:
                submission = next((s for s in submissions if s.get("pickup_receipt_id") == pickup_receipt_id), None)
            if submission is None:
                current = self._current_pickup(case)
                if current is not None:
                    submission = next((s for s in submissions if s.get("pickup_receipt_id") == current["receipt_id"]), None)
            if submission is None:
                raise RecoveryError("缺少当前取件人终端的收库提交，请先由当前持有效取件回执的一组提交", 409, "warehouse_submission_required")

            pickup = case.get("pickup") or {}
            linked_receipt = next(
                (r for r in pickup.get("receipts", []) if r.get("receipt_id") == submission.get("pickup_receipt_id")),
                None,
            )
            current_receipt = self._current_pickup(case)
            if (
                linked_receipt is None
                or current_receipt is None
                or linked_receipt.get("receipt_id") != current_receipt.get("receipt_id")
                or linked_receipt.get("status") != "valid"
                or not linked_receipt.get("is_current")
            ):
                old_id = (linked_receipt or {}).get("receipt_id") or submission.get("pickup_receipt_id")
                current_desc = (
                    f"{current_receipt.get('actor')}（{current_receipt.get('receipt_id')}）" if current_receipt else "无当前有效回执"
                )
                raise RecoveryError(
                    "收库签收核对失败：只能为当前持有效取件回执的一组登记入库；旧组已交回的回执不能代替新组提交",
                    409,
                    "current_pickup_receipt_required",
                    {
                        "submission_id": submission.get("submission_id"),
                        "linked_pickup_receipt_id": old_id,
                        "current_holder": current_desc,
                    },
                )

            clerk = str(payload.get("clerk") or payload.get("warehouse_staff") or "库岗").strip()
            now = self._now()
            basis_receipt_ids: list[str] = []
            adopted_dispositions: list[dict[str, Any]] = []
            for position_id in scope_ids:
                position = next((p for p in case.get("positions", []) if p.get("id") == position_id), None)
                if position is None:
                    continue
                if position.get("adopted_receipt_id"):
                    basis_receipt_ids.append(position["adopted_receipt_id"])
                disposition = next(
                    (d for d in case.get("disposition_receipts", []) if d.get("position_id") == position_id),
                    None,
                )
                if disposition:
                    basis_receipt_ids.append(disposition["receipt_id"])
                    adopted_dispositions.append(
                        {
                            "position_id": position_id,
                            "disposition_receipt_id": disposition["receipt_id"],
                            "evidence_receipt_id": disposition.get("based_on_evidence_receipt_id"),
                            "adopted_source": disposition.get("adopted_source"),
                            "handling_note": disposition.get("handling_note"),
                            "actor": disposition.get("actor"),
                            "created_at": disposition.get("created_at"),
                        }
                    )
            signoff = {
                "receipt_id": payload.get("signoff_receipt_id") or self._rid("WH-IN"),
                "kind": "warehouse_inbound_signoff",
                "case_no": case["case_no"],
                "device_code": case["device"]["code"],
                "clerk": clerk,
                "clerk_role": "库岗",
                "signed_at": now,
                "submission_id": submission["submission_id"],
                "warehouse_submission_snapshot": {
                    "actor": submission.get("actor"),
                    "group": submission.get("group"),
                    "terminal_id": submission.get("terminal_id"),
                    "submitted_at": submission.get("submitted_at"),
                },
                "pickup_receipt_id": current_receipt["receipt_id"],
                "actual_pickup_actor": current_receipt.get("actor"),
                "actual_pickup_group": current_receipt.get("group"),
                "terminal_id": current_receipt.get("terminal_id"),
                "inbound_location": str(payload.get("location") or case["device"].get("warehouse") or ""),
                "result": "库岗核对当前取件人终端回执后，登记一次实际入库",
                "idempotency_key": payload.get("idempotency_key"),
                "scope_position_ids": list(scope_ids),
                "basis_receipt_ids": basis_receipt_ids,
                "adopted_dispositions": adopted_dispositions,
                "replayed": False,
            }
            warehouse["signoff"] = signoff
            submission["status"] = "signed"
            submission["signoff_receipt_id"] = signoff["receipt_id"]
            case["status"] = STATUS_RECOVERED
            case["completed_at"] = now
            case["scope"]["completed_basis_receipt_ids"] = basis_receipt_ids
            self._event(
                case,
                "warehouse_signed",
                clerk,
                f"库岗核对当前取件人 {current_receipt.get('actor')} 的回执 {current_receipt['receipt_id']} 后，登记唯一一次实际入库；签收回执 {signoff['receipt_id']}",
                receipt_id=signoff["receipt_id"],
            )

            device = next(
                (row for row in docs["tracking_device"] if str(row.get("设备编号")) == case["device"]["code"]),
                None,
            )
            if device is not None:
                device["status"] = "已回收"
                device["pending"] = False
                device["abnormal"] = False
                device["回收单号"] = case["case_no"]
                device["入库签收回执号"] = signoff["receipt_id"]
                device["实际签收取件人"] = current_receipt.get("actor")
                device["回收完成时间"] = now
            return {"ok": True, "message": "库岗已核对当前有效取件回执并登记一次实际入库", "signoff": signoff, "replayed": False}

        return self._mutate(case_key, operation)

    # ── 新建回收单（便于独立演练/测试） ─────────────────────────────
    def create_case(self, payload: dict[str, Any]) -> dict[str, Any]:
        device_code = str(payload.get("device_code") or payload.get("device", {}).get("code") or "").strip()
        if not device_code:
            raise RecoveryError("必须提供 device_code", 400, "device_required")
        device = next((row for row in store.rows("tracking_device") if str(row.get("设备编号", "")) == device_code), None)
        if device is None:
            raise RecoveryError(f"追踪设备 {device_code} 不存在", 404, "device_not_found")
        case_no = str(payload.get("case_no") or f"RC-{datetime.now():%Y%m%d%H%M%S}-{device_code}").strip()
        with store.edit_modules([MODULE]) as docs:
            if self._find_case(docs[MODULE], case_no):
                raise RecoveryError(f"回收单 {case_no} 已存在", 409, "case_exists")
            now = self._now()
            accepted = bool(payload.get("accept", False))
            case = {
                "id": max((int(row.get("id", 0)) for row in docs[MODULE]), default=0) + 1,
                "case_no": case_no,
                "title": payload.get("title") or f"{device_code} 异常位置续办与回收交接",
                "status": STATUS_ACCEPTED if accepted else STATUS_NOT_ACCEPTED,
                "created_at": now,
                "accepted_at": now if accepted else None,
                "completed_at": None,
                "updated_at": now,
                "network_state": "online",
                "device": {
                    "module": "tracking_device",
                    "id": device.get("id"),
                    "code": device_code,
                    "name": device.get("设备类型", ""),
                    "wearer": device.get("佩戴对象", ""),
                    "owner": payload.get("owner") or device.get("负责人", ""),
                    "warehouse": payload.get("warehouse") or "保护区库房",
                    "handoff_point": payload.get("handoff_point") or "取件交接点",
                },
                "application": {"initiator": payload.get("initiator") or device.get("负责人", ""), "role": "设备负责人", "submitted_at": now, "reason": payload.get("reason") or "设备回收前核对异常补证结果"},
                "scope": {"original_position_ids": [], "added_position_ids": [], "frozen_position_ids": [], "scope_version": 1, "completed_basis_receipt_ids": []},
                "positions": [],
                "pickup": {"handoff_point": case["device"]["handoff_point"], "current_receipt_id": None, "decision": None, "decision_receipt": None, "consents": [], "receipts": [], "return_receipts": [], "decision_receipts": []},
                "warehouse": {"submissions": [], "signoff": None},
                "disposition_receipts": [],
                "events": [{"id": 1, "at": now, "kind": "application_created", "actor": case["application"]["initiator"], "message": "回收申请已创建"}],
            }
            for index, raw_position in enumerate(payload.get("positions") or [], start=1):
                position_payload = dict(raw_position)
                position_payload.setdefault("position_id", raw_position.get("id") or f"P{index}")
                # 复用 add_position 的规范化逻辑：先挂到临时列表再调用会造成事务嵌套，
                # 因此这里直接构造最小位置；复杂补证可在创建后调用专用接口。
                case["positions"].append(
                    {
                        "id": str(position_payload["position_id"]),
                        "label": position_payload.get("label") or f"异常位置 {position_payload['position_id']}",
                        "location_record_id": position_payload.get("location_record_id"),
                        "collection_point": position_payload.get("collection_point", ""),
                        "reported_at": position_payload.get("reported_at") or now,
                        "reported_by": position_payload.get("reported_by", ""),
                        "anomaly_summary": position_payload.get("anomaly_summary", ""),
                        "status": "reported",
                        "source_requirement": "需补交真实来源并核验",
                        "missing_source": True,
                        "evidence_receipts": [],
                        "adopted_receipt_id": None,
                        "disposition_receipt_id": None,
                        "handling_note": None,
                        "verified_by": None,
                        "closed_at": None,
                    }
                )
                case["scope"]["original_position_ids"].append(str(position_payload["position_id"]))
                case["scope"]["frozen_position_ids"].append(str(position_payload["position_id"]))
            docs[MODULE].append(case)
            return self.public_case(case)


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


recovery_workbench_service = RecoveryWorkbenchService()
