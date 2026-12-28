"""The two files of the record, and how a run changes them.

incidents.csv has a line for each time a part was down, days.csv one for each
day that is over. All times are in UTC.
"""

import csv
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

INCIDENTS = "incidents.csv"
DAYS = "days.csv"

ONE_DAY = timedelta(days=1)
SPEAKS_FOR = timedelta(hours=1)  # how long after a check something is still known
SETTLED = timedelta(minutes=15)  # until GitHub surely lists all runs of a day that is over


class Incident(NamedTuple):
  """A time in which a part was down. It has no end as long as it lasts."""

  part: str
  start: str
  end: str
  reason: str
  issue: str


class Day(NamedTuple):
  date: str
  checks: int
  measured_seconds: int
  website_down_seconds: int
  api_down_seconds: int
  data_down_seconds: int


def read_incidents():
  return [Incident(*row) for row in rows_of(INCIDENTS)]


def read_days():
  return [Day(day, *map(int, numbers)) for day, *numbers in rows_of(DAYS)]


def rows_of(file):
  with open(file, newline="") as lines:
    return list(csv.reader(lines))[1:]


def write(file, kind, rows):
  with open(file, "w", newline="") as lines:
    writer = csv.writer(lines, lineterminator="\n")
    writer.writerow(kind._fields)
    writer.writerows(rows)


def written(moment):
  return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def moment_of(text):
  return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def updated(incidents, found):
  """Ends what works again, and adds what went down."""
  result = []
  for incident in incidents:
    finding = found.get(incident.part)
    works_again = not incident.end and finding is not None and not finding.problem
    result.append(incident._replace(end=written(finding.at)) if works_again else incident)

  for part in newly_down(incidents, found):
    result.append(Incident(part, written(found[part].at), "", found[part].problem, ""))
  return result


def newly_down(incidents, found):
  """The parts that are down and do not stand in the record yet."""
  known = {incident.part for incident in incidents if not incident.end}
  return [part for part, finding in found.items() if finding.problem and part not in known]


def midnight(day):
  return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def is_over(day, now):
  return now >= midnight(day + ONE_DAY) + SETTLED


def day_after(days):
  return date.fromisoformat(days[-1].date) + ONE_DAY


def line_for(day, checks, incidents):
  """The line of a day that is over, from its checks and from those of the hour before it."""
  start, end = midnight(day), midnight(day + ONE_DAY)
  down = {"website": [], "api": [], "data": []}
  for incident in incidents:
    down[incident.part].append((moment_of(incident.start), moment_of(incident.end) if incident.end else end))
  known = [(check, check + SPEAKS_FOR) for check in checks]
  return Day(
    day.isoformat(),
    sum(check >= start for check in checks),
    covered(known + sum(down.values(), []), start, end),
    *(covered(spans, start, end) for spans in down.values()),
  )


def covered(spans, start, end):
  """The seconds between start and end that lie in at least one of the spans."""
  total, reached = timedelta(0), start
  for first, last in sorted(spans):
    first, last = max(first, reached), min(last, end)
    if first < last:
      total += last - first
      reached = last
  return int(total.total_seconds())
