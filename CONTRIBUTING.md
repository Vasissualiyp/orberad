# Contributing

## Scope

The base stays small. It controls agents, and gives plugins the points to do the rest. A change that adds a new service,
a model call or somebody's personal workflow is a plugin and is not accepted into the base. Built-in parts use the public
registries only, so that a plugin can do whatever they do.

## Rules

- Small modules with one responsibility, within the size limits of [docs/development.md](docs/development.md).
- Every change comes with tests; `scripts/check fast` passes before a commit, `scripts/check full` before a merge.
- The contract, [docs/interfaces.md](docs/interfaces.md), changes together with the code, its declarations, every caller
  and the tests, following its last section.
- Commit messages say in plain English what changed. No secrets or personal data anywhere.

## Licence of contributions

Contributions are accepted under the licence of the project, AGPL-3.0-or-later: what comes in is under the same terms
as what goes out.
