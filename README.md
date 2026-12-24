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

To get a `journal` command on your PATH, install the package from the project folder:

```powershell
python -m pip install .
journal --help
```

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
journal grade 2 partly --note "failed payments fell 40 percent, not 60"
journal list
journal show 2
journal stats
```

## Commands

Decision ids are shown by `list` and `due`.

### `add TITLE --expect TEXT --confidence N`

Records a decision.

- `TITLE` is what you decided. Required.
- `--expect TEXT` is what you expect to happen. Required.
- `--confidence N` is your percent chance of being right, a whole number from 50 to 99. Required. Values outside that range are refused with a short reason: below 50 you would just flip the claim.
- `--reasoning TEXT` is why you decided this. Optional.
- `--review-in DAYS` sets the review date as that many days from today, written like `90d`. Default: `90d`.
- `--review-on YYYY-MM-DD` sets the review date to a calendar date. Today or later.

`--review-in` and `--review-on` cannot be used together.

### `due`

Lists ungraded decisions whose review date is today or earlier, soonest first. A review date is a reminder, not a lock: you can grade a decision at any time.

### `grade ID {right,partly,wrong} [--note TEXT]`

Records how a decision turned out. `right` is a full hit, `partly` is half a hit and `wrong` is a miss. `--note` keeps a short explanation.

Grades are final in this version. Grading a decision that already has a grade is refused. There is no edit or delete command yet.

### `list [--open | --graded] [--json]`

Lists decisions, oldest first, as a table. `--open` shows only ungraded decisions and `--graded` shows only graded ones. `--json` prints an array with every field:
`id`, `title`, `reasoning`, `prediction`, `confidence`, `created_at`, `review_on`, `outcome`, `outcome_note`, `graded_at`.

### `show ID`

Prints one decision in full, including its reasoning and grade note.

### `stats [--json]`

Prints the calibration report. See [How calibration is scored](#how-calibration-is-scored). `--json` prints the same numbers as JSON. Average confidence and hit rate are in percent (74.0 means 74 percent).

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

## Where your data lives

The journal is one SQLite file, `journal.db`, in this folder:

- Windows: `%LOCALAPPDATA%\DecisionJournal\journal.db`
- Anywhere `LOCALAPPDATA` is not set: `~/.local/share/DecisionJournal/journal.db`

Set `DECISION_JOURNAL_DIR` to use another folder. The tool creates the folder and the file on first use. Tests and trial runs should always set it:

```powershell
$env:DECISION_JOURNAL_DIR = "$env:TEMP\journal-trial"
journal add "Trial decision" --expect "it works" --confidence 60
```

The file records its schema version in SQLite's `user_version` (currently 1). A file written by a newer version of the tool is refused rather than changed. To back up, copy `journal.db` while no command is running.

## How calibration is scored

Calibration asks one question: when you said a number, how often did it come true?

1. **Hit rate.** Each graded decision scores 1 for `right`, 0.5 for `partly` and 0 for `wrong`.
2. **Buckets.** Decisions are grouped by stated confidence into five 10-point bands: 50-59, 60-69, 70-79, 80-89 and 90-99. Each band shows:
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

- **Small samples.** Ten decisions spread over five bands leave most bands with one or two entries. Even a band with five entries can swing a long way by chance. A band that reads `overconfident` can be bad luck, so one band is not proof that you are overconfident everywhere.
- **Calibration is not skill.** Saying 60 percent on coin flips is well calibrated and still useless. The report checks whether your numbers match outcomes. It does not check whether you chose well, or whether you chose things worth deciding.
- **Your own grading.** You decide whether an outcome was right, partly or wrong, often with the result already known. Grades can drift toward what you hoped for.
- **Selection.** You choose what to record. Leaving out the decisions that went badly makes the numbers look better, and so does logging only the decisions you were sure about.
- **Early grades.** Grading before the outcome has fully played out treats partial results as final.
- **Brier numbers do not compare across people.** The score depends on which decisions were logged and how hard they were.
- **Nothing is checked outside the journal.** The tool trusts what you type. It has no link to the systems where outcomes are recorded.

## Development

- Run tests with `python -m pytest -q`. `tests/conftest.py` points `DECISION_JOURNAL_DIR` at a temporary folder for every test and fails any test that reaches the default journal folder.
- Code map: `journal/db.py` (SQLite storage), `journal/stats.py` (calibration; pure functions), `journal/dates.py` (review dates), `journal/cli.py` (commands, output and exit codes), `journal/__main__.py` (`python -m journal`).

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT License. Copyright (c) 2026 Crisp Tech. See [LICENSE](LICENSE).

Built entirely by Claude Haiku 5.5 in a single session.
