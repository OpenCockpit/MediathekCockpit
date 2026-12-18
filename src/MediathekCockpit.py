# Copyright (C) 2018-2026 by xcentaurix
# License: GNU General Public License v3.0


from Plugins.SystemPlugins.JobCockpit.JobSupervisor import JobSupervisor
from Plugins.SystemPlugins.JobCockpit.JobCockpit import JobCockpit
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.config import config
from Components.Label import Label
from Components.Button import Button
from Components.Sources.StaticText import StaticText
from Tools.BoundFunction import boundFunction
from .Debug import logger
from .__init__ import _
from .Version import PLUGIN, ID
from .EventInfo import EventInfo
from .Menu import Menu
from .ChannelSelection import ChannelSelection
from .Constants import LIST_EVENT_NAME, LIST_DURATION, LIST_TOPIC, LIST_DESCRIPTION
from .CallLater import callLater
from .Search import Search
from .MovieInfo import MovieInfo
from .ServiceUtils import getService
from .MovieFile import MovieFile
from .MovieList import MovieList
from .MediathekPlayer import MediathekPlayer
from .ServiceCenter import ServiceCenter
from .JobUtils import getPendingJobs
from .DownloadTask import deleteFile


class MediathekCockpit(Screen, Menu, ChannelSelection, Search):

    def __init__(self, session, query):
        self.query = query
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
                "EXIT": self.pressClose,
                "RED": self.pressRed,
                "GREEN": self.pressGreen,
                "YELLOW": self.pressYellow,
                "BLUE": self.pressBlue,
                "MENU": self.openMenu,
                "INFO": self.pressInfo,
                "5": self.showMovieInfo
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
        self.tmp_job_manager = JobSupervisor.getInstance().getJobManager("TMP")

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

    def playMovie(self, curr, url, path):
        logger.info("url: %s, path: %s", url, path)
        # The url is streamed, also if the file that is downloaded at the same time is a progressive MP4: the file is read by
        # the player as far as it is written when it is read, which is the end of the file for it (the playback stopped after 7 s
        # at the end of the first 3 MB), while the server delivers the data when the player wants them, and seeks anywhere.
        if url:
            logger.debug("Playing movie from URL: %s", url)
            service = getService(url, curr[LIST_EVENT_NAME])
            self.session.openWithCallback(boundFunction(self.playMovieCallback, path), MediathekPlayer, service,
                                          config.plugins.mediathekcockpit, self.pressInfo, service_center=self.service_center, stream=True)
        else:
            self.session.open(MessageBox, _("Unsupported video format or no valid stream detected."), type=MessageBox.TYPE_ERROR, timeout=4)

    def playMovieCallback(self, path):
        jobs = getPendingJobs("TMP")
        if jobs:
            for job in jobs:
                JobCockpit.abortJob(job, "TMP", True)
        deleteFile(path)
        callLater(0, self.session.nav.playService, self.last_service)

    def pressOk(self):
        curr = self.movie_list.getCurrentSelection()
        if curr:
            url, recording_path = self.movie_file.download(curr, self.tmp_job_manager)
            if recording_path and url:
                self.playMovie(curr, url, recording_path)
            else:
                self.session.open(MessageBox, _("No valid stream detected."), type=MessageBox.TYPE_ERROR, timeout=4)

    def pressRed(self):
        logger.info("...")
        self.pressClose()

    def pressGreen(self):
        logger.info("...")
        self.openChannelSelection()

    def pressYellow(self):
        logger.info("...")
        curr = self.movie_list.getCurrentSelection()
        if curr:
            url, recording_path = self.movie_file.download(curr, self.job_manager)
            if url and recording_path:
                self.session.open(
                    MessageBox,
                    f"{_('Download added')}:\n\n{curr[LIST_EVENT_NAME]}",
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
        query = ""
        curr = self.movie_list.getCurrentSelection()
        if curr:
            query = curr[LIST_TOPIC]
            self.openKeyboard(query)

    def pressInfo(self):
        curr = self.movie_list.getCurrentSelection()
        if curr:
            self.session.open(EventInfo, curr)

    def pressClose(self):
        logger.info("...")
        self.close()

    def showMovieInfo(self):
        logger.info("...")
        curr = self.movie_list.getCurrentSelection()
        self.session.open(MovieInfo, curr)
