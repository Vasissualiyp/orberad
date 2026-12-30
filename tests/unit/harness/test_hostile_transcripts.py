"""What an agent writes into its conversation must not stop the server while it is read."""

import time

from agentctl_core.harness.claude import transcript as claude
from agentctl_core.harness.codex import transcript as codex

SIZE = 400_000


def _seconds(call) -> float:
    started = time.perf_counter()
    call()
    return time.perf_counter() - started


def test_tags_that_never_close() -> None:
    for head, tag in (
        ("<task-notification>", "<status>"),
        ("<command-name>/x</command-name>", "<command-args>"),
    ):
        text = head + tag * (SIZE // len(tag))
        assert _seconds(lambda text=text: claude.classify({}, text)) < 2


def test_an_output_of_many_lines() -> None:
    for text in ("a\n" * (SIZE // 2), "{\n" * (SIZE // 2) + "}", " \n" * (SIZE // 2) + "}"):
        assert _seconds(lambda text=text: codex._output(text)) < 2


def test_the_json_result_after_a_head_is_still_found() -> None:
    text = 'Script completed\nOutput:\n  {"output": "hi\\n", "exit_code": 3}\n'
    assert codex._output(text) == ("hi\n", True)
