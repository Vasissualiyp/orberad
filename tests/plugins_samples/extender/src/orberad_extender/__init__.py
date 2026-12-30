"""Adds a greeting to the point of the plugin `good`, which plugin.toml requires."""


class Plugin:
    id = owner = "extender"

    def register(self, api):
        from orberad_good.plugin import Greeting

        api.points.contribute("good.greetings", Greeting("extender", "greetings from extender"))


def contributor():
    return Plugin()
