import socket
import ssl
import unittest
from unittest.mock import patch
from urllib.error import URLError

import fakes
import measure
import record


class MeasureTest(unittest.TestCase):
  def setUp(self):
    self.clock = fakes.Clock("2026-12-29T10:00:00Z")
    self.soroscan = fakes.Soroscan(self.clock)
    self.addCleanup(self.soroscan.close)
    self.change(
      WEBSITE=f"{self.soroscan.url}/", API=f"{self.soroscan.url}/status", now=self.clock.now, time=self.clock
    )

  def change(self, **values):
    for name, value in values.items():
      patcher = patch.object(measure, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def found(self):
    """What is known about each part, and how many seconds after the start it was found."""
    start = self.clock.now()
    return {
      part: (finding.problem or "works", (finding.at - start).seconds) for part, finding in measure.measure().items()
    }

  def assert_problem(self, place, answer, part, problem):
    self.soroscan.works()
    self.soroscan.answers[place] = [answer]
    self.assertEqual(self.found()[part], (problem, 0))

  def test_asks_once_when_everything_works(self):
    self.assertEqual(self.found(), {"website": ("works", 0), "api": ("works", 0), "data": ("works", 0)})
    self.assertEqual(self.soroscan.asked, ["GET /", "HEAD /assets/index-a1.js", "GET /status"])

  def test_a_part_that_answers_at_the_third_try_works(self):
    self.soroscan.answers["/"] = [fakes.page(code=502), fakes.cut_off, fakes.page()]
    self.assertEqual(self.found()["website"], ("works", 40))

  def test_three_bad_tries_are_down_since_the_first(self):
    self.soroscan.answers["/"] = [fakes.cut_off, fakes.cut_off, fakes.page(code=502), fakes.page()]
    self.assertEqual(
      self.found(), {"website": ("answered with error 502", 0), "api": ("works", 0), "data": ("works", 0)}
    )
    self.assertEqual(self.soroscan.asked.count("GET /"), 3)

  def test_says_what_is_wrong_with_the_website(self):
    elsewhere = self.soroscan.url.replace("127.0.0.1", "localhost")
    for answer, problem in [
      (fakes.page(code=500), "answered with error 500"),
      (fakes.page(code=204), "answered with code 204"),
      (fakes.page(text="<h1>Welcome</h1>"), "answered with another page"),
      (fakes.page(text=fakes.PAGE.replace("root", "other")), "answered with another page"),
      (fakes.page(text='<div id="root"></div>'), "answered with another page"),
      (fakes.sent_to(elsewhere), "sent to another address"),
      (fakes.sent_to("/"), "answered with error 302"),
      (fakes.cut_off, "connection failed"),
    ]:
      with self.subTest(problem):
        self.assert_problem("/", answer, "website", problem)

  def test_the_main_script_belongs_to_the_website(self):
    script = "/assets/index-a1.js"
    self.assert_problem(script, fakes.page(code=404), "website", "main script: answered with error 404")
    self.assert_problem(script, fakes.page(), "website", "main script: not there")

  def test_finds_the_main_script_whatever_the_order_of_its_attributes(self):
    scripts = '<script defer src="/other.js"></script><script src="/assets/index-a1.js" type="module"></script>'
    self.soroscan.answers["/"] = [fakes.page(text=f'{scripts}<div id="root"></div>')]
    self.assertEqual(self.found()["website"], ("works", 0))

  def test_follows_a_redirect_at_the_same_address(self):
    self.soroscan.answers["/"] = [fakes.sent_to("/home")]
    self.assertEqual(self.found()["website"], ("works", 0))

  def test_says_what_is_wrong_with_the_api(self):
    self.assert_problem("/status", fakes.page(code=503), "api", "answered with error 503")
    for answer in [
      fakes.page(),
      fakes.page(text="[]"),
      fakes.page(text='{"last_ledger": 7, "behind_seconds": 5}'),
      fakes.page(text='{"last_closed_at": "2026-12-29T10:00:00Z"}'),
      self.soroscan.status(last_closed_at=None),
      self.soroscan.status(last_closed_at="yesterday"),
    ]:
      with self.subTest(answer):
        self.assert_problem("/status", answer, "api", "answered with something unexpected")

  def test_does_not_wait_for_an_answer_that_never_ends(self):
    self.change(PATIENCE=0.2)
    self.assert_problem("/", fakes.dripping, "website", "took longer than 0.2 seconds")
    self.assert_problem("/status", fakes.dripping, "api", "took longer than 0.2 seconds")

  def test_tells_a_server_that_is_silent_from_one_that_cannot_be_reached(self):
    self.change(PATIENCE=0.4)
    self.assert_problem("/", fakes.silent, "website", "connected, but no answer within 0.4 seconds")
    self.assertEqual(measure.in_words(URLError(socket.timeout())), "no connection within 0.4 seconds")

  def test_nobody_answers(self):
    self.soroscan.close()
    self.assertEqual(self.found(), {"website": ("connection failed", 0), "api": ("connection failed", 0)})

  def test_problems_on_the_way_have_words_of_their_own(self):
    self.assertEqual(measure.in_words(URLError(socket.gaierror())), "name not found")
    self.assertEqual(measure.in_words(URLError(ssl.SSLCertVerificationError())), "certificate not valid")

  def test_data_may_be_ten_minutes_old(self):
    self.soroscan.answers["/status"] = [self.soroscan.status(age=600)]
    self.assertEqual(self.found()["data"], ("works", 0))
    self.soroscan.answers["/status"] = [self.soroscan.status(age=601)]
    self.assertEqual(
      self.found(), {"website": ("works", 0), "api": ("works", 0), "data": ("newest ledger was 10 minutes old", 0)}
    )

  def test_the_age_is_measured_by_the_own_clock(self):
    long_ago = "2026-12-29T09:00:00Z"
    self.soroscan.answers["/status"] = [self.soroscan.status(last_closed_at=long_ago, behind_seconds=0)]
    self.assertEqual(self.found()["data"], ("newest ledger was 60 minutes old", 0))

  def test_says_nothing_about_the_data_without_the_api(self):
    self.soroscan.answers["/status"] = [fakes.cut_off]
    self.assertEqual(self.found(), {"website": ("works", 0), "api": ("connection failed", 0)})

  def test_one_look_at_old_data_is_not_enough(self):
    self.soroscan.answers["/status"] = [self.soroscan.status(age=900), fakes.cut_off]
    self.assertEqual(self.found(), {"website": ("works", 0), "api": ("works", 0)})


class AgreedTest(unittest.TestCase):
  def test_works_when_one_got_through_and_is_down_when_none_did(self):
    good, bad, later_good, later_bad = (
      measure.Finding(record.moment_of(f"2026-12-29T10:{minute}:00Z"), problem)
      for minute, problem in [("03", ""), ("03", "one reason"), ("07", ""), ("07", "another reason")]
    )
    down = later_bad._replace(at=bad.at)
    for first, second, together in [
      (good, later_good, good),
      (good, later_bad, good),
      (bad, later_good, later_good),
      (bad, later_bad, down),
      (good, None, good),
      (None, later_good, later_good),
      (bad, None, None),
      (None, later_bad, None),
      (None, None, None),
    ]:
      looks = [{} if finding is None else {"data": finding} for finding in (first, second)]
      with self.subTest(first=first, second=second):
        self.assertEqual(measure.agreed(*looks), {} if together is None else {"data": together})


if __name__ == "__main__":
  unittest.main()
