"""Main window: tool tabs, one shared ribbon (Home + the active tool's tabs + View), status bar, single instance."""
import os
import re
import sys
import time

from PySide6.QtCore import QPropertyAnimation, QRegularExpression, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QIcon, QRegularExpressionValidator
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGridLayout, QToolButton, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QScrollArea, QStackedWidget, QStatusBar, QVBoxLayout, QWidget)

from . import BATCH_LINK, COLLABORATION, ROOT, engine, preview
from .canvas import LAYOUTS, PdfCanvas
from .widgets import (TOOL_STYLE, Ribbon, apply_theme, badge, colours, current_theme, fill_tips, icon, initial_theme, make_action, refresh_icons,
                      shadow, tooltip)

APP_KEY = "TracePDF-SKETS-single-instance"
APP_NAME = "Skets Trace PDF"
TOOL_NAMES = {"takeoff": "Review & Takeoff", "overlay": "Overlay Pages", "markup": "Markup Comparison"}


class ClickCard(QFrame):
    """A panel that behaves like a button (QPushButton ignores child layouts' heights under the stylesheet). It rests on a soft
    shadow that grows when the mouse is over it (a short animation), so the card seems to lift."""
    clicked = Signal()

    def __init__(self, name):
        super().__init__(objectName=name)
        self.setAttribute(Qt.WA_Hover)
        self.setCursor(Qt.PointingHandCursor)
        self.glow = shadow(self, 14, 2)

    def lift(self, up):
        for prop, end in ((b"blurRadius", 30.0 if up else 14.0), (b"yOffset", 7.0 if up else 2.0)):
            animation = QPropertyAnimation(self.glow, prop, self)
            animation.setDuration(160)
            animation.setEndValue(end)
            animation.start(QPropertyAnimation.DeleteWhenStopped)

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.isEnabled():   # a greyed-out (coming soon) card stays flat
            self.lift(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.lift(False)

    def setEnabled(self, enabled):
        super().setEnabled(enabled)
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class HomeTool(QWidget):
    title = "Home"

    # One compact card per tool (click anywhere on it to open the tool): key, name, summary, icon, colour, its features.
    TOOLS = [
        ("review", "Review & Takeoff", "Mark up, measure and organise a drawing set.", *TOOL_STYLE["review"],
         ["Quantity takeoff & measurements", "Dynamic Fill", "Custom Tool Chest", "OCR & sheet index"]
         + (["Batch Link"] if BATCH_LINK else []) + ["Batch Slip Sheet"]
         + (["Collaborative review"] if COLLABORATION else [])),
        ("overlay", "Overlay Pages", "Stack two revisions and see exactly what changed.", *TOOL_STYLE["overlay"],
         ["Red / blue overlay", "Sheet matching by drawing number", "Layer show, fade and colour", "Automatic or manual alignment"]),
        ("markup", "Markup Comparison", "Verify client comments against the updated set.", *TOOL_STYLE["markup"],
         ["Comment verification", "Side-by-side or Split line view", "Correct a reading, override a verdict", "Annotated PDF, Excel, PDF, CSV reports"]),
    ]

    # All PDF Tools: one card each, after the three tool cards; each opens its tool screen (pdf_tools.py, the same screen as the
    # All PDF Tools ribbon tab). key, name, summary, icon, colour (widgets.TOOL_STYLE), features, group (its All PDF Tools ribbon panel).
    PDF_TOOLS = [
        ("merge", "Merge PDF", "Join several PDFs into one, in the order you choose.", *TOOL_STYLE["merge"],
         ["Add or drop PDFs, see page counts", "Drag to reorder, remove files", "One bookmark per merged file"]),
        ("split", "Split PDF", "Turn one PDF into several smaller PDFs.", *TOOL_STYLE["split"],
         ["Every page as its own PDF", "A new PDF every N pages", "Custom ranges, one PDF per range"]),
        ("remove", "Remove Pages", "Save a copy without the pages you pick.", *TOOL_STYLE["remove"],
         ["Page thumbnails, click to mark", "Or type pages and ranges", "At least one page always stays"]),
        ("crop", "Crop PDF", "Keep a box of the page on some or all pages.", *TOOL_STYLE["crop"],
         ["Drag a box on the page preview", "Or type the margins in mm", "This page, all pages or a list"]),
        ("extract", "Extract Pages", "Copy chosen pages into a new PDF.", *TOOL_STYLE["extract"],
         ["Pick pages or ranges", "Original page order kept", "Full quality, nothing re-rendered"]),
        ("organize", "Organize Pages", "Rearrange and edit pages in one workspace.", *TOOL_STYLE["organize"],
         ["Drag thumbnails to reorder", "Rotate, duplicate, insert, replace", "Crop, extract, remove; save once"]),
        ("compress", "Compress PDF", "Make a PDF smaller for e-mail and upload.", *TOOL_STYLE["compress"],
         ["Three levels, from best quality to smallest", "Shrinks big pictures, keeps vectors", "Shows the size before and after"], "OPTIMIZE PDF"),
        ("ocr", "OCR PDF", "Make scanned pages searchable.", *TOOL_STYLE["ocr"],
         ["Same OCR as Review & Takeoff", "Invisible text layer, look unchanged", "Pages with real text are skipped"], "OPTIMIZE PDF"),
        ("jpg", "PDF to JPG", "Save pages as JPG pictures.", *TOOL_STYLE["jpg"],
         ["72, 150 or 300 dpi", "All pages or the ones you pick", "One JPG file per page"], "CONVERT FROM PDF"),
        ("word", "PDF to Word", "Turn a PDF into an editable Word document.", *TOOL_STYLE["word"],
         ["Text with fonts, sizes and colours", "Tables and pictures kept", "Or an exact picture of each page"], "CONVERT FROM PDF"),
        ("ppt", "PDF to PowerPoint", "One slide per page, exactly as in the PDF.", *TOOL_STYLE["ppt"],
         ["Slide size follows the page", "Page text in the slide notes", "Choose the picture sharpness"], "CONVERT FROM PDF"),
        ("excel", "PDF to Excel", "Pull the tables out into a workbook.", *TOOL_STYLE["excel"],
         ["One sheet per table found", "Numbers become real numbers", "Other text on a Text sheet"], "CONVERT FROM PDF"),
    ]
    PDF_TOOLS = [entry if len(entry) == 7 else (*entry, "ORGANIZE PDF") for entry in PDF_TOOLS]   # the first six are Organize
    # Greyed out on the Home page and the All PDF Tools tab until they are ready (user, 9 December 2026); their screens in
    # pdf_tools.py are kept. Empty this set to bring them back.
    COMING_SOON = {"word", "ppt", "excel"}
    SOON_GREY = "#868e96"

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        body = QWidget(objectName="HomeBody")
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(40, 44, 40, 28)
        layout.setSpacing(8)

        layout.addWidget(QLabel("Review, compare and transform PDFs, all in one workspace", objectName="Hero", alignment=Qt.AlignHCenter))
        layout.addWidget(QLabel("Click a tool to open it. Reopen earlier work from Recent work on the File tab.",
                                objectName="Muted", alignment=Qt.AlignHCenter))
        layout.addSpacing(22)
        # One grid of equal cards, three per row: the three tools, then each PDF tool (no separate section title).
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(18)
        self.cards, self.tool_cards = [], {}
        entries = [((*e, None), False) for e in self.TOOLS] + [(e, True) for e in self.PDF_TOOLS]
        for index, ((key, name, summary, icon_name, colour, features, group), is_pdf_tool) in enumerate(entries):
            soon = key in self.COMING_SOON
            colour = self.SOON_GREY if soon else colour
            card = ClickCard("ToolCard")
            card.setFixedWidth(290)
            card.setToolTip(f"<b>{name}</b><br>{summary}<br><i>{'Coming soon: not available in this version yet' if soon else 'Click to open'}</i>")
            self.cards.append(card)
            column = QVBoxLayout(card)
            column.setContentsMargins(20, 20, 20, 18)
            column.setSpacing(6)
            top = QHBoxLayout()
            top.addWidget(badge(icon_name, colour))
            top.addStretch(1)   # no group tag on the card (the group shows on the All PDF Tools ribbon tab)
            if soon:
                top.addWidget(QLabel("COMING SOON", objectName="SoonTag"), 0, Qt.AlignTop)
                card.setEnabled(False)   # grey, arrow cursor, no click (ClickCard.setEnabled / mouseReleaseEvent)
            column.addLayout(top)
            column.addSpacing(6)
            column.addWidget(QLabel(name, objectName="CardTitle"))
            column.addWidget(QLabel(summary, objectName="Muted", wordWrap=True))
            column.addSpacing(6)
            for feature in features:
                column.addWidget(QLabel(f"<span style='color:{colour}'>&#9679;</span>&nbsp;&nbsp;{feature}", objectName="FeatureName"))
            column.addStretch(1)
            if is_pdf_tool:
                card.clicked.connect(lambda k=key: self.open_pdf_tool(k))
                self.tool_cards[key] = card
            else:
                card.clicked.connect(lambda k=key: shell.switch(k))
            grid.addWidget(card, index // 3, index % 3)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addLayout(grid)
        row.addStretch(1)
        layout.addLayout(row)
        if self.COMING_SOON:
            layout.addSpacing(26)
            layout.addWidget(QLabel("<span style='font-size:12pt; font-weight:650'>More tools are coming soon…</span><br>"
                                    "PDF to Word, PDF to PowerPoint and PDF to Excel are being finished and will be ready in a coming "
                                    "update, with more PDF tools after them.", objectName="Muted", alignment=Qt.AlignHCenter))
        layout.addStretch(1)
        self.theme_changed()

    def open_pdf_tool(self, key):
        self.shell.open_pdf_tool(key)

    def theme_changed(self):
        for card in self.cards:
            card.glow.setColor(QColor(colours()["shadow"]))

    def go(self, target, open_file=False):
        tool_key, tab, panel, arm = target
        self.shell.switch(tool_key)
        if tool_key != "review":
            return  # Overlay / Comparison show their own start dialog or workspace
        tool = self.shell.tools[tool_key]
        if tool_key == "review":
            if panel is not None:
                tool.side_tabs.setCurrentIndex(panel)
            if not tool.job and (open_file or tab != "Home" or panel is not None):
                tool.open_file()
            elif arm and tool.job:
                tool.set_tool(arm)
        self.shell.ribbon.select(tab)

    def build_ribbon(self, ribbon):
        return []

    def command(self, name):
        if name == "open":
            self.go(("review", "Review & Takeoff", None, None), open_file=True)

    def enabled(self, name):
        return name == "open"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("SKETS Studio", "Trace PDF")
        engine.line_weights = self.settings.value("line_weights", True, type=bool)   # View › Line weights (Ctrl+5)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(ROOT / "Installer" / "TracePDF.ico")) if (ROOT / "Installer" / "TracePDF.ico").exists()
                           else QIcon(str(ROOT / "TracePDF.ico")))
        self.setAcceptDrops(True)
        self.resize(1500, 950)

        # Title strip: brand, quick access bar (always visible on every ribbon tab), document name.
        header = QFrame(objectName="AppHeader")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(0, 2, 10, 2)
        header_row.setSpacing(2)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(20, 20))
        logo.setContentsMargins(10, 0, 0, 0)
        header_row.addWidget(logo)
        brand = QLabel(APP_NAME, objectName="Brand")   # a name only: the Home tab opens the Home page (no click action)
        header_row.addWidget(brand)
        self.actions = {}

        def act(name, text, icon_name, shortcut=None, checkable=False):
            action = make_action(self, text, icon_name, shortcut, checkable=checkable, triggered=lambda: self.dispatch(name))
            self.addAction(action)
            self.actions[name] = action
            return action
        quick = [("open", "Open PDF", "open", "Ctrl+O", False), None, ("select", "Select", "select", "V", True), ("pan", "Hand", "pan", "H", True), None,
                 ("undo", "Undo", "undo", "Ctrl+Z", False), ("redo", "Redo", "redo", "Ctrl+Y", False), None,
                 ("copy", "Copy", "copy", "Ctrl+C", False), ("paste", "Paste", "paste", "Ctrl+V", False), ("delete", "Delete", "delete", None, False), None,
                 ("fit", "Fit page", "fit", "F", False), ("zoomout", "Zoom out", "zoomout", "-", False), ("zoomin", "Zoom in", "zoomin", "+", False),
                 # page view controls (user, 18 Dec 2026): Actual size, Fit width, the zoom box and the four page layouts
                 ("actualsize", "Actual size", "actualsize", "Ctrl+0", False), ("fitwidth", "Fit width", "fitwidth", "Shift+F", False),
                 # the sheet and the markups round it (21 Dec 2026), as Bluebeam shows a page with reference pictures outside it
                 ("fitall", "Fit workspace", "fitall", "Ctrl+Shift+F", False),
                 "zoombox", None] + [("layout_" + mode, text, "layout_" + mode, None, True) for mode, text in LAYOUTS.items()] + [None,
                 # the PDF's own line widths on / off (user, 22 Dec 2026, "similar to other PDF viewers"), every page view
                 ("lineweights", "Line weights", "lineweight", "Ctrl+5", True), None,
                 ("find", "Find text", "find", "Ctrl+F", False),   # every PDF on screen (user, 10 December 2026): find.FindBar
                 ("refresh", "Refresh", "refresh", "F5", False)]   # every tool (user, 8 December 2026): MainWindow.refresh
        self.quick_buttons = {}
        for entry in quick:
            if entry is None:
                line = QFrame(objectName="QuickSep")
                line.setFixedSize(1, 18)
                header_row.addWidget(line)
                continue
            if entry == "zoombox":   # the zoom of the page on screen; type a percentage and press Enter, or pick one
                self.zoom_box = QComboBox(objectName="ZoomBox", editable=True)
                self.zoom_box.setInsertPolicy(QComboBox.NoInsert)
                self.zoom_box.addItems([f"{v}%" for v in (10, 25, 50, 75, 100, 125, 150, 200, 300, 400, 800, 1600, 2400)])
                self.zoom_box.setValidator(QRegularExpressionValidator(QRegularExpression(r"\s*\d{1,4}(\.\d*)?\s*%?\s*"), self.zoom_box))
                self.zoom_box.setFixedWidth(84)
                self.zoom_box.setToolTip(tooltip("Zoom", "Type a percentage and press Enter, or pick one (100 % = Actual size)"))
                self.zoom_box.activated.connect(lambda _i: self.apply_zoom())
                self.zoom_box.lineEdit().returnPressed.connect(self.apply_zoom)
                header_row.addWidget(self.zoom_box)
                continue
            name, text, icon_name, shortcut, checkable = entry
            action = act(name, text, icon_name, shortcut, checkable)
            button = QToolButton(objectName="Quick", checkable=checkable, autoRaise=True)
            button.setIcon(icon(icon_name, None, 18))   # the icon's own colour (theme ink for Select / Hand), see toggle_theme
            button.setProperty("icon_name", icon_name)
            button.setIconSize(QSize(18, 18))
            button.setToolTip(action.toolTip())
            button.clicked.connect(lambda _=False, a=action: a.trigger())
            header_row.addWidget(button)
            self.quick_buttons[name] = button
        self.actions["select"].setShortcutContext(Qt.WindowShortcut)
        header_row.addStretch(1)
        self.document = QLabel(objectName="DocName")
        header_row.addWidget(self.document)

        self.ribbon = Ribbon()
        # File tab (first, as in Revit): New, Open, Save, Save As, Export, Print, Close, plus Crop pages and Merge PDFs.
        # Save / Save As / Print / Close go to the tool on screen, like Undo; the tool says when each is available.
        for entry in (("save", "Save", "save", "Ctrl+S"), ("saveas", "Save As", "saveas", "Ctrl+Shift+S"),
                      ("print", "Print", "print", "Ctrl+P"), ("close", "Close", "close", "Ctrl+W")):
            act(*entry)
        self.actions["save"].setToolTip(tooltip("Save", "Save the markups into the PDF you opened (same file and name)", "Ctrl+S"))
        self.actions["saveas"].setToolTip(tooltip("Save As", "Save the open PDF under a new name", "Ctrl+Shift+S"))
        file_page = self.ribbon.page("File")
        file_page.group("File", [
            make_action(self, "New", "new", tip="Start a review, an overlay or a markup comparison", triggered=lambda: self.popup(self.new_entries())),
            make_action(self, "Open", "open", tip="Open a PDF in Review & Takeoff (Ctrl+O)", triggered=lambda: self.dispatch("open")),
            self.actions["save"], self.actions["saveas"]])
        file_page.group("Output", [make_action(self, "Export", "export", tip="Export the open document",
                                               triggered=lambda: self.popup(getattr(self.current(), "export_entries", list)())),
                                   self.actions["print"]])
        # Crop and Merge moved to their own Home page cards (pdf_tools.py); crop_pages / merge_pdfs below are kept.
        file_page.group("Document", [self.actions["close"]])
        self.ribbon.page("Home")   # Home shows the tools page only: no ribbon groups (the panel area is hidden, see ribbon_changed)
        # All PDF Tools tab: one panel per group; every button opens the same tool screen as its Home page card (open_pdf_tool).
        # The button of the tool on screen stays highlighted (checked).
        tools_page = self.ribbon.page("All PDF Tools")
        self.pdf_actions = {}
        for key, name, summary, icon_name, colour, _f, group in HomeTool.PDF_TOOLS:
            self.pdf_actions[key] = make_action(self, name, icon_name, tip=summary, colour=colour, checkable=True,
                                                triggered=lambda _=False, k=key: self.open_pdf_tool(k))
            if key in HomeTool.COMING_SOON:   # greyed out (Qt draws a grey icon), the tip says why
                self.pdf_actions[key].setEnabled(False)
                self.pdf_actions[key].setToolTip(tooltip(name, "Coming soon: not available in this version yet"))
        for group in ("ORGANIZE PDF", "OPTIMIZE PDF", "CONVERT FROM PDF"):
            tools_page.group(group, [self.pdf_actions[e[0]] for e in HomeTool.PDF_TOOLS if e[6] == group])
        self.guide_action = make_action(self, "Tool guide", "pages", tip="Everything this tool can do, and how to use each feature", triggered=self.show_guide)
        self.keys_action = make_action(self, "Keyboard shortcuts", "keys", "F1", triggered=self.show_shortcuts)
        self.addAction(self.keys_action)
        from .find import FindBar   # Ctrl+F (the Find text quick button): every PDF on screen (10 Dec 2026); not F3, which is Snap
        self.find_bar = FindBar(self)
        # Recent work: a drop-down of the last jobs (drawings, overlays, comparisons); choosing one reopens it as it was left.
        self.recent_action = make_action(self, "Recent work", "recent", tip="Reopen a drawing, overlay or comparison you worked on")
        self.recent_menu = QMenu(self)
        self.recent_menu.aboutToShow.connect(self.fill_recent)
        self.recent_button = QToolButton(popupMode=QToolButton.InstantPopup, autoRaise=True, objectName="MenuButton")
        self.recent_button.setDefaultAction(self.recent_action)
        self.recent_button.setMenu(self.recent_menu)
        self.recent_button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.recent_button.setIconSize(QSize(24, 24))
        self.recent_button.setMinimumWidth(48)
        # Start group (Open PDF, Recent work) lives on the File tab, right after the File group
        start = file_page.group("Start", [make_action(self, "Open PDF", "open", tip="Open a drawing in Review & Takeoff (Ctrl+O)",
                                                      triggered=lambda: self.dispatch("open")), self.recent_button])
        file_page.row.removeWidget(start)
        file_page.row.insertWidget(1, start)

        from .review import ReviewTool
        from .overlay_tool import OverlayTool
        from .markup_tool import MarkupTool
        self.stack = QStackedWidget()
        self.tools, self.tool_tabs_for = {}, {}
        for key, cls in (("home", HomeTool), ("review", ReviewTool), ("overlay", OverlayTool), ("markup", MarkupTool)):
            tool = cls(self)
            self.tools[key] = tool
            self.tool_tabs_for[key] = tool.build_ribbon(self.ribbon)
            self.stack.addWidget(tool)
            for canvas in tool.findChildren(PdfCanvas):   # the zoom box follows every zoom of the page on screen
                canvas.zoomed.connect(lambda _s, c=canvas: self.show_zoom(c))
        view = self.ribbon.page("View")
        theme = make_action(self, "Theme", "theme", tip="Switch between the light and the dark theme (remembered)", triggered=self.toggle_theme)
        self.panel_actions = {}
        for key, text, icon_name, shortcut in (("left", "Left panel", "pages", "Ctrl+1"), ("right", "Right panel", "props", "Ctrl+2"),
                                               ("bottom", "Bottom panel", "list", "Ctrl+3")):
            action = make_action(self, text, icon_name, shortcut, checkable=True, triggered=lambda on, k=key: self.toggle_panel(k, on))
            action.setChecked(True)
            self.addAction(action)
            self.panel_actions[key] = action
        view.group("Drawing", [self.actions["lineweights"]])   # Line weights, Ctrl+5 (22 Dec 2026); also on the top bar
        view.group("Panels", list(self.panel_actions.values()))
        self.preview_action = make_action(self, "Preview before saving", "preview", checkable=True, triggered=preview.set_enabled,
                                          tip="Show each result in a Preview window before it is saved, in every tool (remembered)")
        self.preview_action.setChecked(preview.enabled())
        preview.menu_action = self.preview_action   # the tick in the Preview window keeps this button in step
        view.group("Workspace", [self.guide_action, self.keys_action, theme, self.preview_action])
        # Every tab is always on the ribbon (order set below).
        # Home | File | All PDF Tools | Review & Takeoff | Overlay Pages | Markup Comparison | View
        self.ribbon.tab_icons = {"Home": ("home", None), "File": ("open", None), "All PDF Tools": ("pdf", None), "View": ("pages", None)}
        self.ribbon.tab_icons.update({name: TOOL_STYLE[key] for key in ("review", "overlay", "markup") for name in self.tool_tabs_for[key]})
        self.ribbon.show_tabs(["Home", "File", "All PDF Tools"] + [name for key in ("review", "overlay", "markup") for name in self.tool_tabs_for[key]] + ["View"])
        self.ribbon_tool = {name: key for key in ("review", "overlay", "markup") for name in self.tool_tabs_for[key]}
        self.tab_of = {key: name for name, key in self.ribbon_tool.items()}
        self.tab_of["home"] = "Home"   # the Home tab (and the app name) opens the Home tools page; View only shows its buttons
        self.ribbon.tabs.currentChanged.connect(self.ribbon_changed)
        self.ribbon.page("View")

        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(header)
        column.addWidget(self.ribbon)
        column.addWidget(self.find_bar)   # hidden until Ctrl+F
        column.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.status_message = QLabel()
        self._status_widgets = []
        fill_tips(self)
        self.switch("home")

    # ---- tools ----
    def current(self):
        return self.stack.currentWidget()

    def open_pdf_tool(self, key):
        """Shows the PDF tool's own screen (made the first time it is opened); the All PDF Tools tab stays selected."""
        if key in HomeTool.COMING_SOON:   # every way in (card, ribbon button) ends here
            return
        page_key = f"pdf:{key}"
        if page_key not in self.tools:
            from .pdf_tools import TOOLS
            self.tools[page_key] = TOOLS[key](self)
            self.stack.addWidget(self.tools[page_key])
            self.tab_of[page_key] = "All PDF Tools"
            fill_tips(self.tools[page_key])
        self.switch(page_key)

    def ribbon_changed(self, index):
        """A tool tab opens that tool; Home opens the Home tools page (and hides the ribbon panels); File and View keep the screen."""
        if not 0 <= index < len(self.ribbon.shown):
            return
        name = self.ribbon.shown[index]
        self.ribbon.pages.setVisible(name != "Home")   # Home: the tools page only, no ribbon panels
        if getattr(self, "_syncing", False):
            return
        if name == "Home":
            if self.stack.currentWidget() is not self.tools["home"]:
                self.switch("home")
            return
        key = self.ribbon_tool.get(name)
        if key and self.stack.currentWidget() is not self.tools[key]:
            self.switch(key)

    def switch(self, key, reveal=False):
        """Shows a tool. Overlay / Markup with nothing open show their start screen (two PDFs, Compare)."""
        tool = self.tools[key]
        self.stack.setCurrentWidget(tool)
        for name, action in getattr(self, "pdf_actions", {}).items():
            action.setChecked(key == f"pdf:{name}")
        if hasattr(tool, "canvas"):
            tool.canvas.setFocus()  # the tool's keyboard shortcuts need focus inside it
        self._select_ribbon(self.tab_of[key])
        bar = self.statusBar()
        for widget in self._status_widgets:
            bar.removeWidget(widget)
        self._status_widgets = list(getattr(tool, "status_widgets", [])) + [self.status_message]
        for widget in getattr(tool, "status_widgets", []):
            bar.addWidget(widget)
            widget.show()
        bar.addWidget(self.status_message, 1)
        for widget in getattr(tool, "status_right", []):
            bar.addPermanentWidget(widget)
            widget.show()
            self._status_widgets.append(widget)
        self.set_document(getattr(tool, "document_name", ""))
        self.find_bar.tool_changed()
        self.sync_panels()
        self.update_actions()

    def _current_key(self):
        return next((k for k, t in self.tools.items() if t is self.stack.currentWidget()), "home")

    def title_bar(self, dark):
        try:
            import ctypes
            value = ctypes.c_int(1 if dark else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError):
            pass  # not Windows, or an older build: the system title bar stays as it is

    def showEvent(self, event):
        super().showEvent(event)
        self.title_bar(current_theme["name"] == "dark")

    def closeEvent(self, event):
        """Organize Pages keeps its edits in memory until Save PDF…; ask before closing would lose them. 17 Dec 2026: a
        drawing whose PDF does not have its latest changes yet asks Save / Don't Save / Cancel (ask_unsaved)."""
        if getattr(self, "_saved_close", False):   # the drawings were just saved: close without asking again
            super().closeEvent(event)
            return
        organize = self.tools.get("pdf:organize")
        if organize is not None and organize.unsaved():
            self.switch("pdf:organize")
            if QMessageBox.question(self, APP_NAME, "Organize Pages has changes that are not saved yet.\n\n"
                                    "Close anyway and lose them?") != QMessageBox.Yes:
                event.ignore()
                return
        if not self.ask_unsaved():
            event.ignore()
            return
        super().closeEvent(event)

    def ask_unsaved(self):
        """True when the window may close now. Save writes each changed drawing into its own PDF (in place, no copy) and
        then closes the window; a save that fails shows its error and keeps the window, the PDF and the edits open."""
        review = self.tools.get("review")
        jobs = review.unsaved_drawings() if review is not None else []
        if not jobs:
            return True
        names = "\n".join(f"  •  {job['name']}" for job in jobs[:8]) + (f"\n  …and {len(jobs) - 8} more" if len(jobs) > 8 else "")
        box = QMessageBox(QMessageBox.Warning, APP_NAME, f"Save changes to {'this PDF' if len(jobs) == 1 else 'these PDFs'} "
                          f"before closing?\n\n{names}", QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        box.setInformativeText("Save writes the changes into the original PDF. Don't Save closes without them; the "
                               "PDF stays as it is on disk.")
        box.button(QMessageBox.Discard).setText("Don't Save")
        box.setDefaultButton(QMessageBox.Save)
        box.setEscapeButton(QMessageBox.Cancel)
        self.switch("review")
        answer = box.exec()
        box.deleteLater()
        if answer == QMessageBox.Discard:
            return True
        if answer != QMessageBox.Save:
            return False

        def saved(ok):
            if ok:
                self._saved_close = True
                self.close()
        review.save_drawings(jobs, saved)
        return False

    def toggle_panel(self, key, on):
        widget = getattr(self.current(), "panels", dict)().get(key)
        if widget is not None:
            widget.setVisible(on)
            self.settings.setValue(f"panel/{type(self.current()).__name__}/{key}", on)

    def sync_panels(self):
        panels = getattr(self.current(), "panels", dict)()
        for key, action in self.panel_actions.items():
            widget = panels.get(key)
            action.setEnabled(widget is not None)
            if widget is not None:
                on = self.settings.value(f"panel/{type(self.current()).__name__}/{key}", True, type=bool)
                widget.setVisible(on)
                action.setChecked(on)

    def _select_ribbon(self, name):
        self._syncing = True
        self.ribbon.select(name)
        self._syncing = False

    def reveal(self, key):
        """Show a tool even if it would normally ask for its start dialog (it has just opened a job)."""
        self.switch(key, reveal=True)

    def set_document(self, text):
        self.current().document_name = text
        self.document.setText(text)
        self.setWindowTitle(f"{text} — {APP_NAME}" if text else APP_NAME)

    def ribbon_select(self, name):
        self.ribbon.select(name)

    def dispatch(self, name):
        tool = self.current()
        if name == "refresh":
            self.refresh()
        elif name == "find":
            self.find_bar.open()
        elif name == "lineweights":
            self.set_line_weights(self.actions["lineweights"].isChecked())
        elif name in ("actualsize", "fitwidth", "fitall"):
            if self.view_canvas() and tool.enabled("zoomin"):
                {"actualsize": lambda: self.view_canvas().zoom_to(1.0), "fitwidth": self.view_canvas().fit_width,
                 "fitall": self.view_canvas().fit_all}[name]()
        elif hasattr(tool, "command") and tool.enabled(name):
            tool.command(name)
        self.update_actions()

    def view_canvas(self):
        """The page view the zoom controls act on: the tool's canvas (Markup Comparison: the one the others follow)."""
        tool = self.current()
        canvases = tool.canvases() if hasattr(tool, "canvases") else [getattr(tool, "canvas", None)]
        return canvases[0] if canvases and isinstance(canvases[0], PdfCanvas) else None

    def show_zoom(self, canvas=None):
        """Keep the zoom box in step with the page on screen (every zoom, fit, tool or tab change)."""
        view = self.view_canvas()
        if canvas is None or canvas is view:
            on = view is not None and self.zoom_box.isEnabled() and not view.page_rect.isEmpty()
            self.zoom_box.setEditText(f"{view.scale_factor() * 100:.0f}%" if on else "")

    def apply_zoom(self):
        match = re.search(r"\d+(\.\d+)?", self.zoom_box.currentText())
        view = self.view_canvas()
        if match and view and self.zoom_box.isEnabled():
            view.zoom_to(float(match.group()) / 100)
            view.setFocus()
        self.show_zoom()

    def refresh(self):
        """Top bar Refresh, F5 (user, 8 December 2026: a comparison hung at 16 %; "for every tool"). First the PDF worker is
        restarted: every tool renders and reads PDFs through that one worker, and a task stuck in it holds up all the others.
        The task waiting on it is retried on a fresh worker (isolated.call). Then the tool on screen gets refresh_tool():
        Overlay and Markup Comparison start again a run that is gone, the PDF tools redraw their thumbnails, and it returns a
        status message, or None for the default: render every page picture (PdfCanvas) and thumbnail strip (PageStrip) again."""
        from app.core import isolated
        from .canvas import PdfCanvas
        from .widgets import PageStrip
        tool = self.current()
        ended = isolated.restart_worker()
        message = getattr(tool, "refresh_tool", lambda: None)()
        if message is None:
            for canvas in tool.findChildren(PdfCanvas):
                canvas.reload()
            for strip in tool.findChildren(PageStrip):
                strip.reload()
        self.status_message.setText(message or ("PDF engine restarted, pages" if ended else "Pages") + " drawn again (Refresh).")

    def set_line_weights(self, on):
        """View › Line weights, Ctrl+5 (user, 22 Dec 2026): on = the PDF's own line widths, off = every line of the drawing
        1 px wide. Remembered (QSettings line_weights). Every page view of every tool is drawn again at once at the same
        zoom; markups keep their own widths, and Print / Export / thumbnails always use the real widths."""
        engine.line_weights = bool(on)
        self.settings.setValue("line_weights", bool(on))
        for canvas in self.findChildren(PdfCanvas):
            canvas.redraw()
        self.status_message.setText("Line weights shown: the PDF's own line widths (Ctrl+5)." if on else
                                    "Line weights off: every line drawn thin (Ctrl+5 shows them again).")
        self.update_actions()

    def update_actions(self):
        tool = self.current()
        for name, action in self.actions.items():
            action.setEnabled(name in ("refresh", "find", "lineweights") or bool(hasattr(tool, "enabled") and tool.enabled(name)))
        self.actions["lineweights"].setChecked(engine.line_weights)
        checked = getattr(tool, "checked_tool", lambda: None)()
        self.actions["select"].setChecked(checked == "select")
        self.actions["pan"].setChecked(checked == "pan")
        zooms = bool(self.view_canvas() and hasattr(tool, "enabled") and tool.enabled("zoomin"))
        for name in ("actualsize", "fitwidth", "fitall"):
            self.actions[name].setEnabled(zooms)
        for mode in LAYOUTS:   # Review & Takeoff only; the layout in use stays pressed in
            self.actions["layout_" + mode].setEnabled(zooms and hasattr(tool, "set_layout"))
            self.actions["layout_" + mode].setChecked(getattr(tool, "page_layout", None) == mode)
        self.zoom_box.setEnabled(zooms)
        self.show_zoom()
        for name, button in self.quick_buttons.items():
            button.setEnabled(self.actions[name].isEnabled())
            if button.isCheckable():
                button.setChecked(self.actions[name].isChecked())

    def open_job(self, tool, job_id):
        job = engine.get_job(job_id)
        if not job:
            QMessageBox.warning(self, APP_NAME, "That job is no longer on this computer.")
            return
        key = {"takeoff": "review", "overlay": "overlay", "markup": "markup"}.get(tool, "markup")
        if key == "review":
            self.switch(key)
        self.tools[key].open_job(job)   # Overlay / Comparison reveal themselves once the job is ready

    def fill_recent(self):
        self.recent_menu.clear()
        jobs = engine.recent_jobs(15)
        if not jobs:
            self.recent_menu.addAction("No recent work yet: open a PDF or start a comparison").setEnabled(False)
        icons = {"takeoff": "area", "overlay": "layers", "markup": "compare"}
        for job in jobs:
            when = time.strftime("%d %b %Y  %H:%M", time.localtime(job["updated"])) if job["updated"] else ""
            text = f"{job['name'].replace('&', '&&')}	{TOOL_NAMES.get(job['tool'], job['tool']).replace('&', '&&')}   {when}"
            self.recent_menu.addAction(icon(icons.get(job["tool"], "pdf"), None, 18), text,
                                       lambda j=job: self.open_job(j["tool"], j["id"]))

    # ---- File tab ----
    def popup(self, entries):
        menu = QMenu(self)
        for text, function in entries:
            menu.addAction(text, function)
        if not entries:
            menu.addAction("Nothing to export here: open a drawing or a comparison first").setEnabled(False)
        menu.exec(QCursor.pos())
        menu.deleteLater()   # menus and dialogs below used to stay in memory until the app closed (9 Dec 2026)

    def new_entries(self):
        def review():
            self.switch("review")
            self.tools["review"].open_file()
        return [("Review a PDF (Review && Takeoff)…", review),
                ("Overlay comparison of two revisions…", self.tools["overlay"].new_comparison),
                ("Markup comparison (client comments)…", self.tools["markup"].new_comparison)]

    def crop_pages(self):
        self.switch("review")
        self.tools["review"].crop_pages()

    def merge_pdfs(self):
        from .review_extras import MergeDialog
        dialog = MergeDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def busy(self, message):
        self.status_message.setText(message)
        if bool(message) != getattr(self, "_wait_cursor", False):   # one wait cursor at most (9 Dec 2026): a second
            self._wait_cursor = bool(message)                         # message before "" used to leave it stuck for good
            QApplication.setOverrideCursor(Qt.WaitCursor) if message else QApplication.restoreOverrideCursor()

    # ---- window behaviour ----
    def toggle_theme(self):
        name = "dark" if current_theme["name"] == "light" else "light"
        self.settings.setValue("theme", name)
        apply_theme(QApplication.instance(), name)
        self.title_bar(name == "dark")
        from PySide6.QtGui import QColor
        from .canvas import PdfCanvas
        from .widgets import colours
        for canvas in self.findChildren(PdfCanvas):
            canvas.setBackgroundBrush(QColor(colours()["canvas"]))
        refresh_icons(self.findChildren(type(self.actions["open"])))
        for button in self.quick_buttons.values():
            button.setIcon(icon(button.property("icon_name"), None, 18))
        for tool in self.tools.values():
            getattr(tool, "theme_changed", lambda: None)()

    def show_shortcuts(self):
        from .help import ShortcutsDialog
        dialog = ShortcutsDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def show_guide(self):
        from .help import GuideDialog
        dialog = GuideDialog(self, self.show_shortcuts)
        dialog.exec()
        dialog.deleteLater()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls()]
        tool = self.current()
        if not hasattr(tool, "open_paths") or tool is self.tools["home"]:
            self.switch("review")
            tool = self.tools["review"]
        tool.open_paths(paths)

    def open_file_argument(self, path):
        self.switch("review")
        self.tools["review"].open_path(path)
        self.showNormal()
        self.raise_()
        self.activateWindow()


SESSION_FILE = ROOT / "run" / "trace_pdf.pid"   # the running window's pid; launcher.py stop (the uninstaller) reads it too


def session_start():
    """Mark this window as running. A file left from last time means that window did not close normally (a crash, a
    power cut, ended in Task Manager): returns True then."""
    left = SESSION_FILE.exists()
    try:
        SESSION_FILE.parent.mkdir(exist_ok=True)
        SESSION_FILE.write_text(str(os.getpid()))
    except OSError:
        pass
    return left


def session_end():
    try:
        if SESSION_FILE.read_text().strip() == str(os.getpid()):
            SESSION_FILE.unlink()
    except OSError:
        pass


def offer_recovery(window):
    """9 Dec 2026: after an unexpected close, say that the work is kept and offer to reopen the last one."""
    jobs = engine.recent_jobs(1)
    box = QMessageBox(QMessageBox.Information, APP_NAME, "Trace PDF closed unexpectedly last time.", parent=window)
    box.setInformativeText("Your work is safe up to your last change: Review & Takeoff saves every markup as you make it, and "
                           "Overlay Pages and Markup Comparison results are kept. You can open any of them from File › Recent work.")
    reopen = None
    if jobs:
        name = jobs[0]["name"] if len(jobs[0]["name"]) <= 40 else jobs[0]["name"][:38] + "…"
        reopen = box.addButton(f"Reopen {name}", QMessageBox.AcceptRole)
    box.addButton("Close" if jobs else "OK", QMessageBox.RejectRole)
    box.exec()
    if reopen is not None and box.clickedButton() is reopen:
        window.open_job(jobs[0]["tool"], jobs[0]["id"])


_crash_file = None   # kept open: faulthandler writes into it if this process dies natively


def main(argv=None):
    global _crash_file
    argv = argv if argv is not None else sys.argv
    files = [a for a in argv[1:] if a.lower().endswith(".pdf")]
    from app.core.isolated import apply_cpu_mask, crash_log
    apply_cpu_mask()  # also when run from source (python -m desktop); harmless when the launcher already did it
    _crash_file = crash_log("Trace PDF window")
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("SKETS Studio")

    # Single instance: a second launch hands its PDF to the running window and exits.
    socket = QLocalSocket()
    socket.connectToServer(APP_KEY)
    if socket.waitForConnected(300):
        socket.write(("\n".join(files) or "\n").encode())
        socket.waitForBytesWritten(1000)
        return 0
    QLocalServer.removeServer(APP_KEY)
    server = QLocalServer()
    server.listen(APP_KEY)
    closed_unexpectedly = session_start()   # this copy is the running window from here on
    app.aboutToQuit.connect(session_end)    # also sent when Windows shuts down with the app open (exec() never returns then)

    apply_theme(app, initial_theme(QSettings("SKETS Studio", "Trace PDF")))   # dark on a first run; a saved choice is kept
    window = MainWindow()

    def incoming():
        connection = server.nextPendingConnection()
        if connection is None:
            return
        connection.waitForReadyRead(1000)
        connection.deleteLater()   # one per second launch; it used to stay in memory for the whole session
        for path in bytes(connection.readAll()).decode(errors="replace").splitlines():
            if path.strip():
                window.open_file_argument(path.strip())
        window.showNormal()
        window.raise_()
        window.activateWindow()
    server.newConnection.connect(incoming)
    window.showMaximized()
    for path in files:
        QTimer.singleShot(200, lambda p=path: window.open_file_argument(p))
    if closed_unexpectedly and not files:
        QTimer.singleShot(600, lambda: offer_recovery(window))
    code = app.exec()
    from app.core import isolated
    isolated.shutdown()   # the window is closed: stop the PDF worker instead of waiting for it
    isolated.leave(code)  # at once, with no clean-up code run: closing used to crash in PySide's (9 Dec 2026)
