## Unreleased

- Record a decision with its title, expected outcome, a confidence from 50 to 99 and a review date (`journal add`).
- List the decisions whose review date has arrived and are still ungraded (`journal due`).
- Grade a decision as right, partly or wrong, with an optional note (`journal grade`).
- List decisions as a table or as JSON, with filters for open or graded ones (`journal list`), and show one in full (`journal show`).
- Calibration report: hit rate and average stated confidence for each 10-point band, a Brier score and plain-language verdicts, once 10 decisions are graded (`journal stats`, with `--json`).
- Data stays in one local SQLite file. No network access and no telemetry. Set `DECISION_JOURNAL_DIR` to choose another folder.
