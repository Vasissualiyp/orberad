# Workspaces

A workspace is a saved screen: panes side by side and above each other, each with a panel in it. The page is at
`/app/workspaces`, or press `g w`. The first visit makes one with the list of agents and a chat beside it.

## Panes

A pane holds one panel: a chat, the list, the graph, the inbox, the timeline, or one that a plugin brings. Each pane's
header has, from the left, its title and then "split right", "split down", a grip with six dots and "close". In a narrow
pane the split buttons make way and the grip's menu has them. Dragging the line between two panes changes those two
only; a double click on it makes the neighbours even.

- **Work mode** is for using the panels. An agent dragged over the graph or a message box goes to them; anywhere else in
  a pane it goes to the workspace.
- **Edit mode** (the switch in the bar, or `Ctrl-b e`) shows a margin around the panes and a strip of panel tiles. Drag a
  tile onto a pane or into the margin, or click it to add it beside the focused pane. In this mode the workspace takes
  every drop.

While something is dragged, the shape that will be filled is drawn and named. The middle of a pane replaces its panel;
an edge splits it; a margin adds a column or row along the whole side. Dragging a header onto another pane swaps or
moves. Agents and groups can be dragged from a list or the graph, and the Inbox and Timeline buttons of the navigation
into a pane.

## Chats

A click on an agent opens it in the chat that **follows** your clicks (the pane's menu: "Follow the agent I click"). An
agent that is already open is focused instead; Shift or the middle button opens it beside. A pinned chat never changes
under you. Each pane keeps its own draft, scroll position and chosen tab, and moving or resizing panes does not reload
them.

## Keys

Press `Ctrl-b`, then:

| Key | Does |
|---|---|
| `h` `j` `k` `l`, arrows | focus the pane on that side |
| `H` `J` `K` `L` | move the pane to that side |
| `v` / `s` | split right / down |
| `x` | close the pane (the toast offers Undo) |
| `=` | make the panes even |
| `f` | make this chat follow your clicks, or pin it |
| `e` | Work or Edit mode |
| `w` | the list of workspaces |
| `1` … `9` | a workspace by its place |
| `c` | leave for the agents |
| `?` | the list of these keys |

## More than one workspace

The button with the workspace's name lists them all: open, rename, move up or down, delete, and make a new one, empty,
as a copy of the current one, or from a template that a plugin brings. Which workspace is open, the mode and the focused
pane are remembered for each device; the layouts themselves are shared. A change made on one device appears on the
others; if two change the same one at once, both changes are kept where they can be, and a message says when they
could not. Offline, changes wait and are sent when the connection returns. A device that may only look can open and
read them.

At most 30 workspaces with 12 panes each.

## Phones and tablets

Below 720 pixels of width one pane fills the screen and the others are tabs under the bar; there are no splits or drags.
On a wider touch screen, panes are dragged by their headers and tiles are tapped or pulled down into the panes.

## A missing plugin

A pane whose panel comes from a plugin that is not installed says so, names the panel type and keeps what was in it.
Install the plugin again, reload, and it is back; or close the pane.
