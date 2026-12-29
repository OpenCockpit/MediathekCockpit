# Copyright (C) 2018-2027 by xcentaurix
# License: GNU General Public License v3.0


from Components.Sources.List import List
from Components.Sources.COCPageSource import COCPageSource
from skin import parseColor
from .Constants import LIST_COLOR, LIST_COLOR_SEL
from .Query import Query
from .Debug import logger
from .__init__ import _


ROWS = 14  # the rows the list shows: its height in the skin (868) by the item height (62)


class MovieList(Query):
    def __init__(self, parent):
        self.parent = parent
        Query.__init__(self)
        self.parent["list"] = List()
        self.parent["pages"] = COCPageSource()  # the displayed page, for the pager under the list
        self.list = []
        self.index = 0
        self.total_results = 0
        self.page_size = 120
        self.raw_offset = 0
        self.selection_list = []  # the indexes of the movies selected for the download, in the order they were selected
        # the colors of the selected movies of MovieCockpit
        self.selection_color = parseColor("md_key_yellow").argb()
        self.selection_color_sel = parseColor("md_inverse_warning").argb()

    def getList(self, postdata, channel=None):
        logger.info("postdata: %s", postdata)
        self.postdata = postdata
        self.channel = channel
        self.page_size = int(postdata.get("size", 120))
        offset = int(postdata.get("offset", 0))
        if offset == 0:
            self.list = []
            self.index = 0
            self.raw_offset = 0
            self.selection_list = []
            self.updateDownloadButton()
        alist, self.total_results, result_count = self.download(postdata, channel)
        self.raw_offset += result_count
        self.list += alist
        self.index = max(0, min(self.index, len(self.list) - 1))  # a step past the end, and no more movies came
        logger.debug("list: %s", self.list)
        self.parent["list"].setList(self.list)
        self.parent["list"].index = self.index
        self.updateTitle()

    def getCurrentSelection(self):
        if self.parent["list"].getCurrent() is not None:
            return self.parent["list"].getCurrent()
        return None

    def toggleSelection(self):
        if 0 <= self.index < len(self.list):
            self.selectEntry(self.index, self.index not in self.selection_list)
            if self.index < len(self.list) - 1:  # the next page is not fetched for it
                self.down()

    def unselectAll(self):
        for index in self.selection_list[:]:
            self.selectEntry(index, False)

    def selectEntry(self, index, select):
        if select:
            self.selection_list.append(index)
        else:
            self.selection_list.remove(index)
        row = list(self.list[index])
        row[LIST_COLOR] = self.selection_color if select else None
        row[LIST_COLOR_SEL] = self.selection_color_sel if select else None
        self.list[index] = tuple(row)
        self.parent["list"].modifyEntry(index, self.list[index])
        self.updateDownloadButton()

    def getSelectedMovies(self):
        return [self.list[index] for index in self.selection_list]

    def updateDownloadButton(self):
        count = len(self.selection_list)
        self.parent["key_yellow"].setText(_("Download") + (f" ({count})" if count else ""))

    def up(self):
        if self.index > 0:
            self.index -= 1
            self.parent["list"].index = self.index
        else:
            logger.warning("Already at the first item in the list.")
        self.updateTitle()

    def down(self):
        self.index += 1
        if self.index < len(self.list):
            self.parent["list"].index = self.index
        else:
            self.postdata["offset"] = self.raw_offset
            self.getList(self.postdata, self.channel)
        self.updateTitle()

    def left(self):
        self.index = max(0, self.index - ROWS)
        self.parent["list"].index = self.index
        self.updateTitle()

    def right(self):
        self.index += ROWS
        if self.index < len(self.list):
            self.parent["list"].index = self.index
        else:
            self.postdata["offset"] = self.raw_offset
            self.getList(self.postdata, self.channel)
        self.updateTitle()

    def pageUp(self):
        logger.info("page_size: %s, index: %s, list len: %s", self.page_size, self.index, len(self.list))
        self.index = max(0, self.index - self.page_size)
        self.parent["list"].index = self.index
        self.updateTitle()

    def pageDown(self):
        logger.info("page_size: %s, index: %s, list len: %s", self.page_size, self.index, len(self.list))
        self.index += self.page_size
        if self.index < len(self.list):
            self.parent["list"].index = self.index
        else:
            self.postdata["offset"] = self.raw_offset
            self.getList(self.postdata, self.channel)
        self.updateTitle()

    def getPages(self):
        """The displayed page and the number of pages, of ROWS movies. The movies not fetched yet count as well: some of them may be
        skipped (duration, trailer, ...), so the number can get smaller with the next ones."""
        movies = len(self.list) + max(0, self.total_results - self.raw_offset)
        return self.index // ROWS + 1, (movies + ROWS - 1) // ROWS

    def updateTitle(self):
        if self.list:
            page, pages = self.getPages()
            self.parent.title = self.parent.title_base + " - " + _("Page") + ": " + f"{page}/{pages}"
            self.parent["pages"].setPages(page, pages)
        else:
            self.parent.title = self.parent.title_base + " - " + _("No movies available")
            self.parent["pages"].setPages(1, 0)
        logger.info("Updated title: %s", self.parent.title)
