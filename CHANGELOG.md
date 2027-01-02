## Unreleased

## 0.16.0 (2027-01-01)

- `journal --version` prints the version you are running, such as `journal 0.16.0`, and exits. It is listed in `journal --help`.

## 0.15.0 (2027-01-01)

- `journal stats --by-month` prints one row per month the graded decisions were recorded in: how many there are, the average stated confidence, the hit rate and the Brier score. A decision counts in the month it was recorded, so a regrade never moves it. A month with fewer than 10 graded decisions is marked `*`. `--tag` and `--since` work with it, and `--json` prints the rows as `by_month`. It cannot be combined with `--by-tag`.

## 0.14.0 (2027-01-01)

- `journal rename-tag OLD NEW` renames a tag on every decision that carries it, deleted ones included. A decision that already has NEW keeps one copy. Each change is recorded in the tag history, and the command says how many decisions it changed.

## 0.13.0 (2026-12-31)

- `journal stats` (and `stats --by-tag`) now says how many graded decisions are deleted and so left out, in a line under `Graded decisions`. The line appears only when there are some. `stats --json` adds a `deleted_graded` count, 0 when there are none.

## 0.12.0 (2026-12-31)

- `journal dump [--out FILE] [--force]` writes every decision as JSON, deleted ones included, with its grades, tags and their history. Unlike `export`, nothing is left out. It is a readable copy and does not import anything.

## 0.11.0 (2026-12-31)

- `journal tags` lists every tag on a live decision, with how many decisions carry it, how many are graded and how many are open. `journal tags --json` prints the same counts as JSON. Use it to check a tag's spelling before filtering with `--tag`.

## 0.10.0 (2026-12-31)

- `journal due --tag TEXT` and `journal export --tag TEXT` keep only the decisions with that tag, ignoring case, as `list` and `stats` already do. `due --tag` works with `--within`, `--quiet` and `--json`.

## 0.9.0 (2026-12-31)

- `journal stats --by-tag` prints one row per tag: how many graded decisions carry it, the average confidence you stated and your hit rate. A verdict appears once a tag has 10 graded decisions. A decision with two tags counts under both. `journal stats --by-tag --json` prints the rows as `by_tag`.

## 0.8.0 (2026-12-31)

- `journal stats --tag TEXT` counts only the graded decisions with that tag, ignoring case, and prints a `Tag:` line. `journal stats --json` gains a `tag` field, which is `null` without a tag filter.
- `journal find TEXT` also matches tag names, so `find client` finds a decision tagged `client` even when its title does not say so.
- Tag changes are kept in a new `tag_history` table. Each tag a decision gains or loses is recorded, so `edit --tag` keeps a record of the tags it replaces. This includes the tags a decision is created with. `journal show ID --json` prints them as `tag_history`. The text `show` output does not change.
- The journal file moves to schema version 4 on first open. The upgrade keeps every decision, grade, grade note and tag. Tag changes made before the upgrade are not in `tag_history`, which starts empty. Versions 0.7.1 and earlier cannot open a schema 4 file, so copy `journal.db` first if you might go back.

## 0.7.1 (2026-12-29)

- `journal list --since`, `journal list --until` and `journal stats --since` count "today" as the UTC date, as their help and the README say. Before, they used your local date, so in the hours when UTC is already a day ahead of your clock, `--until` refused today's UTC date as "in the future". `--since 7d` now counts back from the UTC date, so in those hours it can include or drop one day's decisions. Review dates and `due --within` still use your local date.

## 0.7.0 (2026-12-28)

- `journal due --json` and `journal show ID --json` print JSON, in the same shape as `list --json`. `show --json` also includes every grade the decision has had. `due --json` cannot be combined with `--quiet`.
- `journal find TEXT` also searches the grade notes, so a note written on an earlier grade can be found too.
- `journal list --until WINDOW` shows only the decisions created up to WINDOW, such as `--until 7d` or `--until 2026-09-30`. Use it with `--since` to see a range, such as one month.
- `journal add --tag TEXT` and `journal edit ID --tag TEXT` put tags on a decision. Repeat `--tag` for more. `edit --tag` replaces the old tags, and `edit --clear-tags` removes them all. A tag ignores case and the spaces at its ends, and each decision keeps a tag once.
- `journal list --tag TEXT` shows only the decisions with that tag. `show` has a `Tags` line, `export` adds a `tags` column at the end, and `--json` output from `list`, `find`, `due` and `show` includes a `tags` list.
- The journal file moves to schema version 3 the first time this version opens it, so it can hold tags. Decisions and grades are kept. Versions before this one cannot open the upgraded file.

## 0.6.0 (2026-12-27)

- `journal find TEXT` lists the decisions whose title, expectation or reasoning contains TEXT, ignoring case, so you can find an id without scanning `list`. It exits 1 when nothing matches.
- `journal export --open` writes only the ungraded decisions, and `journal export --graded` only the graded ones.
- `journal list --since 30d` shows only the decisions created in the last 30 days. `--since 2026-09-01` starts the window at a date. It works with `--open`, `--graded` and `--limit`.

## 0.5.0 (2026-12-27)

- `journal stats --since 90d` counts only the decisions graded in the last 90 days. `--since 2026-09-01` starts the window at a date. The window follows each decision's latest grade. A `Window:` line shows the start date.
- `journal stats --json` has a new `since` field, `null` when no window is given.
- `journal due --within 7d` also lists the decisions whose review date falls in the next 7 days. With `--quiet`, it exits 1 when any of them is due or coming up.

## 0.4.0 (2026-12-26)

- List the deleted decisions with `journal list --deleted`, so you can find the id to restore.

## 0.3.0 (2026-12-25)

- Restore a deleted decision with `journal restore ID`. Its grades and grade history come back with it. `journal delete` prints the command to use.

## 0.2.0 (2026-12-24)

- Install straight from GitHub with `python -m pip install git+https://github.com/crisptech/decision-journal`.
- Edit a decision's title, expectation, reasoning or review date with `journal edit`. The confidence and the grade cannot be changed by edit, so the forecast stays as first written.
- Grade a decision again with `journal grade` to correct it. Every grade is kept and listed by `journal show`. Stats count the latest grade, so a regrade changes the calibration numbers.
- Delete a decision with `journal delete`. It is hidden from `list`, `due`, `export` and `stats`, and the row stays in the file. Deleting a graded decision removes it from the calibration. There is no restore yet.
- Export live decisions as CSV with `journal export`, to the screen or to a file with `--out` (`--force` overwrites).
- `journal due --quiet` prints nothing and exits 1 when something is due, 0 otherwise. A Windows Task Scheduler example is in the README.
- Upgrade note: the first time the new version opens a journal written by 0.1.0, it upgrades the file. Version 0.1.0 cannot open the upgraded file, so copy `journal.db` first if you might go back.
- Continuous integration: the tests run on Windows, macOS and Linux with Python 3.11 and 3.13 on every pull request and on every push to `main`.
- `journal list` on an empty journal says how to record a decision. With `--open` or `--graded`, it says which filter matched nothing.
- `journal list --limit N` shows only the N most recent decisions, in the table or in JSON. A note says how many were left out.
- Titles longer than 40 characters are cut short with `...` in the `list` and `due` tables, so rows fit in 80 columns. `show` and `--json` keep the full title.
- The first decision you record prints the journal file's path. Every `add` prints the command that grades the decision on its review date.
- Usage errors give the reason and a pointer to `--help`, without the full usage block. Running `journal` alone prints a short summary of the tool.
- "No decision with id" errors say to run `journal list` to see ids.
- `journal export` puts a leading apostrophe on text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return, so a spreadsheet shows it as text instead of running it as a formula.
- Speed did not measurably change. Median of 5 runs over 10,000 decisions, Windows, Python 3.13: 0.1.0 measured `journal stats` at 255 to 357 ms and `journal list` at 238 to 305 ms. 0.2.0 measured `journal stats` at 282 to 305 ms and `journal list` at 248 to 289 ms. The ranges overlap, so the difference is run-to-run noise.

## 0.1.0 (2026-12-24)

- Record a decision with its title, expected outcome, a confidence from 50 to 99 and a review date (`journal add`).
- List the decisions whose review date has arrived and are still ungraded (`journal due`).
- Grade a decision as right, partly or wrong, with an optional note (`journal grade`).
- List decisions as a table or as JSON, with filters for open or graded ones (`journal list`), and show one in full (`journal show`).
- Calibration report: hit rate and average stated confidence for each 10-point band, a Brier score and plain-language verdicts, once 10 decisions are graded (`journal stats`, with `--json`).
- Data stays in one local SQLite file. No network access and no telemetry. Set `DECISION_JOURNAL_DIR` to choose another folder.
- Performance: `journal stats` over 10,000 graded decisions takes 207 ms and `journal list` over 10,000 decisions takes 187 ms (median of 5 runs, Windows, Python 3.13).
