import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import timedelta
from functools import partial
from pathlib import Path
from unittest.mock import patch

import check
import fakes
import measure
import record
from record import Day, Incident

REPOSITORY = "/repos/soroscan-io/status"
FIVE_MINUTES = timedelta(minutes=5)
GONE = "connection failed"


def git(folder, *arguments):
  identity = ("-c", "user.name=Somebody", "-c", "user.email=somebody@example.com")
  command = ["git", *identity, *arguments]
  streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
  return subprocess.run(command, cwd=folder, check=True, text=True, **streams).stdout.strip()


class RunTest(unittest.TestCase):
  """Whole runs, with a repository of their own that they push to."""

  @classmethod
  def setUpClass(cls):
    folder = tempfile.TemporaryDirectory()
    cls.addClassCleanup(folder.cleanup)
    cls.new_repository = Path(folder.name) / "origin"
    first = Path(folder.name) / "first"
    git(folder.name, "init", "--quiet", "--initial-branch=main", first)
    (first / record.INCIDENTS).write_text(",".join(Incident._fields) + "\n")
    (first / record.DAYS).write_text(",".join(Day._fields) + "\n")
    git(first, "add", ".")
    git(first, "commit", "--quiet", "--message", "first")
    git(folder.name, "clone", "--quiet", "--bare", first, cls.new_repository)

  def setUp(self):
    self.clock = fakes.Clock("2026-12-29T10:03:00Z")
    self.soroscan = fakes.Soroscan(self.clock)
    self.addCleanup(self.soroscan.close)
    self.github = fakes.GitHub(self.clock)
    self.addCleanup(self.github.close)

    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.origin = Path(folder.name) / "origin"
    shutil.copytree(self.new_repository, self.origin)
    self.addCleanup(os.chdir, os.getcwd())

    self.change(measure, WEBSITE=f"{self.soroscan.url}/", API=f"{self.soroscan.url}/status")
    self.change(measure, now=self.clock.now, time=self.clock)
    self.change(check, time=self.clock)
    self.change(subprocess, run=partial(subprocess.run, stderr=subprocess.DEVNULL))

  def change(self, target, **values):
    for name, value in values.items():
      patcher = patch.object(target, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def clone(self):
    machine = Path(tempfile.mkdtemp(dir=self.origin.parent))
    git(machine, "clone", "--quiet", "--depth", "1", f"file://{self.origin}", ".")
    return machine

  def run_once(self, moment=None, event="schedule", actor="somebody", is_published=True):
    """One run, on one machine or on two. Says whether it wants the page to be published."""
    if moment:
      self.clock.set(moment)
    began = record.written(self.clock.now())
    self.machines, self.printed = 0, []
    try:
      said = self.on_a_machine(event, actor)
      if "first_look" in said:
        said = self.on_a_machine(event, actor, **said)
    except subprocess.CalledProcessError:
      self.github.add_run(began, conclusion="failure")
      return None
    self.github.add_run(began, conclusion="success" if is_published else "failure")
    return said["publish"] == "true"

  def on_a_machine(self, event, actor, first_look=""):
    self.machines += 1
    machine = self.clone()
    os.chdir(machine)
    output = machine / "output"
    environment = {
      "FIRST_LOOK": first_look,
      "GITHUB_API_URL": self.github.url,
      "GITHUB_REPOSITORY": "soroscan-io/status",
      "GITHUB_TOKEN": "secret",
      "GITHUB_EVENT_NAME": event,
      "GITHUB_ACTOR": actor,
      "GITHUB_OUTPUT": str(output),
    }
    with patch.dict(os.environ, environment), patch("builtins.print", self.print):
      check.main()
    return dict(line.split("=", 1) for line in output.read_text().splitlines())

  def print(self, text, file=None):
    if file:
      file.write(f"{text}\n")
    else:
      self.printed.append(text)

  def file(self, name):
    return git(self.origin, "show", f"main:{name}").split("\n")[1:]

  def commits(self):
    return git(self.origin, "log", "--format=%s", "main").split("\n")[:-1]

  def said(self, number=1):
    return [comment["body"] for comment in self.github.comments if comment["issue"] == number]

  def state(self, number=1):
    return self.github.issues[number - 1]["state"]


class IncidentTest(RunTest):
  def test_changes_nothing_when_everything_works(self):
    self.run_once(event="push")
    self.assertFalse(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual((self.file("incidents.csv"), self.file("days.csv"), self.commits()), ([], [], []))
    self.assertEqual(self.github.issues, [])

  def test_from_going_down_to_working_again(self):
    self.run_once(event="push")
    self.soroscan.answers["/"] = [fakes.page(code=502)]

    self.assertTrue(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual(self.file("incidents.csv"), ["website,2026-12-29T10:08:00Z,,answered with error 502,1"])
    issue = self.github.issues[0]
    self.assertEqual((issue["title"], issue["labels"]), ("Website is down", [{"name": "down"}]))
    self.assertIn("- Website is down since 2026-12-29 10:08:00 UTC: answered with error 502\n", issue["body"])

    self.assertFalse(self.run_once("2026-12-29T10:13:00Z"))
    self.assertEqual((self.state(), self.said(), len(self.github.issues)), ("open", [], 1))

    self.soroscan.works()
    self.assertTrue(self.run_once("2026-12-29T10:18:30Z"))
    self.assertEqual(
      self.file("incidents.csv"), ["website,2026-12-29T10:08:00Z,2026-12-29T10:18:30Z,answered with error 502,1"]
    )
    self.assertEqual(self.state(), "closed")
    self.assertEqual(self.said(), ["Website works again since 2026-12-29 10:18:30 UTC, after 11 minutes."])
    self.assertEqual(self.commits(), ["chore: website works again", "chore: website down"])

    self.assertFalse(self.run_once("2026-12-29T10:23:00Z"))
    self.assertEqual((len(self.commits()), len(self.said())), (2, 1))

  def test_one_bad_try_is_not_worth_a_word(self):
    self.soroscan.answers["/"] = [fakes.cut_off, fakes.page()]
    self.soroscan.answers["/status"] = [self.soroscan.status(age=700), self.soroscan.status()]
    self.run_once()
    self.assertEqual((self.file("incidents.csv"), self.github.issues), ([], []))

  def test_what_only_the_first_machine_sees_is_not_down(self):
    self.run_once(event="push")
    self.soroscan.answers["/"] = [fakes.cut_off] * measure.TRIES + [fakes.page()]
    self.assertFalse(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual(self.printed, [f"::notice::website: {GONE} on the first machine, but this one got through"])
    self.assertEqual((self.file("incidents.csv"), self.github.issues), ([], []))

  def test_what_only_the_second_machine_sees_is_not_down(self):
    self.soroscan.answers["/"] = [fakes.cut_off]
    self.soroscan.answers["/status"] = [self.soroscan.status()] * measure.TRIES + [fakes.cut_off]
    self.run_once()
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:03:00Z,,{GONE},1"])

  def test_down_since_the_first_try_for_the_reason_of_the_last_one(self):
    self.soroscan.answers["/"] = [fakes.cut_off] * measure.TRIES + [fakes.page(code=502)]
    self.run_once()
    self.assertEqual(self.file("incidents.csv"), ["website,2026-12-29T10:03:00Z,,answered with error 502,1"])

  def test_a_second_machine_only_looks_at_something_new(self):
    self.run_once(event="push")
    self.assertEqual(self.machines, 1)
    self.soroscan.answers["/"] = [fakes.cut_off]
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual(self.machines, 2)
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual(self.machines, 1)
    self.soroscan.works()
    self.run_once("2026-12-29T10:18:00Z")
    self.assertEqual(self.machines, 1)

  def test_the_second_machine_also_writes_down_what_the_first_one_saw_working(self):
    self.soroscan.answers["/"] = [fakes.cut_off]
    self.run_once()
    self.soroscan.answers = {**self.soroscan.answers, "/": [fakes.page()], "/status": [fakes.cut_off]}
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual(
      self.file("incidents.csv"),
      [
        f"website,2026-12-29T10:03:00Z,2026-12-29T10:08:00Z,{GONE},1",
        f"api,2026-12-29T10:08:00Z,,{GONE},2",
      ],
    )

  def test_one_issue_for_what_goes_down_together(self):
    self.soroscan.is_gone()
    self.run_once()
    self.assertEqual(
      self.file("incidents.csv"),
      [f"website,2026-12-29T10:03:00Z,,{GONE},1", f"api,2026-12-29T10:03:00Z,,{GONE},1"],
    )
    self.assertEqual([issue["title"] for issue in self.github.issues], ["Website is down, API is down"])

    self.soroscan.answers["/status"] = [self.soroscan.status(age=1200)]
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual((self.state(1), self.state(2)), ("open", "open"))
    self.assertEqual(self.said(1), ["API works again since 2026-12-29 10:08:00 UTC, after 5 minutes."])
    self.assertEqual(self.github.issues[1]["title"], "Data is out of date")

    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual(len(self.said(1)), 1)

    self.soroscan.works()
    self.run_once("2026-12-29T10:18:00Z")
    self.assertEqual((self.state(1), self.state(2)), ("closed", "closed"))
    self.assertEqual(self.said(1)[1:], ["Website works again since 2026-12-29 10:18:00 UTC, after 15 minutes."])
    self.assertEqual(self.said(2), ["Data is up to date again since 2026-12-29 10:18:00 UTC, after 10 minutes."])
    self.assertEqual(
      self.file("incidents.csv"),
      [
        f"website,2026-12-29T10:03:00Z,2026-12-29T10:18:00Z,{GONE},1",
        f"api,2026-12-29T10:03:00Z,2026-12-29T10:08:00Z,{GONE},1",
        "data,2026-12-29T10:08:00Z,2026-12-29T10:18:00Z,newest ledger was 20 minutes old,2",
      ],
    )

  def test_old_data_stays_old_while_the_api_is_silent(self):
    self.soroscan.answers["/status"] = [self.soroscan.status(age=1200)]
    self.run_once("2026-12-29T10:03:00Z")
    self.soroscan.answers["/status"] = [fakes.cut_off]
    self.run_once("2026-12-29T10:08:00Z")
    self.soroscan.works()
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual(
      self.file("incidents.csv"),
      [
        "data,2026-12-29T10:03:00Z,2026-12-29T10:13:00Z,newest ledger was 20 minutes old,1",
        f"api,2026-12-29T10:08:00Z,2026-12-29T10:13:00Z,{GONE},2",
      ],
    )

  def test_the_same_run_twice_gives_the_same_files(self):
    self.soroscan.is_gone()
    self.run_once()
    before = self.file("incidents.csv")
    self.assertFalse(self.run_once("2026-12-29T10:03:00Z"))
    self.assertEqual((self.file("incidents.csv"), len(self.github.issues), len(self.commits())), (before, 1, 1))


class BrokenRunTest(RunTest):
  def setUp(self):
    super().setUp()
    self.run_once(event="push")
    self.soroscan.answers["/"] = [fakes.cut_off]

  def break_push(self):
    hook = self.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    return hook

  def test_a_run_that_could_not_push_is_made_up_for(self):
    hook = self.break_push()
    self.assertIsNone(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual((self.file("incidents.csv"), len(self.github.issues)), ([], 1))

    hook.unlink()
    self.assertTrue(self.run_once("2026-12-29T10:13:00Z"))
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},1"])
    self.assertEqual(len(self.github.issues), 1)

  def test_a_run_that_could_not_push_is_made_up_for_also_when_it_works_again(self):
    hook = self.break_push()
    self.run_once("2026-12-29T10:08:00Z")
    hook.unlink()
    self.soroscan.works()
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,2026-12-29T10:13:00Z,{GONE},1"])
    self.assertEqual((self.state(), len(self.said())), ("closed", 1))
    self.assertEqual(self.commits(), ["chore: website down, website works again"])

  def test_an_end_that_could_not_be_pushed_is_not_told(self):
    self.run_once("2026-12-29T10:08:00Z")
    self.soroscan.works()
    hook = self.break_push()
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual((self.state(), self.said()), ("open", []))
    hook.unlink()
    self.run_once("2026-12-29T10:18:00Z")
    self.assertEqual((self.state(), len(self.said())), ("closed", 1))

  def test_somebody_else_pushed_in_the_meantime(self):
    own = self.clone()
    (own / "README.md").write_text("Hello\n")
    git(own, "add", ".")
    git(own, "commit", "--quiet", "--message", "docs: hello")
    keep = check.keep

    def keep_after_somebody(message):
      git(own, "push", "--quiet", "origin", "main")
      return keep(message)

    self.change(check, keep=keep_after_somebody)
    self.assertTrue(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual(self.commits(), ["chore: website down", "docs: hello"])
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},1"])

  def test_goes_on_record_without_github_and_gets_its_issue_later(self):
    self.github.fails = [f"GET {REPOSITORY}/issues", f"POST {REPOSITORY}/issues"]
    self.assertTrue(self.run_once("2026-12-29T10:08:00Z"))
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},"])
    self.github.fails = []
    self.assertTrue(self.run_once("2026-12-29T10:13:00Z"))
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},1"])
    self.assertIn("since 2026-12-29 10:08:00 UTC", self.github.issues[0]["body"])

  def test_opens_no_issue_when_it_cannot_see_the_old_ones(self):
    self.github.fails = [f"GET {REPOSITORY}/issues"]
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual(self.github.issues, [])

  def test_opens_no_issue_for_what_is_over(self):
    self.github.fails = [f"GET {REPOSITORY}/issues"]
    self.run_once("2026-12-29T10:08:00Z")
    self.soroscan.works()
    self.run_once("2026-12-29T10:13:00Z")
    self.github.fails = []
    self.assertFalse(self.run_once("2026-12-29T10:18:00Z"))
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,2026-12-29T10:13:00Z,{GONE},"])
    self.assertEqual(self.github.issues, [])

  def test_an_issue_that_nobody_heard_of_is_found_again(self):
    self.github.goes_silent = [f"POST {REPOSITORY}/issues"]
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},"])
    self.github.goes_silent = []
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T10:08:00Z,,{GONE},1"])
    self.assertEqual(len(self.github.issues), 1)

  def test_a_comment_is_made_once_also_when_the_issue_could_not_be_closed(self):
    self.run_once("2026-12-29T10:08:00Z")
    self.soroscan.works()
    self.github.fails = ["PATCH"]
    self.run_once("2026-12-29T10:13:00Z")
    self.assertEqual((self.state(), len(self.said())), ("open", 1))
    self.github.fails = []
    self.run_once("2026-12-29T10:18:00Z")
    self.assertEqual((self.state(), len(self.said())), ("closed", 1))

  def test_does_not_trust_issues_of_others(self):
    body = "<!-- incidents\napi,2020-01-01T00:00:00Z,,made up,\n-->"
    self.github.add_issue("API is down", body, {"login": "somebody"}, ["down"])
    self.github.add_issue("Something else", None, fakes.BOT)
    self.github.lists_everybody = True
    self.soroscan.works()
    self.run_once("2026-12-29T10:08:00Z")
    self.assertEqual(self.file("incidents.csv"), [])
    self.assertEqual((self.state(1), self.state(2)), ("open", "open"))


class DayTest(RunTest):
  def run_day(self, day, first="00:03", last="23:58"):
    """Runs that found nothing, without doing them one by one."""
    moment, end = (record.moment_of(f"{day}T{time}:00Z") for time in (first, last))
    while moment <= end:
      self.github.add_run(record.written(moment))
      moment += FIVE_MINUTES

  def test_the_first_day_gets_its_line_when_it_is_over(self):
    self.run_once(event="push")
    self.run_day("2026-12-29", first="10:08")
    self.run_once("2026-12-29T23:59:00Z")
    self.assertFalse(self.run_once("2026-12-30T00:03:00Z"))
    self.assertEqual(self.file("days.csv"), [])

    self.assertTrue(self.run_once("2026-12-30T00:18:00Z"))
    seconds = (13 * 60 + 57) * 60
    self.assertEqual(self.file("days.csv"), [f"2026-12-29,169,{seconds},0,0,0"])
    self.assertEqual(self.commits(), ["chore: 2026-12-29"])

    self.assertFalse(self.run_once("2026-12-30T00:23:00Z"))
    self.assertEqual((len(self.file("days.csv")), len(self.commits())), (1, 1))

  def test_counts_only_runs_of_its_own_that_finished_well(self):
    self.run_day("2026-12-29", first="10:03", last="10:58")
    self.github.add_run("2026-12-29T11:03:00Z", conclusion="failure")
    self.github.add_run("2026-12-29T11:08:00Z", conclusion="cancelled")
    self.github.add_run("2026-12-29T11:13:00Z", branch="another")
    self.run_once("2026-12-30T00:18:00Z")
    self.assertEqual(self.file("days.csv"), [f"2026-12-29,12,{(55 + 60) * 60},0,0,0"])

  def test_midnight_belongs_to_the_day_that_begins(self):
    self.github.add_run("2026-12-29T00:00:00Z")
    self.github.add_run("2026-12-30T00:00:00Z")
    self.run_once("2026-12-30T00:18:00Z")
    self.assertEqual(self.file("days.csv"), ["2026-12-29,1,3600,0,0,0"])

  def test_the_record_begins_with_the_first_check(self):
    self.run_once("2027-01-02T09:00:00Z")
    self.assertEqual(self.file("days.csv"), [])
    self.run_once("2027-01-03T00:18:00Z")
    self.assertEqual(self.file("days.csv"), ["2027-01-02,1,3600,0,0,0"])

  def test_makes_up_for_days_without_checks(self):
    self.run_day("2026-12-29")
    self.run_once("2026-12-30T00:18:00Z")
    self.run_day("2026-12-30")
    self.assertTrue(self.run_once("2027-01-02T09:00:00Z"))
    self.assertEqual(
      self.file("days.csv"),
      ["2026-12-29,288,86220,0,0,0", "2026-12-30,289,86400,0,0,0", "2026-12-31,0,3480,0,0,0", "2027-01-01,0,0,0,0,0"],
    )
    self.assertEqual(self.commits()[0], "chore: 2026-12-30, 2026-12-31, 2027-01-01")

  def test_down_over_midnight(self):
    self.run_day("2026-12-29")
    self.soroscan.answers["/"] = [fakes.cut_off]
    self.run_once("2026-12-29T23:50:00Z")
    self.run_once("2026-12-30T00:18:00Z")
    self.assertEqual(self.file("days.csv"), ["2026-12-29,289,86220,600,0,0"])
    self.soroscan.works()
    self.run_once("2026-12-30T00:23:00Z")
    self.run_day("2026-12-30", first="00:28")
    self.run_once("2026-12-31T00:18:00Z")
    self.assertEqual(self.file("days.csv")[1:], ["2026-12-30,285,86400,1380,0,0"])
    self.assertEqual(self.file("incidents.csv"), [f"website,2026-12-29T23:50:00Z,2026-12-30T00:23:00Z,{GONE},1"])
    self.assertEqual(self.said(), ["Website works again since 2026-12-30 00:23:00 UTC, after 33 minutes."])

  def test_waits_for_githubs_list(self):
    self.run_day("2026-12-29")
    self.run_day("2026-12-30")
    lines = ["2026-12-29,288,86220,0,0,0", "2026-12-30,290,86400,0,0,0"]
    for number, day in enumerate(["2026-12-30", "2026-12-31"]):
      self.github.fails = [f"GET {REPOSITORY}/actions"]
      self.run_once(f"{day}T00:18:00Z")
      self.assertEqual(self.file("days.csv"), lines[:number])
      self.github.fails = []
      self.run_once(f"{day}T00:23:00Z")
      self.assertEqual(self.file("days.csv"), lines[: number + 1])


class PublishTest(RunTest):
  def test_publishes_when_somebody_pushed_or_started_the_run(self):
    self.assertTrue(self.run_once(event="push"))
    self.assertTrue(self.run_once(event="workflow_dispatch"))
    self.assertFalse(self.run_once())
    self.assertFalse(self.run_once(event="workflow_dispatch", actor=check.BOT))

  def test_publishes_again_when_the_run_before_did_not_get_that_far(self):
    self.run_once(event="push", is_published=False)
    self.assertTrue(self.run_once("2026-12-29T10:08:00Z"))
    self.assertFalse(self.run_once("2026-12-29T10:13:00Z"))

  def test_publishes_when_nobody_knows_how_the_run_before_ended(self):
    self.assertTrue(self.run_once())
    self.github.fails = [f"GET {REPOSITORY}/actions"]
    self.assertTrue(self.run_once("2026-12-29T10:08:00Z"))
    self.github.fails = []
    self.assertFalse(self.run_once("2026-12-29T10:13:00Z"))


class WordsTest(unittest.TestCase):
  def test_a_duration_is_rather_too_long_than_too_short(self):
    for seconds, words in [
      (1, "1 minute"),
      (60, "1 minute"),
      (61, "2 minutes"),
      (3600, "1 hour"),
      (7499, "2 hours 5 minutes"),
      (86400, "1 day"),
      (183900, "2 days 3 hours 5 minutes"),
    ]:
      self.assertEqual(check.duration(seconds), words)


if __name__ == "__main__":
  unittest.main()
