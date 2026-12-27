// What the two files of the record say. All times are in seconds.

const DAY = 86_400;
const SHOWN_DAYS = 90;
const MAX_AGE = 600; // of the newest ledger

export const PARTS = [
  {
    id: "website",
    name: "Website",
    claim: "soroscan.io opens",
    problem: "down",
  },
  { id: "api", name: "API", claim: "api.soroscan.io answers", problem: "down" },
  {
    id: "data",
    name: "Data",
    claim: "at most 10 minutes old",
    problem: "out of date",
  },
];

const utc = (options) =>
  new Intl.DateTimeFormat("en-US", { ...options, timeZone: "UTC" });
const SHORT_DATE = utc({ month: "short", day: "numeric" });
const DATE = utc({ month: "short", day: "numeric", year: "numeric" });
const LONG_DATE = utc({ month: "long", day: "numeric", year: "numeric" });
const TIME = utc({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

const inSeconds = (text) => Date.parse(text) / 1000;

// only a reason that somebody wrote by hand can be in quotes
const fieldsOf = (line) =>
  [...line.matchAll(/(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))/g)].map(
    ([, quoted, plain]) => quoted?.replaceAll('""', '"') ?? plain,
  );

function rowsOf(text) {
  const [names, ...rows] = text.trim().split(/\r?\n/).map(fieldsOf);
  return rows.map((fields) =>
    Object.fromEntries(names.map((name, index) => [name, fields[index]])),
  );
}

/** publishedAt is the last moment of which the files surely know. */
export function readRecord(incidents, days, publishedAt) {
  return {
    publishedAt,
    incidents: rowsOf(incidents).map(({ part, start, end, reason, issue }) => ({
      part,
      start: inSeconds(start),
      end: end === "" ? undefined : inSeconds(end),
      reason,
      issue,
    })),
    days: new Map(
      rowsOf(days).map(({ date, checks, measured_seconds: measured }) => [
        date,
        { checks: Number(checks), measured: Number(measured) },
      ]),
    ),
  };
}

/** The seconds between start and end that lie in at least one of the spans. */
function covered(spans, start, end) {
  let total = 0;
  let reached = start;
  for (const span of [...spans].sort((one, other) => one[0] - other[0])) {
    const first = Math.max(span[0], reached);
    const last = Math.min(span[1], end);
    if (first < last) {
      total += last - first;
      reached = last;
    }
  }
  return total;
}

function dayOf({ incidents, days, publishedAt }, part, start, now) {
  const end = Math.min(start + DAY, now);
  const spansOf = (id) =>
    incidents
      .filter((incident) => incident.part === id)
      .map((each) => [each.start, each.end ?? now]);
  const down = covered(spansOf(part), start, end);
  // how old the data is stays unknown while the API does not answer
  const unknown =
    part === "data"
      ? covered([...spansOf("api"), ...spansOf("data")], start, end) - down
      : 0;

  const line = days.get(new Date(start * 1000).toISOString().slice(0, 10));
  // as long as a day has no line, only what went wrong is known of it
  const known = line === undefined ? down : line.measured - unknown;
  const isMeasured =
    line === undefined
      ? publishedAt >= start && publishedAt < start + DAY
      : line.checks > 0 && known > 0;
  return {
    start,
    checks: line?.checks,
    down,
    known,
    unknown,
    kind: down > 0 ? "down" : isMeasured ? "good" : "none",
  };
}

/** The last 90 days of a part, and the share of time that it worked in them. */
export function historyOf(record, part, now) {
  const today = now - (now % DAY);
  const days = Array.from({ length: SHOWN_DAYS }, (_, index) =>
    dayOf(record, part, today - (SHOWN_DAYS - 1 - index) * DAY, now),
  );
  const sum = (field) => days.reduce((total, day) => total + day[field], 0);
  return {
    days,
    share:
      record.days.size === 0 ? undefined : shareOf(sum("known"), sum("down")),
  };
}

/** Cut and never rounded, so that one second down is not 100% any more. */
export function shareOf(known, down) {
  if (known === 0) {
    return undefined;
  }
  return down === 0
    ? "100%"
    : `${(Math.floor(((known - down) * 10_000) / known) / 100).toFixed(2)}%`;
}

/** Rather a minute too long than too short. */
function durationOf(seconds) {
  const minutes = Math.ceil(seconds / 60);
  return [
    [Math.floor(minutes / 1440), "day"],
    [Math.floor(minutes / 60) % 24, "hour"],
    [minutes % 60, "minute"],
  ]
    .filter(([number]) => number > 0)
    .map(([number, unit]) => `${number} ${unit}${number === 1 ? "" : "s"}`)
    .join(" ");
}

const capitalized = (text) => text[0].toUpperCase() + text.slice(1);

/** What a bar stands for, line by line. */
export function readoutOf(part, { start, checks, down, unknown, kind }, now) {
  const isOver = start + DAY <= now;
  const findings = {
    down: `${capitalized(part.problem)} for ${durationOf(down)}`,
    good: "No problem found",
    none: isOver ? "Not measured" : "Nothing known yet",
  };
  const lines = [findings[kind], SHORT_DATE.format(start * 1000)];
  if (checks !== undefined) {
    lines[1] += `, ${checks || "no"} ${checks === 1 ? "check" : "checks"}`;
  } else if (kind !== "none") {
    lines[1] += isOver ? ", not counted yet" : ", until now";
  }
  if (unknown > 0) {
    lines.push(`Not known for ${durationOf(unknown)}`);
  }
  return lines;
}

/**
 * When Soroscan was last asked, from GitHub's list of runs, the newest first.
 * A run that waits is done with asking, and only pauses before the next one.
 */
export function lastCheckOf(runs, now) {
  const last = runs.find(
    ({ status, conclusion }) =>
      status === "waiting" || conclusion === "success",
  );
  return (
    last &&
    `Last check ${durationOf(Math.max(now - inSeconds(last.created_at), 1))} ago`
  );
}

/** Since when it is measured, and until when if nothing came for days. */
export function periodOf({ days, publishedAt }, now) {
  const [first] = days.keys();
  const since = `Measured since ${LONG_DATE.format((first === undefined ? publishedAt : inSeconds(first)) * 1000)}.`;
  if (now - publishedAt > 2 * DAY) {
    return `${since} The last result is from ${LONG_DATE.format(publishedAt * 1000)}.`;
  }
  return first === undefined
    ? `${since} The share of time follows when the first day is over.`
    : since;
}

export const axisOf = (now) => [
  SHORT_DATE.format((now - (SHOWN_DAYS - 1) * DAY) * 1000),
  "Today",
];

const momentOf = (seconds) =>
  `${DATE.format(seconds * 1000)}, ${TIME.format(seconds * 1000)} UTC`;

/** A time in which something was down, in words. */
export function storyOf({ part, start, end, reason, issue }, now) {
  const { name, problem } = PARTS.find(({ id }) => id === part);
  const lasted = durationOf((end ?? now) - start);
  return {
    title: `${name} ${end === undefined ? "has been" : "was"} ${problem} for ${lasted}`,
    details: `${end === undefined ? "Since" : "From"} ${momentOf(start)}: ${reason}`,
    issue,
  };
}

/**
 * The answer to the question whether everything works.
 *
 * @param website - whether it answered at all; a browser does not tell what
 * @param behind - how old the newest ledger is, if the API said so
 */
export function verdictOf({ website, behind }, incidents, now) {
  const open = new Map(
    incidents
      .filter(({ end }) => end === undefined)
      .map(({ part, start }) => [part, start]),
  );
  const silence = (part) =>
    open.has(part) ? "does not answer" : "cannot be reached from here";
  const problems = new Map();
  if (!website) {
    problems.set("website", `the website ${silence("website")}`);
  } else if (open.has("website")) {
    problems.set("website", "the website does not work");
  }
  if (behind === undefined) {
    problems.set("api", `the API ${silence("api")}`);
  } else if (behind > MAX_AGE) {
    problems.set("data", `the data is ${durationOf(behind)} old`);
  }
  if (problems.size === 0) {
    const note =
      open.size > 0 ? "The record will say so after the next check." : "";
    return { isGood: true, text: "Everything works right now.", note };
  }

  const isSilent = !website && behind === undefined;
  const text = isSilent
    ? `Soroscan ${silence("api")}`
    : capitalized([...problems.values()].join(", and "));
  const starts = [...problems.keys()]
    .filter((part) => open.has(part))
    .map((part) => open.get(part));
  let note = "";
  if (starts.length === problems.size) {
    note = `It has been on record for ${durationOf(now - Math.min(...starts))}.`;
  } else if (starts.length === 0) {
    const doubt = problems.has("data") ? "" : "it may be your connection, or ";
    note = `The last check found no problem, so ${doubt}it has only just begun.`;
  }
  return { isGood: false, text: `${text} right now.`, note };
}
