# Harnesses

What the base does with each coding agent it drives. The exact shapes are in [interfaces.md](interfaces.md), sections
6.4, 6.7 and 6.8.

**Status.** The program drives all three harnesses as described here. What could not be verified while building it is listed at the end.

## What each supports

| | Claude Code | Codex | opencode |
|---|---|---|---|
| Versions probed | 2.1.347 | 0.177.4 | 2.5.1 |
| States from | hooks, screen | hooks, screen | plugin events, screen |
| Permission prompts | options read from the screen | options read from the screen | once, always, reject |
| Questions | answered in the dialog | answered as a message | answered inside the program |
| Conversation | session file | rollout file | its database, else the screen |
| Subagents | yes | no (their work shows in the parent) | yes |
| Resume, model | yes | yes | yes |

Menus that appear before any hook (workspace trust, hook review, login) are read from the screen and shown as
questions. The program never answers them by itself.

A prompt that a subagent of opencode asks (a permission or a form) is shown on its parent, its text starting with
"subagent: ", and the answer goes to the subagent's own session. Every other event of a subagent stays off the parent.

## Hooks out of order

Harnesses run hooks in the background, so a late hook process may finish after a newer one. Every hook is stamped with
the time its process started (the harness starts them in order); a hook older than the one that set the state changes
nothing but the session id, transcript path, model and working directory. A message typed after a turn ended counts at
once. This holds for all three harnesses (opencode's plugin starts its reports in the order of its events).

## Never a blind key

A menu is answered by the number and the label as displayed: the menu is read right before the keys, the marker is
moved with the arrow keys and checked on the target, then Enter. An answer counts as taken only when the screen shows
another dialog or none; nothing is ever pressed twice. A message is never typed while a permission prompt, a question
dialog or a menu is on the screen (a person can still force it).

## How hooks are injected

No global file of a harness is changed. Everything is given to the one process being started, and adds to the owner's
own settings:

- **Claude Code**: `--settings FILE` with the hooks and `--mcp-config FILE` with the MCP server, both files in the
  agent's run directory.
- **Codex**: `-c` options: one per hook event, one table that trusts exactly these commands by their hashes, and the MCP
  server. The flag that skips hook trust is never used. If a later version computes the hash differently, Codex shows its
  hook review menu and the agent appears as waiting.
- **opencode**: `OPENCODE_CONFIG_CONTENT` names a plugin shipped in this package; each agent runs its own private
  server (`--standalone`). Answers reach the plugin through a directory inside the agent's run directory.

## Model switching

The record's model changes only once the harness took the switch.

- Claude Code: `/model <id>`, and Enter in its model picker, make the model the person's default for every new session
  (they write Claude Code's own settings file). So the program never types either. Only at an idle prompt with an empty
  input box it types `/model` and Enter, reads the picker, walks to the row with the arrow keys (an alias such as
  `opus` takes its own row, `opus-5-6` the row "Opus 5.6"), checks that the marker is on it, and presses `s`, "use this
  session only", and only when the picker's own hint offers it. With a conversation behind it Claude then asks
  "Switch model?": the person asked for the switch, so the menu driver chooses "Yes, switch to <the row's label>" (by
  that label) and the program requires "Set model to <the row's label> for this session only". Otherwise it waits until
  the picker closed and Claude printed "Set model to ... for this session only". On anything else it presses Escape (once more only while a picker
  or list is still open: two at an empty prompt open Claude's rewind menu) and changes nothing: no session-only choice
  or no such row is `unsupported`, anything unexpected a harness error. The hooks' `model` field corrects the record
  later.
- opencode: a `session.switchModel` request to the program's plugin. Not verified: the request may succeed while the
  terminal program keeps sending its own choice. Every event that names a model corrects the record, so a switch that
  did not hold shows once such an event arrives.
- Codex: a running agent cannot be switched (`unsupported`).

## Global hooks

Only for Claude Code: `orberad hook install --global` adds tagged entries to its settings file after showing the change and
asking, and keeps a backup; `uninstall` removes them and `status` shows them. An agent cannot install or uninstall. A
global hook does nothing inside an agent the program started. Codex and opencode have no global hooks.

## Limits of the protection

Answering is offered to people only, and the answer is checked against what the harness shows. These rails guard the
program's own surfaces, not the operating system: a process of the same user, the agent included, can press keys on a
pane or write into a run directory.

## Not verified for Codex

Codex could not be run while this was built. What was seen on Codex 0.177.4: the injected hooks and their payloads for
`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PermissionRequest`, `Stop` and `Interrupt`; the trusted
hash rule; MCP injection; the text of the permission menu; the asynchronous question tool; `codex resume` with options,
model, id and prompt (without `--`); the row types of the rollout file; the model list of `codex debug models`.

**Not verified**, built from documentation and reasoning:

1. `--` before the first prompt, and before the id and prompt after `resume`.
2. A model the account refuses.
3. The reasons of `SessionEnd` and the `source` of `SessionStart` on resume.
4. The screen texts of usage limits and of an expired login.
5. How the focus marker moves with the arrow keys in the permission menu.
6. That the hook review menu reads as a numbered menu.
7. Rollout files with `apply_patch`, `local_shell_call`, images or a failed task.
8. `Interrupt` after an Esc anywhere but at a permission menu.
9. The start of the per-launch MCP server and which variables it receives, beyond the above.
10. Any version other than 0.177.4.
11. Variants of the `codex debug models` JSON other than the one seen.
12. Model switching and global hooks for Codex (not implemented).

## Verified in two real runs

Claude Code 2.1.347 (its cheapest model) and opencode 2.5.1, each started, driven and ended through `orberad`:

- questions: Claude Code's question dialog with a single-choice and a multi-choice part, answered by the menu driver;
  opencode's form, answered through the plugin's inbox;
- permission prompts: Claude Code's options read off the screen (a long label wrapped at 80 columns is joined), "No"
  chosen by the menu driver, and the record idle within seconds although no hook says so;
- the workspace trust dialog before the first hook, shown as a question;
- resume (`orberad revive` brings a killed agent back in the same record), the transcript (Claude Code's session file,
  opencode's database while it runs), the brief, search and a handoff from Claude Code to opencode;
- the opencode plugin loaded from the package directory, and its replies;
- the model picker driver run by `orberad model` (Claude Code 2.1.347): rows, the `s` key, the "Switch model?" dialog and
  its confirmation; the switch holds for the session only and Claude Code's global settings stayed unchanged;
- the watcher against live panes; the fleet's MCP tools inside Claude Code; the web page with both agents.

## Not verified by the implementers

To be checked against the real Claude Code and opencode:

- `session.switchModel` in opencode;
- the parts of an opencode message stored inline in the message (seen in a real database, read the same way as part rows);
- a subagent's permission and form events reaching the plugin, and its replies in the subagent's session;
- opencode with `--prompt=TEXT` when the text starts with a dash;
- the trust dialog answered before the first turn (`[harness.claude] pretrust`);
- when a first prompt given on the command line is submitted;
- revive after a real reboot;
- `hook install --global` with a real Claude Code session;
- finding real harness panes on other tmux sockets.
