"""Requires the plugin `homebox` (see plugin.toml), which nobody has installed."""


class Plugin:
    id = owner = "needs"

    def register(self, api):
        pass


def contributor():
    return Plugin()
