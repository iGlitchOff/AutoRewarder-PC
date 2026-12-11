"""AutoRewarder package. Keep the standalone updater independent of Edge."""

__all__ = ["AutoRewarderAPI"]


def __getattr__(name):
    if name == "AutoRewarderAPI":
        from .api import AutoRewarderAPI

        return AutoRewarderAPI
    raise AttributeError(name)
