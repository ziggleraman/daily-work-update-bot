"""Scheduled Slack messages and the in-process scheduler."""
import sys
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import jobs                                                  # noqa: E402
from bot.deps import Deps                                             # noqa: E402
from bot.scheduler import JobScheduler, next_run                      # noqa: E402
from core.memory_store import MemoryStore                             # noqa: E402
from tests.helpers import validate_blocks                             # noqa: E402
from tests.scenario import TODAY, build                               # noqa: E402


class S:                                                              # minimal settings object
    workdays = (0, 1, 2, 3, 4)
    web_base_url = "http://localhost:5000"
    timezone = "UTC"
    reminder_time, followup_time, summary_time = "09:30", "11:30", "12:00"

    def today(self):
        return TODAY


class JobTests(unittest.TestCase):
    def setUp(self):
        self.store = build(MemoryStore())
        self.deps = Deps(self.store, S())
        self.client = MagicMock()

    def channels(self):
        return sorted(c.kwargs["channel"] for c in self.client.chat_postMessage.call_args_list)

    def test_reminders_go_only_to_people_who_have_not_reported(self):
        r = jobs.send_reminders(self.client, self.deps)
        self.assertEqual(r, {"sent": 2, "skipped": 0, "failed": 0})
        self.assertEqual(self.channels(), ["UBOB0001", "UCY00001"])           # Ann reported; manager and inactive Dee excluded
        self.assertEqual(validate_blocks(self.client.chat_postMessage.call_args.kwargs["blocks"]), [])

    def test_running_twice_never_messages_anyone_twice(self):
        jobs.send_reminders(self.client, self.deps)
        r = jobs.send_reminders(self.client, self.deps)
        self.assertEqual(r, {"sent": 0, "skipped": 2, "failed": 0})
        self.assertEqual(len(self.channels()), 2)

    def test_followup_is_a_separate_second_message_with_different_text(self):
        jobs.send_reminders(self.client, self.deps)
        first = str(self.client.chat_postMessage.call_args.kwargs["blocks"])
        self.client.reset_mock()
        r = jobs.send_reminders(self.client, self.deps, followup=True)
        self.assertEqual(r["sent"], 2)
        self.assertNotEqual(first, str(self.client.chat_postMessage.call_args.kwargs["blocks"]))
        self.assertIn("haven't received", str(self.client.chat_postMessage.call_args.kwargs["blocks"]))

    def test_people_who_report_in_between_get_no_followup(self):
        jobs.send_reminders(self.client, self.deps)
        self.store.save_update("UBOB0001", TODAY, "yesterday ok", "today ok")
        self.client.reset_mock()
        jobs.send_reminders(self.client, self.deps, followup=True)
        self.assertEqual(self.channels(), ["UCY00001"])

    def test_nothing_is_sent_on_a_non_workday(self):
        r = jobs.send_reminders(self.client, self.deps, today=date(2026, 12, 12))          # Saturday
        self.assertEqual(r["sent"], 0); self.client.chat_postMessage.assert_not_called()
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps, today=date(2026, 12, 13))["sent"], 0)

    def test_a_failure_releases_the_claim_and_does_not_block_others(self):
        def flaky(channel, **kw):
            if channel == "UBOB0001":
                raise RuntimeError("channel_not_found")
        self.client.chat_postMessage.side_effect = flaky
        r = jobs.send_reminders(self.client, self.deps)
        self.assertEqual(r, {"sent": 1, "skipped": 0, "failed": 1})
        self.client.chat_postMessage.side_effect = None; self.client.reset_mock()
        r = jobs.send_reminders(self.client, self.deps)                                   # retry reaches only the failed one
        self.assertEqual((r["sent"], r["skipped"], self.channels()), (1, 1, ["UBOB0001"]))

    def test_manager_summary_content_and_once_per_day(self):
        r = jobs.send_manager_summary(self.client, self.deps)
        self.assertEqual(r["sent"], 1); self.assertEqual(self.channels(), ["UMAX0001"])
        blocks = self.client.chat_postMessage.call_args.kwargs["blocks"]
        text = str(blocks)
        self.assertEqual(validate_blocks(blocks), [])
        for needle in ("Daily summary", "1 of 3", "Bob", "Cy", "Waiting for access", "Task three", "Open reports"):
            self.assertIn(needle, text)
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps), {"sent": 0, "skipped": 1, "failed": 0})

    def test_summary_without_managers_and_with_failures(self):
        self.store.upsert_employee("UMAX0001", "Max", is_manager=False)
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps)["sent"], 0)
        self.store.upsert_employee("UMAX0001", "Max", is_manager=True)
        self.client.chat_postMessage.side_effect = RuntimeError("down")
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps)["failed"], 1)
        self.client.chat_postMessage.side_effect = None
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps)["sent"], 1)

    def test_build_jobs_uses_configured_times(self):
        self.assertEqual([(n, t) for n, t, _ in jobs.build_jobs(self.client, self.deps)],
                         [("reminder", "09:30"), ("followup", "11:30"), ("summary", "12:00")])


class SchedulerTests(unittest.TestCase):
    def test_next_run_rules(self):
        thu_morning, fri_evening = datetime(2026, 12, 10, 8, 0), datetime(2026, 12, 11, 18, 0)
        self.assertEqual(next_run(thu_morning, "09:30"), datetime(2026, 12, 10, 9, 30))
        self.assertEqual(next_run(datetime(2026, 12, 10, 9, 30), "09:30"), datetime(2026, 12, 11, 9, 30))   # strictly after now
        self.assertEqual(next_run(fri_evening, "09:30"), datetime(2026, 12, 14, 9, 30))                     # skips the weekend
        self.assertEqual(next_run(fri_evening, "09:30", workdays=(0, 1, 2, 3, 4, 5, 6)), datetime(2026, 12, 12, 9, 30))
        with self.assertRaises(ValueError):
            next_run(thu_morning, "09:30", workdays=())

    def make(self, start, jobs_, **kw):
        clock = [start]
        sched = JobScheduler(jobs_, now_fn=lambda: clock[0], wait_fn=lambda s: clock.__setitem__(0, clock[0] + timedelta(seconds=max(s, 1))), **kw)
        return sched, clock

    def test_runs_jobs_in_time_order_and_survives_a_failing_job(self):
        log = []
        sched, clock = self.make(datetime(2026, 12, 10, 8, 0), [
            ("late", "12:00", lambda: (log.append(("late", clock[0].hour)), sched.stop())),
            ("boom", "09:30", lambda: (_ for _ in ()).throw(RuntimeError("fails"))),
            ("early", "09:00", lambda: log.append(("early", clock[0].hour)))], catch_up_minutes=0)
        sched.run_forever()
        self.assertEqual(log, [("early", 9), ("late", 12)])                    # 'boom' failed in between, loop carried on

    def test_catch_up_after_restart_runs_only_recently_missed_jobs(self):
        ran = []
        jobs_ = [("a", "09:30", lambda: ran.append("a")), ("b", "07:00", lambda: ran.append("b")), ("c", "11:30", lambda: ran.append("c"))]
        sched, _ = self.make(datetime(2026, 12, 10, 10, 0), jobs_)             # 10:00: a missed 30 min ago, b long ago, c upcoming
        self.assertEqual(sched.catch_up_now(), ["a"]); self.assertEqual(ran, ["a"])
        sched, _ = self.make(datetime(2026, 12, 12, 10, 0), jobs_)             # Saturday: nothing
        self.assertEqual(sched.catch_up_now(), [])

    def test_background_thread_starts_and_stops(self):
        sched = JobScheduler([("x", "03:00", lambda: None)])
        t = sched.start(); self.assertTrue(t.is_alive())
        sched.stop(); t.join(timeout=5); self.assertFalse(t.is_alive())


if __name__ == "__main__":
    unittest.main()
