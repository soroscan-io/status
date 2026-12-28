# Soroscan status

Does [Soroscan](https://soroscan.io) work right now, and how much of the time did it? The answer is at [status.soroscan.io](https://status.soroscan.io).

This repository measures it, keeps the record, and publishes the page. All of that runs on machines of GitHub and not on the server of Soroscan, so it goes on when that one is down.

## What is measured

| Part | Works when |
| --- | --- |
| Website | `https://soroscan.io/` answers with the page of the app, and the main script of that page is there |
| API | `https://api.soroscan.io/status` answers with its JSON |
| Data | the newest ledger that the API knows is at most 10 minutes old |

Every five minutes or so [a workflow](.github/workflows/check.yml) asks for all three. GitHub can start it by a timer, but is often hours late with that. So each run starts the next one after a break of four minutes, and the timer only begins again when that broke off.

Something is down when three tries in a row fail on one machine, 20 seconds apart, and right after that three more on a second machine that stands somewhere else. An answer that takes longer than 15 seconds, that is not what it should be, or that sends to another address is a failed try.

It is down from the first failed try until the first check that finds it working again. In truth both happened a little earlier, by up to the time between two checks.

You can look for yourself, with nothing but Python:

```bash
python3 tools/measure.py
```

## The record

[incidents.csv](incidents.csv) has a line for each time a part was down:

| Column | Meaning |
| --- | --- |
| `part` | `website`, `api` or `data` |
| `start`, `end` | from when until when, in UTC; there is no `end` as long as it lasts |
| `reason` | what came back at the last try |
| `issue` | the number of the [issue](https://github.com/soroscan-io/status/issues?q=label%3Adown) about it |

[days.csv](days.csv) has a line for each day that is over, in UTC:

| Column | Meaning |
| --- | --- |
| `date` | the day |
| `checks` | how many checks were made, counted in GitHub's own [list of runs](https://github.com/soroscan-io/status/actions/workflows/check.yml); a run that broke off does not count |
| `measured_seconds` | for how much of the day something is known: a check speaks for the hour after it, and what is down stays down until a check finds it working |
| `website_down_seconds`, `api_down_seconds`, `data_down_seconds` | how long each part was down |

The share of time on the page is that of the last 90 days: the measured seconds in which a part was not down, divided by all measured seconds. It is cut and never rounded up, so one second down is enough for it not to be 100%. A day that is not over yet counts only with what went wrong. While the API does not answer, nobody can tell how old the data is, so that time is left out for the data.

The files are changed by commits of `github-actions[bot]`, one a day and one whenever something goes down or works again. Git keeps all of them, so everybody can see who changed what, and when.

## Get a message

Choose Watch, Custom, Issues at the top of this repository. Whenever something goes down, a new issue says what and why, and it is closed when it works again.

## What it cannot see

- What happens between two checks. Something that is down for only a few minutes can go unnoticed, and less than 80 seconds always does.
- Anything while GitHub itself has trouble. Then checks come late or not at all, so the number of checks stands beside every day.
- Whether it works from where you are. The checks ask from the machines of GitHub only, which stand in the networks of Microsoft and Amazon. When one of them cannot reach Soroscan but the second one can, that does not count as down, and only a notice in that check says so. When neither can, it counts, even if everybody else can reach it. The log of a check says in which region its machine stood, and also its address when it could not reach Soroscan. The first line of the page asks from your own browser instead, but a browser does not tell a page whether another website answered with an error. For that it relies on the last check.
- Whether everything on the website is right. It looks whether the pages, the API and new data are there, and not at every number.

GitHub deletes its list of runs after 90 days. From then on the number of checks of a day stands only here.

## If you want one of your own

The break between two checks is the wait timer of an environment: under Settings, Environments, make one with the name `pause` and let it wait 4 minutes. Without it no run starts another one. To stop the checks, disable the workflow in the list of workflows.

## Development

The page is plain HTML, CSS and JavaScript, with the two files of the record beside it. To see it on your computer:

```bash
mkdir -p _site && cp site/* incidents.csv days.csv _site
python3 -m http.server --directory _site
```

The tests need no network:

```bash
python3 -m unittest discover -s tools
node --test tools/test_page.mjs
```

Something is wrong with Soroscan itself? Please tell it in [soroscan-io/soroscan](https://github.com/soroscan-io/soroscan/issues).

## License

[MIT](LICENSE), except for the font Geist, which is under the [SIL Open Font License](site/geist-license.txt).
