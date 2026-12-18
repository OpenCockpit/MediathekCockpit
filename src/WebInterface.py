# Copyright (C) 2018-2026 by xcentaurix
# License: GNU General Public License v3.0
#
# A page of OpenWebif (the entry "MediathekCockpit" of its Extras menu, the path /mediathek): enter a search text, get the list of movies, select
# movies and download them. Search and download are done on the box, by the same code as the screens of the plugin (Query, MovieFile): the
# browser only shows the list and sends the keys of the selected movies back (a download is the job of the box, with the movie directory,
# the resolution and the filters of the plugin settings). OpenWebif asks for the login, the page has no login of its own.
#
#   GET  /mediathek/           the page
#   GET  /mediathek/search     ?q=text&offset=n   the movies of the page of the search that starts at offset
#   POST /mediathek/download   {"ids": [...]}     adds the download jobs of movies of the last searches
#   GET  /mediathek/jobs       the downloads that are not finished

import json
import os
from collections import OrderedDict
from urllib.parse import unquote

from twisted.internet import defer, threads
from twisted.web import resource, server

from Components.config import config
from Plugins.SystemPlugins.JobCockpit.JobSupervisor import JobSupervisor
from .Constants import (
    LIST_CHANNEL, LIST_TOPIC, LIST_TITLE, LIST_DESCRIPTION, LIST_TIME, LIST_DATE, LIST_DURATION, LIST_SIZE, LIST_ID, LIST_EVENT_NAME
)
from .Debug import logger
from .JobUtils import getPendingJob, getPendingJobs
from .MovieFile import MovieFile
from .Query import Query
from .Version import PLUGIN, VERSION, ID
from .__init__ import _

LINK = "mediathek"  # the path of the page in OpenWebif
MAX_KNOWN = 2000  # the movies of the last searches that a download can name by their key
MAX_IDS = 100  # movies in one download request
MAX_BODY = 64 * 1024
TOKEN_HEADER = "X-Mediathek"  # a download request has it: a page of another site can not send it with the login of the browser


def texts():
    """What the page shows, in the language of the box."""
    return {
        "title": PLUGIN,
        "search": _("Search"),
        "placeholder": _("Enter search text"),
        "download": _("Download"),
        "downloads": _("Downloads"),
        "duration": _("Duration"),
        "minutes": _("Minutes"),
        "none": _("No movies available"),
        "added": _("Download added"),
        "failed": _("Download failed"),
        "err_queued": _("Already in the downloads"),
        "err_stream": _("No valid stream detected.") + " " + _("Maybe it is not available in your country."),
        "err_directory": _("Please check movie directory in plugin settings."),
        "err_unknown": _("Search again"),
        "err_failed": _("Download failed"),
        "all": _("Select all"),
        "more": _("More results"),
        "results": _("movies"),
        "searching": _("Searching..."),
        "adding": _("Adding downloads..."),
        "error": _("The box does not answer"),
        "nodownloads": _("No downloads running"),
    }


class Movies:
    """The movies of the last searches, by their key: a download names the movies it wants by key, and takes the data from here, not from the browser."""

    def __init__(self):
        self.rows = OrderedDict()

    def add(self, rows):
        for row in rows:
            self.rows[row[LIST_ID]] = row
            self.rows.move_to_end(row[LIST_ID])
        while len(self.rows) > MAX_KNOWN:
            self.rows.popitem(last=False)

    def get(self, key):
        return self.rows.get(key)


movies = Movies()
movie_file = MovieFile()


def movieToJson(row):
    return {
        "id": row[LIST_ID],
        "channel": row[LIST_CHANNEL],
        "topic": row[LIST_TOPIC],
        "title": row[LIST_TITLE],
        "description": row[LIST_DESCRIPTION],
        "date": row[LIST_DATE],
        "time": row[LIST_TIME],
        "duration": row[LIST_DURATION] // 60,
        "size": row[LIST_SIZE] // (1024 * 1024),
        "resolutions": [str(name) for name in movie_file.getVideoResolutions(row)],
    }


def searchPostdata(text, offset):
    return {
        "sortOrder": "desc",
        "sortBy": "timestamp",
        "offset": offset,
        "size": config.plugins.mediathekcockpit.size.value,
        "future": config.plugins.mediathekcockpit.future.value,
        "queries": [{"fields": ["topic", "title"], "query": text}],
    }


def searchMovies(text, offset):
    """In a thread: the movies of the page of a search, the offset of the next page and the number of all movies found."""
    rows, total, count = Query().download(searchPostdata(text, offset), None, False)
    return rows, total, offset + count


@defer.inlineCallbacks
def addDownloads(keys):
    """The download jobs of the movies with these keys: one result for each. The streams are read in a thread (an HLS stream takes seconds), the job is
    added here."""
    results = []
    manager = JobSupervisor.getInstance().getJobManager(ID)
    movie_dir_ok = os.path.isdir(config.plugins.mediathekcockpit.movie_dir.value)
    for key in keys:
        row = movies.get(key)
        result = {"id": key, "name": row[LIST_EVENT_NAME] if row else "", "ok": False, "error": ""}
        results.append(result)
        if row is None:
            result["error"] = "unknown"
            continue
        if not movie_dir_ok:
            result["error"] = "directory"
            continue
        try:
            prepared = yield threads.deferToThread(movie_file.prepare, row)
            if prepared is None:
                result["error"] = "stream"
            elif getPendingJob(ID, movie_file.recordingPath(row, prepared[2])):
                result["error"] = "queued"
            else:
                movie_file.addJob(row, prepared, manager)
                result["ok"] = True
        except Exception:  # pylint: disable=broad-except
            logger.exception("download of %s", key)
            result["error"] = "failed"
    return results


def jobsToJson():
    jobs = []
    for job in getPendingJobs(ID):
        jobs.append({"name": str(getattr(job, "name", "")).removeprefix("Download: "), "progress": int(getattr(job, "progress", 0) or 0),
                     "running": getattr(job, "status", None) == getattr(job, "IN_PROGRESS", -1)})
    return jobs


class Answer:
    """The answer to a request that is made later (the work is in a thread). A browser that has gone away is not an error."""

    def __init__(self, request):
        self.request = request
        self.gone = False
        request.notifyFinish().addErrback(self.lost)

    def lost(self, _failure):
        self.gone = True

    def send(self, data, code=200, content_type="application/json; charset=utf-8"):
        if self.gone:
            return
        request = self.request
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        request.setResponseCode(code)
        request.setHeader(b"content-type", content_type.encode())
        request.setHeader(b"cache-control", b"no-store")
        request.setHeader(b"content-length", str(len(body)).encode())
        request.write(body)
        request.finish()

    def failure(self, failure):
        logger.error("request failed: %s", failure.getErrorMessage())
        self.send({"error": "failed"}, 500)


def argument(request, name, default=""):
    values = request.args.get(name.encode())
    return values[0].decode("utf-8", "replace") if values else default


class MediathekResource(resource.Resource):
    """OpenWebif gives the requests for /mediathek (with whatever follows) to this resource (isLeaf)."""
    isLeaf = True

    @staticmethod
    def action(request):
        parts = [unquote(part) for part in request.path.decode("utf-8", "replace").split("/") if part]
        return parts[1] if len(parts) > 1 and parts[0] == LINK else ""

    def render_GET(self, request):
        action = self.action(request)
        if action == "":
            body = PAGE.replace("__TEXTS__", json.dumps(texts(), ensure_ascii=False).replace("</", "<\\/")).replace("__VERSION__", VERSION).encode("utf-8")
            request.setHeader(b"content-type", b"text/html; charset=utf-8")
            request.setHeader(b"cache-control", b"no-store")
            return body
        if action == "search":
            return self.search(request)
        if action == "jobs":
            request.setHeader(b"content-type", b"application/json; charset=utf-8")
            request.setHeader(b"cache-control", b"no-store")
            return json.dumps(jobsToJson()).encode("utf-8")
        request.setResponseCode(404)
        return b"not found"

    def render_POST(self, request):
        if self.action(request) != "download":
            request.setResponseCode(404)
            return b"not found"
        if not request.getHeader(TOKEN_HEADER):
            request.setResponseCode(403)
            return b"forbidden"
        answer = Answer(request)
        try:
            body = request.content.read(MAX_BODY + 1)
            keys = json.loads(body)["ids"] if len(body) <= MAX_BODY else []
            keys = [key for key in keys if isinstance(key, str)][:MAX_IDS]
        except (ValueError, KeyError, TypeError):
            keys = []
        if not keys:
            answer.send({"error": "no movies"}, 400)
            return server.NOT_DONE_YET
        logger.info("download of %s movies", len(keys))
        deferred = addDownloads(keys)
        deferred.addCallback(lambda results: answer.send({"results": results}))
        deferred.addErrback(answer.failure)
        return server.NOT_DONE_YET

    def search(self, request):
        text = argument(request, "q").strip()
        try:
            offset = max(0, int(argument(request, "offset", "0")))
        except ValueError:
            offset = 0
        logger.info("search: %s, offset %s", text, offset)
        answer = Answer(request)

        def found(result):
            rows, total, following = result
            movies.add(rows)
            answer.send({"movies": [movieToJson(row) for row in rows], "total": total, "next": following if following < total else 0})

        deferred = threads.deferToThread(searchMovies, text, offset)
        deferred.addCallback(found)
        deferred.addErrback(answer.failure)
        return server.NOT_DONE_YET


def register():
    """Adds the page to OpenWebif (its menu Extras, a new window). OpenWebif reads the pages of other plugins when it starts, so this has to be done while the
    plugins are loaded. The module that OpenWebif registers them with exists once OpenWebif has run on the box."""
    try:
        from Plugins.Extensions.WebInterface.WebChilds.Toplevel import addExternalChild  # pylint: disable=import-outside-toplevel
    except ImportError:
        logger.info("OpenWebif is not there: no web interface")
        return
    if addExternalChild((LINK, MediathekResource(), PLUGIN, VERSION, True)):
        logger.info("web interface added to OpenWebif: /%s", LINK)


PAGE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MediathekCockpit</title>
<style>
  :root { color-scheme: light dark; --bg: #f4f5f7; --fg: #1d2127; --card: #fff; --line: #d9dde3; --accent: #1f6feb; --muted: #6b7380; }
  @media (prefers-color-scheme: dark) { :root { --bg: #14171c; --fg: #e4e7ec; --card: #1d2229; --line: #2f3742; --accent: #4c8dff; --muted: #8b95a4; } }
  * { box-sizing: border-box; }
  body { margin: 0; font: 15px/1.4 system-ui, sans-serif; background: var(--bg); color: var(--fg); }
  header { position: sticky; top: 0; z-index: 2; display: flex; gap: 8px; padding: 10px 14px; background: var(--card); border-bottom: 1px solid var(--line); }
  header h1 { margin: 0 8px 0 0; font-size: 18px; align-self: center; white-space: nowrap; }
  input[type=search] { flex: 1; min-width: 0; padding: 8px 10px; font: inherit; color: inherit; background: var(--bg); border: 1px solid var(--line); border-radius: 6px; }
  button { padding: 8px 14px; font: inherit; color: #fff; background: var(--accent); border: 0; border-radius: 6px; cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  button.plain { color: var(--fg); background: transparent; border: 1px solid var(--line); }
  main { max-width: 1200px; margin: 0 auto; padding: 12px 14px 90px; }
  #status { margin: 6px 0 10px; color: var(--muted); }
  table { width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
  th, td { padding: 7px 10px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--line); }
  th { font-weight: 600; color: var(--muted); font-size: 13px; }
  tr.row { cursor: pointer; }
  tr.row:hover { background: color-mix(in srgb, var(--accent) 8%, transparent); }
  tr.row.on { background: color-mix(in srgb, var(--accent) 16%, transparent); }
  td.num, th.num { text-align: right; white-space: nowrap; }
  .topic { font-weight: 600; }
  .sub { color: var(--muted); font-size: 13px; }
  .desc { margin-top: 2px; font-size: 13px; color: var(--muted); display: none; }
  tr.on .desc, tr.open .desc { display: block; }
  #more { display: block; margin: 14px auto; }
  footer { position: fixed; left: 0; right: 0; bottom: 0; display: flex; gap: 10px; align-items: center; padding: 10px 14px; background: var(--card); border-top: 1px solid var(--line); }
  footer .grow { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); }
  #jobs { margin-top: 18px; }
  #jobs h2 { font-size: 15px; margin: 0 0 6px; }
  .job { display: flex; gap: 10px; align-items: center; padding: 4px 0; }
  .job .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  progress { width: 140px; }
  .ok { color: #2da44e; } .bad { color: #d1242f; }
  @media (max-width: 640px) { .hide-small { display: none; } }
</style>
</head>
<body>
<header>
  <h1 id="title"></h1>
  <input id="q" type="search" autofocus>
  <button id="go"></button>
</header>
<main>
  <div id="status"></div>
  <table id="table" hidden>
    <thead><tr><th><input type="checkbox" id="all"></th><th></th><th class="num hide-small" id="hdur"></th></tr></thead>
    <tbody id="list"></tbody>
  </table>
  <button id="more" class="plain" hidden></button>
  <div id="jobs" hidden><h2></h2><div id="joblist"></div></div>
</main>
<footer>
  <span class="grow" id="result"></span>
  <button id="dl" disabled></button>
</footer>
<script>
const T = __TEXTS__;
const base = location.pathname.replace(/\\/?$/, "/");
const $ = id => document.getElementById(id);
let nextOffset = 0, current = "", shown = 0, total = 0;
const selected = new Set();

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function updateSelection() {
  $("dl").textContent = T.download + (selected.size ? " (" + selected.size + ")" : "");
  $("dl").disabled = selected.size === 0;
  $("all").checked = shown > 0 && selected.size === shown;
  document.querySelectorAll("tr.row").forEach(tr => tr.classList.toggle("on", selected.has(tr.dataset.id)));
  document.querySelectorAll("tr.row input").forEach(box => { box.checked = selected.has(box.closest("tr").dataset.id); });
}

function addRow(m) {
  const tr = el("tr", "row");
  tr.dataset.id = m.id;
  const box = document.createElement("input");
  box.type = "checkbox";
  const c0 = el("td"); c0.appendChild(box);
  const c1 = el("td");
  c1.appendChild(el("div", "topic", m.topic || m.title));
  if (m.topic && m.title) c1.appendChild(el("div", "", m.title));
  c1.appendChild(el("div", "sub", [m.channel, m.date + " " + m.time, m.resolutions.join("/"), m.size ? m.size + " MB" : ""].filter(Boolean).join("  \\u2022  ")));
  if (m.description) c1.appendChild(el("div", "desc", m.description));
  const c2 = el("td", "num hide-small", m.duration + " " + T.minutes);
  tr.append(c0, c1, c2);
  tr.addEventListener("click", () => {  // also the click on the box: the set decides, updateSelection() sets the box
    if (selected.has(m.id)) selected.delete(m.id); else selected.add(m.id);
    updateSelection();
  });
  tr.addEventListener("dblclick", () => tr.classList.toggle("open"));
  $("list").appendChild(tr);
}

async function search(offset) {
  const status = $("status");
  if (offset === 0) { current = $("q").value.trim(); selected.clear(); $("list").textContent = ""; shown = 0; $("table").hidden = true; $("more").hidden = true; }
  status.textContent = T.searching;
  $("go").disabled = true;
  try {
    const r = await fetch(base + "search?q=" + encodeURIComponent(current) + "&offset=" + offset, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    const data = await r.json();
    data.movies.forEach(addRow);
    shown += data.movies.length;
    total = data.total;
    nextOffset = data.next;
    $("table").hidden = shown === 0;
    $("more").hidden = !nextOffset;
    status.textContent = shown ? shown + " / " + total + " " + T.results : T.none;
  } catch (e) {
    status.textContent = T.error;
  }
  $("go").disabled = false;
  updateSelection();
}

async function download() {
  const ids = Array.from(selected);
  $("dl").disabled = true;
  $("result").className = "grow";
  $("result").textContent = T.adding;
  try {
    const r = await fetch(base + "download", { method: "POST", headers: { "Content-Type": "application/json", "X-Mediathek": "1" }, body: JSON.stringify({ ids }) });
    if (!r.ok) throw new Error(r.status);
    const data = await r.json();
    const done = data.results.filter(x => x.ok), bad = data.results.filter(x => !x.ok);
    done.forEach(x => selected.delete(x.id));
    const out = $("result");
    out.className = "grow " + (bad.length ? "bad" : "ok");
    const reason = x => T["err_" + x.error] || T.err_failed;
    out.textContent = (done.length ? T.added + ": " + done.length : "") + (bad.length ? (done.length ? "  \\u2022  " : "") + T.failed + ": " + bad.map(x => (x.name || x.id) + " (" + reason(x) + ")").join(", ") : "");
  } catch (e) {
    $("result").className = "grow bad";
    $("result").textContent = T.error;
  }
  updateSelection();
  jobs();
}

async function jobs() {
  try {
    const list = await (await fetch(base + "jobs", { cache: "no-store" })).json();
    const box = $("joblist");
    box.textContent = "";
    $("jobs").hidden = false;
    $("jobs").querySelector("h2").textContent = T.downloads;
    if (!list.length) box.appendChild(el("div", "sub", T.nodownloads));
    list.forEach(j => {
      const row = el("div", "job");
      row.appendChild(el("span", "name", j.name));
      const bar = document.createElement("progress");
      bar.max = 100; bar.value = j.progress;
      row.append(bar, el("span", "sub", j.progress + " %"));
      box.appendChild(row);
    });
  } catch (e) { /* the next round */ }
}

document.title = T.title;
$("title").textContent = T.title;
$("q").placeholder = T.placeholder;
$("go").textContent = T.search;
$("more").textContent = T.more;
$("hdur").textContent = T.duration;
$("all").addEventListener("change", () => {
  document.querySelectorAll("tr.row").forEach(tr => { if ($("all").checked) selected.add(tr.dataset.id); else selected.delete(tr.dataset.id); });
  updateSelection();
});
$("go").addEventListener("click", () => search(0));
$("q").addEventListener("keydown", ev => { if (ev.key === "Enter") search(0); });
$("more").addEventListener("click", () => search(nextOffset));
$("dl").addEventListener("click", download);
updateSelection();
jobs();
setInterval(jobs, 5000);
</script>
</body>
</html>
"""
