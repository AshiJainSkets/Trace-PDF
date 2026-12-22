"""Find bar (10 December 2026; user: "add find and search option for every pdf open in this application. user can also
search by pressing control + F").

One bar under the ribbon serves every screen that shows a PDF: Review & Takeoff, Overlay Pages, Markup Comparison and the
PDF tools. The tool on screen says what can be searched and how a match is shown:

    find_documents() -> [{"label": "Marked PDF" (or "" for one PDF), "job": {"id", "path", "pages": [{"width", "height"}]}}]
    show_find(index, hit, page_hits)   go to the match's page, mark the matches on it, bring `hit` into view
    clear_find()                       take the marks away

Matching is aec.search, the same as Review's Search panel: not case sensitive, spacing ignored, and a phrase may run across
the words of one text line."""
import zlib
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QToolButton

from .widgets import icon, make_action, run_async


def search_job(key, path, pages):
    """A search job for a PDF that is not a Review drawing (Overlay, Markup Comparison, PDF tools). PDF text only: OCR of a
    big scanned set would take minutes, so scans are made searchable with OCR PDF or Review & Takeoff first. The text
    cache is named after `key`, the file, its size and its time, so a changed file is read again."""
    stat = Path(path).stat()
    name = zlib.crc32(str(Path(path).resolve()).lower().encode())
    return {"id": f"find/{key}-{name:08x}-{stat.st_size}-{stat.st_mtime_ns}", "path": str(path),
            "pages": [{"width": p["width"], "height": p["height"]} for p in pages], "no_ocr": True}


class FindBar(QFrame):
    def __init__(self, shell):
        super().__init__(objectName="FindBar")
        self.shell = shell
        self.hits, self.index = [], -1   # [(document index, hit)] in document and page order; the one shown
        self.searched = None             # (tool, documents, query) the hits belong to; anything else searches again
        self.generation = 0              # a search answered after the bar moved on is dropped
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 8, 4)
        row.setSpacing(4)
        self.lens = QLabel()
        self.lens.setPixmap(icon("find", None, 16).pixmap(16, 16))
        row.addWidget(self.lens)
        self.query = QLineEdit(placeholderText="Find text in this PDF…", clearButtonEnabled=True)
        self.query.setToolTip("Type a word, number or phrase and press Enter. Not case sensitive; spaces are ignored.")
        self.query.setMinimumWidth(280)
        self.query.setMaximumWidth(420)
        self.query.returnPressed.connect(self.next)
        self.query.textEdited.connect(lambda _text: self.say(""))
        row.addWidget(self.query)
        self.buttons = []
        for name, text, tip, slot in (("up", "Previous match", "Shift+Enter", self.previous),
                                      ("down", "Next match", "Enter", self.next)):
            button = QToolButton()
            button.setDefaultAction(make_action(self, text, name, tip=tip, triggered=slot))
            row.addWidget(button)
            self.buttons.append(button)
        self.count = QLabel(objectName="FindCount")
        row.addWidget(self.count)
        row.addStretch(1)
        close = QToolButton()
        close.setDefaultAction(make_action(self, "Close", "dismiss", tip="Close the Find bar and remove the marks (Esc)", triggered=self.close_bar))
        row.addWidget(close)
        # setContext, not the constructor's context argument: PySide6 ignores that one and the keys become window-wide (see
        # ReviewTool._build), which would make Esc ambiguous with Review's own Esc and fire neither
        for owner, key, function, context in ((self, "Escape", self.close_bar, Qt.WidgetWithChildrenShortcut),
                                              (self.query, "Shift+Return", self.previous, Qt.WidgetShortcut),
                                              (self.query, "Shift+Enter", self.previous, Qt.WidgetShortcut)):
            shortcut = QShortcut(QKeySequence(key), owner)
            shortcut.setContext(context)
            shortcut.activated.connect(function)
        self.hide()

    # ---- opening and closing ----
    def documents(self):
        return getattr(self.shell.current(), "find_documents", lambda: [])()

    def open(self):
        """Ctrl+F or the Find text button: show the bar with the text selected, ready to type."""
        self.show()
        self.query.setFocus(Qt.ShortcutFocusReason)
        self.query.selectAll()
        if not self.documents():
            self.say("Nothing to search here: open a PDF first.", none=True)

    def close_bar(self):
        self.generation += 1
        self.hide()
        self.clear_marks()
        canvas = getattr(self.shell.current(), "canvas", None)
        (canvas or self.shell).setFocus()

    def clear_marks(self):
        for tool in self.shell.tools.values():
            getattr(tool, "clear_find", lambda: None)()

    def tool_changed(self):
        """Another screen: the old matches are for another PDF; Enter searches this one."""
        self.generation += 1
        self.searched, self.hits, self.index = None, [], -1
        self.clear_marks()
        documents = self.documents()
        self.say("" if documents or not self.isVisible() else "Nothing to search here: open a PDF first.", none=not documents)

    def say(self, text, none=False):
        self.count.setText(text)
        self.count.setProperty("none", none)
        self.count.style().unpolish(self.count)
        self.count.style().polish(self.count)

    # ---- searching ----
    def next(self):
        self.step(1)

    def previous(self):
        self.step(-1)

    def step(self, direction):
        """Enter: the next match (Shift+Enter: the previous one), searching first when the text or the PDF changed."""
        if not self.isVisible():
            self.open()
        query = self.query.text().strip()
        if not query:
            self.query.setFocus()
            return
        tool, documents = self.shell.current(), self.documents()
        if not documents:
            self.say("Nothing to search here: open a PDF first.", none=True)
            return
        key = (id(tool), tuple((d["job"]["id"], d["job"]["path"]) for d in documents), query.lower())
        if key != self.searched:
            self.search(tool, documents, query, key, direction)
        elif self.hits:
            self.index = (self.index + direction) % len(self.hits)
            self.show_current()

    def search(self, tool, documents, query, key, direction):
        if getattr(self.shell, "_wait_cursor", False):
            self.say("Please wait: another job is still running.", none=True)
            return
        from app.core import aec
        self.generation += 1
        generation = self.generation
        jobs = [d["job"] for d in documents]
        self.say("Searching…")
        self.shell.busy("Searching…")

        def failed(message):
            self.shell.busy("")
            if generation == self.generation:
                self.say(message, none=True)
        run_async(lambda: [(index, hit) for index, job in enumerate(jobs) for hit in aec.search(job, query)],
                  done=lambda hits: self.found(generation, tool, key, hits, direction), failed=failed)

    def found(self, generation, tool, key, hits, direction):
        self.shell.busy("")
        if generation != self.generation or tool is not self.shell.current():
            return
        self.searched, self.hits = key, hits
        if not hits:
            self.index = -1
            getattr(tool, "clear_find", lambda: None)()
            self.say("No matches", none=True)
            return
        self.index = 0 if direction > 0 else len(hits) - 1
        self.show_current()

    def show_current(self):
        document, hit = self.hits[self.index]
        page_hits = [h for i, h in self.hits if i == document and h["page"] == hit["page"]]
        documents = self.documents()
        label = documents[document]["label"] if document < len(documents) else ""
        self.say(f"{self.index + 1} of {len(self.hits)}   ·   {label + ', ' if label else ''}page {hit['page'] + 1}")
        self.shell.current().show_find(document, hit, page_hits)
