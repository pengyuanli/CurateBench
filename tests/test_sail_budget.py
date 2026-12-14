"""Offline checks of the study spending cap, recovery and retry policy."""

import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from curatebench import sail_budget as budget


MODEL = "zai-org/GLM-5.3-Flash"
FLEX_MODEL = "Qwen/Qwen3.6-35B-A3B"
BALANCE = {"available": True, "balance_unavailable": False, "balance": 48500}
CHAT = {
    "model": MODEL, "max_completion_tokens": 2048, "service_tier": "asap",
    "messages": [{"role": "user", "content": "confidential fixture Δ"}],
}
BATCH = {
    "endpoint": "/v1/responses",
    "requests": [
        {"custom_id": str(index), "params": {
            "input": CHAT["messages"], "model": FLEX_MODEL, "max_output_tokens": 4096,
        }} for index in range(2)
    ],
}


def reply(inputs=120, outputs=37):
    return {"model": MODEL, "usage": {"prompt_tokens": inputs, "completion_tokens": outputs}}


def batch_reply():
    return {"id": "batch1", "status": "completed", "results": [
        {"custom_id": str(index), "response": {"body": {
            "model": FLEX_MODEL, "usage": {"input_tokens": 100, "output_tokens": 20},
        }}} for index in range(2)
    ]}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.disk = self.enterContext(patch.object(budget.shutil, "disk_usage"))
        self.disk.return_value = SimpleNamespace(free=10 * 1024**3)
        self.send = Mock()
        self.send.side_effect = [BALANCE]

    def runner(self, cap=1):
        runner = budget.Budget(self.root, "fixture-key", cap, send=self.send)
        self.addCleanup(runner.db.close)
        return runner

    def report(self):
        return json.loads((self.root / "usage.json").read_text())

    def test_preflight_reserves_input_bytes_and_output_limit(self):
        _, count, usd = budget.reservation("chat/completions", CHAT)
        self.assertEqual(count, 1)
        size = len(CHAT["messages"][0]["content"].encode())
        self.assertAlmostEqual(usd, budget.estimate(MODEL, size + 2048, 2048))
        for overrides in ({"service_tier": "flex"}, {"model": FLEX_MODEL}, {"model": "unknown"},
                          {"max_completion_tokens": True}, {"max_completion_tokens": 8193}, {"n": 2}):
            with self.subTest(overrides=overrides), self.assertRaises(budget.Pause):
                budget.reservation("chat/completions", {**CHAT, **overrides})
        with self.assertRaises(ValueError):
            self.runner(budget.MAX_USD + 1)
        self.send.assert_not_called()

    def test_judge_slug_alias_does_not_allow_another_checkpoint(self):
        requested = "deepseek-ai/DeepSeek-V4-Flash-0731"
        accepted = {**reply(), "model": "deepseek/deepseek-v4-flash-0731"}
        changed = {**reply(), "model": "deepseek/deepseek-v4.1-flash-1017"}
        self.send.side_effect = [BALANCE, accepted, changed]
        runner = self.runner()
        self.assertEqual(runner.judge({**CHAT, "model": requested}), accepted)
        with self.assertRaises(budget.Pause):
            runner.judge({**CHAT, "model": requested})
        self.assertEqual(self.report()["completed_calls"], 1)
        self.assertEqual(self.report()["reserved_calls"], 1)
        self.assertTrue(runner.stopped.is_set())

    def test_actual_usage_and_balance_are_not_double_counted(self):
        self.send.side_effect = [BALANCE, reply(), {**BALANCE, "balance": 48475}]
        runner = self.runner()
        runner.judge(CHAT)
        data = self.report()
        self.assertEqual(data["completed_calls"], 1)
        self.assertEqual(data["reserved_calls"], 0)
        self.assertAlmostEqual(data["list_cost_usd"], budget.estimate(MODEL, 120, 37), places=6)
        runner.refresh()
        self.assertEqual(self.report()["remaining_guard_usd"], 0.75)
        for path in self.root.iterdir():
            self.assertNotIn(b"fixture-key", path.read_bytes())
            self.assertNotIn(b"confidential fixture", path.read_bytes())

    def test_refresh_prevents_requests_if_balance_drops_or_becomes_unavailable(self):
        for bad in ({"balance": 3000}, {"balance_unavailable": True}, {"available": False},
                    {"balance": "48500"}, {"balance": float("nan")}):
            with self.subTest(bad=bad):
                self.send.reset_mock()
                self.send.side_effect = [BALANCE, {**BALANCE, **bad}]
                runner = self.runner()
                runner.last -= 61
                with self.assertRaises(budget.Pause):
                    runner.judge(CHAT)
                self.assertEqual(self.send.call_count, 2)
                self.assertTrue(all(call.args[1] == budget.USAGE for call in self.send.call_args_list))

    def test_refresh_once_per_minute_and_keep_peak_when_balance_recovers(self):
        self.send.side_effect = [BALANCE, {**BALANCE, "balance": 48425}, BALANCE, BALANCE]
        runner = self.runner()
        runner.last -= 61
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: runner.check(), range(8)))
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.report()["remaining_guard_usd"], 0.25)
        runner.refresh()
        self.assertEqual(self.report()["peak_drop_usd"], 0.75)
        self.assertEqual(self.report()["balance_last_seen_usd"], 485)
        runner.db.close()
        (self.root / "usage.json").unlink()
        self.runner()
        self.assertEqual(self.report()["remaining_guard_usd"], 0.25)

    def test_upgrade_preserves_prior_ledger_and_observed_drop(self):
        self.send.side_effect = [BALANCE, reply(), BALANCE]
        runner = self.runner()
        runner.judge(CHAT)
        with runner.db:
            runner.db.execute("DROP TABLE account_guard")
            runner.db.execute("DROP TABLE flex_bindings")
        runner.db.close()
        old = self.report()
        old.pop("peak_drop_usd")
        old["balance_last_seen_usd"] = 484.5
        (self.root / "usage.json").write_text(json.dumps(old))
        self.runner()
        self.assertEqual(self.report()["remaining_guard_usd"], 0.5)
        self.assertEqual(self.report()["completed_calls"], 1)

    def test_changed_rates_on_resume_block_new_submissions(self):
        runner = self.runner()
        runner.db.close()
        self.send.side_effect = [BALANCE]
        with patch.dict(budget.RATES, {MODEL: (2.5, 9.7)}), self.assertRaisesRegex(budget.Pause, "Rates changed"):
            self.runner()

    def test_account_floor_stop_and_disk_checks_prevent_submission(self):
        for kind in ("balance", "stop", "disk"):
            with self.subTest(kind=kind):
                self.root = self.root / kind
                self.send.reset_mock()
                self.send.side_effect = [{**BALANCE, "balance": 3000 if kind == "balance" else 48500}]
                runner = self.runner()
                if kind == "stop":
                    (self.root / "STOP").touch()
                elif kind == "disk":
                    self.disk.return_value = SimpleNamespace(free=1024)
                with self.assertRaises(budget.Pause):
                    runner.judge(CHAT)
                self.assertEqual(self.send.call_count, 1)
                self.assertTrue(runner.stopped.is_set())

    def test_overlapping_requests_cannot_share_an_inflight_reservation(self):
        started, release = Event(), Event()

        def send(*args):
            if args[1] == budget.USAGE:
                return BALANCE
            started.set()
            if not release.wait(5):
                self.fail("Timed out waiting for the second preflight check")
            return reply()

        self.send.side_effect = send
        hold = budget.reservation("chat/completions", CHAT)[2] * budget.FACTOR
        runner = self.runner(hold * 1.5)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(runner.judge, CHAT)
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaises(budget.Pause):
                    runner.judge(CHAT)
            finally:
                release.set()
            first.result()
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.report()["completed_calls"], 1)

    def test_ambiguous_charge_stays_reserved_on_restart(self):
        hold = budget.reservation("chat/completions", CHAT)[2] * budget.FACTOR
        self.send.side_effect = [BALANCE, budget.Pause("connection failed"), BALANCE,
                                 budget.Pause("pending"), BALANCE, reply()]
        runner = self.runner(hold * 1.5)
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        self.assertEqual(self.report()["reserved_calls"], 1)
        resumed = self.runner(hold * 1.5)
        with self.assertRaises(budget.Pause):
            resumed.judge(CHAT)
        self.assertEqual(self.report()["reserved_calls"], 1)
        self.assertEqual(self.report()["completed_calls"], 0)
        self.runner(hold * 1.5).judge(CHAT)
        requests = [call.args for call in self.send.call_args_list if call.args[1] != budget.USAGE]
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(requests[0], requests[2])
        self.assertTrue(requests[0][-1])
        self.assertEqual(self.report()["reserved_calls"], 0)
        self.assertEqual(self.report()["completed_calls"], 1)

    def test_expired_reply_keeps_cost_allowance_without_an_active_request(self):
        self.send.side_effect = [BALANCE, budget.Pause("timeout"), BALANCE]
        runner = self.runner()
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        hold = self.report()
        with runner.db:
            runner.db.execute("UPDATE calls SET status='expired' WHERE status='held'")
        resumed = self.runner()
        self.assertFalse(resumed.resume)
        self.assertEqual(self.report()["reserved_calls"], 0)
        self.assertEqual(self.report()["expired_calls"], 1)
        self.assertEqual(self.report()["expired_allowance_usd"], hold["held_usd"])
        self.assertEqual(self.report()["remaining_guard_usd"], hold["remaining_guard_usd"])

    def test_stale_chat_id_never_starts_a_new_generation(self):
        self.send.side_effect = [BALANCE, budget.Pause("timeout"), BALANCE]
        runner = self.runner()
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        with runner.db:
            runner.db.execute("UPDATE calls SET started='2020-01-01T00:00:00+00:00'")
        with self.assertRaisesRegex(budget.Pause, "Reconcile"):
            self.runner().judge(CHAT)
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(self.report()["reserved_calls"], 1)

    def test_impossible_usage_counts_stop_the_run(self):
        for n, bad in enumerate((reply(None), reply(True), reply(0), reply(10, -1), {**reply(), "model": "other"})):
            self.send.side_effect = [BALANCE, bad]
            runner = self.runner()
            with self.assertRaises(budget.Pause):
                # Five distinct submissions. Identical payloads share one held reservation.
                runner.judge({**CHAT, "max_completion_tokens": 2048 + n})
            self.assertTrue(runner.stopped.is_set())
        self.assertEqual(self.report()["reserved_calls"], 5)

    def test_overrun_counts_actual_cost_and_stops_future_requests(self):
        self.send.side_effect = [BALANCE, reply(100000)]
        runner = self.runner()
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        self.assertEqual(self.report()["completed_calls"], 1)
        self.assertAlmostEqual(self.report()["list_cost_usd"], budget.estimate(MODEL, 100000, 37), places=6)
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        self.assertEqual(self.send.call_count, 2)

    def test_flex_hold_survives_polling_until_all_outputs_are_settled_once(self):
        self.send.side_effect = [
            BALANCE, {"id": "batch1"}, {"status": "queued"}, batch_reply(), batch_reply(),
        ]
        runner = self.runner()
        runner.request("batches", None, BATCH, idempotency_key="unique")
        runner.request("batches/batch1", None)
        self.assertEqual(self.report()["reserved_calls"], 2)
        for _ in range(2):
            runner.request("batches/batch1", None)
            self.assertEqual(self.report()["completed_calls"], 2)
            self.assertEqual(self.report()["reserved_calls"], 0)
            self.assertAlmostEqual(self.report()["list_cost_usd"], budget.estimate(FLEX_MODEL, 200, 40), places=6)

    def test_partial_batch_remains_held(self):
        bad = batch_reply()
        bad["results"][1] = {"error": "failed"}
        self.send.side_effect = [BALANCE, {"id": "batch1"}, bad]
        runner = self.runner()
        runner.request("batches", None, BATCH, idempotency_key="unique")
        with self.assertRaises(budget.Pause):
            runner.request("batches/batch1", None)
        self.assertEqual(self.report()["reserved_calls"], 2)
        self.assertEqual(self.report()["completed_calls"], 0)

    def test_flex_recovery_uses_stored_submission_and_rejects_different_payload(self):
        self.send.side_effect = [BALANCE, {"id": "batch1"}, BALANCE]
        runner = self.runner()
        runner.request("batches", None, BATCH, idempotency_key="unique")
        runner.db.close()
        resumed = self.runner()
        saved = resumed.request("batches", None, BATCH, idempotency_key="unique")
        self.assertEqual(saved["id"], "batch1")
        changed = {**BATCH, "label": "different"}
        with self.assertRaisesRegex(budget.Pause, "changed or unverified"):
            resumed.request("batches", None, changed, idempotency_key="unique")
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(self.report()["reserved_calls"], 2)

    def test_unresolved_flex_submission_is_not_sent_again(self):
        self.send.side_effect = [BALANCE, budget.Pause("unknown"), BALANCE]
        with self.assertRaises(budget.Pause):
            self.runner().request("batches", None, BATCH, idempotency_key="unique")
        with self.assertRaisesRegex(budget.Pause, "Unresolved Flex"):
            self.runner().request("batches", None, BATCH, idempotency_key="unique")
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(self.report()["reserved_calls"], 2)

    def test_duplicate_missing_or_unexpected_flex_ids_never_release_the_hold(self):
        for wrong in ("0", None, "other"):
            with self.subTest(custom_id=wrong):
                self.root = self.root / str(wrong)
                bad = batch_reply()
                bad["results"][1]["custom_id"] = wrong
                self.send.side_effect = [BALANCE, {"id": "batch1"}, bad]
                runner = self.runner()
                runner.request("batches", None, BATCH, idempotency_key="unique")
                with self.assertRaises(budget.Pause):
                    runner.request("batches/batch1", None)
                self.assertEqual(self.report()["reserved_calls"], 2)
                self.assertEqual(self.report()["completed_calls"], 0)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.open = self.enterContext(patch.object(budget, "build_opener")).return_value.open
        self.sleep = self.enterContext(patch.object(budget.time, "sleep"))
        self.enterContext(patch.object(budget.shutil, "disk_usage", return_value=SimpleNamespace(free=10 * 1024**3)))

    def send(self):
        return budget.fetch("fixture-key", "https://example.test/completions", CHAT, "same-id")

    def error(self, status, code="unknown", delay="0"):
        body = json.dumps({"error": {"code": code}}).encode()
        return HTTPError("https://example.test", status, "unavailable", {"Retry-After": delay}, io.BytesIO(body))

    def recovering_runner(self, **kwargs):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.open.side_effect = [io.BytesIO(json.dumps(BALANCE).encode())]
        runner = budget.Budget(root, "fixture-key", kwargs.pop("cap", 1), retry_chat=True, **kwargs)
        self.addCleanup(runner.db.close)
        self.open.reset_mock()
        return runner

    def test_peer_stop_preserves_initial_pause_reason(self):
        runner = self.recovering_runner()
        runner.recoveries = 2
        self.open.side_effect = TimeoutError()
        with self.assertRaisesRegex(budget.Pause, "Chat recovery limit reached"):
            runner.judge(CHAT)
        with self.assertRaisesRegex(budget.Pause, "Stop requested"):
            runner.judge(CHAT)
        self.assertEqual(runner.first_pause, "Chat recovery limit reached")
        self.assertEqual(self.open.call_count, 1)

    def test_timeout_reuses_identity_and_reservation(self):
        runner = self.recovering_runner()
        self.open.side_effect = [TimeoutError(), io.BytesIO(json.dumps(reply()).encode())]
        self.assertEqual(runner.judge(CHAT), reply())
        self.assertEqual(self.open.call_count, 2)
        submissions = [c.args[0] for c in self.open.call_args_list]
        self.assertEqual(submissions[0].data, submissions[1].data)
        self.assertEqual(submissions[0].get_header("Idempotency-key"), submissions[1].get_header("Idempotency-key"))
        self.assertEqual(runner.db.execute("SELECT status FROM calls").fetchall(), [("done",)])
        audit = (runner.folder / "recovery.jsonl").read_text()
        self.assertIn("timeout_retry_same_key", audit)
        self.assertNotIn("confidential", audit)
        self.assertNotIn("fixture-key", audit)

    def test_confirmed_missing_replay_has_one_funded_replacement(self):
        runner = self.recovering_runner()
        self.open.side_effect = [TimeoutError(), self.error(404), io.BytesIO(json.dumps(reply()).encode())]
        self.assertEqual(runner.judge(CHAT), reply())
        keys = [c.args[0].get_header("Idempotency-key") for c in self.open.call_args_list]
        self.assertEqual(len(keys), 3)
        self.assertEqual(keys[0], keys[1])
        self.assertNotEqual(keys[0], keys[2])
        report = json.loads((runner.folder/"usage.json").read_text())
        self.assertEqual((report["completed_calls"], report["expired_calls"], report["reserved_calls"]), (1,1,0))
        self.assertGreater(report["expired_allowance_usd"], 0)
        self.assertIn("expired_reply_replacement", (runner.folder/"recovery.jsonl").read_text())

    def test_missing_replay_cannot_bypass_budget(self):
        hold = budget.reservation("chat/completions", CHAT)[2] * budget.FACTOR
        runner = self.recovering_runner(cap=hold*1.1)
        self.open.side_effect = [TimeoutError(), self.error(404)]
        with self.assertRaisesRegex(budget.Pause, "limit"):
            runner.judge(CHAT)
        self.assertEqual(self.open.call_count, 2)

    def test_expired_replacement_never_spawns_another_replacement_on_resume(self):
        runner = self.recovering_runner()
        self.open.side_effect = [TimeoutError(), self.error(404), TimeoutError()]
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        runner.db.close()
        self.open.side_effect = [io.BytesIO(json.dumps(BALANCE).encode()), self.error(404)]
        resumed = budget.Budget(runner.folder, "fixture-key", 1, retry_chat=True)
        self.addCleanup(resumed.db.close)
        with self.assertRaisesRegex(budget.Pause, "replace this request again"):
            resumed.judge(CHAT)
        self.assertEqual(self.open.call_count, 5)
        self.assertEqual(resumed.db.execute("SELECT status FROM calls ORDER BY rowid").fetchall(),
                         [("expired",), ("held",)])

    def test_balance_limit_during_chat_timeout_blocks_recovery(self):
        runner = self.recovering_runner()
        def timeout(*args, **kwargs):
            runner.last -= 61
            self.open.side_effect = [io.BytesIO(json.dumps({**BALANCE, "balance": 48000}).encode())]
            raise TimeoutError()
        self.open.side_effect = timeout
        with self.assertRaisesRegex(budget.Pause, "limit or account reserve"):
            runner.judge(CHAT)
        self.assertEqual(self.open.call_count, 2)
        self.assertEqual(self.open.call_args.args[0].full_url, budget.USAGE)

    def test_timeout_and_second_timeout_stop_without_a_new_key(self):
        runner = self.recovering_runner()
        self.open.side_effect = [TimeoutError(), TimeoutError()]
        with self.assertRaises(budget.Pause):
            runner.judge(CHAT)
        self.assertEqual(self.open.call_count, 2)
        self.assertTrue(runner.stopped.is_set())
        self.assertEqual(runner.db.execute("SELECT status FROM calls").fetchall(), [("held",)])

    def test_recovery_never_follows_an_initial_404_or_uncertain_server_error(self):
        for status in (404, 500, 503):
            runner = self.recovering_runner()
            self.open.side_effect = [self.error(status)]
            with self.assertRaises(budget.Pause):
                runner.judge(CHAT)
            self.assertEqual(self.open.call_count, 1)

    def test_two_recoveries_per_instance(self):
        runner = self.recovering_runner()
        for _ in range(2):
            self.open.side_effect = [TimeoutError(), io.BytesIO(json.dumps(reply()).encode())]
            runner.judge(CHAT)
        self.open.side_effect = [TimeoutError()]
        with self.assertRaisesRegex(budget.Pause, "recovery limit"):
            runner.judge(CHAT)
        self.assertEqual(self.open.call_count, 5)

    def test_stop_between_timeout_and_replay(self):
        runner = self.recovering_runner()
        def timeout(*args, **kwargs):
            (runner.folder / "STOP").touch()
            raise TimeoutError()
        self.open.side_effect = timeout
        with self.assertRaisesRegex(budget.Pause, "Stop requested"):
            runner.judge(CHAT)
        self.assertEqual(self.open.call_count, 1)

    def test_absolute_deadline_applies_to_first_attempt_recovery_and_backoff(self):
        with patch.object(budget.time, "time", return_value=10) as clock:
            runner = self.recovering_runner(send_until=10)
            with self.assertRaisesRegex(budget.Pause, "time limit"):
                runner.judge(CHAT)
            self.open.assert_not_called()
            runner = self.recovering_runner(send_until=11)
            self.open.side_effect = [self.error(429, delay="5")]
            with self.assertRaisesRegex(budget.Pause, "time limit"):
                runner.judge(CHAT)
            self.sleep.assert_not_called()
            self.assertEqual(self.open.call_count, 1)
            runner = self.recovering_runner(send_until=11)
            def timeout(*args, **kwargs):
                clock.return_value = 12
                raise TimeoutError()
            self.open.side_effect = timeout
            with self.assertRaisesRegex(budget.Pause, "time limit"):
                runner.judge(CHAT)
            self.assertEqual(self.open.call_count, 1)
            self.assertLessEqual(self.open.call_args.kwargs["timeout"], 900)

    def test_only_explicit_refusals_retry_a_paid_call_with_the_same_id(self):
        self.open.side_effect = [
            self.error(429), self.error(503, "model_capacity_unavailable"), io.BytesIO(b'{"ok":true}'),
        ]
        self.assertEqual(self.send(), {"ok": True})
        self.assertEqual(self.open.call_count, 3)
        for call in self.open.call_args_list:
            self.assertEqual(call.args[0].get_header("Idempotency-key"), "same-id")
        self.assertEqual(self.sleep.call_count, 2)

    def test_repeated_rate_limits_have_a_finite_attempt_budget(self):
        self.open.side_effect = [self.error(429) for _ in range(4)]
        with self.assertRaises(budget.Pause):
            self.send()
        self.assertEqual(self.open.call_count, 4)
        self.assertEqual(self.sleep.call_count, 3)

    def test_stop_during_backoff_prevents_a_second_submission(self):
        self.open.side_effect = [io.BytesIO(json.dumps(BALANCE).encode()), self.error(429)]
        with tempfile.TemporaryDirectory() as tmp:
            runner = budget.Budget(tmp, "fixture-key", 1)
            self.addCleanup(runner.db.close)
            self.sleep.side_effect = lambda _: (Path(tmp) / "STOP").touch()
            with self.assertRaisesRegex(budget.Pause, "Stop requested"):
                runner.judge(CHAT)
            self.assertEqual(self.open.call_count, 2)

    def test_balance_refresh_during_backoff_blocks_a_retry_without_an_extra_hold(self):
        self.open.side_effect = [
            io.BytesIO(json.dumps(BALANCE).encode()), self.error(429),
            io.BytesIO(json.dumps({**BALANCE, "balance": 48400}).encode()),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            runner = budget.Budget(tmp, "fixture-key", 1)
            self.addCleanup(runner.db.close)
            self.sleep.side_effect = lambda _: setattr(runner, "last", runner.last - 61)
            with self.assertRaisesRegex(budget.Pause, "reserve reached"):
                runner.judge(CHAT)
            self.assertEqual(self.open.call_count, 3)
            self.assertEqual(self.open.call_args.args[0].full_url, budget.USAGE)
            self.assertEqual(json.loads((Path(tmp) / "usage.json").read_text())["reserved_calls"], 1)

    def test_ambiguous_errors_and_long_backoff_never_blindly_retry(self):
        for exc in (self.error(500), self.error(503), self.error(429, delay="121"), TimeoutError()):
            self.open.reset_mock()
            self.open.side_effect = exc
            with self.assertRaises(budget.Pause):
                self.send()
            self.assertEqual(self.open.call_count, 1)
        self.sleep.assert_not_called()
