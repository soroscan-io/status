"""Stand-ins for the clock, for Soroscan and for GitHub, so that no test needs the network."""

import json
import re
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import record

BOT = {"login": "github-actions[bot]"}


class Clock:
  """Stands still, and only goes on when somebody sleeps or sets it."""

  def __init__(self, moment):
    self.set(moment)

  def set(self, moment):
    self.moment = record.moment_of(moment)

  def now(self):
    return self.moment

  def sleep(self, seconds):
    self.moment += timedelta(seconds=seconds)


class Server:
  """Answers on a free port of this computer until it is closed."""

  def __init__(self):
    class Handler(BaseHTTPRequestHandler):
      def answer(handler):
        self.answer(handler)

      do_GET = do_HEAD = do_POST = do_PATCH = answer

      def log_message(self, *_):
        pass

    self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    self.http.daemon_threads = True
    self.url = f"http://127.0.0.1:{self.http.server_port}"
    threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

  def close(self):
    self.http.shutdown()
    self.http.server_close()


def send(handler, code, kind, text, **headers):
  handler.send_response(code)
  handler.send_header("Content-Type", kind)
  handler.send_header("Content-Length", str(len(text)))
  for name, value in headers.items():
    handler.send_header(name, value)
  handler.end_headers()
  if handler.command != "HEAD":
    handler.wfile.write(text.encode())


PAGE = '<!doctype html><script type="module" crossorigin src="/assets/index-a1.js"></script><div id="root"></div>'


def page(text=PAGE, code=200):
  return lambda handler: send(handler, code, "text/html; charset=utf-8", text)


def script(handler):
  send(handler, 200, "text/javascript; charset=utf-8", "export {}")


def sent_to(url):
  return lambda handler: send(handler, 302, "text/plain", "", Location=url)


def cut_off(handler):
  handler.close_connection = True


def silent(handler):
  """Takes the question, and says nothing for a while."""
  time.sleep(1)
  handler.close_connection = True


def dripping(handler):
  """Sends something all the time, but never gets to the end."""
  handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n")
  for _ in range(50):
    try:
      handler.wfile.write(b"<")
    except OSError:
      return
    time.sleep(0.05)


class Soroscan(Server):
  """Works, until a test says for one of its addresses what else comes back.

  With several answers they come one after the other, and the last one stays.
  """

  def __init__(self, clock):
    super().__init__()
    self.clock = clock
    self.asked = []
    self.works()

  def works(self):
    self.answers = {"/": [page()], "/assets/index-a1.js": [script], "/status": [self.status()]}

  def is_gone(self):
    self.answers = {place: [cut_off] for place in self.answers}

  def status(self, age=5, **changes):
    def answer(handler):
      closed = record.written(self.clock.now() - timedelta(seconds=age))
      content = {"network": "mainnet", "last_ledger": 7, "last_closed_at": closed, "behind_seconds": age, **changes}
      send(handler, 200, "application/json", json.dumps(content))

    return answer

  def answer(self, handler):
    self.asked.append(f"{handler.command} {handler.path}")
    answers = self.answers.get(handler.path, [page()])
    (answers.pop(0) if len(answers) > 1 else answers[0])(handler)


class GitHub(Server):
  """Keeps runs, issues and comments the way GitHub does.

  A run that is started only stands in the list. A request whose start stands
  in `fails` is not done at all, and one in
  `goes_silent` is done, but nobody hears of it. With `lists_everybody` it does
  not care whose issues were asked for.
  """

  def __init__(self, clock):
    super().__init__()
    self.clock = clock
    self.created_at = record.written(clock.now())
    self.runs, self.issues, self.comments = [], [], []
    self.fails, self.goes_silent = [], []
    self.lists_everybody = False

  def add_run(self, moment, conclusion="success", branch="main", status="completed"):
    run = {"id": 1000 + len(self.runs), "created_at": moment, "status": status, "conclusion": conclusion}
    self.runs.insert(0, {**run, "head_branch": branch})
    return self.runs[0]

  def add_issue(self, title, body, user, labels=()):
    issue = {"number": len(self.issues) + 1, "title": title, "body": body, "state": "open", "user": user}
    self.issues.append({**issue, "labels": [{"name": label} for label in labels]})
    return self.issues[-1]

  def answer(self, handler):
    url = urlsplit(handler.path)
    query = {name: values[0] for name, values in parse_qs(url.query).items()}
    size = int(handler.headers.get("Content-Length") or 0)
    content = json.loads(handler.rfile.read(size)) if size else None
    request = f"{handler.command} {url.path}"
    if handler.headers["Authorization"] != "Bearer secret":
      return send(handler, 401, "application/json", '{"message": "Bad credentials"}')
    if any(request.startswith(start) for start in self.fails):
      return send(handler, 503, "application/json", '{"message": "Unavailable"}')
    answer = self.act(request.replace("/repos/soroscan-io/status", ""), query, content)
    if any(request.startswith(start) for start in self.goes_silent):
      return cut_off(handler)
    if answer is None:
      return send(handler, 204, "text/plain", "")
    send(handler, 200, "application/json", json.dumps(answer))

  def act(self, request, query, content):
    if request == "GET /actions/workflows/check.yml":
      return {"created_at": self.created_at}
    if request == "GET /actions/workflows/check.yml/runs":
      return self.list_runs(**query)
    if request == "POST /actions/workflows/check.yml/dispatches":
      self.add_run(record.written(self.clock.now()), conclusion=None, branch=content["ref"], status="queued")
      return None
    if request == "GET /issues":
      found = [
        issue
        for issue in self.issues
        if issue["state"] == query["state"]
        and (self.lists_everybody or issue["user"]["login"] == query["creator"])
      ]
      return found[: int(query["per_page"])]
    if request == "POST /issues":
      return self.add_issue(content["title"], content["body"], BOT, content["labels"])
    number = int(re.search(r"/issues/(\d+)", request)[1])
    if request.startswith("PATCH"):
      self.issues[number - 1].update(content)
      return self.issues[number - 1]
    if request.startswith("POST"):
      comment = {"issue": number, "body": content["body"], "updated_at": record.written(self.clock.now())}
      self.comments.append(comment)
      return comment
    return [
      comment
      for comment in self.comments
      if comment["issue"] == number and comment["updated_at"] >= query["since"]
    ][: int(query["per_page"])]

  def list_runs(self, branch, per_page, status=None, created="0..9", page="1"):
    first, last = created.split("..")
    found = [
      run
      for run in self.runs
      if run["head_branch"] == branch
      and status in (None, run["status"], run["conclusion"])
      and first <= run["created_at"] <= last
    ]
    start = (int(page) - 1) * int(per_page)
    return {"total_count": len(found), "workflow_runs": found[start : start + int(per_page)]}
