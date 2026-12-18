# Copyright (C) 2018-2026 by xcentaurix
# License: GNU General Public License v3.0


from Plugins.Plugin import PluginDescriptor
from . import ConfigInit  # noqa: F401, pylint: disable=unused-import
from .Debug import logger
from .Version import PLUGIN, VERSION
from .MediathekCockpit import MediathekCockpit
from .PluginUtils import WHERE_MEDIATHEK_SEARCH
from . import _
from .SkinUtils import loadPluginSkin


loadPluginSkin(PLUGIN)


def main(session, query="", **__kwargs):
    logger.info("...")
    session.open(MediathekCockpit, query)


def showDownloads(session, event="", service="", **_kwargs):
    logger.info("...")
    if not service:
        service = session.nav.getCurrentService()
    info = service.info()
    if not event:
        event = info.getEvent(0)  # 0 = now, 1 = next
    event_name = event and event.getEventName() or info.getName() or ""
    logger.info("event_name: %s", event_name)
    session.open(MediathekCockpit, event_name)


def autoStart(reason, **kwargs):
    if reason == 0:  # startup
        if "session" in kwargs:
            logger.info("+++ Version: %s starts...", VERSION)
    elif reason == 1:  # shutdown
        logger.info("--- shutdown")


def Plugins(**__kwargs):
    descriptors = [
        PluginDescriptor(
            where=[
                PluginDescriptor.WHERE_AUTOSTART,
                PluginDescriptor.WHERE_SESSIONSTART
            ],
            fnc=autoStart,
            needsRestart=True
        ),
        PluginDescriptor(
            name="MediathekCockpit",
            where=[
                PluginDescriptor.WHERE_PLUGINMENU,
                PluginDescriptor.WHERE_EXTENSIONSMENU
            ],
            icon="plugin.png",
            description=_("Browse Mediathek libraries"),
            fnc=main,
            needsRestart=True
        ),
        PluginDescriptor(
            name=_("Mediathek Downloads"),
            description=_("Mediathek Downloads"),
            where=[
                PluginDescriptor.WHERE_EVENTINFO
            ],
            fnc=showDownloads,
            needsRestart=True
        ),
        PluginDescriptor(
            name=_("MediathekCockpit"),
            description=_("Mediathek Downloads"),
            where=WHERE_MEDIATHEK_SEARCH,
            fnc=main,
            needsRestart=True
        ),
    ]
    try:  # the page of OpenWebif: OpenWebif reads the pages of the plugins when it starts, which is after the plugins are loaded
        from .WebInterface import register  # pylint: disable=import-outside-toplevel
        register()
    except Exception:  # pylint: disable=broad-except
        logger.exception("web interface not added")
    try:
        descriptors += [
            PluginDescriptor(
                where=PluginDescriptor.WHERE_SKINCHANGE,
                fnc=loadPluginSkin
            )
        ]
    except Exception:
        pass

    return descriptors
