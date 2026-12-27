"""Starts the next check, as the last job of .github/workflows/check.yml.

However many runs there are, only the newest one goes on. So a run that
somebody or the clock starts takes over, and never makes a second chain.
"""

import os
import sys
import time
from datetime import timedelta

import measure
import record
from check import Unavailable, connect

TRIES = 5
PAUSE = 30  # seconds between two tries
SHORTEST_BREAK = timedelta(minutes=2)

NO_BREAK = "::error::The environment `pause` has no wait timer, and without one the checks would never rest."


def go_on(github, own_id):
  newest = github.newest_run()
  if newest["id"] != own_id:
    print(f"Run {newest['id']} goes on from here.")
  elif measure.now() - record.moment_of(newest["created_at"]) < SHORTEST_BREAK:
    sys.exit(NO_BREAK)
  else:
    github.start_run()


def main():
  github = connect()
  for _ in range(TRIES):
    try:
      return go_on(github, int(os.environ["GITHUB_RUN_ID"]))
    except Unavailable as error:
      print(f"::warning::{error}")
      time.sleep(PAUSE)
  sys.exit("::error::GitHub did not start the next check.")


if __name__ == "__main__":
  main()
