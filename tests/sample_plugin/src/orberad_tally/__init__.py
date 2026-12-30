"""Tally. Keep this module cheap: every command imports it."""


def contributor():
    from orberad_tally.plugin import Plugin

    return Plugin()
