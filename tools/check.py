"""One run of the record, the way .github/workflows/check.yml starts it.

It measures, writes down what changed, commits that, and tells it in an issue.
What a run could not finish is done by the next one.

One machine alone can be cut off from Soroscan. So when a part goes down, the
first machine only hands on what it found, and a second one does all the rest.
"""

import csv
import json
import os
import re
import subprocess
import time
from datetime import timedelta
from http.client import HTTPException
from itertools import count
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import measure
import record
from record import DAYS, INCIDENTS, ONE_DAY, SPEAKS_FOR, Day, Incident

BOT = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
WORKFLOW = "actions/workflows/check.yml"
README = "https://github.com/soroscan-io/status#readme"

IS_DOWN = {"website": "Website is down", "api": "API is down", "data": "Data is out of date"}
WORKS_AGAIN = {"website": "Website works again", "api": "API works again", "data": "Data is up to date again"}

NOTE = re.compile(r"<!-- incidents\s+(.*?)-->", re.DOTALL)


class Unavailable(Exception):
  """GitHub did not answer as it should."""


class GitHub:
  """What the record needs of GitHub's API."""

  def __init__(self, api, repository, token):
    self.url = f"{api}/repos/{repository}"
    self.token = token

  def ask(self, method, resource, content=None, **query):
    request = Request(
      f"{self.url}/{resource}?{urlencode(query)}",
      method=method,
      data=None if content is None else json.dumps(content).encode(),
      # no version of the API is named, because GitHub refuses one that has become too old
      headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {self.token}"},
    )
    try:
      with urlopen(request, timeout=30) as answer:
        text = answer.read()
        # a run is started without a word
        return json.loads(text) if text else None
    except (OSError, ValueError, HTTPException) as error:
      raise Unavailable(f"{method} {resource}: {error}") from error

  def first_day(self):
    return record.moment_of(self.ask("GET", WORKFLOW)["created_at"]).date()

  def checks(self, first, last):
    """When the checks between two moments were made. Only runs that finished well count."""
    created, times = f"{record.written(first)}..{record.written(last)}", []
    for page in count(1):
      runs = self.runs(status="success", created=created, per_page=100, page=page)
      times += [record.moment_of(run["created_at"]) for run in runs]
      if len(runs) < 100:
        return times

  def last_run_worked(self):
    runs = self.runs(status="completed", per_page=1)
    return bool(runs) and runs[0]["conclusion"] == "success"

  def newest_run(self):
    """The run that was started last, unless somebody called it off."""
    return next(run for run in self.runs(per_page=20) if run["conclusion"] != "cancelled")

  def start_run(self):
    self.ask("POST", f"{WORKFLOW}/dispatches", {"ref": "main"})

  def runs(self, **query):
    return self.ask("GET", f"{WORKFLOW}/runs", branch="main", **query)["workflow_runs"]

  def open_issues(self):
    """The issues that earlier runs opened. Anybody can write an issue, so only those of the bot count."""
    # asked for by its name too, or the issues of others could fill the first page
    issues = self.ask("GET", "issues", state="open", creator=BOT, per_page=100)
    return [issue for issue in issues if issue["user"]["login"] == BOT and NOTE.search(issue["body"] or "")]

  def open_issue(self, title, text):
    return self.ask("POST", "issues", {"title": title, "body": text, "labels": ["down"]})["number"]

  def close_issue(self, number):
    self.ask("PATCH", f"issues/{number}", {"state": "closed"})

  def comments(self, number, since):
    comments = self.ask("GET", f"issues/{number}/comments", since=since, per_page=100)
    return [comment["body"] for comment in comments]

  def comment(self, number, text):
    self.ask("POST", f"issues/{number}/comments", {"body": text})


def connect():
  return GitHub(os.environ["GITHUB_API_URL"], os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])


def attempt(step, *arguments):
  """Does a step that needs GitHub, or leaves it to the next run."""
  try:
    return step(*arguments)
  except Unavailable as error:
    print(f"::warning::{error}")
    return None


def linked(incidents, issues):
  """Brings back what earlier runs told in an issue but could not write down."""
  known = {(incident.part, incident.start): incident for incident in incidents}
  for issue in issues:
    for row in csv.reader(NOTE.search(issue["body"])[1].splitlines()):
      told = Incident(*row)
      place = (told.part, told.start)
      known[place] = known.get(place, told)._replace(issue=str(issue["number"]))
  return sorted(known.values(), key=lambda incident: incident.start)


def with_issue(github, incidents):
  """Opens one issue for everything that is down and has none yet."""
  untold = [incident for incident in incidents if not incident.end and not incident.issue]
  if not untold:
    return incidents
  number = attempt(github.open_issue, ", ".join(IS_DOWN[incident.part] for incident in untold), report(untold))
  if number is None:
    return incidents
  return [incident._replace(issue=str(number)) if incident in untold else incident for incident in incidents]


def report(incidents):
  lines = [f"- {IS_DOWN[part]} since {in_words(start)}: {reason}" for part, start, _, reason, _ in incidents]
  rows = [",".join(incident) for incident in incidents]
  return "\n".join(
    [
      *lines,
      "",
      f"Two machines tried three times each. This issue is closed as soon as it works again. [How it is measured]({README})",
      "",
      "<!-- incidents",
      *rows,
      "-->",
    ]
  )


def tell(github, issues, incidents):
  """Says in the open issues what works again, and closes those that are done."""
  for issue in issues:
    number = issue["number"]
    own = [incident for incident in incidents if incident.issue == str(number)]
    ended = [incident for incident in own if incident.end]
    if not ended:
      continue
    said = "\n".join(github.comments(number, since=min(incident.end for incident in ended)))
    news = [line for line in map(good_news, ended) if line not in said]
    if news:
      github.comment(number, "\n".join(news))
    if len(ended) == len(own):
      github.close_issue(number)


def good_news(incident):
  seconds = (record.moment_of(incident.end) - record.moment_of(incident.start)).total_seconds()
  return f"{WORKS_AGAIN[incident.part]} since {in_words(incident.end)}, after {duration(int(seconds))}."


def in_words(moment):
  return record.moment_of(moment).strftime("%Y-%m-%d %H:%M:%S UTC")


def duration(seconds):
  """Rather a minute too long than too short."""
  minutes = -(-seconds // 60)
  parts = [(minutes // 1440, "day"), (minutes // 60 % 24, "hour"), (minutes % 60, "minute")]
  return " ".join(f"{number} {unit}{'' if number == 1 else 's'}" for number, unit in parts if number)


def finished_days(github, days, incidents):
  """The lines of all days that are over and have none yet."""
  lines, now = [], measure.now()
  day = record.day_after(days) if days else attempt(github.first_day)
  while day is not None and record.is_over(day, now):
    start = record.midnight(day)
    checks = attempt(github.checks, start - SPEAKS_FOR, start + ONE_DAY - timedelta(seconds=1))
    if checks is None:
      break
    line = record.line_for(day, checks, incidents)
    # the record begins with the first check
    if days or lines or line.checks:
      lines.append(line)
    day += ONE_DAY
  return lines


def subject(before, incidents, new_days):
  """What a commit is about."""
  known = {(incident.part, incident.start): incident for incident in before}
  news = []
  for incident in incidents:
    earlier = known.get((incident.part, incident.start))
    if earlier is None:
      news.append(f"{incident.part} down")
    if incident.end and (earlier is None or not earlier.end):
      news.append(f"{incident.part} works again")
  news += [day.date for day in new_days]
  return f"chore: {', '.join(news) or 'add the number of an issue'}"


def git(*arguments):
  identity = ("-c", f"user.name={BOT}", "-c", f"user.email={BOT_EMAIL}")
  return subprocess.run(["git", *identity, *arguments], check=True, stdout=subprocess.PIPE, text=True).stdout


def keep(message):
  """Commits and pushes the two files if they changed."""
  if not git("status", "--porcelain", INCIDENTS, DAYS):
    return False
  git("commit", "--quiet", "--message", message, INCIDENTS, DAYS)
  push(tries=3)
  return True


def push(tries):
  try:
    git("push", "--quiet")
  except subprocess.CalledProcessError:
    if tries == 1:
      raise
    # somebody else may have pushed in the meantime
    time.sleep(measure.PAUSE)
    git("pull", "--quiet", "--rebase")
    push(tries - 1)


def hand_on(found):
  """What the first machine found, for the second one."""
  return json.dumps({part: (record.written(at), problem) for part, (at, problem) in found.items()})


def with_first_look(text, found):
  """What both machines found together."""
  first = {part: measure.Finding(record.moment_of(at), problem) for part, (at, problem) in json.loads(text).items()}
  together = measure.agreed(first, found)
  for part, (_, problem) in first.items():
    if problem and part in together and not together[part].problem:
      print(f"::notice::{part}: {problem} on the first machine, but this one got through")
  return together


def give_out(name, value):
  with open(os.environ["GITHUB_OUTPUT"], "a") as output:
    print(f"{name}={value}", file=output)


def main():
  github = connect()
  before, days = record.read_incidents(), record.read_days()
  found = measure.measure()

  issues = attempt(github.open_issues)
  known = linked(before, issues or [])
  first_look = os.environ["FIRST_LOOK"]
  if first_look:
    found = with_first_look(first_look, found)
  elif record.newly_down(known, found):
    return give_out("first_look", hand_on(found))

  incidents = record.updated(known, found)
  if issues is not None:
    incidents = with_issue(github, incidents)
  new_days = finished_days(github, days, incidents)

  record.write(INCIDENTS, Incident, incidents)
  record.write(DAYS, Day, days + new_days)
  has_changed = keep(subject(before, incidents, new_days))
  attempt(tell, github, issues or [], incidents)

  # nobody asked for it, the clock or the run before did
  is_routine = os.environ["GITHUB_EVENT_NAME"] == "schedule" or os.environ["GITHUB_ACTOR"] == BOT
  must_publish = has_changed or not is_routine or not attempt(github.last_run_worked)
  give_out("publish", "true" if must_publish else "false")


if __name__ == "__main__":
  main()
