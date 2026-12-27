import os
import tempfile
import unittest
from datetime import date, timedelta

import record
from measure import Finding
from record import Day, Incident

DAY = date(2026, 12, 29)
DOWN = Incident("website", "2026-12-29T10:00:00Z", "", "answered with error 502", "3")


def at(time):
  return record.moment_of(f"2026-12-29T{time}Z")


def every_five_minutes(first, last):
  moment, moments = record.moment_of(first), []
  while moment <= record.moment_of(last):
    moments.append(moment)
    moment += timedelta(minutes=5)
  return moments


ALL_DAY = every_five_minutes("2026-12-28T23:03:00Z", "2026-12-29T23:58:00Z")


class UpdatedTest(unittest.TestCase):
  def test_adds_what_went_down(self):
    found = {"website": Finding(at("10:00:00"), "answered with error 502"), "api": Finding(at("10:00:01"))}
    self.assertEqual(record.updated([], found), [DOWN._replace(issue="")])

  def test_ends_what_works_again(self):
    over = DOWN._replace(end="2026-12-29T10:15:00Z")
    self.assertEqual(record.updated([DOWN], {"website": Finding(at("10:15:00"))}), [over])
    self.assertEqual(record.updated([over], {"website": Finding(at("10:20:00"))}), [over])

  def test_leaves_alone_what_is_still_down_or_not_known(self):
    self.assertEqual(record.updated([DOWN], {"website": Finding(at("10:05:00"), "connection failed")}), [DOWN])
    self.assertEqual(record.updated([DOWN], {}), [DOWN])

  def test_the_same_part_can_go_down_again(self):
    over = DOWN._replace(end="2026-12-29T10:15:00Z")
    again = Incident("website", "2026-12-29T11:00:00Z", "", "connection failed", "")
    self.assertEqual(
      record.updated([over], {"website": Finding(at("11:00:00"), "connection failed")}), [over, again]
    )


class LineTest(unittest.TestCase):
  def test_a_day_without_a_problem(self):
    self.assertEqual(record.line_for(DAY, ALL_DAY, []), Day("2026-12-29", 288, 86400, 0, 0, 0))

  def test_the_first_day_begins_with_the_first_check(self):
    checks = every_five_minutes("2026-12-29T18:00:00Z", "2026-12-29T23:58:00Z")
    self.assertEqual(record.line_for(DAY, checks, []), Day("2026-12-29", 72, 6 * 3600, 0, 0, 0))

  def test_a_check_speaks_for_an_hour(self):
    checks = [at("06:00:00"), at("06:30:00"), at("20:00:00"), at("23:30:00")]
    self.assertEqual(record.line_for(DAY, checks, []), Day("2026-12-29", 4, 5400 + 3600 + 1800, 0, 0, 0))

  def test_a_day_without_checks(self):
    self.assertEqual(record.line_for(DAY, [], []), Day("2026-12-29", 0, 0, 0, 0, 0))

  def test_only_its_own_part_of_what_lasts_longer(self):
    before = DOWN._replace(start="2026-12-28T23:50:00Z", end="2026-12-29T00:10:00Z")
    after = Incident("api", "2026-12-29T23:59:00Z", "2026-12-30T00:30:00Z", "connection failed", "4")
    line = record.line_for(DAY, ALL_DAY, [before, after])
    self.assertEqual(line, Day("2026-12-29", 288, 86400, 600, 60, 0))

  def test_what_is_still_down_was_down_until_the_end_of_the_day(self):
    self.assertEqual(record.line_for(DAY, ALL_DAY, [DOWN]).website_down_seconds, 14 * 3600)

  def test_down_all_day(self):
    whole = DOWN._replace(start="2026-12-20T10:00:00Z", end="2026-12-31T10:00:00Z")
    self.assertEqual(record.line_for(DAY, ALL_DAY, [whole]), Day("2026-12-29", 288, 86400, 86400, 0, 0))

  def test_other_days_do_not_count(self):
    before = DOWN._replace(start="2026-12-27T10:00:00Z", end="2026-12-27T11:00:00Z")
    after = DOWN._replace(start="2026-12-31T10:00:00Z", end="2026-12-31T11:00:00Z")
    now = DOWN._replace(start="2026-12-31T12:00:00Z")
    self.assertEqual(record.line_for(DAY, ALL_DAY, [before, after, now]), Day("2026-12-29", 288, 86400, 0, 0, 0))

  def test_time_down_is_known_also_without_checks(self):
    incidents = [
      DOWN._replace(end="2026-12-29T15:00:00Z"),
      Incident("data", "2026-12-29T14:00:00Z", "2026-12-29T16:00:00Z", "newest ledger was 12 minutes old", "4"),
    ]
    line = record.line_for(DAY, [at("10:00:00"), at("16:00:00")], incidents)
    self.assertEqual(line, Day("2026-12-29", 2, 7 * 3600, 5 * 3600, 0, 2 * 3600))


class DayTest(unittest.TestCase):
  def test_a_day_is_over_some_minutes_after_midnight(self):
    self.assertFalse(record.is_over(DAY, at("23:59:59")))
    self.assertFalse(record.is_over(DAY, record.moment_of("2026-12-30T00:14:59Z")))
    self.assertTrue(record.is_over(DAY, record.moment_of("2026-12-30T00:15:00Z")))

  def test_the_next_day_may_be_in_the_next_year(self):
    self.assertEqual(record.day_after([Day("2026-12-31", 288, 86400, 0, 0, 0)]), date(2027, 1, 1))


class FileTest(unittest.TestCase):
  def test_reads_what_it_wrote(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.addCleanup(os.chdir, os.getcwd())
    os.chdir(folder.name)
    days = [Day("2026-12-29", 288, 86400, 0, 60, 0)]
    record.write(record.INCIDENTS, Incident, [DOWN])
    record.write(record.DAYS, Day, days)
    self.assertEqual((record.read_incidents(), record.read_days()), ([DOWN], days))
    record.write(record.DAYS, Day, [])
    self.assertEqual(record.read_days(), [])


if __name__ == "__main__":
  unittest.main()
