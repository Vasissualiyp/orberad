"""The texts of the fixture for people (`orberad web serve --fixture`), where the hostile set has
titles and texts that try to break a page. The agents, keys, states and numbers are the same."""

from __future__ import annotations

TASK = "Escape user text in the page templates"
OUTPUT = "Every value goes through the escaping filter now, and a test covers each template."
SUMMARY = "Template escaping is ready for review"
ASK = "Please escape the user text in the templates, and keep the markup in the help pages."
ANSWER = (
    "I went through the templates one by one.\n\n"
    "- `report.html` and `search.html` printed names as they were; both use the filter now.\n"
    "- The help pages hold markup on purpose and are marked as trusted.\n\n"
    "```html\n<td>{{ row.name | escape }}</td>\n```"
)
TOOL_NAME, TOOL_SUMMARY = "Lint", "Check the templates"
TOOL_INPUT = {"path": "templates/"}
LOG = "templates/report.html: ok\ntemplates/search.html: ok\n2 files checked, no problems\n"
NOTES = (
    "Notes for the review. The filter is applied where a value is printed, not where it is "
    "stored, so that the data stays as the person typed it.\n\n"
    "Links are built by the URL helper, which refuses any scheme but http and https. "
    "File names are shown with their direction fixed, and colour codes of logs are turned "
    "into styles before a line reaches the page."
)

FULL_LOG = "\n".join(f"tests/test_app.py::test_total[case-{i}] PASSED" for i in range(1, 121))
BUILD_LOG = b"compiling sources\nbundling the page\nbuild ok: 14 files written\n"
PLAIN = "- the tests pass\n- no new warnings\n\n```\norberad ls\n```"
STEPS = ("$ npm ci", "$ npm run lint", "$ npm run build")
# Ordinary coloured output, as a terminal holds it.
COLOURS = (
    "\x1b[32m✓\x1b[0m tests/test_app.py \x1b[2m(12 tests)\x1b[0m\n"
    "\x1b[32m✓\x1b[0m tests/test_filter.py \x1b[2m(8 tests)\x1b[0m\n"
    "\x1b[33m!\x1b[0m 1 deprecation warning\n"
    "\x1b[1mTests\x1b[0m  \x1b[32m20 passed\x1b[0m"
)

REPORT = (
    "The importer now reads the file in batches instead of holding all of it in memory. "
    "A file of a few hundred megabytes needs about as much memory as a small one did before.\n\n"
    "What changed:\n\n"
    "1. The reader yields one batch of rows at a time.\n"
    "2. Each batch is checked and written in a transaction of its own.\n"
    "3. A row that does not parse is reported with its line number and skipped.\n\n"
    "The limits of a batch can be set in the configuration file."
)
TABLE = (
    "| file | before | after |\n| --- | --- | --- |\n| small | 40 MB | 38 MB |\n"
    "| large | 900 MB | 45 MB |\n\n"
    "Measured with the sample files in `tests/data`."
)
