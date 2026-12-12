import os
import tempfile
import threading
import unittest

from guard_engine import DEMO_ACTIONS, GuardEngine, StateStore, Status


def make_engine(actions=None):
    calls = []

    def counted(payload):
        calls.append(payload)
        return {"ok": True}

    store = StateStore()
    engine = GuardEngine(store, actions or {"work": counted})
    return engine, store, calls


def req(key="k1", action="work", payload=None):
    return {"idempotency_key": key, "action": action,
            "payload": {} if payload is None else payload}


class NormalFlow(unittest.TestCase):
    def test_success_runs_once_and_returns_result(self):
        engine, store, calls = make_engine()
        out = engine.submit(req())
        self.assertEqual(out["status"], "SUCCESS")
        self.assertEqual(out["result"], {"ok": True})
        self.assertEqual(len(calls), 1)

    def test_audit_trail_has_every_step_in_order(self):
        engine, store, _ = make_engine()
        out = engine.submit(req())
        steps = [e["step"] for e in store.audit_trail(out["tx_id"])]
        self.assertEqual(steps, ["INGEST", "LOCK", "EXECUTE", "RELEASE"])

    def test_transaction_ids_are_unique(self):
        engine, _, _ = make_engine()
        ids = {engine.submit(req(key=f"k{i}"))["tx_id"] for i in range(50)}
        self.assertEqual(len(ids), 50)

    def test_demo_actions_work(self):
        store = StateStore()
        engine = GuardEngine(store, DEMO_ACTIONS)
        out = engine.submit(req("a", "send_email", {"to": "x@example.com"}))
        self.assertEqual(out["status"], "SUCCESS")
        self.assertEqual(out["result"]["delivered_to"], "x@example.com")
        out = engine.submit(req("b", "crm_update", {"lead_id": "L1"}))
        self.assertEqual(out["result"], {"crm_record": "L1", "stage": "contacted"})

    def test_demo_message_id_is_stable(self):
        a = DEMO_ACTIONS["send_email"]({"to": "x@example.com"})["message_id"]
        b = DEMO_ACTIONS["send_email"]({"to": "x@example.com"})["message_id"]
        self.assertEqual(a, b)


class Duplicates(unittest.TestCase):
    def test_second_request_with_same_key_is_blocked(self):
        engine, store, calls = make_engine()
        engine.submit(req())
        out = engine.submit(req())
        self.assertEqual(out["status"], "BLOCKED")
        self.assertIn("Duplicate", out["error"])
        self.assertEqual(len(calls), 1)

    def test_different_keys_are_independent(self):
        engine, _, calls = make_engine()
        engine.submit(req("a"))
        self.assertEqual(engine.submit(req("b"))["status"], "SUCCESS")
        self.assertEqual(len(calls), 2)

    def test_lock_check_is_atomic_even_if_the_state_query_misses(self):
        """If a duplicate slips past step 2, the lock in step 4 must still stop it."""
        engine, store, calls = make_engine()
        engine.submit(req())
        store.find_active = lambda key, exclude_tx_id: None  # simulate the race
        out = engine.submit(req())
        self.assertEqual(out["status"], "BLOCKED")
        self.assertEqual(len(calls), 1)

    def test_concurrent_same_key_runs_the_action_once(self):
        gate = threading.Barrier(8)
        calls = []

        def slow(payload):
            calls.append(1)
            return {"ok": True}

        store = StateStore()
        engine = GuardEngine(store, {"work": slow})
        results = []

        def go():
            gate.wait()
            results.append(engine.submit(req("same"))["status"])

        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(calls), 1)
        self.assertEqual(results.count("SUCCESS"), 1)
        self.assertEqual(results.count("BLOCKED"), 7)


class Rules(unittest.TestCase):
    def check_blocked(self, request, text):
        engine, _, calls = make_engine()
        out = engine.submit(request)
        self.assertEqual(out["status"], "BLOCKED")
        self.assertIn(text, out["error"])
        self.assertEqual(calls, [])

    def test_missing_payload(self):
        self.check_blocked({"idempotency_key": "k", "action": "work"}, "payload")

    def test_payload_must_be_an_object(self):
        self.check_blocked(req(payload=None) | {"payload": [1]}, "payload")

    def test_missing_key(self):
        self.check_blocked({"action": "work", "payload": {}}, "idempotency_key")

    def test_blank_key(self):
        self.check_blocked(req(key="   "), "idempotency_key")

    def test_unknown_action(self):
        self.check_blocked(req(action="nope"), "Unknown action")

    def test_request_must_be_an_object(self):
        self.check_blocked("not a dict", "JSON object")
        self.check_blocked(None, "JSON object")

    def test_blocked_request_does_not_use_up_the_key(self):
        engine, _, _ = make_engine()
        engine.submit({"idempotency_key": "k", "action": "work"})
        self.assertEqual(engine.submit(req("k"))["status"], "SUCCESS")


class Failures(unittest.TestCase):
    def failing_engine(self):
        calls = []

        def boom(payload):
            calls.append(1)
            raise ConnectionError("SMTP 421")

        store = StateStore()
        return GuardEngine(store, {"work": boom}), store, calls

    def test_error_is_recorded_and_sent_to_manual_review(self):
        engine, store, _ = self.failing_engine()
        out = engine.submit(req())
        self.assertEqual(out["status"], "ERROR")
        self.assertIn("ConnectionError: SMTP 421", out["error"])
        queue = store.manual_review_queue()
        self.assertEqual([q["tx_id"] for q in queue], [out["tx_id"]])

    def test_failure_is_not_retried_automatically(self):
        engine, _, calls = self.failing_engine()
        engine.submit(req())
        self.assertEqual(len(calls), 1)

    def test_lock_is_released_after_an_error(self):
        engine, store, calls = self.failing_engine()
        engine.submit(req())
        self.assertEqual(store.status_counts(), {"ERROR": 1})
        engine.submit(req())  # a person re-submitting is allowed
        self.assertEqual(len(calls), 2)


class Store(unittest.TestCase):
    def test_status_counts(self):
        engine, store, _ = make_engine()
        engine.submit(req("a"))
        engine.submit(req("a"))
        engine.submit({"idempotency_key": "z", "action": "work"})
        self.assertEqual(store.status_counts(), {"SUCCESS": 1, "BLOCKED": 2})

    def test_state_persists_in_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.db")
            engine, _, calls = make_engine()
            engine.store = StateStore(path)
            first = engine.submit(req())
            engine2 = GuardEngine(StateStore(path), {"work": lambda p: {"ok": True}})
            self.assertEqual(engine2.submit(req())["status"], "BLOCKED")
            self.assertEqual(engine2.store.get_transaction(first["tx_id"])["status"], "SUCCESS")

    def test_status_enum_values(self):
        self.assertEqual({s.value for s in Status},
                         {"INCOMING", "LOCKED", "SUCCESS", "BLOCKED", "ERROR"})


if __name__ == "__main__":
    unittest.main()
