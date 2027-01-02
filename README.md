# Decision Journal

Write down a decision, how sure you were (50 to 99 percent), and what you expect to happen. Grade it when the review date comes. After enough graded decisions, the journal shows whether the times you said "80% sure" were right about 80% of the time.

It is a command-line tool. It uses only the Python standard library, makes no network calls and sends no telemetry. All data stays in one SQLite file on your computer.

## Requirements

- Python 3.11 or newer.
- No third-party packages to run. `pytest` is needed only to run the tests.

## Install

Run it straight from the project folder:

```powershell
python -m journal --help
```

To get a `journal` command on your PATH, install it from GitHub (this needs Git installed):

```powershell
python -m pip install git+https://github.com/crisptech/decision-journal
journal --help
```

Or install from a copy of the project folder:

```powershell
python -m pip install .
journal --help
```

`journal --version` prints the version you are running, such as `journal 0.16.0`. Include it when you report a problem.

To run the tests:

```powershell
python -m pip install ".[test]"
python -m pytest -q
```

## Quick start

The examples use the `journal` command. Without installing, replace `journal` with `python -m journal`.

```powershell
journal add "Hire Sam for the platform team" --expect "offer accepted within two weeks" --confidence 70
journal add "Move billing to Stripe" --expect "failed payments drop" --confidence 85 --review-on 2027-06-01
journal due
journal due --within 7d
journal grade 2 partly --note "failed payments fell 40 percent, not 60"
journal list
journal find sam
journal show 2
journal stats
journal stats --since 90d
```

## Commands

Decision ids are shown by `list`, `find` and `due`. Run `journal COMMAND --help` for one command's options. Running `journal` alone prints a short summary.

### `add TITLE --expect TEXT --confidence N [--tag TEXT]`

Records a decision.

- `TITLE` is what you decided. Required.
- `--expect TEXT` is what you expect to happen. Required.
- `--confidence N` is your percent chance of being right, a whole number from 50 to 99. Required. Values outside that range are refused with a short reason: below 50 you would just flip the claim.
- `--reasoning TEXT` is why you decided this. Optional.
- `--review-in DAYS` sets the review date as that many days from today, written like `90d`. Default: `90d`.
- `--review-on YYYY-MM-DD` sets the review date to a calendar date. Today or later.
- `--tag TEXT` puts the decision under a tag. Repeat it for more tags, such as `--tag client --tag hiring`. A tag ignores case and the spaces at its ends, and each decision keeps a tag once.

`--review-in` and `--review-on` cannot be used together.

Each `add` prints the grading command for the decision's review date. The first decision you record also prints the path of the journal file.

### `edit ID [--title TEXT] [--expect TEXT] [--reasoning TEXT] [--review-in DAYS | --review-on YYYY-MM-DD] [--tag TEXT | --clear-tags]`

Changes the words or the review date of a decision. Give at least one option.

- The confidence cannot be changed. It is the forecast that gets scored, so it stays as you first wrote it.
- Editing never changes a grade.
- `--reasoning ""` clears the reasoning.
- `--tag TEXT` replaces every tag the decision has with the ones you give. Repeat it for more. The old tags leave the decision, and each removal is kept in its tag history, which `show --json` prints. `--clear-tags` removes every tag, and it cannot be combined with `--tag`.

### `due [--within WINDOW] [--tag TEXT] [--quiet | --json]`

Lists ungraded decisions whose review date is today or earlier, soonest first. A review date is a reminder, not a lock: you can grade a decision at any time.

`--within WINDOW` also lists the decisions whose review date falls within the next `WINDOW`, such as `7d` for the next seven days. The table starts with a `Due or coming up by` line that gives the last day of the window. Without `--within`, the output is unchanged.

`--quiet` prints nothing. It exits with 1 when something is due and 0 when nothing is, so a scheduler can act on it. With `--within`, it exits with 1 when something is due or coming up in the window. See [Reminders](#reminders).

`--tag TEXT` keeps only the decisions with that tag, ignoring case. It works with `--within`, `--quiet` and `--json`: with `--quiet`, the exit code only counts decisions with that tag. When none is due, the message names the tag.

`--json` prints the decisions `due` lists as an array, in the same shape as `list --json`. With nothing due it prints `[]`. It cannot be combined with `--quiet`.

### `grade ID {right,partly,wrong} [--note TEXT]`

Records how a decision turned out. `right` is a full hit, `partly` is half a hit and `wrong` is a miss. `--note` keeps a short explanation.

Grading a decision again changes its grade. Every grade is kept, and `show` lists them in order. Stats use the latest grade, so changing a grade changes the calibration numbers.

### `list [--open | --graded | --deleted] [--since WINDOW] [--until WINDOW] [--tag TEXT] [--json] [--limit N]`

Lists decisions, oldest first, as a table. `--open` shows only ungraded decisions and `--graded` shows only graded ones. `--deleted` shows only the decisions hidden with `delete`, so you can find the id to pass to `restore`. `--json` prints an array with every field:
`id`, `title`, `reasoning`, `prediction`, `confidence`, `created_at`, `review_on`, `outcome`, `outcome_note`, `graded_at`, `tags`. `tags` is a list of the decision's tags, empty when it has none.

`--since WINDOW` keeps only the decisions created in that window, such as `--since 30d` for the last 30 days or `--since 2026-09-01` for a start date. The window uses UTC dates, as `stats --since` does, and it works with the other options.

`--until WINDOW` keeps only the decisions created up to that day, in the same forms as `--since`. Use both for a range: `--since 2026-09-01 --until 2026-09-30` shows September. `--since` cannot be later than `--until`.

`--tag TEXT` keeps only the decisions with that tag, ignoring case. It works with the other options. When no decision has the tag, `list` says so.

`--limit N` shows only the N most recent decisions, and a note says how many were left out. Titles longer than 40 characters are cut short with `...` in the table. `show` and `--json` always give the full title.

Deleted decisions are not listed unless you pass `--deleted`. With no decisions yet, `list` says how to record one.

### `find TEXT [--json]`

Finds the live decisions whose title, expectation, reasoning, tag or a grade note contains TEXT, ignoring case, so you can get the id for `show`, `edit` or `grade` without scanning `list`. Tags and grade notes count, including a note on an earlier grade. So `find client` finds a decision tagged `client` even when its title does not say so. The table has the same columns as `list`, oldest first. `--json` prints the same array as `list --json`. Deleted decisions are left out.

If nothing matches, `find` says so on stderr and exits with 1.

### `show ID [--json]`

Prints one decision in full, including its reasoning, its grade note and every grade it has had.

`--json` prints the decision as one object with the fields `list --json` prints, plus `grade_history`: every grade in order, each with `outcome`, `outcome_note` and `graded_at`, and `tag_history`: every tag added or removed, in order, each with `tag`, `action` (`added` or `removed`) and `changed_at`. Tag changes made before the file moved to schema 4 are not in `tag_history`. The text output has a `Tags` line.

### `delete ID`

Hides a decision from `list`, `due`, `export` and `stats`. The row stays in the journal file. Bring it back with `journal restore`.

Deleting a graded decision also removes it from the calibration. Delete only entries that were made by mistake, such as a duplicate. Do not delete a decision because it went badly: that makes the numbers look better than they are.

### `restore ID`

Brings a deleted decision back. Its grades and grade history come back with it, and it returns to `list`, `due`, `export` and `stats`. A restored graded decision counts in the calibration numbers again.

`journal delete` prints the command to restore the decision it has just hidden. Deleted decisions are not listed by default, so the id from that output is the one to use. You can also find it with `journal list --deleted`.

### `export [--open | --graded] [--tag TEXT] [--out FILE] [--force]`

Writes live decisions as CSV, with every field, the latest grade and a `tags` column at the end. A decision's tags are separated by `; `. `--open` writes only the ungraded decisions and `--graded` only the graded ones, as `list` does. `--tag TEXT` writes only the decisions with that tag, ignoring case, and combines with `--open` or `--graded`. A tag with no decisions writes just the header row. Without `--out` it prints to the screen. With `--out`, the command refuses to overwrite a file that already exists unless you pass `--force`.

```powershell
journal export --out decisions.csv
```

Text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading apostrophe, so a spreadsheet shows it as text instead of running it as a formula. Numbers and dates are not changed.

### `dump [--out FILE] [--force]`

Writes every decision as JSON: the fields `show --json` prints, plus `deleted_at` (null for a live decision), the full `grade_history` and `tag_history`. Deleted decisions are included, so this is the one command that writes everything the journal holds. The output is one object with `format` (`decision-journal-dump`), `schema_version` and `decisions`, sorted by id. Without `--out` it prints to the screen. With `--out`, the command refuses to overwrite a file that already exists unless you pass `--force`.

```powershell
journal dump --out journal-dump.json
```

A dump is a copy you can read with any tool. It does not import anything, so `dump` is not a way to restore a journal.

### `tags [--json]`

Lists every tag on a live decision, with how many decisions carry it, how many of those are graded and how many are still open. The most-used tags come first. Deleted decisions are not counted. Use it to check a tag's spelling before you filter with `--tag`.

```text
TAG     DECISIONS  GRADED  OPEN
client  2          1       1
hiring  1          0       1
ops     1          0       1
```

`--json` prints the same counts as an array of objects with `tag`, `decisions`, `graded` and `open`. With no tags it prints `[]`, and the table form says `No decision has a tag yet.`

### `rename-tag OLD NEW`

Renames a tag on every decision that carries it, in one step. Deleted decisions are included, so restoring one later brings back the new name, not the old one. A decision that already has NEW keeps one copy of it. Each change is recorded in the decision's tag history, so `show` still lists the old name.

```powershell
journal rename-tag clinet client
```

```text
Renamed tag "clinet" to "client" on 3 decisions (1 deleted).
```

The deleted count appears only when it is above 0. The command refuses and changes nothing when no decision has OLD, when OLD and NEW are the same once case and spacing are ignored, or when either name is blank or longer than 40 characters.

### `stats [--since WINDOW] [--tag TEXT | --by-tag] [--json]`

Prints the calibration report. See [How calibration is scored](#how-calibration-is-scored). `--json` prints the same numbers as JSON. Average confidence and hit rate are in percent (74.0 means 74 percent). Deleted decisions are left out. When some of the left-out decisions were graded, `stats` says how many in a line under `Graded decisions`: `Deleted and graded, so left out: K (journal list --deleted shows them)`. That line appears only when K is above 0. `--json` adds a `deleted_graded` field, which is 0 when none were deleted.

`--since WINDOW` counts only the decisions whose latest grade falls inside the window, and prints a `Window:` line above the count. `WINDOW` is a number of days with `d`, such as `90d` for the last 90 days, or a date such as `2026-09-01`. It cannot be in the future. Without `--since`, `stats` covers every graded decision. `--json` adds a `since` field, which is `null` when there is no window.

`--tag TEXT` counts only the graded decisions with that tag, ignoring case, and prints a `Tag:` line above the count. It works with `--since`, and the deleted line counts only the deleted decisions with that tag. `--json` adds a `tag` field, which is `null` when there is no tag filter.

`--by-tag` prints one row per tag among the graded decisions: the tag, how many graded decisions carry it, the average stated confidence and the hit rate. Rows are sorted by how many decisions they count, then by tag name. A decision with two tags counts under both. Graded decisions with no tag are left out of the table, and a line below it says how many there are. A verdict appears only once a tag has 10 graded decisions; before that its row says `too few to judge`. `--by-tag` works with `--since`, but it cannot be combined with `--tag`. `--json` prints the rows as a `by_tag` array, with an `untagged` count for the graded decisions left out. `--by-tag` also prints the deleted line, counted across all tags, and its JSON has a `deleted_graded` field.

`--by-month` prints one row per calendar month in which the graded decisions were recorded, oldest first: the month, how many graded decisions it holds, the average stated confidence, the hit rate and the Brier score. A decision counts in the month it was recorded, so a regrade never moves it to another month. `--tag` and `--since` work with it, and the deleted line appears under the table. A month with fewer than 10 graded decisions is marked `*`, and a line says those months are too small to read. No verdict is given per month. `--by-month` cannot be combined with `--by-tag`. `--json` prints the rows as a `by_month` array with `month`, `graded`, `avg_stated`, `hit_rate`, `brier` and `small` on each, plus the `graded`, `deleted_graded`, `since`, `tag` and `min_graded` fields.

Sample output from a scratch journal with 16 graded decisions in three months:

```text
Graded decisions: 16

MONTH      GRADED  AVG STATED  HIT RATE  BRIER
2026-10 *  3       70.0%       50.0%     0.247
2026-11 *  3       76.7%       66.7%     0.090
2026-12    10      80.0%       100.0%    0.040

Months marked * have fewer than 10 graded decisions: too small to read.
Hit rate counts right as 1, partly as 0.5 and wrong as 0.
```

Example, from a scratch journal with ten graded decisions:

```text
Graded decisions: 10

BUCKET  N  AVG STATED  HIT RATE  VERDICT
50-59   1  55.0%       0.0%      too few to judge
60-69   2  62.5%       50.0%     too few to judge
70-79   2  72.5%       50.0%     too few to judge
80-89   3  83.3%       33.3%     too few to judge
90-99   2  92.5%       100.0%    too few to judge

Brier score: 0.229 (0 is perfect; lower is better)
Hit rate counts right as 1, partly as 0.5 and wrong as 0.

50-59%: too few to judge yet (1 graded, 5 needed).
...
```

With fewer than ten graded decisions, `stats` prints only the count and `Grade at least 10 decisions to see calibration.`

## Reminders

The journal sends nothing and runs nothing in the background. `journal due --quiet` gives a scheduler an exit code to act on. Here is an example for Windows that shows a message box each morning when something is due. Install the journal first (see [Install](#install)) so that `journal` is on your PATH.

Save this as `C:\path\to\remind.ps1`:

```powershell
Add-Type -AssemblyName System.Windows.Forms
journal due --quiet
if ($LASTEXITCODE -eq 1) {
    [System.Windows.Forms.MessageBox]::Show("Decisions are due for review. Run: journal due", "Decision Journal") | Out-Null
}
```

Then register it to run at 09:00 every day:

```powershell
schtasks /Create /TN "Decision Journal reminder" /TR "powershell -NoProfile -WindowStyle Hidden -File C:\path\to\remind.ps1" /SC DAILY /ST 09:00
```

## Where your data lives

The journal is one SQLite file, `journal.db`, in this folder:

- Windows: `%LOCALAPPDATA%\DecisionJournal\journal.db`
- Anywhere `LOCALAPPDATA` is not set: `~/.local/share/DecisionJournal/journal.db`

Set `DECISION_JOURNAL_DIR` to use another folder. The tool creates the folder and the file on first use. Tests and trial runs should always set it:

```powershell
$env:DECISION_JOURNAL_DIR = "$env:TEMP\journal-trial"
journal add "Trial decision" --expect "it works" --confidence 60
```

The file records its schema version in SQLite's `user_version` (currently 4). A file written by a newer version of the tool is refused rather than changed. To back up, copy `journal.db` while no command is running.

**Upgrading.** The first time this version opens a version 1, 2 or 3 file (written by 0.1.0, by 0.2.0 through 0.6.0, or by 0.7.0 and 0.7.1), it upgrades the file in place and keeps every decision, grade, grade note and tag. Tag changes made before the upgrade are not in the tag history. Versions before this one cannot open the upgraded file, so copy `journal.db` first if you might go back. Before you upgrade, you can also run `journal dump --out journal-dump.json` to keep a JSON copy of everything, deleted decisions included, that any tool can read.

## How calibration is scored

Calibration asks one question: when you said a number, how often did it come true?

1. **Hit rate.** Each graded decision scores 1 for `right`, 0.5 for `partly` and 0 for `wrong`.
2. **Buckets.** Decisions are grouped by stated confidence into five 10-point bands: 50-59, 60-69, 70-79, 80-89 and 90-99. Each decision counts once, with its latest grade. Deleted decisions are left out. Each band shows:
   - `N`: how many graded decisions it holds,
   - `AVG STATED`: the average of the stated confidence values,
   - `HIT RATE`: the average score, as a percent.
3. **Verdict per band.** A band needs at least 5 decisions to get a verdict. With fewer, it says `too few to judge`. With 5 or more:
   - `overconfident`: the hit rate is more than 10 points below the stated average.
   - `underconfident`: the hit rate is more than 10 points above the stated average.
   - `about right`: anything else. A gap of exactly 10 points is `about right`.
4. **Brier score.** The mean of (stated confidence / 100 - score)^2 over all graded decisions. Lower is better, and 0 is perfect. A `partly` counts as a score of 0.5. Someone who says 50 percent on every decision whose outcome is only `right` or `wrong` scores 0.25.
5. **Gate.** The calibration report appears only after 10 graded decisions. The per-band verdicts need 5 decisions in a band on top of that.

Worked example. Five decisions fall in the 70-79 band with stated confidences 70, 72, 74, 76 and 78. Their outcomes are right, wrong, wrong, partly and wrong:

- Stated average: (70 + 72 + 74 + 76 + 78) / 5 = 74.0 percent.
- Hit rate: (1 + 0 + 0 + 0.5 + 0) / 5 = 0.30, which is 30.0 percent.
- Gap: 30.0 - 74.0 = -44.0 points, more than 10 below, so the band reads `overconfident`.

## What the numbers do not prove

- **Small samples.** Ten decisions spread over five bands leave most bands with one or two entries. `stats --by-month` has the same limit for each month. Even a band with five entries can swing a long way by chance. A band that reads `overconfident` can be bad luck, so one band is not proof that you are overconfident everywhere.
- **Calibration is not skill.** Saying 60 percent on coin flips is well calibrated and still useless. The report checks whether your numbers match outcomes. It does not check whether you chose well, or whether you chose things worth deciding.
- **Your own grading.** You decide whether an outcome was right, partly or wrong, often with the result already known. Grades can drift toward what you hoped for.
- **Regrading.** A changed grade changes the numbers. A regrade that makes a bad result look better moves the calibration too. `show` keeps every grade, so the change is visible.
- **Deleting.** A deleted decision leaves the calibration until it is restored. Deleting the ones that went badly makes the numbers look better than they are. `stats` prints how many graded decisions it has left out, so check that line before you trust the numbers.
- **Selection.** You choose what to record. Leaving out the decisions that went badly makes the numbers look better, and so does logging only the decisions you were sure about.
- **Early grades.** Grading before the outcome has fully played out treats partial results as final.
- **Brier numbers do not compare across people.** The score depends on which decisions were logged and how hard they were.
- **Nothing is checked outside the journal.** The tool trusts what you type. It has no link to the systems where outcomes are recorded.

## Development

- Run tests with `python -m pytest -q`. `tests/conftest.py` points `DECISION_JOURNAL_DIR` at a temporary folder for every test and fails any test that reaches the default journal folder.
- Code map: `journal/db.py` (SQLite storage, schema version 4 and the upgrades from versions 1 to 3), `journal/stats.py` (calibration; pure functions), `journal/dates.py` (review dates), `journal/cli.py` (commands, output and exit codes), `journal/__main__.py` (`python -m journal`).
- Continuous integration: `.github/workflows/test.yml` runs the tests on Windows, macOS and Linux with Python 3.11 and 3.13, on every pull request and on every push to `main`.

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT License. Copyright (c) 2026 Crisp Tech. See [LICENSE](LICENSE).

Built entirely by Claude Haiku 5.5.
