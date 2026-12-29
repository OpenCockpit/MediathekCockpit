# Copyright (C) 2018-2027 by xcentaurix
# License: GNU General Public License v3.0


from twisted.internet import defer
from Plugins.SystemPlugins.JobCockpit.JobSupervisor import JobSupervisor
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.config import config
from Components.Label import Label
from Components.Button import Button
from Components.Sources.StaticText import StaticText
from Tools.Notifications import AddPopup
from .Debug import logger
from .__init__ import _
from .Version import PLUGIN, ID
from .EventInfo import EventInfo
from .Menu import Menu
from .ChannelSelection import ChannelSelection
from .Constants import LIST_DURATION, LIST_TOPIC, LIST_DESCRIPTION
from .CallLater import callLater
from .Search import Search
from .MovieInfo import MovieInfo
from .ServiceUtils import getService
from .MovieFile import MovieFile, getMovieName
from .MovieList import MovieList
from .MediathekPlayer import MediathekPlayer
from .ServiceCenter import ServiceCenter

MAX_NAMES = 10  # movies named in the message about the downloads of several movies


class MediathekCockpit(Screen, Menu, ChannelSelection, Search):

    def __init__(self, session, query):
        self.query = query
        self.has_query = bool(query)  # opened from the EPG or from another plugin, to search for a movie
        Screen.__init__(self, session)
        self.skinName = "MediathekCockpit"
        Menu.__init__(self)
        ChannelSelection.__init__(self)
        Search.__init__(self)
        self.movie_file = MovieFile()
        self.movie_list = MovieList(self)
        self.service_center = ServiceCenter(self["list"])
        self.last_service = self.session.nav.getCurrentlyPlayingServiceReference()
        self.title_base = PLUGIN + " - " + _("Movies") + " - " + _("Search results")
        self.title = self.title_base + " - " + _("Downloading movies...")

        self["key_red"] = Button(_("Exit"))
        self["key_green"] = Button(_("Channels"))
        self["key_yellow"] = Button(_("Download"))
        self["key_blue"] = Button(_("Search"))
        # the buttons bar shows an action key only if its source has a true boolean: StaticText with text, not Button
        self["key_menu"] = StaticText(_("MENU"))
        self["key_info"] = StaticText(_("INFO"))

        self["description"] = Label("")
        self["duration"] = Label("")

        self["actions"] = ActionMap(
            ["MTC_Actions"],
            {
                "OK": self.pressOk,
                "EXIT": self.pressExit,
                "RED": self.pressRed,
                "GREEN": self.pressGreen,
                "YELLOW": self.pressYellow,
                "BLUE": self.pressBlue,
                "MENU": self.openMenu,
                "INFO": self.pressInfo,
                "5": self.showMovieInfo,
                "VIDEOS": self.movie_list.toggleSelection,
                "VIDEOL": self.movie_list.unselectAll
            }
        )

        self["listActions"] = ActionMap(
            ["MTC_Actions"],
            {
                "UPR": self.movie_list.up,
                "DOWNR": self.movie_list.down,
                "LEFTR": self.movie_list.left,
                "RIGHTR": self.movie_list.right,
                "CHANNELUP": self.movie_list.pageUp,
                "CHANNELDOWN": self.movie_list.pageDown,
            }, -1
        )

        self.job_manager = JobSupervisor.getInstance().getJobManager(ID)
        self.is_closed = False
        self.onClose.append(self.__onClose)

        self["list"].onSelectionChanged.append(self.__onSelectionChanged)
        self.onLayoutFinish.append(self.__onLayoutFinish)

    def __onLayoutFinish(self):
        logger.info("...")
        listbox = self["list"].master and self["list"].master.master
        if listbox and listbox.instance:
            listbox.instance.allowNativeKeys(False)
        if self.query:
            query = self.query
            self.query = ""
            callLater(0, self.openKeyboard, query)
        else:
            self.postdata["offset"] = 0
            callLater(0, self.downloadMovieList)

    def __onClose(self):
        self.is_closed = True

    def __onSelectionChanged(self):
        logger.info("...")
        self["description"].setText("")
        self["duration"].setText("")
        curr = self.movie_list.getCurrentSelection()
        logger.debug("curr: %s", curr)
        if curr:
            self["description"].setText(curr[LIST_DESCRIPTION])
            self["duration"].setText(f"{_('Duration')}: {curr[LIST_DURATION] // 60} {_('Minutes')}")

    def downloadMovieList(self, channel=None):
        logger.info("postdata: %s", self.postdata)
        self.movie_list.getList(self.postdata, channel)

    def playMovie(self, curr, url):
        logger.info("url: %s", url)
        service = getService(url, getMovieName(curr))
        self.session.openWithCallback(self.playMovieCallback, MediathekPlayer, service,
                                      config.plugins.mediathekcockpit, self.pressInfo, service_center=self.service_center, stream=True)

    def playMovieCallback(self):
        callLater(0, self.session.nav.playService, self.last_service)

    def pressOk(self):
        curr = self.movie_list.getCurrentSelection()
        if curr:
            url, _resolution = self.movie_file.getVideoUrl(curr, int(config.plugins.mediathekcockpit.movie_resolution.value))
            if url:
                self.playMovie(curr, url)
            else:
                self.session.open(MessageBox, _("No valid stream detected."), type=MessageBox.TYPE_ERROR, timeout=4)

    def pressRed(self):
        logger.info("...")
        self.pressClose()

    def pressGreen(self):
        logger.info("...")
        self.openChannelSelection()

    @defer.inlineCallbacks
    def downloadMovies(self, movies):
        """The downloads of the selected movies. The screen can be left meanwhile, the downloads are added all the same."""
        logger.info("movies: %s", len(movies))
        self.movie_list.unselectAll()
        self.title = self.title_base + " - " + _("Adding downloads...")
        errors = {
            "directory": _("Please check movie directory in plugin settings."),
            "stream": _("No valid stream detected."),
            "queued": _("Already in the downloads"),
        }
        added, failed = [], []
        for movie in movies:
            name = getMovieName(movie)
            error = yield self.movie_file.addDownload(movie, self.job_manager)
            if error:
                failed.append(f"{name}: {errors[error]}" if error in errors else name)
            else:
                added.append(name)
        texts = []
        for title, names in ((_("Download added"), added), (_("Download failed"), failed)):
            if names:
                more = [f"... (+{len(names) - MAX_NAMES})"] if len(names) > MAX_NAMES else []
                texts.append(f"{title} ({len(names)}):\n\n" + "\n".join(names[:MAX_NAMES] + more))
        text = "\n\n".join(texts)
        mtype, timeout = (MessageBox.TYPE_ERROR, 10) if failed else (MessageBox.TYPE_INFO, 4)
        if not self.is_closed:
            self.movie_list.updateTitle()
        if self.execing:
            self.session.open(MessageBox, text, type=mtype, timeout=timeout)
        else:   # left, or another screen is open on top of it
            AddPopup(text, mtype, timeout, "MediathekCockpitDownloads")

    def pressYellow(self):
        logger.info("...")
        movies = self.movie_list.getSelectedMovies()
        if movies:
            self.downloadMovies(movies)
            return
        curr = self.movie_list.getCurrentSelection()
        if curr:
            url, recording_path = self.movie_file.download(curr, self.job_manager)
            if url and recording_path:
                self.session.open(
                    MessageBox,
                    f"{_('Download added')}:\n\n{getMovieName(curr)}",
                    type=MessageBox.TYPE_INFO,
                    timeout=4
                )
            else:
                self.session.open(
                    MessageBox,
                    f"{_('Download failed')}:\n\n{_('Please check movie directory in plugin settings.')}",
                    type=MessageBox.TYPE_ERROR,
                    timeout=4
                )

    def pressBlue(self):
        logger.info("...")
        curr = self.movie_list.getCurrentSelection()
        self.openKeyboard(curr[LIST_TOPIC] if curr else self.search_text)

    def pressInfo(self):
        curr = self.movie_list.getCurrentSelection()
        if curr:
            self.session.open(EventInfo, curr)

    def pressExit(self):
        """Back from the movies of a search or of a channel to the list of all movies, from there out of the plugin. Opened to search for
        a movie, it goes back to where it was opened."""
        logger.info("...")
        if "queries" in self.postdata and not self.has_query:
            self.showAllMovies()
        else:
            self.pressClose()

    def pressClose(self):
        logger.info("...")
        self.close()

    def showMovieInfo(self):
        logger.info("...")
        curr = self.movie_list.getCurrentSelection()
        self.session.open(MovieInfo, curr)
