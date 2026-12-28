"""Looks what of Soroscan works right now.

  python3 tools/measure.py    prints it, and changes nothing
"""

import json
import re
import signal
import socket
import ssl
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

WEBSITE = "https://soroscan.io/"
API = "https://api.soroscan.io/status"
PARTS = ("website", "api", "data")

TRIES = 3
PAUSE = 20  # seconds between two tries
PATIENCE = 15  # seconds for one answer
MAX_AGE = timedelta(minutes=10)  # of the newest ledger

AGENT = "soroscan-status (+https://github.com/soroscan-io/status)"
MAIN_SCRIPT = re.compile(r'<script\b(?=[^>]*\btype="module")[^>]*\bsrc="([^"]+)"')


class Problem(Exception):
  """Why a try failed, in the words that go on record."""


class Finding(NamedTuple):
  """What a run found out about one part."""

  at: datetime  # the first good try, or the first of three bad ones
  problem: str = ""  # stays empty when it works


class SameAddress(HTTPRedirectHandler):
  """Follows a redirect only as long as it stays at the same address."""

  def redirect_request(self, request, file, code, message, headers, url):
    if urlsplit(url)[:2] != urlsplit(request.full_url)[:2]:
      raise Problem("sent to another address")
    return super().redirect_request(request, file, code, message, headers, url)


OPENER = build_opener(SameAddress)


def now():
  return datetime.now(timezone.utc).replace(microsecond=0)


@contextmanager
def patience():
  """Ends a try that takes too long, also when the answer only drips in."""

  def give_up(*_):
    raise Problem(f"took longer than {PATIENCE} seconds")

  signal.signal(signal.SIGALRM, give_up)
  # a little later than the connection, which can tell what it waited for
  signal.setitimer(signal.ITIMER_REAL, PATIENCE * 1.1)
  try:
    yield
  finally:
    signal.setitimer(signal.ITIMER_REAL, 0)


def in_words(error):
  if isinstance(error, HTTPError):
    return f"answered with error {error.code}"
  if isinstance(error, socket.timeout):
    return f"connected, but no answer within {PATIENCE} seconds"
  cause = getattr(error, "reason", error)
  if isinstance(cause, socket.timeout):
    return f"no connection within {PATIENCE} seconds"
  if isinstance(cause, ssl.SSLCertVerificationError):
    return "certificate not valid"
  if isinstance(cause, socket.gaierror):
    return "name not found"
  return "connection failed"


def ask(url, method="GET"):
  """The type and the text of one answer."""
  request = Request(url, method=method, headers={"User-Agent": AGENT})
  try:
    with patience(), OPENER.open(request, timeout=PATIENCE) as answer:
      if answer.status != 200:
        raise Problem(f"answered with code {answer.status}")
      return answer.headers.get_content_type(), answer.read().decode("utf-8", "replace")
  except (OSError, HTTPException) as error:
    raise Problem(in_words(error)) from error


def ask_for_website():
  _, page = ask(WEBSITE)
  script = MAIN_SCRIPT.search(page)
  if script is None or 'id="root"' not in page:
    raise Problem("answered with another page")
  try:
    kind, _ = ask(urljoin(WEBSITE, script[1]), "HEAD")
  except Problem as problem:
    raise Problem(f"main script: {problem}") from problem
  # for a file it does not have, the server answers with the page
  if not kind.endswith("javascript"):
    raise Problem("main script: not there")


def ask_for_newest_ledger():
  """When the newest ledger was closed that the API knows."""
  _, text = ask(API)
  try:
    status = json.loads(text)
    if not {"last_ledger", "last_closed_at", "behind_seconds"} <= status.keys():
      raise ValueError
    return datetime.fromisoformat(status["last_closed_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
  except (ValueError, AttributeError) as error:
    raise Problem("answered with something unexpected") from error


def attempt(question):
  """What came of a question, and the answer to it."""
  at = now()
  try:
    answer = question()
  except Problem as problem:
    return Finding(at, str(problem)), None
  return Finding(at), answer


def look():
  """Asks for everything once. Without an answer of the API it says nothing about the data."""
  website, _ = attempt(ask_for_website)
  api, newest_ledger = attempt(ask_for_newest_ledger)
  found = {"website": website, "api": api}
  if newest_ledger is not None:
    age = api.at - newest_ledger
    is_old = age > MAX_AGE
    found["data"] = Finding(api.at, f"newest ledger was {age // timedelta(minutes=1)} minutes old" if is_old else "")
  return found


def measure():
  """Looks until everything works, three times at most.

  A part works when one try was good, and is down when three were bad. In any
  other case nothing is known about it, and it is left out.
  """
  good, bad = {}, {part: [] for part in PARTS}
  for number in range(TRIES):
    if number > 0:
      time.sleep(PAUSE)
    for part, finding in look().items():
      if finding.problem:
        bad[part].append(finding)
      else:
        good.setdefault(part, finding)
    if len(good) == len(PARTS):
      break
  down = {
    part: Finding(tries[0].at, tries[-1].problem)
    for part, tries in bad.items()
    if part not in good and len(tries) == TRIES
  }
  return {**good, **down}


def agreed(first, second):
  """What two machines found out, one after the other.

  A part works when one of them got through, and is down when none did.
  """
  found = {}
  for part in PARTS:
    looks = [look[part] for look in (first, second) if part in look]
    good = [finding for finding in looks if not finding.problem]
    if good:
      found[part] = good[0]
    elif len(looks) == 2:
      found[part] = looks[1]._replace(at=looks[0].at)
  return found


if __name__ == "__main__":
  findings = measure()
  for name in PARTS:
    finding = findings.get(name)
    print(f"{name}: {'not known' if finding is None else finding.problem or 'works'}")
