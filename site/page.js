import {
  axisOf,
  historyOf,
  lastCheckOf,
  PARTS,
  periodOf,
  readoutOf,
  readRecord,
  storyOf,
  verdictOf,
} from "./record.js";

const WEBSITE = "https://soroscan.io/";
const API = "https://api.soroscan.io/status";
const ISSUES = "https://github.com/soroscan-io/status/issues";
const RUNS =
  "https://api.github.com/repos/soroscan-io/status/actions/workflows/check.yml/runs?branch=main&per_page=5";
const PATIENCE = 15_000;
const A_MINUTE = 60_000;
const RUNS_STAY = 180; // seconds; GitHub answers each visitor 60 times an hour
const SHOWN_STORIES = 10;

const CLOCK = new Intl.DateTimeFormat("en-US", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

const now = () => Math.floor(Date.now() / 1000);
const find = (selector, place = document) => place.querySelector(selector);
const copyOf = (id) => find(`#${id}`).content.firstElementChild.cloneNode(true);

const rows = PARTS.map(makeRow);
let record;
let runs = [];
let askedForRuns = 0;
let showsAllStories = false;

const ask = (url, options) =>
  fetch(url, { signal: AbortSignal.timeout(PATIENCE), ...options });

/** Asks from where the reader is. Of the website a browser only tells whether it answered. */
async function look() {
  const [website, behind] = await Promise.all([
    ask(WEBSITE, { mode: "no-cors", cache: "no-store" }).then(
      () => true,
      () => false,
    ),
    ask(API, { cache: "no-store" })
      .then((answer) => answer.json())
      .then(
        ({ behind_seconds: seconds }) =>
          Number.isFinite(seconds) ? seconds : undefined,
        () => undefined,
      ),
  ]);
  return { website, behind };
}

async function loadRecord() {
  const answers = await Promise.all(
    ["incidents.csv", "days.csv"].map((file) =>
      ask(file, { cache: "no-cache" }),
    ),
  );
  if (!answers.every(({ ok }) => ok)) {
    throw new Error("The record is not there");
  }
  const [incidents, days] = await Promise.all(
    answers.map((answer) => answer.text()),
  );
  return readRecord(
    incidents,
    days,
    Date.parse(answers[1].headers.get("last-modified")) / 1000,
  );
}

async function loadRuns() {
  if (now() - askedForRuns >= RUNS_STAY) {
    askedForRuns = now();
    const answer = await ask(RUNS);
    if (answer.ok) {
      runs = (await answer.json()).workflow_runs;
    }
  }
}

function lineOf(text) {
  const line = document.createElement("span");
  line.textContent = text;
  return line;
}

function makeRow(part) {
  const row = copyOf("part");
  find("h3", row).textContent = part.name;
  find(".claim", row).textContent = part.claim;
  find("#parts").append(row);

  const chart = find(".days", row);
  const readout = find(".readout", row);
  const bars = Array.from(
    { length: Number(chart.getAttribute("aria-valuemax")) + 1 },
    () => document.createElement("i"),
  );
  chart.prepend(...bars);
  chart.setAttribute("aria-label", `${part.name}, day by day`);

  let days = [];
  let picked;

  function show() {
    const isPicked = picked !== undefined;
    const index = picked ?? bars.length - 1;
    const lines = readoutOf(part, days[index], now());
    chart.setAttribute("aria-valuenow", index);
    chart.setAttribute("aria-valuetext", lines.join(", "));
    chart.classList.toggle("is-picked", isPicked);
    bars.forEach((bar, place) =>
      bar.classList.toggle("is-shown", place === index),
    );
    readout.hidden = !isPicked;
    readout.replaceChildren(...lines.map(lineOf));
    // slides over its own width, so that it never leaves the drawing
    const across = `${((index + 0.5) / bars.length) * 100}%`;
    readout.style.left = across;
    readout.style.transform = `translateX(-${across})`;
  }

  function pick(index) {
    if (days.length > 0) {
      picked =
        index === undefined
          ? undefined
          : Math.max(0, Math.min(index, bars.length - 1));
      show();
    }
  }

  function follow({ clientX }) {
    const { left, width } = chart.getBoundingClientRect();
    pick(Math.floor(((clientX - left) / width) * bars.length));
  }

  chart.addEventListener("pointermove", follow);
  chart.addEventListener("pointerdown", follow);
  chart.addEventListener("pointerleave", ({ pointerType }) => {
    // a finger that is lifted would take the text with it
    if (pointerType === "mouse") {
      pick(undefined);
    }
  });
  chart.addEventListener("pointercancel", () => pick(undefined));
  chart.addEventListener("blur", () => pick(undefined));
  document.addEventListener("pointerdown", ({ target }) => {
    if (!chart.contains(target)) {
      pick(undefined);
    }
  });
  chart.addEventListener("keydown", (event) => {
    const index = picked ?? bars.length - 1;
    const next = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      Home: 0,
      End: bars.length - 1,
    }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      pick(next);
    } else if (event.key === "Escape") {
      pick(undefined);
    }
  });

  return () => {
    const history = historyOf(record, part.id, now());
    ({ days } = history);
    find(".share", row).textContent = history.share ?? "";
    bars.forEach((bar, index) => {
      bar.dataset.kind = days[index].kind;
    });
    find(".axis", row).replaceChildren(...axisOf(now()).map(lineOf));
    show();
  };
}

function showStories() {
  const stories = [...record.incidents].sort(
    (one, other) => other.start - one.start,
  );
  const shown = showsAllStories ? stories : stories.slice(0, SHOWN_STORIES);
  const list = find("#stories");
  // what is there already stays, so that nobody loses their place in it
  while (list.children.length < shown.length) {
    list.append(copyOf("story"));
  }
  shown.forEach((incident, index) => {
    const { title, details, issue } = storyOf(incident, now());
    const item = list.children[index];
    find("h3", item).textContent = title;
    find("p", item).textContent = details;
    const link = find("a", item);
    link.hidden = issue === "";
    link.textContent = `Issue ${issue}`;
    link.href = `${ISSUES}/${issue}`;
  });
  find("#nothing").hidden = stories.length > 0;
  const more = find("#more");
  more.hidden = shown.length === stories.length;
  more.textContent = `Show all ${stories.length}`;
}

find("#more").addEventListener("click", () => {
  showsAllStories = true;
  showStories();
  // the button is gone, so whoever came by keyboard goes on from here
  find("a", find("#stories").children[SHOWN_STORIES])?.focus();
});

function showRecord() {
  find("#record").hidden = record === undefined;
  find("#missing").hidden = record !== undefined;
  if (record !== undefined) {
    find("#period").textContent = periodOf(record, now());
    rows.forEach((update) => update());
    showStories();
  }
}

function showLastCheck() {
  const text = lastCheckOf(runs, now());
  const link = find("#last-check");
  link.hidden = text === undefined;
  link.textContent = text ?? "";
}

function showVerdict({ isGood, text, note }) {
  const verdict = find("#verdict");
  // a screen reader says it again whenever it is set
  if (verdict.textContent !== text) {
    verdict.textContent = text;
  }
  verdict.classList.toggle("is-bad", !isGood);
  find("#note").textContent = note;
}

async function refresh() {
  const looking = look();
  loadRuns().then(showLastCheck, showLastCheck);
  record = await loadRecord().catch(() => record);
  showRecord();
  const finding = await looking;
  const asked = `Your browser asked the website and the API at ${CLOCK.format(Date.now())}.`;
  if (navigator.onLine) {
    const verdict = verdictOf(finding, record?.incidents ?? [], now());
    showVerdict({ ...verdict, note: `${asked} ${verdict.note}` });
  } else {
    showVerdict({
      isGood: true,
      text: "You are offline.",
      note: "So this page cannot tell whether Soroscan works.",
    });
  }
}

function measureDot() {
  document.documentElement.style.setProperty(
    "--dot",
    `${1 / devicePixelRatio}px`,
  );
}

measureDot();
addEventListener("resize", measureDot); // comes with every zoom too

refresh();
setInterval(() => document.hidden || refresh(), A_MINUTE);
document.addEventListener(
  "visibilitychange",
  () => document.hidden || refresh(),
);
