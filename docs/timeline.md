# Timeline

What each agent did and when, at `/app/timeline` (press `g t`), in a workspace pane, and for one agent in the
**History** tab of its chat. It is built from the journal of each machine; `orberad history` prints the same events.

## Reading it

Each lane is one agent, under its group; agents without a group and removed agents have sections of their own. A bar is
a state: blocking states (a permission prompt, a question, an error) are taller and patterned, so that colour is never
the only sign. Glyphs are events, with a count where several share a place; zoom in to tell them apart. The line marks
the present. A group's heading folds it, and its bars become one band.

- The choice at the top narrows it to a group, a machine or one agent. In the graph, `t` opens the selected agent's
  timeline, and a group dragged onto "History" opens the group's.
- **1h 24h 7d 30d** set the range, **Fit** shows everything loaded, **Now** follows the present again.
- **Only active** folds agents that did nothing in the range; **By start** orders by start instead of latest activity.

A click on a mark or a bar opens its details: the state and how long it lasted, the events around it, and buttons to
open the conversation at that time or the agent. A removed agent has no conversation to open, and the panel says so. A
double click opens the conversation at once. If the transcript no longer reaches back that far, it opens at the end and
says so.

## Mouse, touch and keys

The wheel zooms at the pointer; Shift or a sideways scroll pans; drag to pan and to scroll the lanes. On a touch screen,
two fingers zoom.

| Key | Does |
|---|---|
| `+` `=` / `-` | zoom in / out |
| `←` / `→` | earlier / later |
| `[` / `]` | shorter / longer range |
| `t` | follow the present |
| `0` | fit |
| `j` `k`, `g g`, `G` | next, previous, first, last lane |
| `h` `l` | previous, next mark |
| `Enter`, `o` | details, open the conversation |
| `x` | fold the section |
| `/` | filter the lanes by name |
| `Escape` | close the details, then drop the selection |

On a phone the timeline has two tabs: **Feed**, the events as a list by day, and **Lanes**.

## How far back

Events are kept in classes: starts, ends and names for a year, states and messages for 30 days, machines going up and
down for 7. The settings of the `timeline` section of the config change this (interfaces.md, section 9.5), and the
Settings page can too. A machine that does not answer is named, and what was last seen of it stays on screen.

Plugins add kinds of event with their own glyph: see [plugin-authors.md](plugin-authors.md).
