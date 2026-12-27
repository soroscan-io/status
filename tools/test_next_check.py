import os
import unittest
from unittest.mock import patch

import fakes
import measure
import next_check
import record

RUNS = "/repos/soroscan-io/status/actions/workflows/check.yml"


class NextCheckTest(unittest.TestCase):
  def setUp(self):
    self.clock = fakes.Clock("2026-12-29T10:07:40Z")
    self.github = fakes.GitHub(self.clock)
    self.addCleanup(self.github.close)
    for target, name, value in [
      (measure, "now", self.clock.now),
      (next_check, "time", self.clock),
    ]:
      patcher = patch.object(target, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)
    self.own = self.add_run("2026-12-29T10:03:00Z")

  def add_run(self, moment, conclusion=None, status="waiting", **more):
    return self.github.add_run(moment, conclusion=conclusion, status=status, **more)

  def end(self, run):
    """The last job of a run. Says with which words it failed, if it did."""
    environment = {
      "GITHUB_API_URL": self.github.url,
      "GITHUB_REPOSITORY": "soroscan-io/status",
      "GITHUB_TOKEN": "secret",
      "GITHUB_RUN_ID": str(run["id"]),
    }
    with patch.dict(os.environ, environment), patch("builtins.print"):
      try:
        next_check.main()
      except SystemExit as failure:
        return failure.code

  def started(self):
    return [(run["created_at"], run["head_branch"]) for run in self.github.runs if run["status"] == "queued"]

  def test_starts_the_next_one_at_the_first_try(self):
    self.assertIsNone(self.end(self.own))
    self.assertEqual(self.started(), [("2026-12-29T10:07:40Z", "main")])
    self.assertEqual(self.clock.now(), record.moment_of("2026-12-29T10:07:40Z"))

  def test_only_the_newest_of_several_goes_on(self):
    from_the_clock = self.add_run("2026-12-29T10:03:30Z")
    from_a_push = self.add_run("2026-12-29T10:04:00Z")
    for run in [self.own, from_the_clock]:
      self.assertIsNone(self.end(run))
    self.assertEqual(self.started(), [])
    self.end(from_a_push)
    self.assertEqual(len(self.started()), 1)

  def test_leaves_it_to_a_newer_one_in_any_state(self):
    for status, conclusion in [("pending", None), ("in_progress", None), ("completed", "failure")]:
      with self.subTest(status):
        self.add_run("2026-12-29T10:05:00Z", status=status, conclusion=conclusion)
        self.end(self.own)
        self.assertEqual(self.started(), [])
        self.github.runs.pop(0)

  def test_goes_on_when_the_newer_one_was_called_off_or_is_none_of_ours(self):
    self.add_run("2026-12-29T10:05:00Z", status="completed", conclusion="cancelled")
    self.add_run("2026-12-29T10:06:00Z", branch="another")
    self.end(self.own)
    self.assertEqual(len(self.started()), 1)

  def test_never_goes_on_without_a_break(self):
    self.clock.set("2026-12-29T10:03:40Z")
    self.assertEqual(self.end(self.own), next_check.NO_BREAK)
    self.assertEqual(self.started(), [])

  def test_tries_again_until_github_answers(self):
    self.github.fails = [f"POST {RUNS}"]
    sleep = self.clock.sleep

    def sleep_until_it_answers(seconds):
      sleep(seconds)
      if self.clock.now() >= record.moment_of("2026-12-29T10:09:00Z"):
        self.github.fails = []

    with patch.object(self.clock, "sleep", sleep_until_it_answers):
      self.assertIsNone(self.end(self.own))
    self.assertEqual(self.started(), [("2026-12-29T10:09:10Z", "main")])

  def test_fails_when_github_never_answers(self):
    self.github.fails = [f"GET {RUNS}"]
    self.assertIn("did not start", self.end(self.own))
    self.assertEqual(self.started(), [])

  def test_a_start_that_nobody_heard_of_is_not_made_twice(self):
    self.github.goes_silent = [f"POST {RUNS}"]
    self.assertIsNone(self.end(self.own))
    self.assertEqual(len(self.started()), 1)


if __name__ == "__main__":
  unittest.main()
