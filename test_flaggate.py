import copy
import unittest

from flaggate import GateError, decode, digest, flags_index, verify


class FlagGateTest(unittest.TestCase):
    def setUp(self):
        state = {"enabled": True, "value_sha256": digest("5s")}
        self.plan = {
            "version": 1,
            "scope_sha256": "demo-scope",
            "items": [{
                "flag": "checkout_timeout", "status": "match",
                "production": state, "staging": dict(state),
            }],
        }
        self.approval = {"plan_sha256": digest(self.plan), "approved_at": 1000}

    def test_matching_current_state(self):
        verify(self.plan, self.approval, copy.deepcopy(self.plan), 1100)

    def test_scope_value_and_state_drift_block(self):
        for field, modified in (("enabled", False), ("value_sha256", digest("12s"))):
            with self.subTest(field=field):
                fresh = copy.deepcopy(self.plan)
                fresh["items"][0]["production"][field] = modified
                with self.assertRaisesRegex(GateError, "changed"):
                    verify(self.plan, self.approval, fresh, 1100)
        with self.assertRaisesRegex(GateError, "changed"):
            verify(self.plan, self.approval, self.plan | {"scope_sha256": "other"}, 1100)

    def test_wrong_plan_and_expired_approval_block(self):
        with self.assertRaisesRegex(GateError, "does not match"):
            verify(self.plan, self.approval | {"plan_sha256": "wrong"}, self.plan, 1100)
        for diff in (1801, -1):
            with self.assertRaisesRegex(GateError, "expired"):
                verify(self.plan, self.approval, self.plan, 1000 + diff)

    def test_missing_scoped_flag_blocks(self):
        row = self.plan["items"][0] | {"status": "missing", "production": None}
        with self.assertRaisesRegex(GateError, "missing"):
            verify(self.plan | {"items": [row]}, self.approval, self.plan, 1100)

    def test_flag_api_shape_and_privacy(self):
        row = {"feature": {"name": "checkout"}, "enabled": True, "feature_state_value": "5s"}
        self.assertEqual(flags_index([row]), {"checkout": {
            "enabled": True, "value_sha256": digest("5s"),
        }})
        with self.assertRaises(GateError):
            flags_index([row, row])
        with self.assertRaises(GateError):
            flags_index([row | {"enabled": 1}])
        with self.assertRaises(GateError):
            decode(b'{"flag":1,"flag":2}')


if __name__ == "__main__":
    unittest.main()
