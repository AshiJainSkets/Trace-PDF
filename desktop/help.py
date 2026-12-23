"""Tool guide and keyboard-shortcut dialogs (View tab, F1)."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from . import BATCH_LINK, COLLABORATION
from .widgets import colours, icon

APP_NAME = "Skets Trace PDF"

SHORTCUTS = [
    ("General", [("Open a PDF (new tab)", ["Ctrl", "O"]), ("Save PDF / Save As", ["Ctrl", "S / Shift+S"]), ("Print / Close tab", ["Ctrl", "P / W"]),
                 ("Next / previous drawing tab", ["Ctrl", "Tab / Shift+Tab"]),
                 ("Find text (every tool)", ["Ctrl", "F"]), ("Find: next / previous match", ["Enter / Shift+Enter"]),
                 ("Select tool", ["V"]), ("Hand (pan)", ["H"]), ("Pan while held", ["Space"]),
                 ("Cancel / back to Select", ["Esc"]), ("Keyboard shortcuts", ["F1"]),
                 ("Left / right / bottom panel", ["Ctrl", "1 / 2 / 3"])]),
    ("Markup", [("Text", ["T"]), ("Callout", ["Q"]), ("Cloud", ["C"]), ("Rectangle", ["B"]), ("Ellipse", ["E"]),
                ("Polygon", ["G"]), ("Line", ["J"]), ("Polyline", ["Y"]), ("Arrow", ["W"]), ("Highlight", ["I"])]),
    ("Measure", [("Calibrate", ["K"]), ("Length", ["L"]), ("Polylength", ["P"]), ("Area", ["A"]), ("Perimeter", ["R"]),
                 ("Volume", ["U"]), ("Count", ["N"]), ("Dynamic Fill", ["D"])]),
    ("While drawing", [("Finish", ["Enter"]), ("Finish (mouse)", ["Double-click"]), ("Remove last point", ["Backspace"]),
                       ("Ortho 0° / 45° / 90°", ["Shift (hold)"]), ("Ortho lock on / off", ["F8"]), ("Object snap on / off", ["F3"])]),
    ("Edit", [("Undo", ["Ctrl", "Z"]), ("Redo", ["Ctrl", "Y"]), ("Copy", ["Ctrl", "C"]), ("Paste at cursor", ["Ctrl", "V"]),
              ("Delete selected", ["Del"])]),
    ("View", [("Fit page", ["F"]), ("Fit width", ["Shift", "F"]), ("Fit workspace (sheet + markups round it)", ["Ctrl", "Shift", "F"]),
              ("Actual size (100 %)", ["Ctrl", "0"]), ("Zoom in / out", ["+ / −"]), ("Line weights on / off", ["Ctrl", "5"]),
              ("Scroll up / down", ["Wheel"]), ("Scroll sideways", ["Shift", "Wheel"]),
              ("Zoom in / out at the cursor", ["Ctrl", "Wheel"]), ("Pan", ["Middle / right drag"]),
              ("Previous / next page", ["PgUp / PgDn"]), ("First / last page", ["Home / End"]), ("Overlay: previous / next sheet", ["Ctrl", "PgUp / PgDn"]),
              ("Refresh (stuck work, missing pictures)", ["F5"])]),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        c = colours()
        self.setStyleSheet(f"""QLabel#Key {{ background: {c['panel2']}; border: 1px solid {c['line']}; border-bottom-width: 2px;
            border-radius: 4px; padding: 1px 7px; font-family: 'Cascadia Mono', Consolas, monospace; font-size: 8pt; }}""")
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 14)
        head = QLabel("Keyboard shortcuts", objectName="Hero")
        column.addWidget(head)
        column.addWidget(QLabel("Single-letter keys work while the drawing has focus. They never fire while you type in a field.", objectName="Muted"))
        grid = QGridLayout()
        grid.setSpacing(12)
        for index, (title, rows) in enumerate(SHORTCUTS):
            box = QGroupBox(title)
            form = QGridLayout(box)
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(5)
            for row, (action, keys) in enumerate(rows):
                form.addWidget(QLabel(action), row, 0)
                caps = QHBoxLayout()
                caps.setSpacing(3)
                caps.addStretch(1)
                for i, key in enumerate(keys):
                    if i:
                        caps.addWidget(QLabel("+", objectName="Muted"))
                    caps.addWidget(QLabel(key, objectName="Key"))
                form.addLayout(caps, row, 1)
            grid.addWidget(box, index // 3, index % 3, Qt.AlignTop)
        column.addLayout(grid)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)


def _page(title, lead, sections):
    """One guide page. A section body is a paragraph (str), a bullet list (list), a numbered list (list starting "#"),
    a two-column table (("table", [(term, meaning), ...])) or a highlighted note (("tip", text) / ("warn", text))."""
    c = colours()
    html = [f"<h1 style='margin:0 0 4px 0;font-size:18pt'>{title}</h1>",
            f"<p style='color:{c['muted']};font-size:10pt;margin-top:0'>{lead}</p>"]
    for heading, body in sections:
        if heading:
            html.append(f"<h3 style='margin:16px 0 5px 0;color:{c['accent']}'>{heading}</h3>")
        if isinstance(body, tuple) and body[0] in ("tip", "warn"):
            edge = c["accent"] if body[0] == "tip" else "#e8590c"
            label = "Tip" if body[0] == "tip" else "Important"
            html.append(f"<table width='100%' cellpadding='8' style='margin:6px 0;background:{c['panel2']};border-left:4px solid {edge}'>"
                        f"<tr><td><b style='color:{edge}'>{label}:</b> {body[1]}</td></tr></table>")
        elif isinstance(body, tuple) and body[0] == "table":
            wrap = "width='40%' style='" if any(len(a) > 32 for a, _ in body[1]) else "style='white-space:nowrap;"
            rows = "".join(f"<tr><td {wrap}padding:4px 12px 4px 0' valign='top'><b>{a}</b></td>"
                           f"<td style='padding:4px 0'>{b}</td></tr>" for a, b in body[1])
            html.append(f"<table cellspacing='0' style='margin:2px 0 6px 0'>{rows}</table>")
        elif isinstance(body, list):
            ordered = bool(body) and body[0] == "#"
            items = body[1:] if ordered else body
            tag = "ol" if ordered else "ul"
            html.append(f"<{tag} style='margin-top:0'>" + "".join(f"<li style='margin-bottom:4px'>{item}</li>" for item in items) + f"</{tag}>")
        else:
            html.append(f"<p style='margin-top:0'>{body}</p>")
    return "".join(html)


RT = "Review &amp; Takeoff"

TOPICS = [
    ("Overview", "home", lambda: _page(APP_NAME, "A Windows desktop application for reviewing, measuring and comparing construction drawings in PDF. "
                                                "It works offline, and everything you do is saved on this computer.", [
        ("The three tools", ("table", [
            (RT, "Mark up drawings, set scales, measure quantities (takeoff), track comments, reuse stamps and symbols, read scanned "
                 "sheets, label and link sheets, swap in revised sheets and review with colleagues."),
            ("Overlay Pages", "Lay two revisions of the same drawing on top of each other: earlier linework red, revised linework blue, "
                              "unchanged linework dark, so changes stand out at a glance."),
            ("Markup Comparison", "Check whether a client's marked-up comments were carried out in the updated drawing, with a "
                                  "verdict and evidence for every comment; magenta clouds show every other place where the two "
                                  "drawings differ, and the results can be exported.")])),
        ("Where to start", ["#", "New to the tool? Read <b>Getting started</b> (next topic): a ten-minute first job.",
                            "Want to know what is on screen? Read <b>The window</b>.",
                            "Looking for one feature? Pick it in this list, or type a word in the search box above it."]),
        ("Limits", ("table", [("Review &amp; Takeoff", "PDFs up to 500 pages and 1,000 MB (Add New Page, Copy Page and Slip Sheet also stop at 500 pages)"),
                              ("Overlay Pages", "two PDFs, up to 500 pages and 1,000 MB each"),
                              ("Markup Comparison", "two PDFs, up to 500 pages and 1,000 MB each"),
                              ("All PDF Tools", "no page limit; the PDF only has to open (not password-protected)")])),
        ("", ("tip", "Press <b>F1</b> at any time for the keyboard shortcuts."))])),

    ("Getting started", "check", lambda: _page("Getting started: your first takeoff", "A complete first job, from opening a drawing to an Excel quantity sheet.", [
        ("1  Open a drawing", ["#", "Click <b>Open PDF</b> (folder icon in the top bar, <b>File › Start › Open PDF</b>, or <b>File › Open</b> at the "
                                    "left of the " + RT + " ribbon), or drag a PDF onto the window.",
                               "The drawing opens in " + RT + ". Pages appear as thumbnails on the left; click one to show it."]),
        ("2  Set the scale", ["#", "Open the <b>" + RT + "</b> ribbon tab and click <b>Set scale</b>.",
                              "Choose the scale printed on the drawing (for example <i>1:100</i> or <i>1/4\" = 1'-0\"</i>) and click <b>Apply scale</b>.",
                              "The status bar at the bottom now shows <b>Scale: 1:100</b>."]),
        ("3  Measure", ["#", "Click <b>Area</b> (or press <b>A</b>).",
                        "Click each corner of a room. Click the first corner again, or press <b>Enter</b>, to finish.",
                        "The area appears on the drawing and in the <b>Markups list</b> at the bottom."]),
        ("4  Name it", ["#", "With the area selected, type a <b>Subject</b> in the Properties panel on the right, for example <i>Floor tiles</i>, and press Enter.",
                        "New areas reuse that subject, so all tiled rooms add up together."]),
        ("5  Total and export", ["#", "Tick <b>Totals</b> in the Markups list to see the sum per subject.",
                                 "Click <b>Export Excel…</b>, choose where to save, and open the file in Excel."]),
        ("", ("tip", "You never need to save: every change is stored as you go. Reopen the drawing later from <b>File › Recent work</b> on the ribbon."))])),

    ("The window", "pages", lambda: _page("The window", "What each part of the screen is for.", [
        ("Top bar", "The application name, then the <b>quick access</b> buttons, which are always available: Open PDF, Select, Hand, "
                    "Undo, Redo, Copy, Paste, Delete, the <b>zoom</b> buttons, the <b>zoom box</b>, the four <b>page layout</b> buttons, "
                    "<b>Line weights</b>, Find and <b>Refresh</b>. The open document's name is on the right. "
                    "The bar follows the theme: light in the light theme, dark in the dark theme."),
        ("Zoom and page layout (top bar)", ("table", [
            ("Fit page (F)", "The whole page in the window (both pages of a pair in the Facing layouts)."),
            ("Zoom out / Zoom in (− / +)", "Smaller or bigger, a step at a time. Or hold <b>Ctrl</b> and roll the mouse wheel: up zooms in, down zooms out, at the cursor."),
            ("Mouse wheel", "Rolls the page up and down (hold <b>Shift</b> to roll it sideways); it stops at the page's edge. In Single page "
                            "and Facing, rolling on past the bottom (or top) shows the next (or previous) page at the same zoom and "
                            "in the same place, so the drawing does not move sideways. One notch turns one page. "
                            "<b>Ctrl</b> + wheel zooms."),
            ("Actual size (Ctrl+0)", "The <b>1:1</b> button: 100 %, one PDF point to one screen pixel."),
            ("Fit width (Shift+F)", "The page as wide as the window; the part of the page in the middle of the window stays in view."),
            ("Fit workspace (Ctrl+Shift+F)", "The sheet <b>and every markup round it</b> in the window. Some PDFs (Bluebeam sets) keep "
                                             "reference pictures, callouts and arrows on the grey <b>workspace</b> outside the sheet; "
                                             "Trace PDF shows them there, as Bluebeam does, and opens such a page with the whole "
                                             "workspace in view. Fit page then shows the sheet alone. Zoom in and pan to them like on "
                                             "the sheet; markups can be drawn, moved and saved there too. The sheet's size in the PDF "
                                             "is not changed. On a page with nothing outside its sheet it is the same as Fit page."),
            ("Zoom box", "Always shows the zoom of the page on screen, whatever changed it (a button, Ctrl + wheel, Fit). Type a "
                         "percentage and press <b>Enter</b>, or pick one from its list (10 % to 2400 %, the largest zoom)."),
            ("Single page", "One page at a time (the usual view). Page Up / Page Down, the page bar at the bottom right or the Pages panel go to the others."),
            ("Continuous", "Every page, one under the other. Roll the mouse wheel (or drag with the hand, the middle / right mouse button) to scroll; the "
                           "page in the middle of the window becomes the <b>current page</b> (it is highlighted in the Pages panel). "
                           "Page Up / Page Down bring the next page's top into view at the same zoom."),
            ("Facing", "Two pages side by side: 1-2, 3-4 and so on. Page Up / Page Down move a pair at a time."),
            ("Continuous facing", "Every pair, one under the other."),
            ("Which layout is on", "Its button stays pressed in (blue frame); Trace PDF remembers it for the next drawing. Zoom buttons "
                                   "work in " + RT + ", Overlay Pages and Markup Comparison; the page layouts are for " + RT + "."),
            ("Markups in the layouts", "Click on a page to draw or select on it: it becomes the current page. Markups of every page "
                                       "on screen are shown; scales, the Properties panel and the status bar follow the current page."),
            ("Line weights (Ctrl+5)", "The button with three lines, thin to thick (also on the <b>View</b> tab). Pressed in (the "
                                      "default): the drawing's lines have the widths saved in the PDF. Press it, or <b>Ctrl+5</b>, and "
                                      "every line of the drawing is drawn <b>thin</b>, one screen pixel wide at any zoom, which makes "
                                      "busy or heavy drawings easier to read. Press again to bring the widths back. It works in "
                                      "every tool's page view, keeps the zoom and the place on the page, and is remembered for "
                                      "the next start. Only the view changes: the PDF, saving, <b>Print</b>, Export and the "
                                      "thumbnails keep the real widths, and your markups keep their own line widths.")])),
        ("Refresh (F5)", "The green round arrow at the end of the top bar works in every tool. Use it when something stops moving "
                         "(a comparison stays on the same percentage, a page or thumbnail stays empty or blurred). It restarts the "
                         "PDF engine, so stuck work goes on, and draws the pages of the tool on screen again. Nothing you made is lost: "
                         "your markups, zoom, chosen pages and unsaved Organize Pages changes stay. A comparison or overlay that was "
                         "running starts again from the beginning, and one that was still running when Trace PDF was closed is run again."),
        ("Colours and hover help", "Every tool has one icon and one colour, the same on its Home card, its ribbon button or tab and its "
                                   "own screen. Rest the mouse on any button, card or option for a short description of what it does."),
        ("Ribbon tabs (in this order)", ("table", [("Home", "Shows the Home page (no ribbon buttons): a card per tool, then a card for each of the twelve PDF tools (PDF to Word, PowerPoint and Excel are greyed out for now: <b>COMING SOON</b>). The application name at the top left is only a name; use this tab to get to the Home page."), ("File", "New, Open, Save (Ctrl+S), Save As; <b>Start</b>: Open PDF and Recent work (a drop-down of your last jobs); Export, Print; Close."),
                                   ("All PDF Tools", "Three panels: <b>ORGANIZE PDF</b> (Merge, Split, Remove Pages, Crop, Extract, Organize Pages), <b>OPTIMIZE PDF</b> (Compress, OCR) and <b>CONVERT FROM PDF</b> (to JPG, Word, PowerPoint, Excel; Word, PowerPoint and Excel are greyed out for now). Each button opens that tool's own screen; the button of the tool on screen stays highlighted."),
                                   (RT, "All drawing commands, in groups: File (<b>Open</b>, to open another PDF), Annotate, Shapes, Scale, Takeoff, Measure, Volume / Fill, Content (Symbols, Erase Content, Snapshot, Watermark, Edit Text), Sheets" + (", Collaborate." if COLLABORATION else ".") + " On a smaller screen the last groups are past the right edge: a blue <b>»</b> button then shows at the ribbon's right end; click it (or roll the mouse wheel over the ribbon) to slide the ribbon sideways, and <b>«</b> at the left end slides it back."),
                                   ("Overlay Pages", "Commands for the overlay; choosing the tab opens that tool."),
                                   ("Markup Comparison", "Commands for comparisons; choosing the tab opens that tool."),
                                   ("View", "<b>Line weights</b> (Ctrl+5); show or hide panels; <b>Tool guide</b> (this guide), <b>Keyboard shortcuts</b> (F1), <b>Theme</b> (light / dark) and <b>Preview before saving</b>.")])),
        ("Panels in " + RT, ("table", [("Top: drawing tabs", "One tab per open PDF. Click to switch, × to close, + to open another (see <b>Opening &amp; saving</b>)."),
                                       ("Left: Pages", "Page thumbnails. Click to open a page. <b>Drag a thumbnail</b> up or down to move that page (its markups move with it). "
                                                       "Right-click for Page Labels, Rename page, Add New Page, Copy Page or Delete Page. "
                                                       "Drag the panel's right edge to make it wider: the page pictures grow with it and are drawn sharper."),
                                       ("Centre: drawing", "Wheel = scroll up / down (Shift + wheel = sideways), Ctrl + wheel = zoom at the cursor; middle-drag, right-drag or hold <b>Space</b> = pan."),
                                       ("Right: Properties / Tool Chest / Search", "Edit the selected markup, place stamps and symbols, find text."),
                                       ("Bottom: Markups list", "Every markup and measurement, with filters, totals and export.")])),
        ("Status bar", ("table", [("X / Y", "Cursor position in PDF points."), ("Scale", "Active scale of this page, plus Set scale… and Calibrate…"),
                                  ("Units", "Metric (m), Metric (mm), Imperial (ft-in), Imperial (in)."),
                                  ("SNAP / ORTHO", "Object snap on/off (F3) and ortho lock (F8)."),
                                  ("Page bar", "<b>|&lt;</b> first page, <b>&lt;</b> previous page, the page box (<i>3 of 9</i>: the page on "
                                               "screen and how many there are), <b>&gt;</b> next page, <b>&gt;|</b> last page. Type a page number "
                                               "in the box and press <b>Enter</b> to go to it. Keys: Home, Page Up, Page Down, End. In the "
                                               "Facing layouts they move a pair at a time. Greyed out on the first or last page."),
                                  ("Paper size", "Left of the page bar: the size of the page on screen and its standard size, e.g. "
                                                 "<i>210 × 297 mm (ISO A4)</i>, <i>17 × 11 in (ANSI B / Tabloid)</i>, <i>610 × 914 mm (ARCH D)</i>. "
                                                 "Width first, as the page is shown (a turned page reads the other way round). A size "
                                                 "that is no ISO, ANSI or ARCH size says <i>Custom Size / Random Size</i>. <b>Click or "
                                                 "right-click</b> it to choose the unit (Millimeters, Centimeters, Inches, Points) and the "
                                                 "standard (ISO, ANSI, ARCH). Your choice is kept for every page and the next time you "
                                                 "open the app. Rest the pointer on it for the orientation and every standard it matches."),
                                  ("Right side", "Tool hint, paper size, the page bar, zoom level and save state.")])),
        ("", ("tip", "Hide or show the left, right and bottom panels with <b>Ctrl+1</b>, <b>Ctrl+2</b>, <b>Ctrl+3</b> (also on the View tab)."))])),

    ("Opening & saving", "open", lambda: _page("Opening, saving and reopening work", "How files come in, where work is kept, and how to get back to it.", [
        ("Open a PDF", ["Top bar or <b>File › Open</b> / <b>File › Start › Open PDF</b>, or <b>Ctrl+O</b>.",
                        "Already working on a drawing? Click <b>Open</b> (folder icon, group <i>File</i>) at the left of the " + RT + " ribbon, "
                        "or the <b>+</b> at the end of the drawing tabs. The new PDF opens in its own tab and the first one stays open.",
                        "Drag one or more PDFs onto the window: each opens in its own tab.",
                        "In Windows Explorer, right-click a PDF › <b>Open with › Skets Trace PDF</b>.",
                        "If the app is already open, the PDF opens in the same window."]),
        ("Saving", "Every markup, measurement, scale, label and comment is kept the moment you make it (Recent work brings it back). "
                   "<b>File › Save</b> (<b>Ctrl+S</b>) or the <b>Save</b> button writes your markups straight into the PDF you opened, "
                   "same folder and name: no preview, no file window, no second PDF. <b>Saved</b> appears once the file is written. "
                   "If the file cannot be written (it is open in another program, or read-only), a message says so, the file stays "
                   "as it was and your markups stay here: close it there and press Ctrl+S again, or use Save As. If another program changed "
                   "the file after you opened it, you are asked before it is replaced. "
                   "To keep the original as it is, use <b>Save As</b> (Ctrl+Shift+S) or <b>Export PDF</b>: they show the Preview and ask for "
                   "a name and folder. A PDF made in Trace PDF (New, Merge) is asked for the first time. In Markup Comparison, Save writes "
                   "the annotated PDF as before.<br>Opened again, the markups are back on the page and in the Markups list, ready to edit. "
                   "Other PDF programs (Bluebeam, Acrobat, PDF-XChange) show them as their own comments, to select and edit where that program supports the type. Pasted snapshots and links become part of the file and do not come back as markups."),
        ("Closing with unsaved changes", ["When you close Trace PDF and a PDF you opened has changes it does not have yet "
                                          "(markups, page edits, a watermark…), a question lists those PDFs:",
                                          "<b>Save</b>: writes the changes into each original PDF, in place (no copy), then closes. "
                                          "If a PDF cannot be written (open in another program, read-only), the reason is shown and "
                                          "Trace PDF stays open with the PDF and your changes.",
                                          "<b>Don't Save</b>: closes; the PDFs stay as they are on disk. Your work is still in Recent work.",
                                          "<b>Cancel</b>: nothing closes.",
                                          "Not asked when nothing changed since you opened or saved, or after Undo back to that point. "
                                          "A PDF made in Trace PDF (New, Merge) has no original file, so it is not asked about: use Save "
                                          "As first."]),
        ("File tab", ("table", [("New", "Review a PDF, or start an Overlay or a Markup comparison."),
                                ("Export", "The exports of the tool on screen (PDF with markups, Excel, CSV, comparison reports)."),
                                ("Print (Ctrl+P)", "Review &amp; Takeoff prints the pages you choose with their markups; Overlay and Comparison print the sheet on screen."),
                                ("Start", "<b>Open PDF</b> and <b>Recent work</b> (moved here from the Home tab)."),
                                ("Close (Ctrl+W)", "Closes the drawing tab in front (or the comparison); it stays in Recent work.")])),
        ("Drawing tabs", ["Every PDF you open in " + RT + " gets a tab above the drawing, so you can work on as many PDFs as you like at once.",
                          "Click a tab (or <b>Ctrl+Tab</b> / <b>Ctrl+Shift+Tab</b>) to switch. Each tab comes back exactly as you left it: "
                          "page, zoom, selection, search results and its own Undo / Redo.",
                          "Point at a tab to see the file's full name, page count and folder. Drag tabs to change their order.",
                          "The <b>×</b> on a tab closes it; <b>+</b> opens another PDF. Opening a PDF that is already open brings its tab forward.",
                          "While a job runs on a drawing (Erase, Slip Sheet, Sheet index…) the tabs wait until it has finished, "
                          "so its result always lands in the right drawing."]),
        ("", ("tip", "Merging and cropping PDFs are on the <b>All PDF Tools</b> tab and on the Home page (<b>Merge PDF</b>, <b>Crop PDF</b>; see the topic <b>All PDF Tools</b>).")),
        ("Reopening", "Click <b>File › Recent work</b> on the ribbon: a drop-down lists your last 15 drawings, overlays and comparisons with their tool and date. Choose one to reopen it exactly as you left it."),
        ("Opening a saved PDF", "Markups in a PDF you open stay markups: those saved by Trace PDF come back exactly as they were (select them, move them, see them in the <b>Markups</b> list with their subject, author, status, comment and replies), and so are the comments from Bluebeam, Acrobat and other PDF reviewers (boxes, clouds, ellipses, polygons, lines, arrows, pen marks, highlights, notes, text boxes and callouts). Saving writes each one once. Underlines, stamps and pictures from other programs, links and form fields stay in the PDF as they are; they are shown but not listed."),
        ("Comments made in another program", "They look <b>exactly as in the program that made them</b> (its fonts, frames, arrow heads, colours), on screen, in print and in the saved PDF. "
                                             "Opening and saving do not change them. You can select them, move them, delete them, answer them and set their status: their look stays. "
                                             "If you change the <b>colour, line, text or shape</b> of one, Trace PDF draws that one from then on. "
                                             "Notes, pen marks of several strokes and clouds of an odd shape can be moved and deleted, not reshaped."),
        ("Sharing your work", "Use <b>Export PDF</b> (a marked-up PDF anyone can open)" + (", <b>Export Excel / CSV</b> (quantities), or a "
                              "markup package / XFDF (see <b>Collaboration</b>)." if COLLABORATION else " or <b>Export Excel / CSV</b> (quantities).")),
        ("", ("warn", "Work is stored inside the program folder. Uninstalling removes it, so export anything you need first."))])),

    ("All PDF Tools", "combine", lambda: _page("All PDF Tools", "Twelve everyday PDF jobs in three groups. Open them from the <b>All PDF Tools</b> ribbon tab (three panels) or from their cards on the Home page (Home tab); both open the same tool. Every tool saves new files; your original PDF is never changed. <b>PDF to Word, PDF to PowerPoint and PDF to Excel are greyed out for now (COMING SOON)</b>: they cannot be opened yet and will be ready in a coming update.", [
        ("ORGANIZE PDF", ("table", [("Merge PDF", "Join several PDFs into one, in your order."), ("Split PDF", "One PDF into several (per page, per N pages, per range)."),
                                    ("Remove Pages", "A copy without the pages you pick."), ("Crop PDF", "Keep a box of the page on some or all pages."),
                                    ("Extract Pages", "Chosen pages into a new PDF, in their original order."),
                                    ("Organize Pages", "One workspace: reorder, rotate, duplicate, insert, replace, crop, extract and remove pages, then save once.")])),
        ("OPTIMIZE PDF", ("table", [("Compress PDF", "A smaller copy: big pictures are resampled and re-saved, unused data removed."),
                                    ("OCR PDF", "Scanned pages become searchable: the same OCR as " + RT + ", saved as an invisible text layer.")])),
        ("CONVERT FROM PDF", ("table", [("PDF to JPG", "One JPG picture per page."), ("PDF to Word (coming soon)", "An editable .docx (or an exact picture of each page)."),
                                        ("PDF to PowerPoint (coming soon)", "A .pptx with one slide per page."), ("PDF to Excel (coming soon)", "An .xlsx with one sheet per table found.")])),
        ("On the Home page", "Each tool has its own card after the Markup Comparison card, with its own coloured icon (the same icon and colour "
                             "as its ribbon button). Click anywhere on a card to open the tool. The PDF to Word, PDF to PowerPoint and PDF "
                             "to Excel cards are grey with a <b>COMING SOON</b> tag and do nothing when clicked (their ribbon buttons are grey "
                             "too); the line under the cards says more tools are coming."),
        ("Every tool works the same way", ["#", "Click its button on the <b>All PDF Tools</b> tab, or its card on the Home page. The tool's own "
                                           "screen opens in the main window: the options on the left (<b>1 PDF</b>, <b>2 Options</b>, the blue button at "
                                           "the bottom) and the pages of the PDF on the right. <b>Home</b> at the top left goes back to the Home page.",
                                           "Click <b>Choose PDF…</b> or drop a PDF on the screen. Its name, page count, size and page thumbnails appear.",
                                           "Pick pages: click thumbnails (Ctrl+click adds, Shift+click a run) or type pages and ranges such as <i>1-3, 5, 8-</i> "
                                           "(<i>8-</i> means page 8 to the end). <b>All</b> and <b>Clear</b> help.",
                                           "Click the blue button and choose where to save. A green line confirms; buttons under it open the result in "
                                           + RT + " (or in Word, PowerPoint, Excel) or show it in its folder. Red text explains any problem (a range outside the PDF, a password-protected file, …).",
                                           "Each tool keeps its PDF and options while you visit other tools; open it again to carry on."]),
        ("Merge PDF", ["Add PDFs with <b>Add PDFs…</b> or drag them in; each row shows a thumbnail, the page count and the size.",
                       "Put them in order by dragging rows or with <b>Move up</b> / <b>Move down</b>; <b>Remove</b> or <b>Clear</b> takes files out.",
                       "<b>Merge and save…</b> writes one PDF with every page in that order and a bookmark per file."]),
        ("Split PDF", ["Choose <b>Every page as its own PDF</b>, <b>A new PDF every N pages</b>, or <b>Custom ranges</b> (one PDF per range, e.g. <i>1-2, 4, 5-6</i> gives three PDFs).",
                       "<b>Split PDF…</b> asks for a folder; the files are named after the original with their pages, e.g. <i>plans-p1-2.pdf</i>."]),
        ("Remove Pages", ["Click the pages to delete: they get a red frame, and the line below says how many are removed and kept.",
                          "<b>Remove pages and save…</b> writes a copy without them. At least one page must stay."]),
        ("Crop PDF", ["Click a page on the left to preview it. Drag a box on the preview, or type the four margins in millimetres (they follow the box).",
                      "Choose <b>Apply to</b>: This page, All pages, or Pages (type a list). <b>Reset</b> returns to the whole page.",
                      "<b>Crop and save…</b> sets the visible area (CropBox) of those pages; the drawing keeps its full quality."]),
        ("Extract Pages", ["Pick pages or ranges; <b>Extract and save…</b> copies them into a new PDF in their original order (each page once)."]),
        ("Organize Pages", "Its own page in this guide: <b>Organize Pages</b> (next in the list) gives every way to use it, step by step, "
                           "including several PDFs in tabs and dragging pages from one PDF to another."),
        ("Compress PDF", ["Choose a level: <b>Less compression</b> (best quality), <b>Recommended</b>, or <b>Extreme</b> (smallest file). "
                          "Each says which picture resolution and JPEG quality it uses.",
                          "<b>Compress and save…</b> shows the size before and after. Text and drawn lines keep full quality; "
                          "PDFs without large pictures (most CAD drawings) shrink only a little."]),
        ("OCR PDF", ["Pick pages, or leave the box empty for all pages. Pages that already have real text are skipped unless you tick "
                     "<b>Read every page again</b>.",
                     "<b>Make searchable and save…</b> reads the text (a few seconds per page) and saves a copy that looks the same but whose text "
                     "can be searched, selected and copied in any PDF viewer."]),
        ("PDF to JPG", ["Pick pages (empty = all), a resolution (72, 150 or 300 dpi) and the JPEG quality, then a folder. "
                        "Files are named after the PDF with the page number, e.g. <i>plans-p001.jpg</i>."]),
        ("PDF to Word (coming soon)", ["<b>Editable</b> rebuilds the text (fonts, sizes, bold, italic, colours), tables and pictures, page by page with the "
                         "original page size. <b>Exact look</b> puts a picture of each page instead (not editable; best for drawings).",
                         "After saving, <b>Open file</b> opens it in Word."]),
        ("PDF to PowerPoint (coming soon)", ["One slide per page, the page shown exactly; the page's text is in the slide notes. Choose the picture resolution. "
                               "<b>Open file</b> opens it in PowerPoint."]),
        ("PDF to Excel (coming soon)", ["Each table found becomes its own sheet (P1-T1 = page 1, table 1) with numbers as real numbers; pages without a table "
                          "go to a <b>Text</b> sheet; the <b>Summary</b> sheet lists everything. <b>Open file</b> opens it in Excel."])])),

    ("Organize Pages", "pages", lambda: _page("Organize Pages", "One workspace for the pages of one or more PDFs: reorder, rotate, duplicate, insert, replace, crop, extract and remove pages, and move or copy pages between PDFs that are open at the same time, each in its own tab (like the document tabs of a PDF viewer). Nothing is written until you save; your PDFs are never changed.", [
        ("Open it", ("table", [("All PDF Tools tab", "Click <b>Organize Pages</b> in the ORGANIZE PDF panel."),
                               ("Home page", "Click the <b>Organize Pages</b> card.")])),
        ("The screen", ("table", [("Left panel", "1 PDF (the PDF on show, with its full file name), 2 Select pages (with Undo, Redo, Start over), 3 Pages from another PDF, and <b>Save PDF…</b> at the bottom."),
                                  ("Page bar (over the pages)", "<b>Rotate left</b>, <b>Rotate right</b>, <b>Rotate 180°</b>, <b>Duplicate</b>, <b>Move earlier</b>, <b>Move later</b>, then <b>Crop…</b>, <b>Extract…</b>, <b>Remove</b>. They work on the selected pages (grey until a page is selected). In a narrow window the last ones move under the bar's <b>»</b> button."),
                                  ("Tabs (above the pages)", "One tab per open PDF, with its file name. A <b>*</b> after the name means it has changes not saved yet. The <b>✕</b> on a tab closes it. <b>Open PDF…</b> at the right opens another PDF in a new tab."),
                                  ("Pages", "The pages of the PDF on show, each drawn as it will be saved. The caption gives its place (<i>Page 3</i>) and where it came from (<i>p.3</i>, or <i>Plans… p.2</i> for a page of another PDF), plus <i>90°</i> or <i>crop</i> when changed."),
                                  ("Status line", "Above Save PDF…: what the last change did, and whether there are changes not saved."),
                                  ("Paper size (status bar)", "The size of the selected page as it will be saved, with its standard size "
                                                              "(<i>420 × 297 mm (ISO A3)</i>). <b>Rotate left</b> / <b>right</b> swaps width "
                                                              "and height at once; a crop shows the crop box's size. Click or right-click it "
                                                              "for the unit and the standard, as in Review &amp; Takeoff.")])),
        ("Open PDFs (four ways)", ["#", "<b>Choose PDF…</b> in the left panel, or <b>Open PDF…</b> above the pages: pick a PDF. It opens in a new tab; PDFs already open stay, with their changes.",
                                   "Drop one or more PDF files from File Explorer on the empty screen: each opens in its own tab.",
                                   "Drop PDF files on the <b>tabs</b>: each opens in a new tab.",
                                   "A PDF that is already open is not opened twice: its tab is shown instead."]),
        ("Switch between PDFs", "Click a tab. Each PDF keeps its own pages, changes and Undo steps while another one is on show."),
        ("Select pages (three ways)", ["Click a thumbnail; <b>Ctrl+click</b> adds or removes one, <b>Shift+click</b> selects a run.",
                                       "Type pages in <b>2 Select pages</b>, for example <i>1-3, 5, 8-</i> (<i>8-</i> = page 8 to the end).",
                                       "<b>All</b> selects every page, <b>Clear</b> none. The buttons that need pages turn on when some are selected."]),
        ("Reorder pages in one PDF (three ways)", ["Drag the selected thumbnails to a new place: a blue line shows where they will go.",
                                                   "<b>Move earlier</b> / <b>Move later</b> move them one place at a time.",
                                                   "For a far move: select, then drag; the list scrolls when you hold the pointer near its top or bottom edge."]),
        ("Copy or move pages to another open PDF (four ways)", ["#",
                         "<b>Drag onto a tab:</b> select pages, drag them onto the other PDF's tab and let go. They are <b>copied</b> to the end of that PDF, and that tab opens with the new pages selected.",
                         "<b>Drop at an exact place:</b> drag the pages onto the other tab and <b>hold them still on the tab for about half a second</b>. The tab opens; keep dragging over its pages (the blue line shows the place) and let go.",
                         "<b>Move instead of copy:</b> hold <b>Shift</b> while you let go (on a tab or among its pages). The pages leave the PDF they came from. At least one page must stay in every PDF.",
                         "<b>Without dragging:</b> select pages, then <b>Copy to ▾</b> or <b>Move to ▾</b> in <i>4 Pages from another PDF</i>, and pick the PDF in the list: the pages go to its end.",
                         "Both PDFs get the change as their own step: <b>Undo</b> on each tab takes back its part."]),
        ("Pages from a PDF that is not open", ["Type which of its pages to use in <b>Pages of the other PDF</b> (empty = all), then <b>Insert PDF…</b> (after the last selected page, or at the end) or <b>Replace…</b> (the selected pages are swapped for them).",
                                               "Or drop PDF files on the <b>pages</b>: all their pages are inserted after the last selected page (or at the end)."]),
        ("Rotate and duplicate", ["In the page bar over the pages: <b>Rotate left</b> (90° anticlockwise), <b>Rotate right</b> (90° clockwise), <b>Rotate 180°</b>: the selected pages turn.",
                                  "<b>Duplicate</b> puts a copy right after each selected page."]),
        ("Crop", ["#", "Select the pages and click <b>Crop…</b>. The first selected page is shown large.",
                  "Drag a box on it, or type the four margins in millimetres.",
                  "<b>Apply crop</b> uses the box on every selected page; <b>Cancel</b> goes back unchanged. <b>Reset</b>, then Apply crop, shows the whole page again. While cropping, the tabs and the page list wait."]),
        ("Extract and remove", ["<b>Extract…</b> saves the selected pages, as they are shown, as a new PDF. The pages on screen do not change.",
                                "<b>Remove</b>, the <b>Delete</b> key, or the top bar's delete button takes the selected pages out. One page always stays."]),
        ("Undo and start over (four ways)", ["<b>Undo</b> / <b>Redo</b> in the left panel.", "<b>Ctrl+Z</b> / <b>Ctrl+Y</b>.",
                                             "The Undo / Redo buttons on the top bar.",
                                             "<b>Start over</b>: back to the PDF as it was opened (Undo takes that back too). Each tab has its own steps."]),
        ("Save (two ways)", ["#", "<b>Save PDF…</b> at the bottom of the left panel, or <b>Ctrl+S</b>.",
                             "It saves the PDF <b>on show</b> (the current tab) as a new file; choose where. Your original PDF is not changed. With <i>Preview before saving</i> on, you see the result first.",
                             "The tab loses its <b>*</b>. Save each tab you changed on its own."]),
        ("Close", ["The <b>✕</b> on a tab closes that PDF. If it has changes not saved yet, you are asked first.",
                   "Closing the last tab goes back to the empty screen. Closing the program with any tab not saved also asks first."]),
        ("Find text (Ctrl+F)", "Press <b>Ctrl+F</b> and type: the matching page of the PDF on show is scrolled into view and labelled. It reads the PDF's own text (run OCR PDF first on scanned sheets)."),
        ("If something goes wrong", ("table", [("\"Select one or more pages first\"", "Click thumbnails or type pages, then try again."),
                                               ("\"You cannot remove every page\"", "Every PDF keeps at least one page: keep one, or copy instead of moving."),
                                               ("Copy to / Move to are grey", "Open a second PDF (Open PDF…) and select pages first."),
                                               ("The pages went to the end, not where I wanted", "Hold them on the tab for half a second, so it opens, then drop among its pages. Or drag them to the right place afterwards."),
                                               ("A tab shows *", "That PDF has changes not saved. Save PDF… while it is on show.")]))])),
    ("Scale & calibration", "scale", lambda: _page("Scale and calibration", "Quantities are only correct when the page has the right scale. Set it once per page (or for all pages).", [
        ("Option A: printed scale", ["#", RT + " › <b>Set scale</b>.",
                                     "Pick a preset (architectural 1/16\" to 3\" = 1'-0\", engineering 1\" = 10' to 100', metric 1:1 to 1:2500), "
                                     "or type one in <b>or type</b>, for example <i>1:75</i> or <i>3/16\" = 1'-0\"</i>.",
                                     "Choose <b>This page</b> or <b>All pages</b>, then <b>Apply scale</b>."]),
        ("Option B: calibrate from a dimension", ["#", "Click <b>Calibrate</b> (or press <b>K</b>).",
                                                  "Click both ends of a dimension whose real length you know (a dimension string, a grid spacing, a door width). Snap helps you hit the ends exactly.",
                                                  "Enter the real distance and its unit, choose This page or All pages, then <b>Apply scale</b>."]),
        ("Managing scales", ["The status bar <b>Scale</b> list switches between the scales of the current page.",
                             "With nothing selected, the Properties panel lists <b>Scales on page n</b>; <b>Remove</b> deletes one (only when no measurement uses it)."]),
        ("", ("tip", "Check the scale before measuring: draw a <b>Length</b> along a known dimension and compare the result."))])),

    ("Quantity takeoff", "area", lambda: _page("Quantity Takeoff & Measurements", "Lengths, areas, perimeters, volumes and counts from a scaled drawing.", [
        ("Before you start", "Set the page scale (see <b>Scale &amp; calibration</b>). If you pick a measuring tool on a page with no scale, the app asks for one first."),
        ("The tools", ("table", [("Length (L)", "Two clicks: start and end."), ("Polylength (P)", "Click along a run; finish with Enter, double-click or right-click."),
                                 ("Area (A)", "Click the corners in order; click the first corner or press Enter to close."),
                                 ("Perimeter (R)", "Same as Area; reports the boundary length."),
                                 ("Volume (U)", "Same as Area, multiplied by the <b>Depth</b> set in <i>Volume / Fill</i> before you start."),
                                 ("Count (N)", "Click each item; numbered badges appear; press Enter or right-click to finish the group."),
                                 ("Dynamic Fill (D)", "Click inside a room (see <b>Dynamic Fill</b>).")])),
        ("While drawing", ["The box beside the cursor shows the live segment length, angle, running total, area and volume.",
                           "Hold <b>Shift</b> to lock to 0° / 45° / 90° (or press <b>F8</b> to keep it on).",
                           "The green marker snaps to line ends, midpoints, corners, centres and intersections; <b>F3</b> turns snap off.",
                           "<b>Backspace</b> removes the last point; <b>Esc</b> cancels.",
                           "The pointer is a see-through cross and ring with a dark border, so the line under it stays visible; the red "
                           "dot in the middle is the exact point. To make it bigger or smaller, press <b>Esc</b> so nothing is selected "
                           "and move the <b>Pointer size</b> slider in Properties (a picture under it shows the new size)."]),
        ("After measuring", ["#", "Give the measurement a <b>Subject</b> in Properties (for example <i>Skirting – timber</i>). The next measurement of the same type reuses it.",
                             "Tick <b>Totals</b> in the Markups list to add up by subject.",
                             "Switch <b>Units</b> in the status bar if you need imperial or millimetres.",
                             "Export with <b>Export Excel…</b> or <b>Export CSV…</b> (see <b>Exporting</b>)."]),
        ("", ("tip", "Areas and volumes also store their perimeter; it shows in Properties, in the list (\"P …\") and in the export."))])),

    ("More measurements", "dimension", lambda: _page("Dimension, angle, radius, diameter and spot", "Measuring helpers in the <b>Measure</b> group. They are shown on the drawing but are not added to totals.", [
        ("", ("table", [("Dimension", "Click two points: a dimension line with arrows and the distance (needs a scale)."),
                        ("Angle", "Click the first arm, the corner (vertex), then the second arm: the angle in degrees (no scale needed)."),
                        ("Radius", "Click the centre, then a point on the circle (needs a scale)."),
                        ("Diameter", "Click two opposite points on the circle (needs a scale)."),
                        ("Spot", "Click once: labels the X / Y position in PDF points. The Markups list shows the same X / Y in its Quantity column.")]))])),

    ("Dynamic Fill", "fill", lambda: _page("Dynamic Fill", "Measure rooms, slabs, ceilings or hardscape areas by clicking inside them, or fill every room in a box at once: no corner-by-corner tracing.", [
        ("One room", ["#", "Set the page scale.", RT + " › <b>Dynamic Fill</b> (or press <b>D</b>).",
                   "Click anywhere inside the enclosed area.",
                   "The boundary is found and saved as an <b>area</b> measurement, named after the room name printed inside it (for example <i>OFFICE 1</i>)."]),
        ("Many rooms at once", ["#", RT + " › <b>Dynamic Fill</b> (or press <b>D</b>): the same tool as for one room. Clicking fills one room, dragging fills many.",
                   "<b>Drag a box</b> over the rooms, as for a snapshot. While you drag, a dashed box shows what you are choosing, and the readout beside the pointer gives its width, height and area at the page scale.",
                   "Every closed area lying wholly inside the box is filled: the rooms and also closed shapes inside them, such as desks. An area cut by the box edge is left out.",
                   "Each area is named after its room name, so the <b>Markups</b> list shows OPEN OFFICE, MEETING, STORE…",
                   "If some rooms have no name on the drawing, you are asked for a <b>first number</b>. Those rooms are named <i>Room 1</i>, <i>Room 2</i>… and get a numbered stamp in the middle of their own area, with the area's value just under it. A room whose name is found gets no stamp: its name is its Subject in the Markups list. The number offered is the next one not used in this PDF (1 in a new PDF); the next fill goes on from there.",
                   "Dynamic Fill stays on, so you can click the next room or drag the next box straight away. Rooms that are already filled are not filled twice.",
                   "There used to be a separate <b>Fill Area</b> button for the box. It gave exactly the same areas as Dynamic Fill, so it was removed (16 Dec 2026). Fills made with it are ordinary area measurements and can still be selected, edited and exported."]),
        ("A whole sheet in one box", "The box can cover most of a large sheet (A0, ARCH E): every room is found, also closets and small rooms "
                                     "(anything from 0.5 m² at the page scale) and rooms drawn in thin grey lines. Grid bubbles, tags, table rows "
                                     "and grey-filled walls are not rooms and are left out. Keep the title block out of the box: its boxes are closed "
                                     "areas too."),
        ("Desks, columns and other islands", "Closed shapes standing free inside a room (desks, columns, a stair core) are cut out of the "
                                             "room's area, so the area is the floor around them, as in Bluebeam. The room's number and value go to the free "
                                             "spot nearest its middle where they fit clear of the desks. Their text (DESK) does not name the room. A shape touching the wall was already left out."),
        ("Room labels", "The room's name and area text never cut the fill: the whole room is filled, also the floor under its label, "
                        "and the name is read from it (<i>OPEN OFFICE</i>, not <i>m2</i>). This also holds on a sheet made searchable with "
                        "OCR or a scan, where the letters are part of the page picture."),
        ("Where the value goes", "In a room named from the drawing, the measured value is written just under the room's printed name "
                                 "(and its printed area, if any), not on top of it. Where desks are in the way, it goes to the nearest free "
                                 "floor beside the name. The saved PDF shows it in the same place."),
        ("Gaps such as doorways", "Openings in the outline (door gaps, broken lines) let the fill leak out. Set <b>Fill gap</b> (in pt) in "
                                  "<i>Volume / Fill</i> to the width of the opening on the sheet (default 2 pt) and click again."),
        ("If something goes wrong", ("table", [("\"Click inside an enclosed area, not on a line\"", "You clicked on a line; click anywhere else inside the room (clicking on the room name or area text is fine)."),
                                               ("\"Already filled\"", "Every room in the box already has a Dynamic Fill area. Delete an area first to fill that room again."),
                                               ("\"That area is not enclosed\"", "Raise Fill gap, or trace that room with the Area tool."),
                                               ("Boundary too complex", "Use the Area tool for that space.")])),
        ("", ("tip", "The result is measured to the inside face of the walls and leaves out door swings, so it can read slightly under the area printed on the plan. Room names and other text do not stop the fill; the room name names the area. Drag its corner handles to adjust it like any area."))])),

    ("Markups", "callout", lambda: _page("Markups and editing", "Annotate drawings, then select, move, reshape, copy and style anything you drew.", [
        ("Markup tools", ("table", [("Text (T)", "Click where the text goes and type it."),
                                    ("Callout (Q)", "Click the arrow tip, an optional bend, then the text position; type the text."),
                                    ("Cloud (C)", "Drag or click two corners around the change."),
                                    ("Rectangle (B) / Ellipse (E)", "Drag or click two corners."),
                                    ("Polygon (G)", "Click the corners; Enter or click the first corner to close."),
                                    ("Line (J) / Polyline (Y) / Arrow (W)", "Click the points; Enter finishes a polyline."),
                                    ("Highlight (I)", "Drag across the area to highlight.")])),
        ("Select and edit", ["#", "Press <b>V</b> (or the Select button in the top bar) and click a markup.",
                             "Drag it to move it; drag a square handle to move one corner or point.",
                             "<b>Del</b> deletes it, <b>Ctrl+C</b> / <b>Ctrl+V</b> copies and pastes it at the cursor, <b>Ctrl+Z</b> / <b>Ctrl+Y</b> undo and redo (up to 200 steps)."]),
        ("Properties panel", ["<b>Subject</b> or <b>Text</b>, <b>Scale</b> (measurements), <b>Depth</b> (volumes), <b>Status</b>" + (", <b>Comment</b> and <b>Replies</b>." if COLLABORATION else " and <b>Comment</b>."),
                              "<b>Appearance</b>: colour, fill, opacity, No fill, line width, <b>line style</b> (solid, dashed or dotted) and text size.",
                              "<b>Line width</b> has a slider: the markup gets thicker or thinner on the drawing while you drag, and is saved "
                              "when you let go (one Undo step). The number box beside it takes an exact value.",
                              "<b>Zoom to</b>, <b>Use as tool default</b> (new markups of that type look the same) and <b>Delete</b>."]),
        ("Your name (author)", ["Until you set one, your Windows sign-in name is used.",
                                "To change it: in " + RT + " press <b>Esc</b> so nothing is selected, then type your name under <b>Reviewer</b> "
                                "in the Properties panel and press <b>Enter</b> (or click elsewhere).",
                                "It is used for new markups" + (", replies, your shared package file name" if COLLABORATION else "") +
                                " and the Comparison <i>Reviewer</i> field. Markups made earlier keep the name they were made with.",
                                "Clear the box to go back to your Windows name."]),
        ("", ("tip", "With no markup selected, the Properties panel sets the default colour and width (slider) for the current tool, the pointer size, and your reviewer name."))])),

    ("Markups list & issues", "list", lambda: _page("Markups list and issue tracking", "The bottom panel lists every markup and measurement, so nothing is missed.", [
        ("Columns", "#, Page, Type, Subject, Quantity, Scale, Status, Author, Date and Comment. Click a column heading to sort."),
        ("Find what you need", ["Type in <b>Filter</b> to search subjects, comments, authors and types.",
                                "Choose a status (Open, In Review, Resolved, Rejected), <b>Measurements</b> or <b>Markups</b>, and <b>All pages</b> or <b>Current page</b>.",
                                "Tick <b>Totals</b> to see quantities added up by subject and type."]),
        ("Track an issue", ["#", "Click a row: the drawing jumps to that markup and selects it. It works the other way too: click a markup on the "
                                 "drawing and its row is highlighted (its Type shows what it is, e.g. Area or Arrow), however the list is sorted.",
                            "Set its <b>Status</b> in the Properties panel (Open → In Review → Resolved or Rejected).",
                            "Add a <b>Reply</b> to explain what was done; it is stamped with your name and the time." if COLLABORATION else
                            "Write what was done in its <b>Comment</b>.",
                            "Filter by status to see what is still open."]),
        ("", ("tip", "Status colours: orange = Open, blue = In Review, green = Resolved, grey = Rejected."))])),

    ("Tool Chest", "props", lambda: _page("Custom Tool Chest", "Ready-made stamps, drawing symbols and standard comments, plus your own reusable markups.", [
        ("Place a tool", ["#", "Open the <b>Tool Chest</b> tab on the right.",
                          "Choose a set: <i>Stamps</i> (APPROVED, REVISED, FOR CONSTRUCTION, SUPERSEDED…), <i>Design symbols</i>, "
                          "<i>Construction symbols</i>, <i>AEC symbols</i> (door, window, outlet, light, smoke detector, sprinkler, diffusers, "
                          "WC, basin, north arrow, column) or <i>Review comments</i>. The symbols are explained in <b>Drawing symbols</b>.",
                          "Click a tool and then click the drawing, or drag the tool onto the drawing. <b>Esc</b> cancels."]),
        ("Save your own", ["#", "Draw and style a markup the way you want it, then select it.",
                           "Click <b>New set</b> to create a set (built-in sets cannot be changed), then <b>Add selected</b>.",
                           "<b>Remove</b> deletes the selected tool (or an empty set)."]),
        ("Share with the team", ["<b>Export my sets…</b> saves <b>all your own sets</b> (marked <i>(mine)</i>) in one small <i>.json</i> "
                                 "file, to send to colleagues or keep as a backup. It does not matter which tool is highlighted. "
                                 "Built-in sets are not exported, because everyone already has them; with no sets of your own, a "
                                 "message tells you how to make one.",
                                 "<b>Import sets…</b> adds the sets from such a file to your Tool Chest and tells you what was added. Your "
                                 "own sets are kept; a set with the same name is added as <i>(imported)</i>.",
                                 "The <i>.json</i> file is plain text that lists each tool's name, type, colour and size. You never need to "
                                 "open or edit it; Import reads it."]),
        ("In the saved PDF", "Stamps are written as real PDF stamps that look as on screen (rounded box, colour and words), so the words "
                             "show in Bluebeam, Acrobat and any viewer. Stamp words use Western European letters.")])),

    ("Drawing symbols", "symbol", lambda: _page("Drawing symbols", "Scalable, editable symbols for architectural drawings: grid bubbles, level datums, elevation marks, tags, revision clouds and more.", [
        ("Place a symbol", ["#", RT + " › Content › <b>Symbols</b>. The Tool Chest opens on <i>Design symbols</i>; choose "
                                 "<i>Construction symbols</i> in the list above it for more.",
                            "Click a symbol, then click the drawing (its top-left corner goes where you click), or drag it onto the drawing. "
                            "<b>Esc</b> cancels."]),
        ("The sets", ("table", [("Design symbols", "Grid bubble, Level datum, Interior elevation (sheet number and four views), Wall tag, "
                                                   "Rounded tag, Revision cloud + delta, Door swing."),
                                ("Construction symbols", "Cut-corner box, Round-top box, Letter box, X box, Diagonal box, Bowtie valve, Hexagon tag, Circle with bar."),
                                ("AEC symbols", "Door, window, outlet, light, smoke detector, sprinkler, diffusers, WC, basin, north arrow, column.")])),
        ("Edit it", ["<b>Double-click</b> a symbol to change its text in Properties. A symbol with several texts takes one line per text, "
                     "in order. For the Interior elevation: the sheet number, then the top, right, bottom and left views.",
                     "<b>Drag a corner handle</b> to make it bigger or smaller. It keeps its shape and the text grows with it.",
                     "<b>Turn 90°</b> turns it a quarter turn clockwise; <b>Mirror</b> flips it left to right. The text always stays upright.",
                     "<b>Appearance</b>: colour, line width, and a see-through fill (untick <b>No fill</b>)."]),
        ("In the saved PDF", "Save (Ctrl+S) and Export PDF write each symbol as one stamp made of real lines and text, so Bluebeam and "
                             "Acrobat show it exactly as on screen and can move or scale it. Symbol text uses Western European letters; "
                             "other characters print as ?."),
        ("", ("tip", "Like any markup, a symbol can be copied (Ctrl+C / Ctrl+V) or kept in your own Tool Chest set (Add selected)."))])),

    ("Erase Content", "erase", lambda: _page("Erase Content", "Remove everything inside a box or any shape on a sheet (text, lines and pictures): on one page, on all pages, or on the pages you choose.", [
        ("Steps", ["#", RT + " › Content › <b>Erase Content</b>.",
                   "Drag a box around what to remove, or <b>click the corners of any shape</b> (a tilted box, an L, a triangle) and "
                   "click the first corner again, press <b>Enter</b> or double-click to close it. <b>Esc</b> cancels.",
                   "A window shows a picture of the box. Choose <b>This page</b>, <b>All pages</b>, or <b>Pages:</b> and type them (for example 2-5, 8).",
                   "Type the <b>Reason for erasure</b> (for example <i>wall removed as per RFI 12</i>). It can be left empty and added later.",
                   "Click <b>Erase</b>. The box is now empty on those pages, and each of them gets an <b>Erased content</b> entry in the "
                   "Markups list."]),
        ("Tracking erasures in the model", ["#", "Each erased page has its own entry in the <b>Markups list</b>: Type <b>Erasure</b>, its page, "
                   "and the reason in the Comment column. Nothing is drawn on the sheet: the page stays clean, with no box or outline.",
                   "Click the entry in the list: Trace PDF opens its page and zooms on the erased area (no box or highlight is shown). "
                   "Open <b>Properties</b>.",
                   "Change the text under <b>Reason for erasure</b> if needed; it is saved when you click elsewhere.",
                   "Tick <b>Updated in Model</b> once the change is done in the model (Revit or other). Untick it to set it back.",
                   "To see all erasures: filter the list for <i>Erasure</i>. <b>Export CSV…</b> / <b>Export Excel…</b> list them with "
                   "Type Erasure, the reason and an <b>Updated in Model</b> column (Yes / No).",
                   "<b>Save</b> keeps the entries in the PDF: opening it again in Trace PDF brings them back with their reason and tick. "
                   "Other PDF programs (Bluebeam, Acrobat…) list each one in their <b>Comments / Markups</b> panel with subject <i>Erasure</i>, "
                   "the reason and <i>Updated in Model: Yes / No</i> as its text, and the status <i>Completed</i> when it is updated in "
                   "the model. Clicking it there goes to the erased place; nothing is drawn on the page there either. "
                   "A status or text changed in that program comes back when the PDF is opened in Trace PDF again."]),
        ("Good to know", ["Only what is inside the box is removed: lines and letters that cross its edge are cut exactly at the edge, "
                          "and the rest of the sheet is not touched. The content inside is really removed: its text can no longer "
                          "be found or copied.",
                          "Comments and markups that were already in the PDF (for example made in Bluebeam) are erased inside the box "
                          "too; the part outside stays visible but becomes part of the sheet. Your own Trace PDF markups stay, "
                          "except <b>pasted snapshots</b>: the part of a snapshot inside the box is erased too, and a snapshot "
                          "wholly inside the box is removed. The window's picture shows the snapshots, as on screen.",
                          "The same box is used on every chosen page. On a page of another size it keeps the same distance from the "
                          "nearest corner, so a title-block box stays in the title block.",
                          "<b>Undo</b> (Ctrl+Z) brings the content back and removes its Erased content entries. Deleting an entry does "
                          "not bring the content back. Your original PDF changes only if you save to it; "
                          "Save (Ctrl+S) writes the erased sheets to the file you save."]),
        ("", ("tip", "Typical use: remove an old date, stamp or revision note from every title block before reissuing a set."))])),

    ("Snapshot", "snapshot", lambda: _page("Snapshot", "Copy part of a sheet and paste it on other sheets at the same place, in one step.", [
        ("Steps", ["#", RT + " › Content › <b>Snapshot</b>.",
                   "Drag a box around the part of the sheet to copy. <b>Esc</b> cancels.",
                   "Choose where it goes: <b>At the same place on all other pages</b>, <b>At the same place on pages:</b> (for example "
                   "2-5, 8), or <b>Where I click (on any page)</b>.",
                   "Click <b>Paste</b>. With <i>Where I click</i>, go to any page and click: the copy's top-left corner goes there."]),
        ("Move, resize and rotate a copy", ["#", "Press <b>V</b> and click the copy. A box with four square corner handles and a round handle "
                                            "above it appears.",
                                            "Drag inside the box to <b>move</b> it.",
                                            "Drag a <b>corner</b> to make it bigger or smaller. It keeps its shape (the picture is never stretched) and "
                                            "the opposite corner stays where it is.",
                                            "Drag the <b>round handle</b> around the box to <b>rotate</b> it. It turns about its centre and clicks to "
                                            "every 15° (0°, 15°, 90° …) when you come close.",
                                            "Or type the values in Properties › <b>Position, size and rotation</b>: <b>X</b> and <b>Y</b> (the "
                                            "top-left corner before rotating, in points), <b>Width</b>, <b>Height</b> (with <b>Keep proportions</b> "
                                            "ticked, changing one changes the other) and <b>Rotation</b> in degrees. Each value is applied when you "
                                            "press Enter or leave the box."]),
        ("Good to know", ["Each copy is a markup: <b>Del</b> removes it, Ctrl+C / Ctrl+V copies it (with its size and rotation).",
                          "A copy covers what is under it, like a sticker. On pages of the same size it goes exactly where the box was; "
                          "on a page of another size it keeps the same distance from the nearest corner. A page too small for it is skipped.",
                          "The snapshot copies what you see in the box, including comments and markups that were already in the PDF "
                          "(for example made in Bluebeam). It keeps the sheet as it was when you took it; later changes to that sheet "
                          "do not change the copies.",
                          "Save (Ctrl+S) and Export PDF draw it into the pages as real lines and text, sharp at any zoom, rotated as on "
                          "screen, and store it once however many pages use it."]),
        ("", ("tip", "Typical use: put a key plan, a stamp block or a standard note on every sheet of a set."))])),

    ("Watermark", "watermark", lambda: _page("Watermark", "Put a word such as DRAFT, or a picture such as your logo, on all pages or chosen pages.", [
        ("Steps", ["#", RT + " › Content › <b>Watermark</b>.",
                   "<b>Text</b> tab: type the text, choose the <b>Font</b> (see below), the <b>Font size</b> (or tick <b>Auto-fit to page</b>) and the "
                   "<b>Colour</b>. <b>Image</b> tab: <b>Choose Image…</b> (PNG, JPG, BMP or TIFF) and set its <b>Width</b> as a share of the page width.",
                   "Set <b>Opacity</b>, <b>Rotation</b> (degrees: -45 runs down to the right, 45 up to the right), <b>Position</b> "
                   "(centre, a corner or an edge), <b>Layer</b> and <b>Pages</b> (all, this page, or for example 2-5, 8).",
                   "To put it anywhere else, <b>drag it in the preview</b>. Position changes to <i>Custom (dragged)</i>; the same place "
                   "is used on every chosen page.",
                   "Use ‹ and › to look at other pages, then click <b>Add</b>."]),
        ("Good to know", ["<b>Behind content</b> puts it under the drawing, so lines stay on top. Where a sheet is filled white "
                          "it is hidden; the preview shows the real result a moment after each change, so you see this before "
                          "adding. Choose <b>On top of content</b> then.",
                          "The watermark becomes part of the sheet (text stays text, an image keeps its sharpness). <b>Undo</b> "
                          "(Ctrl+Z) removes it; Save (Ctrl+S) writes it to the file you save.",
                          "The window remembers your last watermark, so the next set needs no retyping (except the font: see below)."]),
        ("Font", ["The list has the six PDF fonts (Helvetica, Times, Courier and their bold) and common Windows fonts: Arial, "
                  "Calibri, Times New Roman, Verdana, Tahoma, Segoe UI, Georgia, Trebuchet MS, Courier New, Consolas, "
                  "ISOCPEUR and more, each shown in its own look. Only the fonts on this PC are listed.",
                  "When the window opens, Trace PDF reads the text of the PDF (up to its first 50 pages) and finds the font most of "
                  "its letters use. If that font is in the list (same font, same weight), it is chosen; the line under the box "
                  "says which font and how much of the text uses it.",
                  "If the PDF's font is not on this PC, or the PDF has no readable text (a scan), the box is left blank "
                  "(<i>Choose a font</i>): pick one yourself. Until you do, Helvetica is used.",
                  "You can always choose another font. A Windows font is put into the PDF with only the letters used, so the "
                  "file grows by a few KB."]),
        ("", ("tip", "Typical use: DRAFT or FOR REVIEW across every sheet before sending a set out for comments."))])),

    ("Edit Text", "text", lambda: _page("Edit Text", "Change the sheet's own words (a room name, a note, a date) where they are.", [
        ("Steps", ["#", RT + " › Content › <b>Edit Text</b>.",
                   "Point at any text on the sheet: its line gets a blue outline.",
                   "Click it. A text box opens right on the line with its words selected (as in Bluebeam). Type the new words.",
                   "Press <b>Enter</b> (or click elsewhere). The old words are replaced in the same place, size and colour; they are never written twice. <b>Esc</b> leaves them as they were."]),
        ("Good to know", ["One line is changed at a time. Leave the words empty to remove them.",
                          "The new words use the nearest standard PDF font (Helvetica, Times or Courier, bold or italic as the "
                          "old text was), so they can look a little different from a special font.",
                          "Scanned sheets have no real text: run <b>OCR all pages</b> first. On a scanned sheet the printed words are cleared from the picture and the new words are written over the same spot, at the printed size, weight and colour. Text written at a slant cannot be edited.",
                          "Comments and markups already in the PDF (for example from Bluebeam) are not touched.",
                          "<b>Undo</b> (Ctrl+Z) brings the old words back; <b>Save</b> (Ctrl+S) writes the change to the file you save."])])),

    ("OCR, search & sheet index", "text", lambda: _page("Find, OCR, text search and sheet index", "Find any text, make scanned sheets searchable, and read sheet details automatically.", [
        ("Find text in any PDF (Ctrl+F)", ["#", "Press <b>Ctrl+F</b>, or click the magnifier on the top bar. The Find bar opens under the ribbon "
                                           "with the cursor in it. It works on every screen that shows a PDF: Review &amp; Takeoff, "
                                           "Overlay Pages, Markup Comparison and the PDF tools.",
                                           "Type a word, number or phrase (<i>A-102</i>, <i>FIRE EXIT</i>) and press <b>Enter</b>. "
                                           "Capitals and spacing do not matter.",
                                           "The first match is shown and zoomed to: every match on that page is marked in yellow, the "
                                           "current one in orange. The bar says where you are, for example <i>3 of 12 · page 4</i>.",
                                           "<b>Enter</b> (or the down arrow) goes to the next match, <b>Shift+Enter</b> (or the up arrow) "
                                           "to the previous one; after the last match it starts again at the first.",
                                           "<b>Esc</b> or the <b>×</b> closes the bar and removes the marks."]),
        ("Find on each screen", ["<b>Review &amp; Takeoff</b>: the drawing in the tab in front, including scanned pages (read with OCR "
                                 "the first time).",
                                 "<b>Overlay Pages</b>: both PDFs; the bar says <i>Earlier</i> or <i>Revised</i>, and the sheet pair "
                                 "with the match is shown. Marks follow the alignment of their layer.",
                                 "<b>Markup Comparison</b>: both PDFs (<i>Marked PDF</i> / <i>Updated PDF</i>), in Side-by-side and "
                                 "Split line. An updated page that no marked page pairs with is shown on its own on the right.",
                                 "<b>PDF tools</b> (Split, Remove Pages, Extract, Compress, OCR PDF…): the page's thumbnail is scrolled "
                                 "into view and labelled <i>1 match found</i>. The pages you chose are not changed.",
                                 "Overlay, Markup Comparison and the PDF tools search the PDF's own text. A scanned PDF has none: "
                                 "run <b>OCR PDF</b> first, or open it in Review &amp; Takeoff.",
                                 "No match: the bar says <i>No matches</i> in red."]),
        ("Search panel (Review &amp; Takeoff)", ["#", "Open the <b>Search</b> tab on the right.", "Type a room name, tag, note or a whole phrase (<i>SECTION A-A</i>) and press <b>Find</b> or <b>Enter</b>. Capitals and spacing do not matter.",
                    "Click a result to jump to it on the drawing."]),
        ("Scanned drawings (OCR)", ["Pages with no real text are read with OCR automatically the first time they are searched.",
                                    "<b>OCR all pages</b> (Sheets group) reads the whole set in advance; <b>OCR this page</b> in the Search tab reads the current one.",
                                    "OCR takes a few seconds per sheet and works offline."]),
        ("Sheet index", ["#", "Click <b>Sheet index</b>. Its window offers <b>Default</b> and <b>Manual</b>.",
                         "<b>Default</b> reads each page's sheet number, title and revision from its title block, as before.",
                         "<b>Manual</b>: click <b>Select</b> and drag a box around the sheet number; the window then asks straight away for a box around the title (Esc skips it). Both are read from the same place on every page and joined with a dash: <i>A-101 - GROUND FLOOR PLAN</i>. You can change the joiner.",
                         "Need more? Click <b>+ Add part</b> and drag a box around it (a revision, a date, a second title line), up to six parts: <i>A-101 - GROUND FLOOR PLAN - REV C</i>. The ✕ of an added part removes it.",
                         "Click <b>Build index</b>. The list appears in the Search tab (click to open a sheet) and the thumbnails show <i>A-101 · P02</i>.",
                         "<b>Export to Excel…</b> saves the index (page, page label, sheet number, title, revision, entry; in Manual, one column per part) as an .xlsx file. <b>Export PDF</b> turns it into PDF bookmarks."]),
        ("", ("tip", "Sheet titles are found best when the title block has a \"TITLE\" or \"DRAWING TITLE\" label and a \"REV\" label."))])),

    ("Page Labels", "label", lambda: _page("Page Labels (Name Builder)", "Name every page from text in its title block, instead of Page 1, 2, 3.", [
        ("Steps", ["#", RT + " › <b>Page Labels</b>, or right-click a page thumbnail › <b>Page Labels (Name Builder)…</b>.",
                   "Click <b>Select</b> and drag a box around the sheet number on the drawing. It becomes <b>{Box 1}</b> and its text is shown.",
                   "Click <b>Select</b> again and box the sheet title: <b>{Box 2}</b>. Edit the <b>Page name</b> pattern if you like, for example <i>{Box 1} - {Box 2}</i>. (Patterns saved before 18 Dec 2026 with {OCR1}, {OCR2} still work.)",
                   "Tick <b>Use OCR where a box has no text</b> for scanned sheets.",
                   "Click <b>Read all pages</b> and check the list; double-click a label to correct it.",
                   "Click <b>Apply</b>."]),
        ("Good to know", ["Each box is read from the <b>same position on every page</b>, so it works for sets with one title-block layout.",
                          "A page where the boxes are empty keeps \"Page n\".",
                          "<b>Rename page…</b> on a thumbnail changes just one label; <b>Reset to page numbers</b> removes them all.",
                          "The same right-click menu also has <b>Add New Page</b> (a blank page of the same size after it), <b>Copy Page</b> "
                          "(a duplicate after it, with its markups and scale) and <b>Delete Page</b> (asks first; its markups go with it). "
                          "Later pages and labels move up or down; <b>Save</b> (Ctrl+S) writes the new page order to your PDF.",
                          "To change the page order, drag a thumbnail to its new place (a blue line shows where it goes). Its markups, "
                          "scale, label and sheet links move with it.",
                          "Exported PDFs carry the labels for Acrobat and Bluebeam (round brackets become square brackets in the PDF)."])])),

    ("Batch Link", "next", lambda: _page("Batch Link", "Turn every sheet reference into a clickable link.", [
        ("Steps", ["#", RT + " › <b>Batch Link</b>.",
                   "References to other sheets in the set (A-501, 3/A-501, long project codes) become blue dashed boxes.",
                   "<b>Double-click</b> a blue box to jump to that sheet (or select it and use <b>Go to page</b> in Properties)."]),
        ("Good to know", ["Links are found by matching text against the sheet numbers of the set, so each sheet needs a readable number in its title block (check with <b>Sheet index</b>).",
                          "Scanned sets: run <b>OCR all pages</b> first.",
                          "Running Batch Link again replaces the previous links instead of adding duplicates.",
                          "<b>Export PDF</b> writes them as real PDF links."])])),

    ("Batch Slip Sheet", "reset", lambda: _page("Batch Slip Sheet", "Replace outdated sheets with revised ones and keep your markups, measurements and links.", [
        ("Steps", ["#", RT + " › <b>Slip Sheet</b>.",
                   "Choose one or more revised PDFs (hold Ctrl to pick several).",
                   "Choose what happens to the old sheets: keep each one <b>right after its new sheet</b>, keep them <b>at the end of the set</b>, "
                   "or <b>remove</b> them so the set holds only the revised sheets. Tick <b>Stamp … SUPERSEDED</b> to put a red box across kept "
                   "old sheets. Click <b>Replace sheets</b> (or Cancel to stop). Your choice is remembered for next time.",
                   "Each revised sheet is compared with its sheet in your set. Only the sheets that really changed are replaced; "
                   "the message lists the sheets replaced, the new sheets added and the sheets left as they were because nothing changed."]),
        ("How revised sheets are found", ["<b>Matching.</b> A revised sheet is paired with the sheet that has the same sheet number in "
                                          "the title block (for example A-102), wherever it is in the set. A sheet whose number cannot be "
                                          "read is paired by its look, words and page size, as in the Overlay tool, but only with a sheet "
                                          "that looks the same. A single-sheet PDF can also be matched by the sheet number in its file name.",
                                          "<b>Comparing.</b> Each pair is drawn and lined up, so a sheet that was only plotted a few points "
                                          "off is not a change. Then lines, shapes, symbols, fills, text and dimensions are compared, the "
                                          "same way the Markup Comparison finds its differences, and the PDF comments (clouds, notes, "
                                          "stamps) are compared by type, place and text. A wall or a view that moved on the sheet counts as "
                                          "a change.",
                                          "<b>Unchanged sheets stay.</b> A sheet with no change is not replaced: it keeps its page, its "
                                          "markups and its place, and gets no old copy or SUPERSEDED stamp. If no sheet in the chosen PDFs "
                                          "changed, nothing is replaced and the message says so.",
                                          "<b>New sheets are added.</b> A revised sheet whose number is not in your set (for example A-104 "
                                          "in a set that ends at A-103) is added after the sheet with the nearest lower number.",
                                          "A revised page that has no readable number and looks like none of your sheets is left out and "
                                          "named in the message, as is a number the revised PDF holds twice.",
                                          "Very small edits, about 8 square points of ink or less (a 3 pt gap cut in a thin line), are below "
                                          "what the comparison counts as a change, so it does not react to font smoothing and plot noise.",
                                          "Old sheets kept by an earlier slip are never replaced again, stamped or not: slipping a newer A-102 "
                                          "later replaces only the current A-102, and that one is kept as old too.",
                                          "Picking several revised PDFs that hold the same sheet: they are applied in turn, so the <b>last</b> "
                                          "file wins and the earlier one becomes an old sheet."]),
        ("What happens to your work", ["Markups, measurements, scales and links move onto the new sheet, lined up automatically.",
                                       "If you kept the old sheets, their SUPERSEDED copies keep the original markups.",
                                       "Undo history is cleared after a slip sheet; reopen the original PDF to start again.",
                                       "Markups on unchanged sheets stay exactly where they were.",
                                       "Files with no matching sheet are listed as skipped.",
                                       "Your original PDF is never changed."]),
        ("", ("tip", "Moved measurements can differ by up to about 1 % where the revised sheet was re-scaled. Check key quantities afterwards."))])),

    ("Collaboration", "merge", lambda: _page("Collaborative review", "Review the same drawing with colleagues without overwriting each other's work.", [
        ("Threaded comments", "Every markup has a <b>Status</b>, a <b>Comment</b> and <b>Replies</b> (with author and time)."),
        ("Your name (author)", "Set it under <b>Reviewer</b> in the Properties panel (see <b>Markups</b>); it names your shared package file."),
        ("Live sync over the network", ["#", "Put the drawing somewhere everyone can reach, and agree a shared folder on the project drive.",
                                        "Each reviewer opens the <b>same PDF file name</b> and clicks <b>Sync folder…</b> to choose that folder.",
                                        "Click <b>Live sync</b>. Your changes are published after each edit, and colleagues' changes merge in within seconds.",
                                        "<b>Sync now</b> merges immediately (useful when Live sync is off)."]),
        ("By e-mail or another tool", ["<b>Export package</b> saves your markups as <i>&lt;drawing&gt;__&lt;your name&gt;.tracepdf.json</i>; the receiver uses <b>Import &amp; merge</b>.",
                                       "<b>Export XFDF</b> / <b>Import XFDF</b> exchange markups with Bluebeam Revu and Adobe Acrobat."]),
        ("How merging works", "New markups are added; when two people changed the same markup, the newer change wins; replies from both are kept."),
        ("", ("warn", "Sync matches files by drawing file name. Everyone must open the same PDF (same name) for their markups to meet."))])),

    ("Exporting", "export", lambda: _page("Exporting", "Getting your results out of the app.", [
        ("", ("table", [("Export Excel… / Export CSV…", "(Markups list) One row per markup: page, type, subject, quantity, unit, perimeter, scale, depth, "
                                                         "status, author, dates and comment. Excel adds a <b>Totals</b> sheet. Units follow the status-bar setting."),
                        ("Export PDF", "(Sheets group) A copy of the drawing with your markups as real PDF annotations (author, subject, quantity "
                                       "and comment in each), " + ("Batch Link links, " if BATCH_LINK else "sheet links, ") + "bookmarks from the sheet index or page labels, page labels, and "
                                       "searchable text on scanned pages. Every markup looks as in the app: areas, highlights and filled "
                                       "shapes with their see-through fill, outline and value; clouds with their scallops; callouts with "
                                       "their line, bend and arrow head; arrows with the same head; text in full. Bluebeam and Acrobat "
                                       "also know the clouds and callouts as clouds and callouts."),
                        *([("Export package / XFDF", "(Collaborate group) Markups only, for colleagues or Bluebeam / Acrobat.")] if COLLABORATION else []),
                        ("Markup Comparison reports", "(Markup Comparison tab) Annotated PDF, Excel report, PDF report or CSV report. "
                                                      "The Excel report first asks which results to list: tick Verified resolved, Verified "
                                                      "unresolved, Needs human review and / or Unreadable.")]))])),

    ("Overlay Pages", "layers", lambda: _page("Overlay Pages", "See exactly what changed between two revisions of a drawing set.", [
        ("Steps", ["#", "Click the <b>Overlay Pages</b> tab (or its card on Home). Its start screen opens: the PDFs on the left, how it works on the right.",
                   "Browse to the <b>Earlier PDF</b> and the <b>Revised PDF</b>, then click <b>Compare revisions</b>.",
                   "When it is ready, the overlay opens: red = only in the earlier revision, blue = only in the revised one, dark = unchanged."]),
        ("Moving through the set", ["Sheets are paired by drawing number; the right panel shows how many pairs matched and which pages did not.",
                                    "Use <b>Previous sheet</b> / <b>Next sheet</b> (Ctrl+PgUp / Ctrl+PgDn), the thumbnails, or the <b>Earlier</b> / <b>Revised</b> lists to pair any two pages."]),
        ("Layers", ["The ribbon buttons <b>Earlier</b> and <b>Revised</b> (or the ticks in the right panel) show or hide each layer; a button that is on has a box in its layer colour. Use the sliders to fade them.",
                    "If you turn both off, the app asks which one to show instead of leaving a blank sheet.",
                    "Right-click <b>Earlier</b> or <b>Revised</b> › <b>Get Settings</b> to change its colour (red and blue by default); the choice is remembered."]),
        ("Changing a PDF", ["<b>Browse…</b> beside the Earlier or Revised list picks another PDF for that side; the overlay is prepared again with it.",
                            "Right-click a thumbnail (the Earlier PDF's pages) for <b>Add New Page</b>, <b>Copy Page</b> or <b>Delete Page</b>: "
                            "you choose where to save the changed Earlier PDF, then the overlay is prepared again with it."]),
        ("Lining up", ["Automatic alignment is applied when the two sheets match well; the status bar says how well, for example <i>sheets lined up automatically (95 % match)</i> or <i>the sheets already line up (99 % match)</i>.",
                       "If the outlines are doubled, click <b>Drag to align</b> and drag the drawing, or type Horizontal / Vertical (pt), Rotation (°) and Scale (%).",
                       "<b>Reset alignment</b> returns to the automatic position.",
                       "<b>Ctrl+Z</b> undoes a drag, a typed value or a reset; <b>Ctrl+Y</b> redoes it (for the sheet pair on screen)."]),
        ("", ("tip", "Zoom in for detail: a moment after you stop zooming, both sheets are redrawn at full PDF quality for your screen."))])),

    ("Markup Comparison", "compare", lambda: _page("Markup Comparison", "Check that a client's comments were carried out in the updated drawing.", [
        ("Steps", ["#", "Click the <b>Markup Comparison</b> tab (or its card on Home). Its start screen opens: the PDFs and the view on the left, how it works on the right.",
                   "Choose the <b>Marked PDF</b> (with the client's comments) and the <b>Updated PDF</b>.",
                   "Under <b>View</b>, pick <b>Side-by-side</b> (the two sheets next to each other) or <b>Split line</b> (one sheet with a line you "
                   "drag across: marked PDF on the left of it, updated PDF on the right), then <b>Run comparison</b>.",
                   "Progress shows each comment being checked; the results open when it finishes.",
                   "<b>If the PDFs look swapped</b>: when the Marked PDF has no markups but the Updated PDF has some, a window "
                   "<i>Check the two PDFs</i> opens first and names both files with their markup counts. <b>Close</b> (the default, also Esc) "
                   "starts nothing: swap the two PDFs (Browse… in each box) and click Run comparison again. <b>Run anyway</b> compares the PDFs "
                   "as they are. In every other case the comparison starts at once, as before.",
                   "If the progress stops moving (for example it stays at 16 % for a minute or more), click <b>Refresh</b> (the green "
                   "round arrow at the end of the top bar, or press F5). It restarts the PDF engine and the comparison starts again from the "
                   "beginning; the results are the same. Refresh also runs again a comparison that was still running when Trace PDF was closed."]),
        ("Reading the results", ("table", [("<span style='color:#2f9e44'>Verified resolved</span>", "Evidence shows the change was made at the place the client marked. Examples: the requested tag is printed at the marked spot or placed right next to it (its arrow may have moved a little); "
                                            "everything under an X is gone (not just moved); a ticked item is still there; the curve or fill the comment names was removed / added at the arrow; a requested dimension is now printed."),
                                           ("<span style='color:#e03131'>Verified unresolved</span>", "Evidence shows it was not made."),
                                           ("<span style='color:#9a6700'>Needs human review</span>", "Not certain; check it yourself. Typical: design comments (move, resize, fix, make legible), a tag moved far away, or the change shown another way (e.g. a hatch instead of a tag)."),
                                           ("<span style='color:#1c7ed6'>Unreadable</span>", "The comment could not be read.")])),
        ("Reviewing a request", ["#", "Click a request in the list (filter by result or search at the top).",
                                 "The marked and updated sheets zoom to it side by side (untick <b>Sync views</b> in the status bar to move them separately), "
                                 "or, in <b>Split line</b>, on one sheet: drag the blue line to wipe between the marked and the updated drawing. "
                                 "Switch any time with <b>View › Side-by-side / Split line</b> on the Markup Comparison tab. "
                                 "Coloured boxes: red = delete, yellow = modify, green = add; dashed grey = not verified.",
                                 "The detail panel shows what was requested, what was found and why, with two small pictures of the place: "
                                 "the marked PDF on the left, the updated PDF on the right (point at one to see which is which).",
                                 "If a value was misread, correct it under <b>Correct the reading</b> and click <b>Re-check this request</b>.",
                                 "To overrule the verdict, choose a result, enter your name and a reason, and click <b>Apply override</b>."]),
        ("Moving between pages", ["The <b>Pages</b> panel, between the request list and the sheets, shows every page of the marked PDF: "
                                  "the page number, the sheet number from its title block (for example Z-110.0) and how many requests are on it.",
                                  "Click a page to open it next to its matching updated page, the whole sheet in view. All the result boxes on that "
                                  "page are drawn; click one to see its request. Scroll the panel to see more pages; drag its edge to make the pictures bigger.",
                                  "When you choose a request or step to a difference, the panel lights up its page.",
                                  "Need more room for the sheets? Click the <b>x</b> at the top right of the panel. A slim <b>Show all pages</b> bar "
                                  "stays in its place: click it to bring the pages back. Trace PDF remembers your choice for the next comparison."]),
        ("Differences (the magenta clouds)", ["The comparison also compares the two whole sheets, the client's markups left out, as the "
                                              "Difference clouds of Bluebeam Revu's Compare Documents do. Every place where the drawing changed "
                                              "gets a <span style='color:#cc1a99'>magenta cloud</span>, also where nobody commented: a new blank "
                                              "tag, a new or moved line, a changed fill or line weight, changed text.",
                                              "The line under the result counts says how many differences there are and how many have no client "
                                              "comment on them.",
                                              "To list them, choose <b>Differences (N)</b> in the filter above the list (D001, D002 …, sheet by "
                                              "sheet, top to bottom). <b>Next difference</b> and <b>Previous difference</b> on the ribbon step "
                                              "through them; a click inside a cloud selects it.",
                                              "Only what really changed is clouded. A large change gets several small clouds hugging its changed "
                                              "parts (they share one D number), not one cloud over the whole drawing. A view or title that was only "
                                              "moved on the sheet, words that only moved, and tiny specks from font smoothing or line edges are not "
                                              "differences; a real change inside a moved view still is.",
                                              "The detail panel says what changed (added, removed or changed; text added, removed or moved) and which "
                                              "request, if any, covers that place. A request's detail lists the differences in its area. "
                                              "<i>Changed: lines or shapes only, no text changed</i> means lines were both added and removed there "
                                              "(for example a line moved or a hatch redrawn) but no words of text were added or removed.",
                                              "A cloud only says that the drawing changed there, not whether the change was wanted: check it on the "
                                              "two sheets.",
                                              "<b>Outside the sheet.</b> When the updated PDF has markups on the workspace round its sheets "
                                              "(reference pictures, callouts, arrows, clouds, as Bluebeam sets have), they are compared too: a "
                                              "picture added, removed, replaced or moved, an arrow pointing elsewhere, a callout with new words, "
                                              "each gets a cloud there and a line such as <i>Changed outside the sheet: picture moved by 0, 150 "
                                              "pt</i>. Both sheets show their workspace; the updated sheet shows its markups round the sheet "
                                              "(the sheet itself stays clean). Markups that stayed the same are not clouded.",
                                              "The clouds are <b>hidden</b> when a comparison finishes or is opened, so the result boxes "
                                              "are easy to see. Click <b>Show differences</b> on the ribbon to show them (click again to hide). "
                                              "<b>Next difference</b>, <b>Previous difference</b> and the <b>Differences (N)</b> filter show "
                                              "them too. The exported reports always include the differences.",
                                              "A comparison made before 21 December 2026 finds its differences again (once, in the background) "
                                              "the first time it is opened, so it gets the newest clouds too (round the sheet as well)."]),
        ("Highlight selected tag only (crowded sheets)", ["#",
                  "It is <b>off</b> each time the app starts: every result box, and the client's own markups, show in their colours.",
                  "Turn it on in either of two ways: tick <b>Highlight selected tag only</b> under the search box in the Requests panel, or click "
                  "<b>Selected tag only</b> in the <i>Review</i> group of the Markup Comparison ribbon. Both stay in step.",
                  "Click a request (in the list, or its box on a sheet). Its box keeps its colour and is drawn on top; every other box turns "
                  "<b>grey</b>. On the marked sheet the client's markups turn grey too, except the selected request's own markup, which stays in colour.",
                  "Click another request: the colour moves to it at once. It works in <i>Side by side</i> and <i>Split line</i> views.",
                  "Untick the box (or click the ribbon button again) to see every colour again."]),
        ("More", ["<b>Merge selected</b>: Ctrl+click several requests from the same page to treat them as one.",
                  "Exports: <b>Annotated PDF</b>, <b>Excel report</b>, <b>PDF report</b>, <b>CSV report</b>.",
                  "<b>Excel report</b> asks which results to list on its Requests sheet: tick any of <i>Verified resolved</i>, "
                  "<i>Verified unresolved</i>, <i>Needs human review</i> and <i>Unreadable</i> (each shows how many there are). "
                  "The Summary sheet still counts all of them. Your last choice is remembered.",
                  "Each row of the Excel report holds exactly one snapshot of the marked PDF and one of the updated PDF. The pictures "
                  "belong to their cells: hiding, filtering, sorting or resizing rows in Excel takes the pictures along, so they never pile up.",
                  "The annotated PDF colours each box by its result (green, red, amber, blue) with a label such as <i>R3  Verified resolved</i>, "
                  "a results legend on every sheet, and a summary page at the end listing every request (click a row to go to its sheet).",
                  "The differences are magenta cloud markups (subject <i>Difference</i>) under the result boxes, listed after the summary; "
                  "the Excel report has a <i>Differences</i> sheet, the PDF report a differences table, and the CSV file lists them after "
                  "the requests (Review ID D001 …, Colour DIFFERENCE)."])])),

    ("Troubleshooting", "keys", lambda: _page("Troubleshooting and questions", "Common messages and what to do.", [
        ("", ("table", [("\"The Updated PDF has markups, but the Marked PDF has none\"", "Markup Comparison reads the client's comments from the Marked PDF only. "
                         "Click Close, put the client-marked PDF in Marked PDF and the new drawing in Updated PDF, then Run comparison. Run anyway if they are right as they are."),
                        ("Two snapshots on top of each other in an Excel report", "Reports made before 15 December 2026 pinned each picture by its top corner only, so "
                         "filtering, sorting or resizing rows in Excel slid one picture over the next. Export the report again: each picture now stays in its own cell."),
                        ("A measuring tool asks for a scale", "The page has no scale yet: choose the printed scale, or cancel and use Calibrate."),
                        ("No green snap marker", "Scanned sheets have no vector lines to snap to; snapping works on CAD-made PDFs. Check SNAP is on (F3)."),
                        ("\"No vector snap points on this page\"", "Same as above: click by eye and zoom in for accuracy."),
                        ("Dynamic Fill says not enclosed", "Raise Fill gap (Volume / Fill group), or use the Area tool."),
                        ("Search finds nothing on a scan", "Run <b>OCR all pages</b> first; very low-resolution scans may not read."),
                        ("\"The PDF engine stopped unexpectedly and is retrying automatically\"", "The app recovered by itself and continues; the result is still correct. If it happens often on one computer, ask IT to check that PC; on a PC with a known faulty CPU core, IT can set Trace PDF to avoid that core (Technical Guide, chapter 4)."),
                        ("Trace PDF closed by itself", "Start it again: it says it closed unexpectedly and offers to reopen your latest work. "
                         "Nothing up to your last change is lost: Review & Takeoff saves every markup as you make it, and Overlay "
                         "and Markup Comparison results are kept (File › Recent work). If it happens again, send IT the file "
                         "<b>run\\crash.log</b> from the Trace PDF folder: it shows where it stopped."),
                        ("The sheet looks soft just after zooming", "Normal for a moment: it turns sharp about a fifth of a second after the "
                         "wheel stops, and also when you pause while dragging. If it stays soft, press <b>F5</b> (Refresh)."),
                        ("Stamp words missing in an exported PDF", "PDFs exported before 9 December 2026 wrote stamps as empty boxes. "
                         "Open the drawing again (File › Recent work) and Export PDF once more: the words are there now."),
                        ("Where is Batch Link?", "Hidden for now. Links already in a drawing still work and still export."),
                        ("Edit Text writes the new words under the old ones", "Fixed on 14 December 2026. On a scanned sheet made searchable "
                         "with OCR, the old printed words stayed and the new ones were written a little lower. The printed words are now "
                         "cleared and the new words go exactly where they were."),
                        ("Markups turn into part of the drawing after saving", "Fixed on 14 December 2026. A saved PDF opened again "
                         "now gives its markups back as markups, selectable and listed. PDFs saved before then: their markups also come "
                         "back, read as comments (as from Bluebeam)."),
                        ("Exported cloud is a plain box, or a callout has no line", "Fixed on 15 December 2026. Save PDF now "
                         "draws clouds with their scallops and callouts with their line and arrow head, as on screen."),
                        ("Comments from Bluebeam or Acrobat look different (crossed arrows, text in the wrong place)", "Fixed on "
                         "22 December 2026. They are now shown exactly as their own program drew them. A drawing that you opened "
                         "before then in <b>Recent work</b> was already changed: open its original PDF again (File › Open). A PDF "
                         "that you saved with an older Trace PDF keeps the changed look; use the original from the reviewer."),
                        ("\"list index out of range\" when a PDF is opened", "Fixed on 22 December 2026. The PDF names only some of "
                         "its pages (for example after joining several PDFs). It opens now; the pages without a name show their number."),
                        ("The drawing jumps or moves sideways while scrolling", "Fixed on 22 December 2026. Pages keep their place "
                         "on the screen when you scroll and turn pages; one notch of the wheel turns one page."),
                        ("Dynamic Fill counts the desks in the room's area", "Fixed on 15 December 2026. Closed shapes inside a room are "
                         "now cut out of its area (fill the room again to update an older one)."),
                        ("Exported area or highlight shows only an outline", "Fixed on 14 December 2026. Areas, highlights and filled "
                         "shapes now keep their see-through fill and colour in the saved PDF, and an area shows its value (for example "
                         "4,382.20 m²) in the middle, as in the app. Save or Export PDF again to get it."),
                        ("Comparison stops: \"Annot is not bound to a page\"", "Fixed on 14 December 2026. A grouped Bluebeam markup (or a "
                         "reply to a reply) in one of the PDFs stopped Markup Comparison at 3 % and kept Overlay Pages from naming the "
                         "sheets. Grouped markups and replies now work everywhere; nothing needs to be ungrouped."),
                        ("Page thumbnails on the left blink (grow and shrink)", "Fixed on 10 December 2026. At some window heights, for "
                         "example with the Find bar open, the scroll bar kept appearing and disappearing and the thumbnails resized with it. "
                         "The panel now always keeps room for the scroll bar."),
                        ("Markups list Type is blank for symbols", "Fixed on 10 December 2026: on the dark theme the dark symbol colour is "
                         "shown lighter in the list, so <i>Symbol</i> reads on every row. Install the current build."),
                        *([("Live sync shows nothing from colleagues", "Everyone must open the same PDF file name and choose the same shared folder.")] if COLLABORATION else []),
                        ("Quantities look wrong", "Check the Scale in the status bar and the Units; verify with a Length along a known dimension."),
                        ("Markup Comparison: a magenta cloud where nothing changed", "Zoom in on both sheets: a line weight, a hatch or a logo "
                         "drawn differently is a real ink difference. Views that only moved and font-smoothing specks are left out "
                         "(since 7 December 2026; an older comparison is checked again once when you open it). A cloud is never a verdict.")])),
        ("Keyboard shortcuts", "Press <b>F1</b>, use <b>View › Keyboard shortcuts</b>, or the button below this guide."),
        ("Tool guide and theme", "<b>View › Tool guide</b> opens this guide; <b>View › Theme</b> switches between light and dark. "
                                 "A new installation starts dark; your choice is remembered and kept when the app is updated."),
        ("Preview before saving", "When <b>View › Preview before saving</b> is on (the default), every tool shows its result in a Preview window "
                                  "before it is saved (not Ctrl+S in Review &amp; Takeoff, which saves into the opened PDF at once). Click <b>Save…</b> to choose where to save it, or <b>Cancel</b> to save nothing. Untick "
                                  "<b>Show this preview before saving</b> in that window to save straight away; the View button turns it back on. "
                                  "In the Preview, hold Ctrl and roll the mouse wheel to zoom, roll it alone to scroll, and drag to move: a PDF page sharpens a moment after each zoom, "
                                  "like the main sheets.")])),
]


GUIDE_TOPICS_VERSION = 2


class GuideDialog(QDialog):
    """Topic list (with search) on the left, the formatted page on the right."""

    def __init__(self, parent, shortcuts):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} — Tool guide")
        self.resize(1080, 720)
        c = colours()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 10)
        split = QSplitter(Qt.Horizontal)
        side = QWidget()
        side.setMaximumWidth(270)
        side.setStyleSheet(f"QWidget#GuideSide {{ border-right: 1px solid {c['line']}; }}")
        side.setObjectName("GuideSide")
        side_column = QVBoxLayout(side)
        side_column.setContentsMargins(10, 10, 6, 6)
        self.search = QLineEdit(placeholderText="Search the guide…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        side_column.addWidget(self.search)
        self.topics = QListWidget()
        self.topics.setStyleSheet("QListWidget { border: 0; } QListWidget::item { padding: 7px 8px; border-radius: 5px; }")
        self.pages = [(name, icon_name, build) for name, icon_name, build in TOPICS
                      if (COLLABORATION or name != "Collaboration") and (BATCH_LINK or name != "Batch Link")]
        self.texts = [re.sub("<[^>]+>", " ", build()).lower() for _, _, build in self.pages]
        for name, icon_name, _ in self.pages:
            self.topics.addItem(QListWidgetItem(icon(icon_name, c["accent"], 18), name))
        side_column.addWidget(self.topics, 1)
        self.none = QLabel("No topic mentions that.", objectName="Muted")
        self.none.hide()
        side_column.addWidget(self.none)
        self.page = QTextBrowser()
        self.page.setOpenExternalLinks(False)
        self.page.setStyleSheet(f"QTextBrowser {{ border: 0; padding: 18px 26px; font-size: 10pt; background: {c['panel']}; }}")
        split.addWidget(side)
        split.addWidget(self.page)
        split.setStretchFactor(1, 1)
        column.addWidget(split, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        keys = buttons.addButton("Keyboard shortcuts", QDialogButtonBox.HelpRole)
        keys.clicked.connect(shortcuts)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.setContentsMargins(14, 0, 14, 0)
        row.addWidget(buttons)
        column.addLayout(row)
        self.topics.currentRowChanged.connect(self.show_topic)
        self.topics.setCurrentRow(0)

    def show_topic(self, row):
        if 0 <= row < len(self.pages):
            self.page.setHtml(self.pages[row][2]())
            word = self.search.text().strip()
            if word:
                self.page.find(word)  # jump to (and select) the first match on the page

    def filter(self, text):
        words = text.strip().lower().split()
        first = None
        for row, (name, _, _) in enumerate(self.pages):
            hit = all(w in name.lower() or w in self.texts[row] for w in words)
            self.topics.item(row).setHidden(not hit)
            if hit and first is None:
                first = row
        self.none.setVisible(first is None)
        current = self.topics.currentRow()
        if first is not None and (current < 0 or self.topics.item(current).isHidden()):
            self.topics.setCurrentRow(first)
        elif first is not None:
            self.show_topic(current)
