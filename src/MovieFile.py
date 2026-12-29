# Copyright (C) 2018-2027 by xcentaurix
# License: GNU General Public License v3.0


import os
from twisted.internet import defer, threads
from Components.config import config
from .Constants import LIST_CHANNEL, LIST_TIMESTAMP, LIST_EVENT_NAME, LIST_SHORT_DESCRIPTION, LIST_DESCRIPTION, LIST_DURATION, LIST_URL_WEBSITE
from .ChannelUtils import getServiceReference
from .RecordingUtils import calcRecordingFilename
from .DownloadJob import DownloadJob
from .JobUtils import getPendingJob
from .HLSParser import decode_hls_m3u8, TRACK_FILE, TRACK_SEGMENTS
from .Debug import logger
from .ConfigInit import VIDEO_RESOLUTIONS, VIDEO_RESOLUTIONS_DICT
from .WebRequests import WebRequests
from .Version import ID

MAX_NAME_BYTES = 180   # of the event and the title in a file name: 255 are possible, with date, channel and extensions (.audio.part)


def isHEVC(codecs):
    """True if the CODECS of a variant name a HEVC video stream."""
    return bool(codecs) and any(c.strip().lower().startswith(("hvc1", "hev1")) for c in codecs.split(","))


def getMovieName(curr):
    """The event name with the title, if it is not the event name itself: the topic alone ("Filme") is the same for many movies."""
    return " - ".join(filter(None, (curr[LIST_EVENT_NAME], curr[LIST_SHORT_DESCRIPTION])))


class MovieFile:
    def __init__(self):
        self.web_requests = WebRequests()

    def download(self, curr, job_manager):
        logger.info("...")
        if not os.path.exists(config.plugins.mediathekcockpit.movie_dir.value):
            return None, None
        prepared = self.prepare(curr)
        if prepared is None:
            return None, None
        return self.addJob(curr, prepared, job_manager)

    @defer.inlineCallbacks
    def addDownload(self, curr, job_manager):
        """The download of one of several movies: the stream is read in a thread (an HLS stream takes seconds), the job is added here, in
        the main thread. "" or what went wrong: "directory", "stream", "queued", "failed"."""
        if not os.path.isdir(config.plugins.mediathekcockpit.movie_dir.value):
            return "directory"
        try:
            prepared = yield threads.deferToThread(self.prepare, curr)
            if prepared is None:
                return "stream"
            if getPendingJob(ID, self.recordingPath(curr, prepared[2])):
                return "queued"
            self.addJob(curr, prepared, job_manager)
        except Exception:  # pylint: disable=broad-except
            logger.exception("download of %s", curr[LIST_EVENT_NAME])
            return "failed"
        return ""

    def prepare(self, curr):
        """What the download of a movie needs from the network: (url, tracks, extension of the file), None if there is no valid
        stream. It only reads from the web, so the web interface runs it in a thread (it takes seconds for an HLS stream)."""
        url, _resolution = self.getVideoUrl(curr, int(config.plugins.mediathekcockpit.movie_resolution.value))
        logger.debug("Selected video URL: %s", url)
        if not url:
            logger.error("No valid video URL found")
            return None
        tracks = []
        if url.endswith(".m3u8"):
            logger.info("Downloading HLS playlist: %s", url)
            tracks = self.getHLSTracks(url)
            if not tracks:
                return None
            if len(tracks) > 1 or tracks[0][0] == TRACK_FILE:
                ext = ".mp4"   # an MP4 file, or video and audio muxed into one
            else:
                url2, ext = os.path.splitext(os.path.dirname(url))
                if ext == ".csmil":
                    ext = os.path.splitext(url2)[1]
        else:
            logger.info("Downloading video URL: %s", url)
            ext = url[url.rfind("."):] if url.rfind(".") != -1 else ".mp4"
        return url, tracks, ext

    def recordingPath(self, curr, ext):
        name = getMovieName(curr).replace("[", "(").replace("]", ")")   # deleteFile looks for the files with a glob pattern
        name = name.encode("utf-8")[:MAX_NAME_BYTES].decode("utf-8", "ignore").strip()
        return calcRecordingFilename(curr[LIST_TIMESTAMP], curr[LIST_CHANNEL], name,
                                     config.plugins.mediathekcockpit.movie_dir.value) + ext

    def addJob(self, curr, prepared, job_manager):
        """Adds the download job of a movie (prepare) to the job manager; (url, path of the recording). Not for a thread."""
        url, tracks, ext = prepared
        recording_path = self.recordingPath(curr, ext)
        job_manager.AddJob(
            DownloadJob(
                url,
                tracks,
                recording_path,
                curr[LIST_EVENT_NAME],
                curr[LIST_SHORT_DESCRIPTION],
                curr[LIST_DESCRIPTION],
                curr[LIST_TIMESTAMP],
                getServiceReference(curr[LIST_CHANNEL]),
                curr[LIST_DURATION],
                curr[LIST_URL_WEBSITE]
            )
        )
        return url, recording_path

    def getVideoResolutions(self, curr):
        """Return list of available video resolutions."""
        resolutions = []

        for resolution_id in VIDEO_RESOLUTIONS:
            if curr[resolution_id] and curr[resolution_id].startswith("http"):
                resolutions.append(VIDEO_RESOLUTIONS_DICT[resolution_id])

        return resolutions

    def getVideoUrl(self, curr, val):
        """Get the best available video URL based on preferred resolution."""
        # Try preferred resolution first, then fall back to others
        for resolution in [val] + VIDEO_RESOLUTIONS:
            url = curr[resolution]
            if url and url.startswith("http"):
                return url, VIDEO_RESOLUTIONS_DICT[resolution]
        # Return empty values if no valid URL found
        return "", ""

    def parsePlaylist(self, url):
        """The parsed HLS playlist of url (see decode_hls_m3u8)."""
        return decode_hls_m3u8(self.web_requests.getContent(url), url.rsplit('/', 1)[0] + '/')

    def getHLSTracks(self, url):
        """The tracks to download for an HLS stream: [video] or, if the audio is a track of its own (EXT-X-MEDIA TYPE=AUDIO,
        like arte's CMAF streams), [video, audio], which are muxed into one file afterwards. A track is (TRACK_FILE, url) or
        (TRACK_SEGMENTS, segments), see TRACK_FILE. [] if the stream can not be downloaded.

        Of a master playlist the variant with the highest bandwidth is taken, H.264 before HEVC (a HEVC variant only if
        there is no H.264 one), with the default rendition of its audio group."""
        logger.debug("Processing HLS playlist: %s", url)
        try:
            result = self.parsePlaylist(url)
            audio = None
            if result['variants']:
                variant = max(result['variants'], key=lambda v: (not isHEVC(v.codecs), v.bandwidth))
                logger.debug("Found master playlist with %d variants, selected: %s (%s, %s, audio %s)",
                             len(result['variants']), variant.url, variant.codecs, variant.bandwidth, variant.audio)
                audio = self.getAudioRendition(result['renditions'], variant.audio)
                url = variant.url
                result = self.parsePlaylist(url)
            video = self.getTrack(result, url)
            if video is None:
                return []
            tracks = [video]
            if audio:
                logger.debug("Separate audio track: %s (%s)", audio.url, audio.language)
                audio_track = self.getTrack(self.parsePlaylist(audio.url), audio.url)
                if audio_track is None:
                    return []
                tracks.append(audio_track)
            return tracks
        except Exception as e:
            logger.error("Error processing playlist %s: %s", url, str(e))
            return []

    @staticmethod
    def getAudioRendition(renditions, group_id):
        """The audio rendition of the audio group of a variant that has to be downloaded with it: its default one, else its
        first one. None if the variant has no audio group, or its audio is in the variant itself (a rendition without URI)."""
        audio = [r for r in renditions if r.type == "AUDIO" and r.group_id == group_id] if group_id else []
        if not audio:
            return None
        rendition = next((r for r in audio if r.default), audio[0])
        return rendition if rendition.url else None

    @staticmethod
    def getTrack(result, url):
        """How the media playlist result (of url) is downloaded: (TRACK_FILE, file url) or (TRACK_SEGMENTS, segments), None
        if it can not be."""
        segments, init = result['segments'], result['init']
        if not segments:
            logger.error("No segments found in playlist: %s", url)
            return None
        parts = ([init] if init else []) + segments
        if not any(s.byterange for s in parts):
            logger.debug("Found media playlist with %d segments", len(segments))
            return (TRACK_SEGMENTS, parts)
        # byte ranges: supported if they are one file, from its start, one range after the other (a CMAF playlist)
        if all(s.byterange for s in parts) and len({s.url for s in parts}) == 1:
            position = 0
            for s in parts:
                length, offset = s.byterange
                if offset != position:
                    break
                position += length
            else:
                logger.debug("Found media playlist of %d byte ranges of one file: %s (%d bytes)", len(segments), parts[0].url, position)
                return (TRACK_FILE, parts[0].url)
        logger.error("Byte ranges that are not one whole file are not supported: %s", url)
        return None
