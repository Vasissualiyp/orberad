# Tally

A sample plugin for agentctl-core. It adds:

- a **Counter** panel for workspaces, and a template "Counter board";
- a kind of timeline event, `x.tally.count`, shown as `T`;
- a kind of notification, `tally.ping`, that each device can turn off;
- a channel, `tally.log`, that keeps the notes it is given in the plugin's own state.

It reaches nothing outside the program and needs no other program. Add it from a clone with
`actl plugin add ./sample_plugin --yes`, then restart a running web server.

Its counts are written to the journal and its channel keeps the titles of its last 50 notes under
`<state>/plugins/tally/`.
