"""The rules Claude and Codex share, and the one "no hook seen yet" for every kind."""

from __future__ import annotations

import pytest

from agentctl_core.harness import prompts
from agentctl_core.model.types import Agent

TRUST = "Do you trust this folder?\n❯ No, exit\n  Yes, I trust this folder\n\nEnter to confirm"


def rec(kind: str, **fields) -> Agent:
    return Agent(key=f"{kind}-0123456789ab", host="box1", kind=kind, **fields)


@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_no_hook_seen_until_the_transcript_is_named(kind: str) -> None:
    resumed = rec(kind, session_id="11111111-2222-4333-8444-555555555555")
    assert not prompts.hooked(resumed)  # a resumed agent has its session id from the start
    assert prompts.hooked(rec(kind, transcript_path="/home/alice/t.jsonl"))


def test_opencode_never_waits_for_a_first_hook() -> None:
    assert prompts.hooked(rec("opencode"))
    assert prompts.hooked(rec("opencode", session_id="ses_0000demo"))
    # so its screen is never read as a dialog before the first hook
    assert prompts.scrape("opencode", "opencode", TRUST, rec("opencode"), now=0, qid=str) is None
