"""回收续办工作台关键业务规则的离线单元测试。

运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest

_TMP_DIR = tempfile.mkdtemp(prefix="recovery-workbench-test-")
os.environ["WORKBENCH_DB"] = os.path.join(_TMP_DIR, "workbench-test.sqlite3")

from app.seed import SEED_ROWS  # noqa: E402
from app.services.recovery_workbench import (  # noqa: E402
    RecoveryError,
    recovery_workbench_service as svc,
)
from app.store import store  # noqa: E402

CASE_NO = "RC-20260523-CAM005"


def reset_seed() -> None:
    with store.connect() as db:
        db.execute("DELETE FROM modules")
        db.executemany(
            "INSERT INTO modules (name, records) VALUES (?, ?)",
            [
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ],
        )


def tearDownModule() -> None:
    reset_seed()


def resolve_a_and_b() -> None:
    """完成 A 的中断回执找回、A/B 补证与办结。"""
    svc.reconcile(CASE_NO, {"actor": "值班员"})
    case = svc.get_case(CASE_NO)
    a_source = next(p for p in case["positions"] if p["id"] == "A")["evidence_receipts"][0]["source"]
    # 原始中断点击使用同一幂等键重入，必须返回原回执。
    replay = svc.submit_evidence(
        CASE_NO,
        "A",
        {"source": a_source, "idempotency_key": "click-A-source-20260523-0912"},
    )
    assert replay["replay"] is True
    svc.confirm_position(
        CASE_NO,
        "A",
        {"actor": "值班员", "handling_note": "A 中断回执已核对真实落库，来源采用甲组现场补点。"},
    )
    svc.submit_evidence(
        CASE_NO,
        "B",
        {
            "actor": "乙",
            "group": "乙组",
            "terminal_id": "PDA-YI-ROBO-02",
            "idempotency_key": "B-source-test",
            "source": {
                "source_name": "乙组现场核验来源（罗布泊东区二号采集点）",
                "evidence_ref": "PDA-YI-B-01.JPG",
            },
        },
    )
    duplicate = svc.submit_evidence(
        CASE_NO,
        "B",
        {
            "actor": "乙",
            "group": "乙组",
            "terminal_id": "PDA-YI-ROBO-02",
            "source": {
                "source_name": "乙组现场核验来源（罗布泊东区二号采集点）",
                "evidence_ref": "PDA-YI-B-01.JPG",
            },
        },
    )
    assert duplicate["duplicate"] is True
    b_receipt_count = len(
        next(p for p in svc.get_case(CASE_NO)["positions"] if p["id"] == "B")["evidence_receipts"]
    )
    assert b_receipt_count == 1
    svc.confirm_position(
        CASE_NO,
        "B",
        {"actor": "值班员", "handling_note": "B 已纳入原回收申请，乙组来源和现场核验齐全。"},
    )


class RecoveryWorkbenchTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_seed()

    def test_three_buckets_and_seed_scenario(self) -> None:
        overview = svc.overview()
        self.assertEqual(overview["counts"], {"not_accepted": 1, "accepted": 1, "recovered": 1})
        case = svc.get_case(CASE_NO)
        self.assertEqual(case["status"], "已受理")
        self.assertEqual(case["current_holder"]["actor"], "甲")
        self.assertIn("B", case["scope"]["added_position_ids"])
        a = next(p for p in case["positions"] if p["id"] == "A")
        self.assertEqual(a["evidence_receipts"][0]["response_delivery"], "lost")

    def test_interrupted_receipt_reconciles_without_duplicate(self) -> None:
        svc.reconcile(CASE_NO)
        case = svc.get_case(CASE_NO)
        a = next(p for p in case["positions"] if p["id"] == "A")
        self.assertEqual(a["evidence_receipts"][0]["response_delivery"], "confirmed")
        same_source = a["evidence_receipts"][0]["source"]
        result = svc.submit_evidence(CASE_NO, "A", {"source": same_source})
        self.assertTrue(result["duplicate"])
        case = svc.get_case(CASE_NO)
        a = next(p for p in case["positions"] if p["id"] == "A")
        self.assertEqual(len(a["evidence_receipts"]), 1)

    def test_keep_a_branch_signs_once_and_replays(self) -> None:
        resolve_a_and_b()
        submission = svc.submit_warehouse(
            CASE_NO,
            {"actor": "甲", "group": "甲组", "terminal_id": "PDA-JIA-ROBO-01"},
        )
        self.assertTrue(submission["submission"]["signable"])
        signoff = svc.sign_warehouse(
            CASE_NO,
            {"clerk": "王库管", "idempotency_key": "sign-keep-a-1"},
        )
        self.assertFalse(signoff["replayed"])
        self.assertEqual(signoff["signoff"]["actual_pickup_actor"], "甲")
        first_id = signoff["signoff"]["receipt_id"]

        replay = svc.sign_warehouse(
            CASE_NO,
            {"clerk": "王库管", "idempotency_key": "sign-keep-a-retry"},
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["signoff"]["receipt_id"], first_id)

        case = svc.get_case(CASE_NO)
        self.assertEqual(case["status"], "已回收")
        self.assertEqual(case["warehouse"]["signoff"]["basis_receipt_ids"][0], "EVR-CAM005-A-20260523-01")
        device = next(row for row in store.rows("tracking_device") if row["设备编号"] == "SAT-CAM-005")
        self.assertEqual(device["status"], "已回收")
        self.assertEqual(device["实际签收取件人"], "甲")
        self.assertEqual(len(case["warehouse"]["submissions"]), 1)

    def test_reassign_to_b_rejects_returned_a_receipt_and_signs_b(self) -> None:
        resolve_a_and_b()
        decision = svc.decide_pickup_assignment(
            CASE_NO,
            {"decision": "reassign_to_b", "consent_confirmed": True, "actor": "工作台值班员"},
        )
        self.assertEqual(decision["receipt"]["decision"], "reassign_to_b")
        returned = svc.return_pickup(
            CASE_NO,
            {"actor": "甲", "group": "甲组", "terminal_id": "PDA-JIA-ROBO-01"},
        )
        self.assertEqual(returned["pickup_receipt"]["status"], "returned")

        old_submission = svc.submit_warehouse(
            CASE_NO,
            {
                "actor": "甲",
                "group": "甲组",
                "terminal_id": "PDA-JIA-ROBO-01",
                "pickup_receipt_id": "PICK-CAM005-A-20260523-01",
            },
        )
        self.assertFalse(old_submission["submission"]["signable"])

        b_pickup = svc.confirm_pickup(
            CASE_NO,
            {"actor": "乙", "group": "乙组", "terminal_id": "PDA-YI-ROBO-02"},
        )
        self.assertTrue(b_pickup["receipt"]["is_current"])
        b_submission = svc.submit_warehouse(
            CASE_NO,
            {"actor": "乙", "group": "乙组", "terminal_id": "PDA-YI-ROBO-02"},
        )
        self.assertTrue(b_submission["submission"]["signable"])

        with self.assertRaises(RecoveryError) as context:
            svc.sign_warehouse(
                CASE_NO,
                {"clerk": "库岗", "submission_id": old_submission["submission"]["submission_id"]},
            )
        self.assertEqual(context.exception.code, "current_pickup_receipt_required")

        signoff = svc.sign_warehouse(
            CASE_NO,
            {"clerk": "库岗", "submission_id": b_submission["submission"]["submission_id"]},
        )
        self.assertEqual(signoff["signoff"]["actual_pickup_actor"], "乙")
        replay = svc.sign_warehouse(CASE_NO, {"clerk": "库岗"})
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["signoff"]["receipt_id"], signoff["signoff"]["receipt_id"])

    def test_unresolved_extra_position_blocks_even_after_a_b_closed(self) -> None:
        resolve_a_and_b()
        added = svc.add_position(
            CASE_NO,
            {
                "position_id": "C",
                "label": "另一条异常位置 C",
                "collection_point": "罗布泊西南采集点",
                "anomaly_summary": "来源缺失",
                "actor": "丙",
                "group": "丙组",
                "terminal_id": "PDA-BING-03",
            },
            late=False,
        )
        self.assertEqual(added["position"]["scope_role"], "additional_blocking")
        case = svc.get_case(CASE_NO)
        self.assertEqual(case["scope"]["frozen_position_ids"], ["A", "B"])
        self.assertIn("C", case["scope"]["additional_blocking_position_ids"])

        with self.assertRaises(RecoveryError) as context:
            svc.sign_warehouse(CASE_NO, {"clerk": "库岗"})
        self.assertEqual(context.exception.code, "unresolved_anomaly")

        svc.submit_evidence(
            CASE_NO,
            "C",
            {"actor": "丙", "group": "丙组", "terminal_id": "PDA-BING-03", "source": {"source_name": "丙组C补点来源"}},
        )
        svc.confirm_position(CASE_NO, "C", {"actor": "值班员", "handling_note": "C 补齐并核验通过。"})
        svc.submit_warehouse(CASE_NO, {"actor": "甲", "group": "甲组", "terminal_id": "PDA-JIA-ROBO-01"})
        signoff = svc.sign_warehouse(CASE_NO, {"clerk": "库岗"})
        self.assertEqual(signoff["signoff"]["actual_pickup_actor"], "甲")

    def test_completed_recovery_lists_only_frozen_basis(self) -> None:
        case = svc.get_case("RC-20260418-PAN007")
        signoff = case["warehouse"]["signoff"]
        self.assertEqual(len(signoff["adopted_dispositions"]), 2)
        self.assertEqual(len(signoff["basis_receipt_ids"]), 4)
        self.assertEqual([item["position_id"] for item in signoff["adopted_dispositions"]], ["D1", "D2"])
        self.assertEqual(len(case["later_discovered_positions"]), 1)
        later = case["later_discovered_positions"][0]
        self.assertEqual(later["location_record_id"], 12)
        self.assertFalse(later["included_in_this_recovery"])


if __name__ == "__main__":
    unittest.main()
