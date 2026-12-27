import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(
  new URL("../site/record.js", import.meta.url),
  "utf8",
);
const {
  historyOf,
  lastCheckOf,
  periodOf,
  readoutOf,
  readRecord,
  PARTS,
  shareOf,
  storyOf,
  verdictOf,
} = await import(`data:text/javascript,${encodeURIComponent(source)}`);

const at = (text) => Date.parse(text) / 1000;
const NOON = at("2027-01-10T12:00:00Z");
const [WEBSITE, API, DATA] = PARTS;

function recordOf({
  incidents = [],
  days = [],
  publishedAt = "2027-01-10T00:18:00Z",
}) {
  const lines = (names, rows) => `${[names, ...rows].join("\n")}\n`;
  return readRecord(
    lines("part,start,end,reason,issue", incidents),
    lines(
      "date,checks,measured_seconds,website_down_seconds,api_down_seconds,data_down_seconds",
      days,
    ),
    at(publishedAt),
  );
}

const kindsOf = (record, part, count, now = NOON) =>
  historyOf(record, part.id, now)
    .days.slice(-count)
    .map(({ kind }) => kind);

test("the last check is the newest one that is done with asking", () => {
  const run = (status, created_at, conclusion = null) => ({
    status,
    conclusion,
    created_at,
  });
  const good = run("completed", "2027-01-10T11:50:20Z", "success");
  const others = [
    run("pending", "2027-01-10T11:59:00Z"),
    run("in_progress", "2027-01-10T11:58:00Z"),
    run("completed", "2027-01-10T11:57:00Z", "cancelled"),
    run("completed", "2027-01-10T11:56:00Z", "failure"),
  ];
  assert.equal(lastCheckOf([], NOON), undefined);
  assert.equal(lastCheckOf(others, NOON), undefined);
  assert.equal(
    lastCheckOf([...others, good], NOON),
    "Last check 10 minutes ago",
  );
  const paused = run("waiting", "2027-01-10T11:57:00Z");
  assert.equal(
    lastCheckOf([others[0], paused, good], NOON),
    "Last check 3 minutes ago",
  );
  // the clock of a visitor can be behind
  assert.equal(lastCheckOf([paused], NOON - 600), "Last check 1 minute ago");
});

test("a share is cut and never rounded up", () => {
  assert.equal(shareOf(90 * 86_400, 0), "100%");
  assert.equal(shareOf(90 * 86_400, 1), "99.99%");
  assert.equal(shareOf(100_000, 5), "99.99%");
  assert.equal(shareOf(10_000, 2), "99.98%");
  assert.equal(shareOf(200, 1), "99.50%");
  assert.equal(shareOf(86_400, 86_400), "0.00%");
});

test("the first day has a bar, but no share yet", () => {
  const record = recordOf({ publishedAt: "2027-01-10T09:03:00Z" });
  assert.equal(historyOf(record, "website", NOON).share, undefined);
  assert.deepEqual(kindsOf(record, WEBSITE, 90), [
    ...Array(89).fill("none"),
    "good",
  ]);
  assert.match(
    periodOf(record, NOON),
    /^Measured since January 10, 2027\. The share of time follows/,
  );
  assert.deepEqual(
    readoutOf(WEBSITE, historyOf(record, "website", NOON).days[89], NOON),
    ["No problem found", "Jan 10, until now"],
  );

  const bad = recordOf({
    publishedAt: "2027-01-10T09:03:00Z",
    incidents: ["website,2027-01-10T09:03:00Z,,connection failed,1"],
  });
  assert.equal(historyOf(bad, "website", NOON).share, undefined);
  assert.deepEqual(kindsOf(bad, WEBSITE, 2), ["none", "down"]);
});

test("a day without checks counts for nothing", () => {
  const days = [
    "2027-01-07,120,30000,0,0,0",
    "2027-01-08,0,0,0,0,0",
    "2027-01-09,1,3600,360,0,0",
  ];
  const record = recordOf({
    days,
    incidents: [
      "website,2027-01-09T10:00:00Z,2027-01-09T10:06:00Z,connection failed,1",
    ],
  });
  assert.deepEqual(kindsOf(record, WEBSITE, 5), [
    "none",
    "good",
    "none",
    "down",
    "good",
  ]);
  assert.equal(historyOf(record, "website", NOON).share, "98.92%");
  assert.equal(historyOf(record, "api", NOON).share, "100%");
  const texts = historyOf(record, "website", NOON).days.map((day) =>
    readoutOf(WEBSITE, day, NOON).join(": "),
  );
  assert.deepEqual(texts.slice(-5), [
    "Not measured: Jan 6",
    "No problem found: Jan 7, 120 checks",
    "Not measured: Jan 8, no checks",
    "Down for 6 minutes: Jan 9, 1 check",
    "No problem found: Jan 10, until now",
  ]);
});

test("what lasts over midnight belongs to both days, and counts before its day is over", () => {
  const record = recordOf({
    days: ["2027-01-09,288,86400,0,0,600"],
    incidents: ["data,2027-01-09T23:50:00Z,,old,2"],
  });
  assert.deepEqual(kindsOf(record, DATA, 3), ["none", "down", "down"]);
  assert.equal(historyOf(record, "data", NOON).share, "66.20%");
});

test("nothing is known about the data while the API is silent", () => {
  const incidents = [
    "api,2027-01-09T00:00:00Z,2027-01-09T12:00:00Z,connection failed,1",
    "data,2027-01-09T06:00:00Z,2027-01-09T15:00:00Z,old,2",
  ];
  const record = recordOf({
    days: ["2027-01-09,288,86400,0,43200,32400"],
    incidents,
  });
  assert.equal(historyOf(record, "api", NOON).share, "50.00%");
  assert.equal(historyOf(record, "data", NOON).share, "50.00%");
  assert.deepEqual(
    readoutOf(DATA, historyOf(record, "data", NOON).days[88], NOON),
    ["Out of date for 9 hours", "Jan 9, 288 checks", "Not known for 6 hours"],
  );
});

test("says when nothing came for days", () => {
  const record = recordOf({
    days: ["2027-01-05,288,86400,0,0,0"],
    publishedAt: "2027-01-06T00:18:00Z",
  });
  assert.deepEqual(kindsOf(record, WEBSITE, 6), [
    "good",
    "good",
    "none",
    "none",
    "none",
    "none",
  ]);
  assert.equal(
    periodOf(record, NOON),
    "Measured since January 5, 2027. The last result is from January 6, 2027.",
  );
});

test("a share needs a day with checks among those that are shown", () => {
  const record = recordOf({
    days: ["2026-01-05,288,86400,0,0,0"],
    publishedAt: "2026-01-06T00:18:00Z",
  });
  assert.equal(historyOf(record, "website", NOON).share, undefined);
});

test("a time down is told in days, hours and minutes", () => {
  const titleOf = (start, end) =>
    storyOf({ part: "api", start: at(start), end }, NOON).title;
  assert.equal(
    titleOf("2027-01-08T08:55:01Z"),
    "API has been down for 2 days 3 hours 5 minutes",
  );
  assert.equal(
    titleOf("2027-01-10T10:00:00Z", at("2027-01-10T11:00:01Z")),
    "API was down for 1 hour 1 minute",
  );
});

test("a reason can be written by hand", () => {
  const [incident] = recordOf({
    incidents: [
      'website,2027-01-09T10:00:00Z,2027-01-09T12:05:00Z,"new server, ""as announced""",',
    ],
  }).incidents;
  assert.deepEqual(storyOf(incident, NOON), {
    title: "Website was down for 2 hours 5 minutes",
    details: 'From Jan 9, 2027, 10:00 UTC: new server, "as announced"',
    issue: "",
  });
});

test("the answer tells what does not work, and what the record knows of it", () => {
  const verdict = (website, behind, ...parts) => {
    const start = NOON - 600;
    const { isGood, text, note } = verdictOf(
      { website, behind },
      parts.map((part) => ({ part, start })),
      NOON,
    );
    assert.equal(isGood, text === "Everything works right now.");
    return [text, note];
  };
  const known = "It has been on record for 10 minutes.";
  const unknown =
    "The last check found no problem, so it may be your connection, or it has only just begun.";

  assert.deepEqual(verdict(true, 600), ["Everything works right now.", ""]);
  assert.deepEqual(verdict(true, 5, "api"), [
    "Everything works right now.",
    "The record will say so after the next check.",
  ]);
  assert.deepEqual(verdict(true, 601), [
    "The data is 11 minutes old right now.",
    "The last check found no problem, so it has only just begun.",
  ]);
  assert.deepEqual(verdict(true, 5, "website"), [
    "The website does not work right now.",
    known,
  ]);
  assert.deepEqual(verdict(false, 5), [
    "The website cannot be reached from here right now.",
    unknown,
  ]);
  assert.deepEqual(verdict(false, undefined), [
    "Soroscan cannot be reached from here right now.",
    unknown,
  ]);
  assert.deepEqual(verdict(false, undefined, "website", "api"), [
    "Soroscan does not answer right now.",
    known,
  ]);
  assert.deepEqual(verdict(false, 720, "website"), [
    "The website does not answer, and the data is 12 minutes old right now.",
    "",
  ]);
});
