"""Shared Qt pieces: background tasks, theme, vector icons, the ribbon and the page strip."""
import itertools
import traceback

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QScrollArea, QSizePolicy, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget)


# ---- background work ------------------------------------------------------------------------------------------
# 9 Dec 2026 (the app closing by itself): every task used to get its own QObject, kept alive by its own callbacks. So every
# task leaked, with its arguments and callbacks and, through them, old page pictures: memory grew all session, and closing
# the app had to destroy thousands of them at once, which crashed inside PySide (pyside6.abi3.dll +0x1c91e, its
# "sender destroyed" clean-up; 43 times in 30 days). Now one relay object carries every result, and each task's function,
# arguments and callbacks are kept in _tasks and let go on the UI thread only.
class _Relay(QObject):
    finished = Signal(object)   # a task id, emitted on a pool thread


_relay = None
_tasks = {}                     # task id -> [fn, args, done, failed, (ok, result)]; only the UI thread adds or removes
_task_ids = itertools.count(1)


def _run(task_id):
    """On a pool thread. The outcome goes into the task's entry and this thread lets go of everything before telling the
    UI thread, so nothing is ever freed here (Qt objects must be freed on the UI thread)."""
    task = _tasks[task_id]
    try:
        task[4] = (True, task[0](*task[1]))
    except Exception as error:  # reported to the UI thread, never swallowed
        task[4] = (False, str(error) or error.__class__.__name__)
    del task
    _relay.finished.emit(task_id)


def _finish(task_id):
    fn, args, done, failed, (ok, value) = _tasks.pop(task_id)
    callback = done if ok else failed
    try:
        if callback:
            callback(value)
    except Exception:
        # Printed here (into run\trace_pdf.log). Left to PySide, an error raised while a file dialog or message box is
        # open came back out of that dialog instead, so an unrelated Save failed and its file was deleted unseen.
        traceback.print_exc()


def run_async(fn, *args, done=None, failed=None):
    """Run fn(*args) on the thread pool; done/failed are called back on the UI thread."""
    global _relay
    if _relay is None:
        _relay = _Relay()
        _relay.finished.connect(_finish, Qt.QueuedConnection)
    task_id = next(_task_ids)
    _tasks[task_id] = [fn, args, done, failed, None]
    QThreadPool.globalInstance().start(lambda: _run(task_id))


def swap_scroll_widget(scroll, body):
    """Put `body` in a QScrollArea. setWidget() deletes the old widget at once; when the swap is triggered by a field inside
    that widget (a combo pick, a button, Enter in a box) that deletes the object whose signal is still running and can
    crash the app. The old widget is taken out and deleted after the signal returns."""
    old = scroll.takeWidget()
    scroll.setWidget(body)
    if old is not None:
        old.deleteLater()


def image_from_png(data):
    """PNG bytes, or the raw (width, height, channels, pixels) that engine.preview / engine.detail return."""
    if isinstance(data, tuple):
        width, height, channels, pixels = data
        # 4 channels: a page with markups outside its sheet, see-through round it (premultiplied, as the PDF engine gives it)
        fmt = {1: QImage.Format_Grayscale8, 4: QImage.Format_RGBA8888_Premultiplied}.get(channels, QImage.Format_RGB888)
        return QImage(pixels, width, height, width * channels, fmt).copy()   # copy: the QImage must own its pixels
    image = QImage()
    image.loadFromData(data, "PNG")
    return image


# ---- theme ----------------------------------------------------------------------------------------------------
# One palette per theme. Every colour in the stylesheet comes from here (head* = the title strip with the app name and the quick bar).
THEMES = {
    "light": dict(bg="#eceff3", panel="#ffffff", panel2="#f3f5f8", line="#d3dae2", ink="#1b2733", muted="#5d6b79",
                  accent="#0b6bcb", accent2="#0a5cad", soft="#e1edfb", press="#c4daf4", hoverline="#9fb1c4", canvas="#c9d0d7", group="#d6dde5", ribbonline="#c5ced8",
                  head="#ffffff", headink="#1b2733", headmuted="#66768a", headhover="rgba(11,107,203,0.10)", headline="#d3dae2",
                  shadow="#40102030"),
    "dark": dict(bg="#181e24", panel="#222a32", panel2="#1c232a", line="#344049", ink="#e1e7ec", muted="#8e9ba8",
                 accent="#3b8eea", accent2="#5aa2f0", soft="#1f3a57", press="#2a5482", hoverline="#5f6f7e", canvas="#12171c", group="#3a4652", ribbonline="#4b5864",
                 head="#11171d", headink="#e1e7ec", headmuted="#9fb0c0", headhover="rgba(255,255,255,0.10)", headline="rgba(255,255,255,0.16)",
                 shadow="#a0000000"),
}
current_theme = {"name": "light"}


def initial_theme(settings):
    """Theme at start-up: the saved choice; a first run (no settings at all) starts dark; an existing user who never picked a
    theme keeps the light look they have always had. The answer is saved, so later updates never change it."""
    name = settings.value("theme")
    if name not in THEMES:
        name = "light" if settings.allKeys() else "dark"
        settings.setValue("theme", name)
        settings.sync()
    return name


def colours():
    return THEMES[current_theme["name"]]


def title_bar(window, dark):
    """Dark or light Windows title bar for a top-level window (DWMWA_USE_IMMERSIVE_DARK_MODE = 20)."""
    try:
        import ctypes
        value = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(int(window.winId()), 20, ctypes.byref(value), ctypes.sizeof(value))
    except (AttributeError, OSError):
        pass  # not Windows, or an older build


class _TitleBars(QObject):
    """Gives every dialog and window the title bar that matches the theme when it is shown."""

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Show and isinstance(watched, QWidget) and watched.isWindow():
            title_bar(watched, current_theme["name"] == "dark")
        return False


_title_filter = _TitleBars()


def apply_theme(app, name):
    if not getattr(app, "_title_filter_on", False):
        app.installEventFilter(_title_filter)
        app._title_filter_on = True
    for window in app.topLevelWidgets():
        if window.isVisible():
            title_bar(window, name == "dark")
    current_theme["name"] = name
    c = THEMES[name]
    app.setStyle("Fusion")
    palette = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "panel"), (QPalette.AlternateBase, "panel2"),
                      (QPalette.Button, "panel"), (QPalette.WindowText, "ink"), (QPalette.Text, "ink"),
                      (QPalette.ButtonText, "ink"), (QPalette.ToolTipBase, "panel"), (QPalette.ToolTipText, "ink"),
                      (QPalette.Highlight, "accent"), (QPalette.PlaceholderText, "muted")):
        palette.setColor(role, QColor(c[key]))
    palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    app.setStyleSheet(f"""
        QWidget {{ font-family: 'Segoe UI'; font-size: 9pt; }}
        #AppHeader {{ background: {c['head']}; }}
        #AppHeader QLabel {{ color: {c['headink']}; background: transparent; }}
        #Brand {{ font-weight: 700; font-size: 10pt; color: {c['headink']}; padding: 0 14px 0 4px; }}
        #RibbonLine {{ background: {c['ribbonline']}; border: 0; }}
        QTabBar#RibbonTabs {{ background: {c['panel2']}; }}
        QTabBar#RibbonTabs::tab {{ background: transparent; color: {c['muted']}; padding: 3px 14px 4px 14px; border: 1px solid transparent; border-bottom: 0;
                                   border-top: 2px solid transparent; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
        QTabBar#RibbonTabs::tab:hover:!selected {{ color: {c['ink']}; background: {c['soft']}; }}
        QTabBar#RibbonTabs::tab:selected {{ background: {c['panel']}; color: {c['ink']}; border-color: {c['line']}; border-top: 2px solid {c['accent']}; font-weight: 600; }}
        #DocBar {{ background: {c['panel2']}; border-bottom: 1px solid {c['line']}; }}
        QTabBar#DocTabs {{ background: transparent; }}
        QTabBar#DocTabs::tab {{ background: transparent; color: {c['muted']}; padding: 5px 4px 5px 10px; margin-right: 2px; min-width: 110px; max-width: 260px;
                               border: 1px solid transparent; border-bottom: 0; border-top: 2px solid transparent;
                               border-top-left-radius: 6px; border-top-right-radius: 6px; }}
        QTabBar#DocTabs::tab:hover:!selected {{ color: {c['ink']}; background: {c['soft']}; }}
        QTabBar#DocTabs::tab:selected {{ background: {c['panel']}; color: {c['ink']}; border-color: {c['line']}; border-top: 2px solid {c['accent']}; font-weight: 600; }}
        QToolButton#TabClose {{ border: 0; border-radius: 4px; padding: 1px; margin-left: 4px; background: transparent; }}
        QToolButton#TabClose:hover {{ background: {c['soft']}; }}
        QToolButton#TabPlus {{ border: 0; border-radius: 5px; padding: 3px; background: transparent; }}
        QToolButton#TabPlus:hover {{ background: {c['soft']}; }}
        #FindBar {{ background: {c['panel2']}; border-bottom: 1px solid {c['line']}; }}
        #FindBar QLineEdit {{ min-height: 24px; padding: 0 6px; }}
        #FindBar QToolButton {{ border: 0; border-radius: 4px; padding: 3px; background: transparent; }}
        #FindBar QToolButton:hover {{ background: {c['soft']}; }}
        #FindBar QToolButton:disabled {{ background: transparent; }}
        QLabel#FindCount {{ color: {c['muted']}; padding: 0 6px; }}
        QLabel#FindCount[none="true"] {{ color: #e03131; }}
        #RibbonGroup {{ border: 1px solid {c['group']}; border-radius: 6px; margin: 3px 2px 2px 2px; background: {c['panel']}; }}
        #RibbonGroup QToolButton {{ background: transparent; }}
        #RibbonGroup QToolButton:hover {{ background: {c['soft']}; border-color: {c['hoverline']}; }}
        #RibbonGroup QToolButton:checked {{ background: {c['soft']}; border-color: {c['accent']}; }}
        #RibbonGroup QToolButton:pressed {{ background: {c['press']}; border-color: {c['accent']}; }}
        #RibbonGroup QToolButton:disabled {{ background: transparent; border-color: transparent; }}
        QToolButton#Quick {{ border: 1px solid transparent; border-radius: 5px; padding: 3px; margin: 0 1px; }}
        QToolButton#Quick:hover {{ background: {c['headhover']}; }}
        QToolButton#Quick:checked {{ background: {c['soft']}; border-color: {c['accent']}; }}
        QToolButton#Quick:pressed {{ background: {c['press']}; border-color: {c['accent']}; }}
        QToolButton#Quick:focus {{ border: 1px dashed {c['accent']}; }}
        QToolButton#Quick:disabled {{ background: transparent; border-color: transparent; }}
        QToolButton#PaperSize {{ border: 1px solid {c['line']}; border-radius: 4px; padding: 1px 20px 1px 7px; margin: 0 6px 0 2px; }}
        QToolButton#PaperSize::menu-indicator {{ subcontrol-origin: padding; subcontrol-position: center right; right: 6px; }}
        QToolButton#PaperSize:hover {{ background: {c['soft']}; border-color: {c['hoverline']}; }}
        QToolButton#PaperSize:disabled {{ color: {c['muted']}; }}
        #QuickSep {{ background: {c['headline']}; margin: 0 6px; }}
        #DocName {{ color: {c['headmuted']}; }}
        #RibbonCaption {{ color: {c['muted']}; font-size: 8pt; }}
        QToolButton#RibbonMore {{ background: {c['panel']}; border: 1px solid {c['accent']}; border-radius: 5px; color: {c['accent']};
                                  font-size: 13pt; font-weight: 700; padding: 0; }}
        QToolButton#RibbonMore:hover {{ background: {c['soft']}; }}
        QToolButton {{ border: 1px solid transparent; border-radius: 5px; padding: 2px 4px; }}
        QToolButton:hover {{ background: {c['soft']}; border-color: {c['hoverline']}; }}
        QToolButton:checked {{ background: {c['soft']}; border-color: {c['accent']}; }}
        QToolButton:pressed {{ background: {c['press']}; border-color: {c['accent']}; }}
        QToolButton:focus {{ border: 1px dashed {c['accent']}; }}
        QToolButton:disabled {{ color: {c['muted']}; background: transparent; border-color: transparent; }}
        QToolButton#Toggle {{ font-weight: 700; font-size: 8pt; padding: 1px 8px; border-color: {c['line']}; }}
        QToolButton#Toggle:hover {{ border-color: {c['hoverline']}; }}
        QToolButton#Toggle:checked {{ background: {c['accent']}; color: white; border-color: {c['accent']}; }}
        QToolButton#Toggle:checked:hover {{ background: {c['accent2']}; }}
        QStatusBar {{ background: {c['panel2']}; border-top: 1px solid {c['line']}; }}
        QStatusBar QLabel {{ color: {c['muted']}; padding: 0 4px; }}
        #Panel {{ background: {c['panel']}; }}
        #PanelTitle {{ color: {c['muted']}; font-weight: 700; font-size: 8pt; letter-spacing: 1px; padding: 6px 8px; }}
        QToolButton#PagesBar {{ background: {c['panel']}; border: 0; border-radius: 0; border-right: 1px solid {c['line']}; }}
        QToolButton#PagesBar:hover {{ background: {c['soft']}; }}
        #Quantity {{ font-size: 16pt; font-weight: 650; }}
        #Muted {{ color: {c['muted']}; }}
        #Hud {{ background: rgba(15,23,32,0.92); color: #f1f5f9; border-radius: 6px; padding: 6px 9px; }}
        #Banner {{ background: #c92a2a; color: white; border-radius: 5px; padding: 8px 12px; }}
        #Banner[kind="info"] {{ background: #1f6f43; }}
        #Card {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 10px; }}
        /* ---- a tool's own screen (All PDF Tools, the Overlay / Markup start screens): top bar, options panel, work area ---- */
        #ToolBar {{ background: {c['panel']}; border-bottom: 1px solid {c['line']}; }}
        #ToolBar QLabel {{ background: transparent; }}
        #ToolTitle {{ font-size: 14pt; font-weight: 650; }}
        #SidePanel {{ background: {c['panel']}; border-right: 1px solid {c['line']}; }}
        #SidePanel QLabel, #SideBody QLabel {{ background: transparent; }}
        #SideBody {{ background: {c['panel']}; }}
        #SideFooter {{ background: {c['panel']}; border-top: 1px solid {c['line']}; }}
        #WorkArea {{ background: {c['bg']}; }}
        #StepTitle {{ color: {c['muted']}; font-weight: 700; font-size: 8pt; letter-spacing: 1px; padding-top: 6px; }}
        #Hint {{ background: {c['panel2']}; color: {c['muted']}; border: 1px solid {c['line']}; border-radius: 8px; padding: 8px 10px; }}
        #DropZone {{ background: {c['panel']}; border: 2px dashed {c['line']}; border-radius: 14px; }}
        #DropZone QLabel {{ background: transparent; }}
        #StepCard {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 12px; }}
        #StepCard QLabel {{ background: transparent; }}
        QPushButton#BackButton {{ background: transparent; border: 1px solid transparent; padding: 4px 10px; color: {c['muted']}; }}
        QPushButton#BackButton:hover {{ background: {c['soft']}; border-color: {c['line']}; color: {c['ink']}; }}
        #Card:hover {{ border-color: {c['accent']}; }}
        #CardTitle {{ font-size: 13pt; font-weight: 650; }}
        QToolButton#ViewChoice {{ background: {c['panel2']}; border: 1px solid {c['line']}; border-radius: 8px; }}
        QToolButton#ViewChoice:hover {{ border-color: {c['accent']}; }}
        QToolButton#ViewChoice:checked {{ background: {c['soft']}; border: 2px solid {c['accent']}; }}
        #Hero {{ font-size: 20pt; font-weight: 650; }}
        QPushButton#Primary {{ background: {c['accent']}; color: white; border: 1px solid {c['accent']}; border-radius: 6px; padding: 7px 18px; font-weight: 600; }}
        QPushButton#Primary:disabled {{ background: {c['line']}; border-color: {c['line']}; color: {c['muted']}; }}
        QPushButton#Primary:focus {{ border: 1px dashed {c['panel']}; }}
        QTableWidget {{ gridline-color: {c['line']}; selection-background-color: {c['soft']}; selection-color: {c['ink']}; }}
        QHeaderView::section {{ background: {c['panel']}; border: 0; border-bottom: 1px solid {c['line']}; padding: 4px 6px; font-weight: 600; }}
        QSplitter::handle {{ background: {c['line']}; }}
        QListWidget#Pages {{ background: {c['panel']}; border: 0; }}
        QListWidget#Pages::item {{ border: 1px solid {c['line']}; border-radius: 4px; }}
        QListWidget#Pages::item:selected {{ border: 2px solid {c['accent']}; background: {c['soft']}; color: {c['ink']}; }}

        /* ---- consistent controls ---- */
        QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit {{
            background: {c['panel2']}; color: {c['ink']}; border: 1px solid {c['line']}; border-radius: 4px;
            padding: 3px 6px; min-height: 18px; selection-background-color: {c['accent']}; }}
        QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover, QSpinBox:hover, QPlainTextEdit:hover {{ border-color: {c['hoverline']}; }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
        QLineEdit:read-only {{ color: {c['muted']}; }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled, QPlainTextEdit:disabled {{
            background: {c['bg']}; color: {c['muted']}; border-color: {c['line']}; }}
        QComboBox::drop-down {{ border: 0; width: 18px; }}
        QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['line']}; selection-background-color: {c['soft']}; selection-color: {c['ink']}; }}
        QDoubleSpinBox::up-button, QDoubleSpinBox::down-button, QSpinBox::up-button, QSpinBox::down-button {{ width: 14px; border: 0; }}
        QPushButton {{ background: {c['panel2']}; color: {c['ink']}; border: 1px solid {c['line']}; border-radius: 5px; padding: 4px 12px; min-height: 18px; }}
        QPushButton:hover {{ border-color: {c['hoverline']}; background: {c['soft']}; }}
        QPushButton:focus {{ border: 1px dashed {c['accent']}; }}
        QPushButton:pressed {{ background: {c['press']}; border: 1px solid {c['accent']}; }}
        QPushButton:disabled {{ color: {c['muted']}; background: {c['bg']}; border-color: {c['line']}; }}
        QPushButton#Secondary {{ padding: 6px 14px; }}
        QPushButton#Primary:hover {{ background: {c['accent2']}; border-color: {c['accent2']}; }}
        QPushButton#Primary:pressed {{ background: {c['accent2']}; border: 1px solid {c['ink']}; }}
        QRadioButton, QCheckBox {{ spacing: 7px; padding: 2px 0; }}
        QRadioButton:hover, QCheckBox:hover {{ color: {c['accent']}; }}
        QRadioButton:focus, QCheckBox:focus {{ background: {c['soft']}; border-radius: 3px; }}
        QRadioButton:disabled, QCheckBox:disabled {{ color: {c['muted']}; }}
        QGroupBox {{ border: 1px solid {c['line']}; border-radius: 6px; margin-top: 14px; padding: 8px 6px 6px; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {c['muted']}; font-weight: 600; }}
        QCheckBox {{ spacing: 6px; }}
        QTabWidget::pane {{ border: 0; border-top: 1px solid {c['line']}; background: {c['panel']}; }}
        QTabWidget > QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 6px 12px; border: 0; border-bottom: 2px solid transparent; }}
        QTabWidget > QTabBar::tab:selected {{ color: {c['ink']}; border-bottom-color: {c['accent']}; font-weight: 600; }}
        QTabWidget > QTabBar::tab:hover:!selected {{ color: {c['ink']}; background: {c['panel2']}; border-bottom-color: {c['hoverline']}; }}
        QTableWidget {{ background: {c['panel']}; alternate-background-color: {c['panel2']}; border: 1px solid {c['line']}; border-radius: 4px; }}
        QTableWidget::item {{ padding: 2px 6px; }}
        QListWidget {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 4px; }}
        QListWidget::item {{ padding: 4px; }}
        QListWidget::item:hover {{ background: {c['panel2']}; }}
        QListWidget::item:selected {{ background: {c['soft']}; color: {c['ink']}; }}
        QScrollArea {{ background: transparent; border: 0; }}
        #HomeBody {{ background: {c['bg']}; }}
        #Section {{ color: {c['muted']}; font-weight: 700; font-size: 8pt; letter-spacing: 1px; padding-top: 10px; }}
        QToolButton#MenuButton {{ padding-bottom: 9px; }}
        QToolButton#MenuButton::menu-indicator {{ subcontrol-origin: padding; subcontrol-position: bottom center; bottom: -6px; }}
        #ToolCard {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 14px; }}
        #ToolCard:hover {{ border-color: {c['accent']}; background: {c['soft']}; }}
        #ToolCard QLabel {{ background: transparent; }}
        #ToolCard:disabled {{ background: {c['bg']}; border: 1px dashed {c['line']}; }}
        #ToolCard QLabel:disabled {{ color: {c['muted']}; }}
        #SoonTag {{ border: 1px solid {c['line']}; border-radius: 9px; padding: 2px 8px; font-size: 7pt; font-weight: 700; letter-spacing: 1px; }}
        QListWidget#ToolPages {{ background: {c['bg']}; }}
        QListWidget#ToolPages::item {{ border: 1px solid {c['line']}; border-radius: 4px; background: {c['panel']}; }}
        QListWidget#ToolPages::item:selected {{ border: 2px solid {c['accent']}; background: {c['soft']}; color: {c['ink']}; }}
        QListWidget#ToolPages[remove="true"]::item:selected {{ border: 2px solid #e03131; background: rgba(224,49,49,0.18); color: {c['ink']}; }}
        #FeatureName {{ color: {c['muted']}; font-size: 8.5pt; }}
        QProgressBar {{ background: {c['panel2']}; border: 1px solid {c['line']}; border-radius: 4px; height: 14px; text-align: center; color: {c['ink']}; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
        QScrollBar::handle {{ background: {c['line']}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
        QScrollBar::handle:hover {{ background: {c['muted']}; }}
        QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ width: 0; height: 0; background: none; }}
        QSplitter::handle:horizontal {{ width: 1px; }}
        QSplitter::handle:vertical {{ height: 1px; }}
        QToolTip {{ background: {c['panel']}; color: {c['ink']}; border: 1px solid {c['accent']}; padding: 5px 8px; }}
        QMenu {{ background: {c['panel']}; border: 1px solid {c['line']}; padding: 4px; }}
        QMenu::item {{ padding: 5px 22px 5px 10px; border-radius: 4px; color: {c['ink']}; }}
        QMenu::item:selected {{ background: {c['soft']}; color: {c['ink']}; }}
        QMenu::item:disabled {{ color: {c['muted']}; }}
        QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 6px; }}
        QMenu::icon {{ padding-left: 6px; }}
    """)


# ---- icons (20x20 stroke drawings, coloured to the theme) -----------------------------------------------------
ICONS = {
    "open": '<path d="M2.5 16V4.5h5l1.5 2h8.5V16zM10 9v5m-2.2-2.2L10 9l2.2 2.2"/>',
    "select": '<path d="M5 3l10 6.5-4.6 1 2.6 5-2 1-2.6-5L5 15z"/>',
    "pan": '<path d="M7 10V4.5a1.2 1.2 0 012.4 0V9m0-1V3.3a1.2 1.2 0 012.4 0V9m0-.5V4.5a1.2 1.2 0 012.4 0V11c0 3.3-2.3 6-5.4 6-2 0-3.2-.8-4.4-2.4L3.6 12a1.2 1.2 0 011.9-1.4L7 12"/>',
    "undo": '<path d="M7 5L3 9l4 4M3 9h9a5 5 0 010 10h-2"/>',
    "refresh": '<path d="M16 10a6 6 0 11-1.76-4.24"/><path d="M15.2 2.6v3.6h-3.6"/>',
    "redo": '<path d="M13 5l4 4-4 4m4-4H8a5 5 0 000 10h2"/>',
    "copy": '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M13 4H4.5A1.5 1.5 0 003 5.5V14"/>',
    "paste": '<rect x="4" y="4" width="12" height="14" rx="1.5"/><path d="M7.5 4V2.5h5V4M7 9h6M7 12h6M7 15h3"/>',
    "delete": '<path d="M4 6h12M8 6V3.5h4V6m-6 0l.8 11h6.4L14 6M8.5 9v5.5m3-5.5v5.5"/>',
    "fit": '<path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4"/><rect x="7" y="7" width="6" height="6"/>',
    "zoomin": '<circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.5 12.5L17 17M6 8.5h5M8.5 6v5"/>',
    "zoomout": '<circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.5 12.5L17 17M6 8.5h5"/>',
    # page view controls of the top bar (18 Dec 2026): Actual size, Fit width and the four page layouts
    "actualsize": '<rect x="2.5" y="3" width="15" height="14" rx="1.5"/><path d="M5.5 8l1.5-1.2v6.7M12 8l1.5-1.2v6.7"/>'
                  '<path d="M10 8.6v.1M10 11.4v.1" stroke-width="1.8"/>',
    "fitwidth": '<rect x="5" y="2.5" width="10" height="15" rx="1"/><path d="M2 10h16M4 8l-2 2 2 2M16 8l2 2-2 2"/>',
    # Fit workspace (21 Dec 2026): a small sheet with markups round it, inside the four fit corners
    # View › Line weights (22 Dec 2026): three lines, thin to thick
    "lineweight": '<path d="M3 4.5h14" stroke-width="0.9"/><path d="M3 9.5h14" stroke-width="2"/><path d="M3 15h14" stroke-width="3.4"/>',
    "fitall": '<path d="M2 6V2h4M14 2h4v4M18 14v4h-4M6 18H2v-4"/><rect x="7" y="7.5" width="6.5" height="5"/><circle cx="5" cy="5.5" r="1.3"/><path d="M15.5 14.5l-2-2"/>',
    "layout_single": '<rect x="5" y="2.5" width="10" height="15" rx="1"/><path d="M7.5 6h5M7.5 8.5h5M7.5 11h3"/>',
    "layout_continuous": '<rect x="5.5" y="1.5" width="9" height="7.5" rx="1"/><rect x="5.5" y="11" width="9" height="7.5" rx="1"/>',
    "layout_facing": '<rect x="2" y="4" width="7.5" height="12" rx="1"/><rect x="10.5" y="4" width="7.5" height="12" rx="1"/>',
    "layout_cfacing": '<rect x="2.5" y="1.5" width="6.8" height="7.5" rx="1"/><rect x="10.7" y="1.5" width="6.8" height="7.5" rx="1"/>'
                      '<rect x="2.5" y="11" width="6.8" height="7.5" rx="1"/><rect x="10.7" y="11" width="6.8" height="7.5" rx="1"/>',
    "text": '<path d="M4 5V3.5h12V5M10 3.5V16.5M7.5 16.5h5"/>',
    "callout": '<rect x="8" y="2.5" width="9.5" height="6.5" rx="1"/><path d="M8 9L3 17m0 0l.6-3.4M3 17l3-1.7"/>',
    "cloud": '<path d="M4 7a2 2 0 013-2.4A2 2 0 0110.5 4a2 2 0 013.5.8A2 2 0 0116.6 8a2 2 0 01-.1 3.6 2 2 0 01-2 3.1 2 2 0 01-3.5.8 2 2 0 01-3.4-.2 2 2 0 01-3.2-2 2 2 0 01-1-3.4A2 2 0 014 7z"/>',
    "rect": '<rect x="3" y="5" width="14" height="10" rx=".5"/>',
    "ellipse": '<ellipse cx="10" cy="10" rx="7.5" ry="5.5"/>',
    "polygon": '<path d="M10 2.5l7 5-2.7 9H5.7L3 7.5z"/>',
    "line": '<path d="M3.5 16.5l13-13"/><circle cx="3.5" cy="16.5" r="1.2"/><circle cx="16.5" cy="3.5" r="1.2"/>',
    "polyline": '<path d="M2.5 15l5-8 4.5 6 5.5-9"/>',
    "arrow": '<path d="M3.5 16.5l13-13m0 0H10m6.5 0V10"/>',
    "highlight": '<path d="M12.5 3l4.5 4.5-7 7H5.5v-4.5zM3 17h14"/>',
    "scale": '<path d="M2.5 7.5h15v5h-15zM5.5 7.5v2.5M8.5 7.5v1.5M11.5 7.5v2.5M14.5 7.5v1.5"/>',
    "calibrate": '<path d="M3 14L14 3M3 14l3-.5M3 14l.5-3M14 3l-3 .5M14 3l-.5 3M8 17h9"/><circle cx="17" cy="14" r="1.6"/>',
    "region": '<rect x="2.5" y="3.5" width="15" height="13" stroke-dasharray="2.5 2"/><path d="M6 12.5h8M6 11v3M14 11v3"/>',
    "length": '<path d="M2.5 10h15M2.5 6.5v7M17.5 6.5v7M5 10l2-1.6M5 10l2 1.6M15 10l-2-1.6M15 10l-2 1.6"/>',
    "polylength": '<path d="M2.5 15.5L7 6l5 7 5.5-9"/><circle cx="2.5" cy="15.5" r="1.3"/><circle cx="7" cy="6" r="1.3"/><circle cx="12" cy="13" r="1.3"/><circle cx="17.5" cy="4" r="1.3"/>',
    "area": '<path d="M3 4h9v5h5v7H3z" fill="currentColor" fill-opacity=".25"/>',
    "perimeter": '<path d="M3 4h9v5h5v7H3z" stroke-dasharray="2.6 1.8"/>',
    "volume": '<path d="M3 7l7-3.5L17 7v7l-7 3.5L3 14zM3 7l7 3.5L17 7M10 10.5v7"/>',
    "count": '<circle cx="6" cy="7" r="3"/><circle cx="14" cy="7" r="3"/><circle cx="10" cy="14.5" r="3"/>',
    "angle": '<path d="M3 16.5h14M3 16.5L14 4M8.5 16.5a5.5 5.5 0 00-1.8-4"/>',
    "radius": '<circle cx="10" cy="10" r="7"/><path d="M10 10l5-5"/>',
    "diameter": '<circle cx="10" cy="10" r="7"/><path d="M5 15L15 5"/>',
    "dimension": '<path d="M3 4v12M17 4v12M3 8h14M5 8l1.5-1.2M5 8l1.5 1.2M15 8l-1.5-1.2M15 8l-1.5 1.2"/>',
    "spot": '<path d="M10 2.5v15M2.5 10h15"/><circle cx="10" cy="10" r="3.5"/>',
    "theme": '<circle cx="10" cy="10" r="6.5"/><path d="M10 3.5a6.5 6.5 0 000 13z" fill="currentColor"/>',
    "pages": '<rect x="2.5" y="3" width="5" height="6.5"/><rect x="2.5" y="11" width="5" height="6"/><path d="M10 3h7.5v14H10"/>',
    "props": '<path d="M3 5h14M3 10h14M3 15h14"/><circle cx="7" cy="5" r="1.6"/><circle cx="13" cy="10" r="1.6"/><circle cx="9" cy="15" r="1.6"/>',
    "list": '<rect x="2.5" y="3.5" width="15" height="13"/><path d="M2.5 7.5h15M2.5 11.5h15M7 7.5v9"/>',
    "keys": '<rect x="2" y="5" width="16" height="10" rx="1.5"/><path d="M5 8h1M8 8h1M11 8h1M14 8h1M5 11.5h10"/>',
    "preview": '<path d="M1.5 10S4.5 4.5 10 4.5 18.5 10 18.5 10 15.5 15.5 10 15.5 1.5 10 1.5 10z"/><circle cx="10" cy="10" r="2.6"/>',
    "export": '<path d="M10 3v9m-3.5-3.5L10 12l3.5-3.5M3.5 13v3.5h13V13"/>',
    "prev": '<path d="M12.5 4l-6 6 6 6"/>',
    "next": '<path d="M7.5 4l6 6-6 6"/>',
    "page_first": '<path d="M5.5 4v12M14.5 4l-6 6 6 6"/>',   # page bar (21 Dec 2026): |< and >|
    "page_last": '<path d="M14.5 4v12M5.5 4l6 6-6 6"/>',
    "find": '<circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.5 12.5L17 17"/>',   # Find bar (10 Dec 2026)
    "up": '<path d="M4 12.5l6-6 6 6"/>',
    "down": '<path d="M4 7.5l6 6 6-6"/>',
    "layers": '<path d="M10 3l7.5 4-7.5 4-7.5-4zM2.5 11l7.5 4 7.5-4"/>',
    "move": '<path d="M10 2.5v15M2.5 10h15M10 2.5L8 4.5m2-2l2 2M10 17.5l-2-2m2 2l2-2M2.5 10l2-2m-2 2l2 2M17.5 10l-2-2m2 2l-2 2"/>',
    "reset": '<path d="M4 10a6 6 0 106-6H6m0 0l2.5-2.5M6 4l2.5 2.5"/>',
    "compare": '<rect x="2.5" y="4" width="6.5" height="12"/><rect x="11" y="4" width="6.5" height="12"/><path d="M5 8h2M13.5 10h2"/>',
    "check": '<path d="M4 10.5l4 4 8-9"/>',
    "merge": '<path d="M4 4v4a4 4 0 004 4h8M16 12l-3-3m3 3l-3 3M4 16v-2"/>',
    "pdf": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M7.5 12h5M7.5 14.5h3"/>',
    "home": '<path d="M3 9.5L10 3.5l7 6V17h-4.5v-4.5h-5V17H3z"/>',
    "label": '<path d="M3 4h7.5l6.5 6.5-6.5 6.5L3 10.5z"/><circle cx="6.8" cy="7.8" r="1.3"/>',
    "fill": '<path d="M4 9l6-6 6 6-6 6z"/><path d="M16 12s1.5 2 1.5 3a1.5 1.5 0 01-3 0c0-1 1.5-3 1.5-3z" fill="currentColor"/>',
    "new": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M10.5 9.5v5M8 12h5"/>',
    "save": '<path d="M3.5 3.5h10l3 3v10h-13z"/><path d="M6.5 3.5v4h6v-4M6.5 16.5v-5h7v5"/>',
    "saveas": '<path d="M9.5 16.5h-6v-13h10l3 3v3.5"/><path d="M6.5 3.5v4h6v-4"/><path d="M11.5 17.5l.6-2.4 4.2-4.2 1.8 1.8-4.2 4.2z"/>',
    "print": '<path d="M5.5 7.5v-5h9v5M5.5 14.5h-2.5v-7h14v7h-2.5"/><path d="M5.5 11.5h9v6h-9z"/>',
    "close": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M8.2 10.2l3.6 3.6M11.8 10.2l-3.6 3.6"/>',
    "dismiss": '<path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/>',   # a plain x: closes a panel
    "splitline": '<rect x="2.5" y="4" width="15" height="12"/><path d="M10 2v16"/><circle cx="10" cy="10" r="1.8" fill="currentColor"/>',
    "recent": '<circle cx="10" cy="10" r="7"/><path d="M10 6v4.2l2.8 1.8"/>',
    "split": '<path d="M4 2.5h8l4 4v11H4z" stroke-dasharray="0"/><path d="M2 10h16" stroke-dasharray="2 1.6"/><path d="M12 2.5v4h4"/>',
    "removepage": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M7.8 10.3l4.4 4.4M12.2 10.3l-4.4 4.4"/>',
    "extract": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M10.5 9v6M8 12.5l2.5 2.5 2.5-2.5"/>',
    "optimize": '<path d="M3 15a7 7 0 1114 0"/><path d="M10 15l3.5-5"/><circle cx="10" cy="15" r="1.2" fill="currentColor"/>',
    "convert": '<path d="M3 7h11l-3-3M17 13H6l3 3"/>',
    "compress": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M10.5 7.5v3.2m-2-1.6l2 1.8 2-1.8M10.5 16.5v-3.2m-2 1.6l2-1.8 2 1.8"/>',
    "ocr": '<path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4"/><path d="M6.5 7h7M10 7v7"/>',
    "jpg": '<rect x="2.5" y="4" width="15" height="12" rx="1"/><circle cx="7" cy="8" r="1.5"/><path d="M3 15l4.5-4.5 3 3 2.5-2.5 4.5 4.5"/>',
    "word": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M7.2 9.5l1.2 5 1.8-4 1.8 4 1.2-5"/>',
    "ppt": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M8.5 15v-6h2.2a1.6 1.6 0 010 3.2H8.5"/>',
    "excel": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M7.8 9.5l4.4 5.5M12.2 9.5l-4.4 5.5"/>',
    "crop": '<path d="M5.5 2v12.5H18M2 5.5h12.5V18"/>',
    "combine": '<path d="M2.5 2.5h6v8h-6zM11.5 2.5h6v8h-6z"/><path d="M5.5 10.5v2.5h9v-2.5M10 13v4.5M8 15.5l2 2 2-2"/>',
    "organize": '<rect x="2.5" y="2.5" width="6" height="7.5" rx="1"/><rect x="11.5" y="10" width="6" height="7.5" rx="1"/><path d="M11 4.5h3a2.5 2.5 0 012.5 2.5v1m-1.8-1.6l1.8 1.8 1.8-1.8M9 15.5H6A2.5 2.5 0 013.5 13v-1m-1.8 1.6l1.8-1.8 1.8 1.8"/>',
    "rotleft": '<path d="M4.5 9a6 6 0 116 6.5"/><path d="M2 6.5l2.5 3 3-2.5"/>',
    "rotright": '<path d="M15.5 9a6 6 0 10-6 6.5"/><path d="M18 6.5l-2.5 3-3-2.5"/>',
    "insert": '<path d="M7 2.5h6l3.5 3.5v11.5H7z"/><path d="M13 2.5V6h3.5M1.5 11H9m-2.5-2.5L9 11l-2.5 2.5"/>',
    "replace": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M7.5 12a3 3 0 015.2-2m.3 2a3 3 0 01-5.2 2M12.8 8.3V10H11M7.2 15.7V14H9"/>',
    "symbol": '<circle cx="6.5" cy="10" r="4.5"/><path d="M11 10h7M18 8.5v3M5.2 8.3l2.6 3.4M7.8 8.3l-2.6 3.4"/>',
    "erase": '<path d="M3 12.5l7-7 6 6-6.5 6H8z"/><path d="M6.5 9l6 6M11 17.5h6.5"/>',
    "snapshot": '<path d="M2.5 6.5h3.5l1.5-2h5l1.5 2h3.5v10h-15z"/><circle cx="10" cy="11.3" r="3"/>',
    "watermark": '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4"/><path d="M7 15.5l1-4.5 1.5 3 1.5-3 1 4.5" transform="rotate(-35 10 13)"/>',
}


# Each icon's own colour, used wherever no colour is given (ribbon, quick bar, menus): one meaning, one colour, in both themes.
# Neutral pointer tools (select, hand, previous / next) keep the theme's ink colour.
_BLUE, _INDIGO, _VIOLET, _RED, _ORANGE, _AMBER, _GREEN, _TEAL, _CYAN, _GREY, _PINK = (
    "#1c7ed6", "#4c6ef5", "#845ef7", "#e03131", "#e8590c", "#f08c00", "#2f9e44", "#0ca678", "#1098ad", "#7d8b99", "#d6336c")
ICON_COLOURS = {
    "open": _AMBER, "new": _BLUE, "save": _BLUE, "saveas": _BLUE, "print": _GREY, "export": _TEAL, "close": _RED, "recent": _VIOLET,
    "undo": _INDIGO, "redo": _INDIGO, "refresh": _TEAL, "copy": _CYAN, "paste": _CYAN, "delete": _RED,
    "fit": _INDIGO, "zoomin": _INDIGO, "zoomout": _INDIGO, "actualsize": _INDIGO, "fitwidth": _INDIGO, "fitall": _INDIGO, "lineweight": _INDIGO,
    **dict.fromkeys(("layout_single", "layout_continuous", "layout_facing", "layout_cfacing"), _INDIGO), "find": _INDIGO, "move": _INDIGO, "reset": _GREY, "keys": _GREY, "theme": _AMBER, "preview": _TEAL,
    "pages": _CYAN, "props": _CYAN, "list": _CYAN, "dismiss": _GREY,   # grey reads on both themes, so no redraw on a theme change
    **dict.fromkeys(("text", "callout", "cloud", "rect", "ellipse", "polygon", "line", "polyline", "arrow"), _RED),
    "highlight": _AMBER, "label": _PINK, "fill": _AMBER,
    **dict.fromkeys(("scale", "calibrate", "region", "length", "polylength", "area", "perimeter", "volume", "count", "angle",
                     "radius", "diameter", "dimension", "spot"), _BLUE),
    "layers": _ORANGE, "compare": _GREEN, "check": _GREEN, "splitline": _GREEN, "merge": _VIOLET, "pdf": _RED, "home": _BLUE,
    "combine": _VIOLET, "split": _PINK, "removepage": _RED, "crop": _INDIGO, "extract": _CYAN, "optimize": _ORANGE,
    "convert": _AMBER, "compress": _ORANGE, "ocr": _TEAL, "jpg": _AMBER, "word": "#2f6bc4", "ppt": "#d24726", "excel": "#21844a",
    "organize": _GREEN, "rotleft": _TEAL, "rotright": _TEAL, "insert": _AMBER, "replace": _ORANGE,
    "symbol": _PINK, "erase": _RED, "snapshot": _CYAN, "watermark": _VIOLET,
}

# Every tool's icon and colour: the same on its Home card, its ribbon button, its ribbon tab and its own screen.
_TOOL_ICONS = {"review": "area", "overlay": "layers", "markup": "compare", "merge": "combine", "split": "split", "remove": "removepage",
               "crop": "crop", "extract": "extract", "organize": "organize", "compress": "compress", "ocr": "ocr", "jpg": "jpg",
               "word": "word", "ppt": "ppt", "excel": "excel"}
TOOL_STYLE = {key: (name, ICON_COLOURS[name]) for key, name in _TOOL_ICONS.items()}
TOOL_STYLE["review"] = ("area", _BLUE)


def tint(colour, alpha):
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha})"


def badge(icon_name, colour, box=44, glyph=26):
    """The rounded, tinted square with a tool's icon (Home cards, tool screens)."""
    label = QLabel(objectName="ToolBadge", alignment=Qt.AlignCenter)
    label.setFixedSize(box, box)
    label.setStyleSheet(f"background: {tint(colour, 0.16)}; border: 1px solid {tint(colour, 0.35)}; border-radius: {box // 4}px;")
    label.setPixmap(icon(icon_name, colour, glyph).pixmap(glyph, glyph))
    return label


def shadow(widget, blur=18, y=3):
    """A soft drop shadow (cards, panels); its colour follows the theme when apply_theme runs again."""
    from PySide6.QtWidgets import QGraphicsDropShadowEffect
    effect = QGraphicsDropShadowEffect(widget, blurRadius=blur, xOffset=0, yOffset=y)
    effect.setColor(QColor(colours()["shadow"]))
    widget.setGraphicsEffect(effect)
    return effect


def icon(name, colour=None, size=24):
    colour = colour or ICON_COLOURS.get(name) or colours()["ink"]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none" stroke="{colour}" '
           f'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" color="{colour}">{ICONS[name]}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.fill(Qt.transparent)
        with_painter = QPainter(pixmap)
        renderer.render(with_painter)
        with_painter.end()
        pixmap.setDevicePixelRatio(scale)
        result.addPixmap(pixmap)
    return result


# Hover descriptions by button name: one short line on what each command does. make_action uses them when no tip is given
# and fill_tips gives them to plain buttons that have none, so every tooltip in the app has the same look.
TIPS = {
    # quick bar and File / View
    "Open PDF": "Open a drawing in Review & Takeoff", "Select": "Pick, move and edit markups", "Hand": "Drag to move around the page",
    "Undo": "Undo the last change", "Redo": "Redo what was undone", "Copy": "Copy the selected markups",
    "Paste": "Paste the copied markups on this page", "Delete": "Delete the selected markups", "Fit page": "Show the whole page",
    "Zoom in": "Make the page bigger", "Zoom out": "Make the page smaller", "Print": "Print the page on screen",
    "Actual size": "Zoom to 100 %: one PDF point to one screen pixel", "Fit width": "Make the page as wide as the window",
    "Single page": "Show one page at a time (Page Up / Page Down for the others)",
    "Continuous": "Show every page in one column; scroll from page to page",
    "Facing": "Show two pages side by side (1-2, 3-4, ...)",
    "Continuous facing": "Show every page, two side by side, in one scrolling column",
    "Refresh": "Use when something stops moving or a picture does not appear: restarts the PDF engine and draws this tool's pages "
               "again (a comparison that is stuck starts again from the beginning)",
    "Close": "Close the open document", "Left panel": "Show or hide the left panel (pages)",
    "Right panel": "Show or hide the right panel (properties, tool chest, search)", "Bottom panel": "Show or hide the bottom panel (markups list)",
    "Keyboard shortcuts": "Every keyboard shortcut in one list",
    # Review & Takeoff: markups
    "Text": "Type text on the page", "Callout": "A text box with a leader line pointing at a spot", "Cloud": "Draw a revision cloud around an area",
    "Rectangle": "Draw a rectangle: drag from corner to corner", "Ellipse": "Draw an ellipse: drag its outline box",
    "Polygon": "Draw a closed shape: click the corners, double-click to finish", "Line": "Draw a straight line",
    "Polyline": "Draw connected lines: click each point, double-click to finish", "Arrow": "Draw an arrow from tail to head",
    "Highlight": "Mark an area with a see-through colour",
    "Edit Text": "Change the sheet's own words: point at a line of text (it is outlined), click it and type the new words",
    # Review & Takeoff: measurements
    "Calibrate": "Set the scale: click two points of a known distance and type its real length",
    "Length": "Measure a straight distance between two points", "Polylength": "Measure a path: click each point, double-click to finish",
    "Area": "Measure an area: click the corners, double-click to finish", "Perimeter": "Measure the distance around a shape",
    "Volume": "An area times a depth you type", "Count": "Count items: click each one, the total is kept",
    "Dynamic Fill": "Click inside a room to measure it, or drag a box to fill every closed room in it at once. Each area is named "
                    "after its room (needs a scale)",
    "Dimension": "Click two points: a dimension line with the distance", "Angle": "Click arm, corner, arm: the angle in degrees",
    "Radius": "Click the centre, then a point on the circle", "Diameter": "Click two opposite points on the circle",
    "Spot": "Click once: labels the X / Y position",
    # Overlay Pages and Markup Comparison
    "New comparison": "Choose two PDFs and start a new comparison", "Previous sheet": "Show the previous matched sheet pair",
    "Next sheet": "Show the next matched sheet pair", "Drag to align": "Drag the revised layer to line it up by hand",
    "Reset alignment": "Clear the manual alignment of this sheet pair", "Merge selected": "Treat the selected requests as one",
    "Show all": "Show every request again (clear the filter)", "Annotated PDF": "Save the updated PDF with the results drawn on it",
    "Excel report": "Save the results as an Excel workbook", "PDF report": "Save the results as a PDF report",
    "CSV report": "Save the results as a CSV file",
    "Earlier": "Show or hide the earlier PDF", "Revised": "Show or hide the revised PDF",
    "Reset adjustments": "Clear the manual alignment of this sheet pair",
    "Use automatic alignment": "Line the revised sheet up with the earlier one automatically",
    # Review & Takeoff panels
    "Add selected": "Add the selected markups to this tool set", "Export": "Export the open document", "Import": "Load a tool set from a file",
    "New set": "Create your own tool set (built-in sets cannot be changed)", "Remove": "Remove the selected item",
    "Export CSV": "Save the markups list as a CSV file", "Export Excel": "Save the markups list as an Excel workbook",
    "Totals": "Add the quantities up by subject", "Find": "Search the text of the PDF",
    "Find text": "Find words in the PDF on screen, in every tool. Enter: next match, Shift+Enter: previous, Esc: close",
    "OCR this page": "Read the text of this page so it can be searched",
    "Sheet index": "Sheet number, title and revision per page: read from the title block (Default) or from boxes you pick (Manual); export to Excel",
}


def tooltip(text, description=None, shortcut=None):
    """The one tooltip look: the name in bold, its shortcut, and a short line on what it does."""
    import html
    key = f"&nbsp;&nbsp;<span style='color:{colours()['muted']}'>{shortcut}</span>" if shortcut else ""
    return f"<b>{html.escape(text)}</b>{key}" + (f"<br>{html.escape(description)}" if description else "")


class PaperSize(QToolButton):
    """Status bar (user, 21 Dec 2026, from a picture of Bluebeam's "17.00 x 11.00 in"): the paper size of the page on show,
    e.g. "210 × 297 mm (ISO A4)", as the page is shown (after its /Rotate and crop, so turned pages read the other way
    round). A click or a right-click opens one menu: the unit (mm, cm, in, pt) and the paper-size standard (ISO, ANSI,
    ARCH). Both are kept in QSettings (paper/unit, paper/system), so every page, tool and later session uses them; every
    PaperSize on screen follows a change at once. Review & Takeoff and Organize Pages each have one (set_page)."""
    UNITS = (("mm", "Millimeters (mm)"), ("cm", "Centimeters (cm)"), ("in", "Inches (in)"), ("pt", "Points (pt)"))
    SYSTEMS = (("ISO", "ISO (A0, A1 … A4, B sizes)"), ("ANSI", "ANSI (A Letter, B Tabloid … E)"),
               ("ARCH", "ARCH (A … E, E1, E2, E3)"))
    instances = []

    def __init__(self, parent=None):
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QActionGroup
        from PySide6.QtWidgets import QMenu
        super().__init__(parent, objectName="PaperSize", autoRaise=True)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.settings = QSettings("SKETS Studio", "Trace PDF")
        self.page_size = None
        menu = QMenu(self)
        self.actions_for = {}
        for title, key, choices in (("UNITS", "paper/unit", self.UNITS), ("PAPER SIZE STANDARD", "paper/system", self.SYSTEMS)):
            if self.actions_for:
                menu.addSeparator()
            menu.addAction(title).setEnabled(False)
            group = QActionGroup(menu)
            for value, text in choices:
                action = menu.addAction(text)
                action.setCheckable(True)
                group.addAction(action)
                action.triggered.connect(lambda _=False, k=key, v=value: self.choose(k, v))
                self.actions_for[(key, value)] = action
        self.setMenu(menu)
        PaperSize.instances.append(self)
        self.destroyed.connect(lambda *_: PaperSize.instances.remove(self) if self in PaperSize.instances else None)
        self.refresh()

    def unit(self):
        value = str(self.settings.value("paper/unit", "mm"))
        return value if value in dict(self.UNITS) else "mm"

    def system(self):
        value = str(self.settings.value("paper/system", "ISO"))
        return value if value in dict(self.SYSTEMS) else "ISO"

    def contextMenuEvent(self, event):   # right-click: the same menu as a click
        self.showMenu()

    def choose(self, key, value):
        self.settings.setValue(key, value)
        for other in list(PaperSize.instances):
            other.refresh()

    def set_page(self, size):
        """size: (width, height) of the page as shown, in points; None when no page is open."""
        self.page_size = tuple(size) if size else None
        self.refresh()

    def refresh(self):
        from app.core import paper
        unit, system = self.unit(), self.system()
        for (key, value), action in self.actions_for.items():
            action.setChecked(value == (unit if key == "paper/unit" else system))
        help_line = "Click or right-click to choose the unit (mm, cm, in, pt) and the paper-size standard (ISO, ANSI, ARCH)."
        if not self.page_size:
            self.setText("Paper size")
            self.setEnabled(False)
            self.setToolTip(tooltip("Paper size", "The size of the page on show, with its standard size. " + help_line))
            return
        width, height = self.page_size
        self.setEnabled(True)
        self.setText(paper.label(width, height, unit, system))
        found = paper.standards(width, height)
        matches = "; ".join(f"{s}: {' / '.join(found[s]) or 'none'}" for s in paper.SYSTEMS)
        self.setToolTip(tooltip("Paper size of this page",
                                f"{paper.dimensions(width, height, unit)}, {paper.orientation(width, height)} "
                                f"({paper.dimensions(width, height, 'pt')}). {matches}. "
                                + ("Matches no ISO, ANSI or ARCH size: Custom Size (Random Size). "
                                   if not any(found.values()) else "") + help_line))
        self.updateGeometry()


def _bare(text):
    return text.replace("&&", "&").replace("…", "").replace("...", "").strip()


def fill_tips(root):
    """Gives every plain button under root without a tooltip its TIPS line (buttons with a ribbon action already have one)."""
    from PySide6.QtWidgets import QAbstractButton
    for widget in root.findChildren(QAbstractButton):
        if widget.toolTip() or (isinstance(widget, QToolButton) and widget.defaultAction()):
            continue
        description = TIPS.get(_bare(widget.text()))
        if description:
            widget.setToolTip(tooltip(_bare(widget.text()), description))


def make_action(parent, text, icon_name=None, shortcut=None, tip=None, checkable=False, triggered=None, colour=None):
    """colour: a fixed icon colour; None = the icon's own colour (ICON_COLOURS), else the theme's ink colour."""
    action = QAction(text, parent)
    if icon_name:
        action.setIcon(icon(icon_name, colour))
        action.setProperty("icon_name", icon_name)
        action.setProperty("icon_colour", colour)
    if shortcut:
        action.setShortcut(shortcut)
    action.setToolTip(tooltip(text, tip or TIPS.get(text), shortcut))
    action.setCheckable(checkable)
    if triggered:
        action.triggered.connect(triggered)
    return action


def refresh_icons(actions):
    for action in actions:
        name = action.property("icon_name")
        if name:
            action.setIcon(icon(name, action.property("icon_colour")))


# ---- ribbon ---------------------------------------------------------------------------------------------------
class RibbonPage(QWidget):
    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 3, 4, 2)
        self.row.setSpacing(0)
        self.row.addStretch(1)

    def minimumSizeHint(self):
        # never squeeze buttons ("Dyn...ill"): a narrow window scrolls the panel sideways instead
        return self.sizeHint()

    def group(self, title, items, big=True):
        """items: QAction or QWidget. big=True: large icon over text; else a 3-row grid of small buttons."""
        frame = QFrame(objectName="RibbonGroup")
        box = QVBoxLayout(frame)
        box.setContentsMargins(4, 0, 4, 0)
        box.setSpacing(1)
        grid = QGridLayout()
        grid.setSpacing(2)
        for index, item in enumerate(items):
            if isinstance(item, QAction):
                button = QToolButton()
                button.setDefaultAction(item)
                button.setAutoRaise(True)
                if big:
                    button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                    button.setIconSize(QSize(24, 24))
                    button.setMinimumWidth(48)
                else:
                    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                    button.setIconSize(QSize(16, 16))
                    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                item = button
            if big:
                grid.addWidget(item, 0, index)
            else:
                grid.addWidget(item, index % 3, index // 3)
        box.addLayout(grid)
        box.addStretch(1)
        caption = QLabel(title, objectName="RibbonCaption", alignment=Qt.AlignHCenter)
        box.addWidget(caption)
        self.row.insertWidget(self.row.count() - 1, frame)
        return frame


class SideScroll(QScrollArea):
    """A ribbon panel's scroll area: the mouse wheel scrolls it sideways (the thin scrollbar alone was easy to miss).
    18 Dec 2026: when the panel is wider than the window, a » button on its right edge (and « on the left once scrolled)
    brings the groups past the edge into view; the Sheets group of Review & Takeoff was missed at 1500 px."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.arrows = []
        for text, step, tip in (("«", -1, "Show the commands on the left"), ("»", 1, "More commands: show the groups past the edge")):
            arrow = QToolButton(self, text=text, objectName="RibbonMore")
            arrow.setToolTip(tip)
            arrow.setCursor(Qt.PointingHandCursor)
            arrow.clicked.connect(lambda _checked=False, s=step: self.page_by(s))
            arrow.hide()
            self.arrows.append(arrow)
        bar = self.horizontalScrollBar()
        bar.rangeChanged.connect(self.place_arrows)
        bar.valueChanged.connect(self.place_arrows)

    def page_by(self, step):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() + step * max(200, self.viewport().width() * 2 // 3))

    def place_arrows(self, *_):
        bar, (left, right) = self.horizontalScrollBar(), self.arrows
        height = max(20, self.viewport().height() - 14)
        for arrow in self.arrows:
            arrow.setFixedSize(28, height)   # the » glyph needs 25 px (interface audit)
        left.move(2, 5)
        right.move(self.viewport().width() - 30, 5)
        left.setVisible(bar.value() > bar.minimum())
        right.setVisible(bar.value() < bar.maximum())
        left.raise_()
        right.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_arrows()

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - (event.angleDelta().y() or event.angleDelta().x()))


class Ribbon(QWidget):
    """Office-style ribbon: a tab row and one page of grouped commands per tab. Tabs can be shown per tool."""

    def __init__(self):
        super().__init__(objectName="Ribbon")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.tabs = QTabBar(objectName="RibbonTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setIconSize(QSize(14, 14))
        self.tabs.setExpanding(False)
        self.pages = QStackedWidget()
        self.pages.setFixedHeight(114)  # three button rows + group captions + room for the slim sideways scrollbar
        layout.addWidget(self.tabs)
        layout.addWidget(self.pages)
        line = QFrame(objectName="RibbonLine")  # light rule between the ribbon panels and the workspace (as in Revit)
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.names = []      # every page, in creation order
        self.shown = []      # the tabs currently in the tab row
        self.tab_icons = {}  # tab name -> (icon name, colour): the three tools' tabs carry their Home card icon
        self.tabs.currentChanged.connect(self._changed)

    def _changed(self, index):
        if 0 <= index < len(self.shown):
            self.pages.setCurrentIndex(self.names.index(self.shown[index]))

    def page(self, name):
        if name in self.names:
            return self.pages.widget(self.names.index(name)).widget()
        page = RibbonPage()
        holder = SideScroll(widgetResizable=True, frameShape=QFrame.NoFrame)  # wide panels scroll sideways on small screens
        holder.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder.setWidget(page)
        self.names.append(name)
        self.pages.addWidget(holder)
        self.show_tabs(self.shown + [name])
        return page

    def show_tabs(self, visible):
        # The tab row is rebuilt: hiding QTabBar tabs with setTabVisible left re-shown tabs zero pixels wide.
        current = self.shown[self.tabs.currentIndex()] if 0 <= self.tabs.currentIndex() < len(self.shown) else None
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self.shown = [name for name in visible if name in self.names]
        for name in self.shown:
            index = self.tabs.addTab(name.replace("&", "&&"))
            if name in self.tab_icons:
                self.tabs.setTabIcon(index, icon(*self.tab_icons[name], 16))
        self.tabs.blockSignals(False)
        self.select(current if current in self.shown else self.shown[0])

    def select(self, name):
        if name in self.shown:
            self.tabs.setCurrentIndex(self.shown.index(name))
            self._changed(self.shown.index(name))


# ---- page strip -----------------------------------------------------------------------------------------------
def wrap_label(text, metrics, width, lines=3):
    """A thumbnail label broken into lines that fit `width` pixels: at most `lines` lines, the last one ending in … when the
    name is longer (the full name is the tooltip). Qt's own wrapping is not used because its height is not known in
    advance, and a label taller than its item is drawn over the picture."""
    rows = []
    for paragraph in text.split("\n"):
        row = ""
        for word in paragraph.split():
            if row and metrics.horizontalAdvance(f"{row} {word}") > width:
                rows.append(row)
                row = word
            else:
                row = f"{row} {word}".strip()
        rows.append(row)
    if len(rows) > lines:
        rows = rows[:lines - 1] + [" ".join(rows[lines - 1:])]
    return "\n".join(metrics.elidedText(row, Qt.ElideRight, width) for row in rows)


THUMB_W, THUMB_H = 118, 84   # the page pictures at the rail's narrowest; they grow with it (7 December 2026)


class PageStrip(QListWidget):
    """Vertical thumbnails; thumbnails load lazily on the thread pool. Dragging the rail wider makes the pictures wider too
    (fit_width), and they are drawn again sharper once they are larger than the pictures loaded."""

    def __init__(self, choose):
        super().__init__(objectName="Pages")
        self.setViewMode(QListWidget.IconMode)
        self.setFlow(QListWidget.LeftToRight)   # a wrapping grid that is one column wide in the rail
        self.setWrapping(True)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setIconSize(QSize(THUMB_W, THUMB_H))
        # wrap_label breaks the lines; Qt must not wrap or shorten them again. Its text box is 2 px narrower on the selected item
        # (2 px border), and its own wrap there made a 4th line that the item had no room for, drawn over the picture.
        # So the selected page shows exactly the lines of the others (a line up to 2 px too wide uses the 4 px padding).
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideNone)
        self.setSpacing(2)
        self.setMinimumWidth(150)
        self.setMaximumWidth(560)
        self.itemClicked.connect(lambda item: choose(item.data(Qt.UserRole)))
        self.generation = 0
        self.move_fn, self.drop_row = None, None   # move_fn(page, to): drag a page to another place (enable_moving)
        self.menu_actions = []   # [(text, function(page))] shown on right-click
        self.pages, self.thumbnail_fn, self.label_fn, self.loaded_px = [], None, None, 0
        from PySide6.QtCore import QTimer
        self.fit_timer = QTimer(self, singleShot=True, interval=120, timeout=self.fit_width)   # once the drag pauses

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_timer.start()

    def thumb_width(self):
        """The picture width that fills the rail: its inside width less the item's padding and the scroll bar's room.
        The scroll bar's room is always kept (10 Dec 2026). Measured from the viewport, the width changed when the scroll bar
        came and went, and at some heights that never stopped: wider pictures -> taller list -> scroll bar -> narrower
        pictures -> shorter list -> no scroll bar -> wider again. The rail blinked (seen when the Find bar made it 34 px shorter)."""
        room = self.contentsRect().width() - self.verticalScrollBar().sizeHint().width()
        return max(THUMB_W, room - 22)

    def _size_items(self):
        metrics = self.fontMetrics()
        width = self.iconSize().width()
        for row in range(self.count()):
            item = self.item(row)
            text = wrap_label(item.toolTip(), metrics, width)
            item.setText(text)
            # the item is exactly tall enough for the picture plus the label's lines, so the name never covers the drawing
            item.setSizeHint(QSize(width + 16, self.iconSize().height() + 20 + max(16, metrics.lineSpacing()) * (text.count("\n") + 1)))

    def fit_width(self):
        width = self.thumb_width()
        if width == self.iconSize().width():
            return
        self.setIconSize(QSize(width, round(width * THUMB_H / THUMB_W)))
        self._size_items()
        if self._wanted_px() > self.loaded_px and self.pages:   # larger than the loaded pictures: draw them again, sharper
            self._load()

    def _wanted_px(self):
        if self.iconSize().width() <= THUMB_W:
            return 190   # the usual rail: the pictures it always had (and their cache)
        ratio = self.devicePixelRatioF() or 1.0
        return max(190, 100 * -(-int(self.iconSize().width() * ratio * 1.3) // 100))   # long edge of an A-size sheet, in 100s

    def enable_moving(self, move_fn):
        """14 Dec 2026: pages can be dragged to another place (Review & Takeoff); an accent line shows where the page goes."""
        self.move_fn = move_fn
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)   # with Static movement this starts a real drag; the drop is ours
        self.viewport().setAcceptDrops(True)   # drag events go to the viewport (QAbstractScrollArea)
        self.setDropIndicatorShown(False)

    def target_row(self, pos):
        """Where a drop at `pos` (viewport coordinates) goes: before the first page below (or right of) it."""
        for row in range(self.count()):
            rect = self.visualItemRect(self.item(row))
            if pos.y() < rect.top() or (pos.y() < rect.bottom() and (pos.y() < rect.center().y() if rect.width() * 2 > self.viewport().width()
                                                                     else pos.x() < rect.center().x())):
                return row
        return self.count()

    def dragEnterEvent(self, event):
        event.accept() if self.move_fn and event.source() is self else super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if not (self.move_fn and event.source() is self):
            return super().dragMoveEvent(event)
        super().dragMoveEvent(event)   # Qt's part: scrolls the list when the pointer is near its edge
        self.drop_row = self.target_row(event.position().toPoint())
        self.viewport().update()
        event.setDropAction(Qt.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self.drop_row = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not (self.move_fn and event.source() is self):
            return super().dropEvent(event)
        to, item = self.target_row(event.position().toPoint()), self.currentItem()
        self.drop_row = None
        self.viewport().update()
        event.setDropAction(Qt.CopyAction)   # not Move: Qt would delete the dragged item itself after a move
        event.accept()
        if item is not None and to not in (self.row(item), self.row(item) + 1):
            page, move = item.data(Qt.UserRole), self.move_fn
            QTimer.singleShot(0, lambda: move(page, to))   # after the drag has finished

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.drop_row is None or not self.count():
            return
        rect = self.visualItemRect(self.item(min(self.drop_row, self.count() - 1)))
        y = rect.top() - 2 if self.drop_row < self.count() else rect.bottom() + 2
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(colours()["accent"]), 3))
        painter.drawLine(rect.left(), y, rect.right(), y)
        painter.end()

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
        if not item or not self.menu_actions:
            return
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        for entry in self.menu_actions:
            if entry is None:
                menu.addSeparator()
                continue
            text, function = entry
            menu.addAction(text, lambda f=function, page=item.data(Qt.UserRole): f(page))
        menu.exec(event.globalPos())
        menu.deleteLater()   # one per right-click; they used to stay in memory all session (9 Dec 2026)

    def set_pages(self, pages, thumbnail_fn, label_fn=None):
        """thumbnail_fn(page, px) -> PNG bytes whose long edge is px pixels."""
        self.pages, self.thumbnail_fn, self.label_fn = list(pages), thumbnail_fn, label_fn
        self.clear()
        for info in pages:
            label = label_fn(info) if label_fn else f"Page {info['page'] + 1}"
            item = QListWidgetItem(label)
            item.setToolTip(label)
            item.setData(Qt.UserRole, info["page"])
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignBottom)
            self.addItem(item)
        self._size_items()
        self._load()

    def reload(self):
        """Top bar Refresh: fetch every thumbnail again (same pages, same labels)."""
        if self.thumbnail_fn:
            self._load()

    def _load(self):
        self.generation += 1
        generation, pages, px = self.generation, self.pages, self._wanted_px()
        self.loaded_px = px

        def load(index):
            if generation != self.generation or index >= len(pages):
                return
            run_async(self.thumbnail_fn, pages[index]["page"], px,
                      done=lambda data: (generation == self.generation and self.item(index)
                                         and self.item(index).setIcon(QIcon(QPixmap.fromImage(image_from_png(data)))), load(index + 1)),
                      failed=lambda _message: load(index + 1))
        load(0)

    def reload_page(self, page):
        """Fetch one page's thumbnail again (a markup the PDF draws was moved or deleted, 22 Dec 2026)."""
        row = next((r for r in range(self.count()) if self.item(r).data(Qt.UserRole) == page), None)
        if row is None or not self.thumbnail_fn:
            return
        generation = self.generation

        def done(data):
            if generation == self.generation and self.item(row):
                self.item(row).setIcon(QIcon(QPixmap.fromImage(image_from_png(data))))
        run_async(self.thumbnail_fn, page, self._wanted_px(), done=done, failed=lambda _m: None)

    def relabel(self):
        """Ask label_fn again (a count in the label changed) without loading the pictures again."""
        if self.label_fn:
            for row in range(self.count()):
                self.item(row).setToolTip(self.label_fn(self.pages[row]))
            self._size_items()
            self.doItemsLayout()   # taller items (one more line) are not placed again by themselves: the extra line was cut off

    def set_current(self, page):
        for row in range(self.count()):
            if self.item(row).data(Qt.UserRole) == page:
                self.setCurrentRow(row)
                self.scrollToItem(self.item(row))
                return


def page_actions(edit):
    """The page-management entries of the page panel's right-click menu, the same in every tool: edit(action, page)."""
    return [("Add New Page", lambda page: edit("add", page)), ("Copy Page", lambda page: edit("copy", page)),
            ("Delete Page", lambda page: edit("delete", page))]


def confirm_delete(parent, page, label, markups=0):
    from PySide6.QtWidgets import QMessageBox
    extra = f"\n\nIts {markups} markup{'s' if markups != 1 else ''} will be deleted with it." if markups else ""
    return QMessageBox.question(parent, "Delete Page", f"Delete page {page + 1} ({label})?{extra}",
                                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes


class ToolScreen(QWidget):
    """The layout every tool screen shares (the twelve PDF tools, the Overlay and Markup start screens): a top bar with Home,
    the tool's icon, name and one line on what it does; an options panel on the left (self.side scrolls, self.footer holds
    the status line and the main button); the work area on the right (self.main)."""

    def __init__(self, key, title, blurb, back, back_tip="Back to the Home page"):
        super().__init__()
        from PySide6.QtWidgets import QPushButton
        self.icon_name, self.colour = TOOL_STYLE[key]
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QFrame(objectName="ToolBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 10, 18, 10)
        row.setSpacing(12)
        self.back = QPushButton("  Home", objectName="BackButton")
        self.back.setIcon(icon("prev", _BLUE, 16))
        self.back.setToolTip(back_tip)
        self.back.setCursor(Qt.PointingHandCursor)
        self.back.clicked.connect(back)
        row.addWidget(self.back, 0, Qt.AlignVCenter)
        row.addWidget(badge(self.icon_name, self.colour, 42, 24), 0, Qt.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(QLabel(title, objectName="ToolTitle"))
        words.addWidget(QLabel(blurb, objectName="Muted", wordWrap=True))
        row.addLayout(words, 1)
        outer.addWidget(bar)
        body = QHBoxLayout()
        body.setSpacing(0)
        side = QFrame(objectName="SidePanel")
        side.setFixedWidth(360)
        side_column = QVBoxLayout(side)
        side_column.setContentsMargins(0, 0, 0, 0)
        side_column.setSpacing(0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget(objectName="SideBody")
        self.side = QVBoxLayout(inner)
        self.side.setContentsMargins(18, 14, 18, 14)
        self.side.setSpacing(8)
        scroll.setWidget(inner)
        side_column.addWidget(scroll, 1)
        footer = QFrame(objectName="SideFooter")
        self.footer = QVBoxLayout(footer)
        self.footer.setContentsMargins(18, 12, 18, 14)
        self.footer.setSpacing(8)
        side_column.addWidget(footer)
        work = QFrame(objectName="WorkArea")
        self.main = QVBoxLayout(work)
        self.main.setContentsMargins(18, 16, 18, 16)
        self.main.setSpacing(10)
        body.addWidget(side)
        body.addWidget(work, 1)
        outer.addLayout(body, 1)

    def section(self, title):
        """A numbered step title in the options panel ("1  PDF", "2  OPTIONS")."""
        self.side.addWidget(QLabel(title.upper(), objectName="StepTitle"))

    def hint(self, text):
        label = QLabel(text, objectName="Hint", wordWrap=True)
        self.side.addWidget(label)
        return label


def step_cards(steps, colour):
    """'How it works' cards for a start screen: [(icon name, title, text)] side by side, numbered, in the tool's colour."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(14)
    for number, (icon_name, title, text) in enumerate(steps, 1):
        card = QFrame(objectName="StepCard")
        column = QVBoxLayout(card)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(badge(icon_name, colour, 38, 22))
        top.addStretch(1)
        top.addWidget(QLabel(f"<span style='color:{colour}; font-size:16pt; font-weight:700'>{number}</span>"), 0, Qt.AlignTop)
        column.addLayout(top)
        column.addWidget(QLabel(f"<b>{title}</b>", wordWrap=True))
        column.addWidget(QLabel(text, objectName="Muted", wordWrap=True))
        column.addStretch(1)
        row.addWidget(card, 1)
    return box


def hline():
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setObjectName("Muted")
    return line


def app_instance():
    return QApplication.instance()
