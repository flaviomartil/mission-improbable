"""Unit tests for workspace containment, ActionIntent approval, and SQLite WAL hash-chain storage."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mission_improbable.engine import build_demo_mission, run_and_repair_mission
from mission_improbable.policy import ApprovalGate, PolicyError, WorkspacePolicy
from mission_improbable.storage import MissionStore


class PolicyAndStorageTests(unittest.TestCase):
    def test_path_containment_blocks_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy = WorkspacePolicy(root_dir=Path(tmp))
            inside = policy.resolve_contained("reports/dossier.html")
            self.assertTrue(str(inside).startswith(str(Path(tmp).resolve())))
            with self.assertRaises(PolicyError):
                policy.resolve_contained("../../outside.txt")

    def test_approval_gate_read_only_and_digest_binding(self) -> None:
        spec = build_demo_mission()
        digest = spec.digest()

        ok_dry, _ = ApprovalGate.authorize(None, digest, mutating=True, dry_run=True, read_only=True)
        self.assertTrue(ok_dry)

        ok_live, _ = ApprovalGate.authorize(None, digest, mutating=True, dry_run=False, read_only=True)
        self.assertFalse(ok_live)

        intent = ApprovalGate.create_intent("run", ".", digest, {"mission_id": spec.mission_id})
        ok_valid, _ = ApprovalGate.authorize(intent, digest, mutating=True, dry_run=False, read_only=True)
        self.assertTrue(ok_valid)

        ok_wrong, _ = ApprovalGate.authorize(intent, "deadbeef" * 8, mutating=True, dry_run=False, read_only=True)
        self.assertFalse(ok_wrong)

    def test_sqlite_wal_hash_chain_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "state.db"
            store = MissionStore(db_path)
            spec = build_demo_mission()
            res = run_and_repair_mission(
                spec,
                store=store,
                dry_run=True,
                inject_failures={"primary_api_ds": "checksum_mismatch"},
            )
            self.assertTrue(res.chain_verified)
            ok, count, _ = store.verify_chain(spec.mission_id)
            self.assertTrue(ok)
            self.assertGreater(count, 4)

            jsonld = store.export_jsonld(spec.mission_id)
            self.assertEqual(jsonld["@type"], "mi:MissionDossier")
            self.assertTrue(jsonld["mi:chainVerified"])

            # Tamper with event payload directly in SQLite
            store._conn.execute("UPDATE events SET payload_json = '{\"tampered\":true}' WHERE seq = 1")
            store._conn.commit()
            ok_after, _, msg = store.verify_chain(spec.mission_id)
            self.assertFalse(ok_after)
            self.assertIn("Hash mismatch", msg)
            store.close()


if __name__ == "__main__":
    unittest.main()
