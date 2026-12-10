"""Desktop presentation for photo review and long-running batch operations."""
import re
from html import escape
from pathlib import Path
from string import Template
from PySide6.QtCore import Qt, QRectF, QSize, QTimer, QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPalette, QIcon, QPainterPath
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QLabel, QListWidget, QVBoxLayout,
                               QHBoxLayout, QProgressBar, QTextBrowser, QWidget, QSizePolicy, QPushButton)

# The same roles supply both Qt's native elements and the review stylesheet.
DARK = {
    "canvas":"#1b1c32", "panel":"#13101f", "line":"#353147", "ink":"#f5f3fc",
    "muted":"#c2bbd1", "subtle":"#211e32", "base":"#191625", "alternate":"#1d192c",
    "fieldline":"#574c69", "hover":"#252036", "selected":"#362b52", "selectedline":"#9179bc",
    "button":"#242032", "hoverbutton":"#342d47", "pressed":"#433855",
    "accent":"#a48aff", "onaccent":"#191325", "accenthover":"#b59fff",
    "accentdown":"#9575ef", "link":"#c4abff", "disabled":"#a29ab2", "disabledfill":"#272332",
    "danger":"#ffb6b6", "track":"#302b40", "viewer":"#0b0a12", "viewertext":"#c6c0d6",
    "ok":"#86dca9", "okfill":"#172a21", "warn":"#f2c66d", "warnfill":"#2c2417",
}
LIGHT = {
    "canvas":"#f2f1f8", "panel":"#ffffff", "line":"#dcd9e8", "ink":"#211c32",
    "muted":"#625b73", "subtle":"#e9e6f3", "base":"#fbfaff", "alternate":"#f6f4fb",
    "fieldline":"#b7b1c6", "hover":"#f1edf9", "selected":"#eee7ff", "selectedline":"#9476c7",
    "button":"#faf9fd", "hoverbutton":"#eee9f8", "pressed":"#e1d9f0",
    "accent":"#6843ac", "onaccent":"#ffffff", "accenthover":"#573594",
    "accentdown":"#492780", "link":"#6843ac", "disabled":"#787285", "disabledfill":"#f1eff5",
    "danger":"#923232", "track":"#ded9e9", "viewer":"#e6e4ee", "viewertext":"#575064",
    "ok":"#1d6b41", "okfill":"#e6f4eb", "warn":"#7f5200", "warnfill":"#fbf1db",
}

STYLE = Template("""
QWidget {color:$ink;font-family:"Segoe UI","DejaVu Sans";font-size:13px;}
QMainWindow, QWidget#workspace {background:$canvas;}
QDialog, QMenu, QToolTip {background:$panel;color:$ink;}
QMenu {menu-scrollable:1;border:1px solid $fieldline;padding:4px;}
QMenu::item {padding:5px 24px 5px 10px;}
QMenu::item:selected {background:$selected;color:$ink;}
QMenu::item:disabled {color:$disabled;}
QFrame#mast, QFrame#card, QFrame#activityPanel {background:$panel;border:1px solid $line;border-radius:11px;}
QDialog#activity {background:transparent;}
QLabel#title {font-size:22px;font-weight:700;}
QLabel#summary, QLabel#detail {color:$muted;}
QLabel#summary {font-size:12px;}
QLabel#heading {font-size:16px;font-weight:700;}
QLabel#imageTitle {font-size:15px;font-weight:700;}
QLabel#status {color:$ink;background:$subtle;padding:8px 12px;border-radius:6px;}
QScrollArea#viewerArea {background:$viewer;border:0;border-radius:8px;}
QLabel#viewer {color:$viewertext;background:transparent;}
QAbstractItemView, QLineEdit, QComboBox {background:$base;alternate-background-color:$alternate;
 selection-background-color:$selected;selection-color:$ink;border:1px solid $fieldline;border-radius:5px;}
QLineEdit, QComboBox {padding:5px;}
QListWidget {background:$panel;border:1px solid transparent;outline:0;}
QListWidget::item {padding:7px 8px;border:1px solid transparent;border-radius:5px;}
QListWidget::item:hover {background:$hover;}
QListWidget::item:selected {background:$selected;border-color:$selectedline;color:$ink;}
QListWidget:focus {border-color:$selectedline;}
QListWidget::indicator {width:16px;height:16px;}
QSplitter::handle {background:transparent;}
QPushButton {background:$button;color:$ink;border:1px solid $fieldline;border-radius:7px;
 padding:7px 12px;font-weight:600;min-height:18px;}
QPushButton:hover {background:$hoverbutton;border-color:$selectedline;}
QPushButton:pressed {background:$pressed;}
QPushButton:focus {border:2px solid $link;padding:6px 11px;}
QPushButton#small {padding:3px 8px;font-size:12px;}
QPushButton#small:focus {padding:2px 7px;}
QPushButton#primary {background:$accent;color:$onaccent;border-color:$accent;}
QPushButton#primary:hover {background:$accenthover;}
QPushButton#primary:pressed {background:$accentdown;}
QPushButton:disabled, QPushButton#primary:disabled {color:$disabled;background:$disabledfill;border-color:$line;}
QPushButton#danger {color:$danger;}
QLabel#activityTitle {font-size:17px;font-weight:700;}
QLabel#counter {font-size:14px;font-weight:600;color:$ink;}
QLabel#percent, QLabel#selectionCount {font-weight:600;color:$muted;}
QLabel#dragBadge {padding:5px 10px;background:$accent;color:$onaccent;border-radius:5px;font-weight:600;}
QProgressBar {border:0;background:$track;border-radius:5px;min-height:10px;max-height:10px;}
QProgressBar::chunk {background:$accent;border-radius:5px;}
QHeaderView::section {background:$panel;color:$muted;border:0;border-bottom:1px solid $line;
 padding:7px 6px;font-size:12px;font-weight:700;}
QTableView {background:$panel;border:1px solid $line;border-radius:8px;outline:0;}
QTableView::item {padding:0px 6px;border-bottom:1px solid $subtle;}
QTableView::item:selected {background:$selected;color:$ink;}
QLabel#notice, QLabel#noticeOk {color:$ink;border-radius:6px;padding:9px 12px;}
QLabel#notice {background:$warnfill;border-left:4px solid $warn;}
QLabel#noticeOk {background:$okfill;border-left:4px solid $ok;}
QLabel#fieldCaption {color:$muted;font-size:11px;font-weight:700;}
QLineEdit#path {background:$subtle;border-color:$line;color:$muted;}
QLineEdit#big {padding:8px 10px;font-size:14px;}
QLabel#guideCaption {color:$muted;font-size:12px;font-weight:700;padding-left:9px;}
QTextBrowser#guideText {background:$base;border:1px solid $line;border-radius:8px;}
QTextBrowser#guideText QScrollBar:vertical {background:$base;width:12px;margin:8px 4px 8px 0px;border:0;}
QTextBrowser#guideText QScrollBar::handle:vertical {background:$fieldline;border-radius:4px;min-height:40px;}
QTextBrowser#guideText QScrollBar::handle:vertical:hover {background:$selectedline;}
QTextBrowser#guideText QScrollBar::add-line:vertical, QTextBrowser#guideText QScrollBar::sub-line:vertical {height:0px;border:0;}
QTextBrowser#guideText QScrollBar::add-page:vertical, QTextBrowser#guideText QScrollBar::sub-page:vertical {background:transparent;}
""")

# Typography inside the help window. Size and spacing separate the sections.
GUIDE_CSS = Template("""
h2 {font-size:19px;font-weight:700;color:$ink;margin-top:30px;margin-bottom:8px;}
p {font-size:14px;color:$ink;margin-top:0px;margin-bottom:10px;line-height:125%;}
""")

def theme_colors(mode):
    return LIGHT if mode == "light" else DARK


def apply_theme(mode="dark"):
    app = QApplication.instance()
    theme = theme_colors(mode)
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    colors = QPalette()
    for role, key in {
        "Window":"canvas", "WindowText":"ink", "Base":"base", "AlternateBase":"alternate",
        "Text":"ink", "Button":"button", "ButtonText":"ink", "Highlight":"selected",
        "HighlightedText":"ink", "ToolTipBase":"subtle", "ToolTipText":"ink",
        "PlaceholderText":"muted", "Light":"fieldline", "Midlight":"hoverbutton",
        "Mid":"line", "Dark":"pressed", "Shadow":"track", "Link":"link", "Accent":"accent",
    }.items():
        colors.setColor(getattr(QPalette.ColorRole,role), QColor(theme[key]))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        colors.setColor(QPalette.Disabled, role, QColor(theme["disabled"]))
    app.setPalette(colors)
    app.setStyleSheet(STYLE.substitute(theme))


def label(text, name):
    item = QLabel(text)
    item.setObjectName(name)
    item.setTextFormat(Qt.PlainText)
    return item


def button(text, slot, kind=""):
    item = QPushButton(text)
    item.setObjectName(kind)
    item.setCursor(Qt.PointingHandCursor)
    item.clicked.connect(slot)
    return item


def app_icon():
    return QIcon(str(Path(__file__).resolve().parents[1] / "autoglass.ico"))


def line_icon(path, color, disabled):
    """Draw a 24-unit line icon. The disabled state gets its own readable colour
    instead of Qt's automatic dimming, which almost hides it on the dark theme."""
    icon = QIcon()
    for mode, ink in ((QIcon.Normal, color), (QIcon.Disabled, disabled)):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{path}" fill="none" '
               f'stroke="{ink}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>')
        pix = QPixmap(40,40)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        QSvgRenderer(svg.encode()).render(painter)
        painter.end()
        pix.setDevicePixelRatio(2)
        icon.addPixmap(pix, mode)
    return icon


def camera_mark(size=40):
    return app_icon().pixmap(QSize(size,size), 2.0)


def theme_icon(to_light):
    pix = QPixmap(36,36)
    pix.fill(Qt.transparent)
    pix.setDevicePixelRatio(2)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QApplication.palette().link().color(),1.6,Qt.SolidLine,Qt.RoundCap))
    if to_light:
        p.drawEllipse(QPointF(9,9),3.3,3.3)
        p.translate(9,9)
        for _ in range(8):
            p.drawLine(QPointF(0,-6.0),QPointF(0,-7.5))
            p.rotate(45)
    else:
        moon = QPainterPath(QPointF(10,2))
        moon.cubicTo(4,6,8,14,15.8,12)
        moon.cubicTo(11,21,0,14,3.1,6.8)
        moon.quadTo(5,2.4,10,2)
        p.drawPath(moon)
    p.end()
    return QIcon(pix)


class ActivityRing(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(36,36)
        self.phase = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)

    def advance(self):
        self.phase = (self.phase + 10) % 360
        self.update()

    def paintEvent(self,event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(self.palette().shadow().color(),3))
        painter.drawEllipse(QRectF(3,3,30,30))
        painter.setPen(QPen(self.palette().color(QPalette.Accent),3,Qt.SolidLine,Qt.RoundCap))
        painter.drawArc(QRectF(3,3,30,30), (90-self.phase)*16, -95*16)


class ActivityDialog(QDialog):
    def __init__(self, parent, title, total=None):
        super().__init__(parent,Qt.Dialog|Qt.FramelessWindowHint)
        self.setObjectName("activity")
        # A frameless window is always rectangular. Keep the window itself clear and
        # draw the rounded panel inside it, so no square corners show past the border.
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setFixedWidth(400)
        self.setAccessibleName(title)
        panel = QFrame(self)
        panel.setObjectName("activityPanel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(22,20,22,16)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        self.ring = ActivityRing()
        heading.addWidget(self.ring)
        captions = QVBoxLayout()
        captions.setSpacing(3)
        captions.addWidget(label(title,"activityTitle"))
        self.detail = label("Preparing…","detail")
        captions.addWidget(self.detail)
        heading.addLayout(captions,1)
        layout.addLayout(heading)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        line = QHBoxLayout()
        self.count = label("","counter")
        self.percent = label("","percent")
        line.addWidget(self.count)
        line.addStretch()
        line.addWidget(self.percent)
        layout.addLayout(line)
        self.update_progress(0,total,"Preparing…")

    def update_progress(self,n,total,message):
        self.detail.setToolTip(message)
        self.detail.setText(self.detail.fontMetrics().elidedText(message,Qt.ElideMiddle,295))
        if total:
            self.bar.setRange(0,total)
            self.bar.setValue(n)
            self.count.setText(f"{n} / {total}")
            self.count.setAccessibleName(f"{n} of {total} photos")
            percent = 100 if n == total else min(99,round(100*n/total))
            self.percent.setText(f"{percent}%")
        else:
            self.bar.setRange(0,0)
            self.count.clear()
            self.percent.clear()

    def showEvent(self,event):
        super().showEvent(event)
        self.ring.timer.start(55)

    def hideEvent(self,event):
        self.ring.timer.stop()
        super().hideEvent(event)

    def reject(self):
        # The worker owns the dialog lifetime. Escape must not dismiss it.
        pass

    def closeEvent(self,event):
        event.ignore()


def read_guide(path):
    """Split the plain-text guide into its title and (heading, paragraphs) sections.
    A blank line separates sections, and each section starts with its heading."""
    text = Path(path).read_text(encoding="utf-8-sig").strip()
    blocks = [[line.strip() for line in block.splitlines() if line.strip()]
              for block in re.split(r"\n\s*\n", text)]
    blocks = [block for block in blocks if block]
    title = blocks[0][0] if blocks else "Help"
    return title, [(block[0], block[1:]) for block in blocks[1:]]


def guide_html(sections):
    parts = []
    for n, (heading, paragraphs) in enumerate(sections):
        first = ' style="margin-top:0px"' if n == 0 else ""
        parts.append(f"<h2{first}>{escape(heading)}</h2>")
        parts += [f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs]
    return "".join(parts)


class GuideDialog(QDialog):
    """Help window: a contents list beside the whole guide, kept in step while scrolling."""
    def __init__(self, parent, path, colors):
        super().__init__(parent)
        title, sections = read_guide(path)
        product, _, name = title.rpartition("|")
        product, name = product.strip(), name.strip() or "Help"
        self.setWindowTitle(f"{name} – {product}" if product else name)
        self.resize(880, 600)
        self.setMinimumSize(640, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(camera_mark(36))
        header.addWidget(mark)
        captions = QVBoxLayout()
        captions.setSpacing(1)
        captions.addWidget(label(name, "title"))
        if product:
            captions.addWidget(label(product, "summary"))
        header.addLayout(captions, 1)
        layout.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(14)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.addWidget(label("CONTENTS", "guideCaption"))
        self.topics = QListWidget()
        self.topics.setObjectName("guideTopics")
        self.topics.setAccessibleName("Help topics")
        self.topics.setFixedWidth(230)
        self.topics.addItems([heading for heading, _ in sections])
        side.addWidget(self.topics, 1)
        body.addLayout(side)
        self.text = QTextBrowser()
        self.text.setObjectName("guideText")
        self.text.setAccessibleName(name)
        self.text.document().setDocumentMargin(26)
        self.text.document().setDefaultStyleSheet(GUIDE_CSS.substitute(colors))
        self.text.setHtml(guide_html(sections))
        body.addWidget(self.text, 1)
        layout.addLayout(body, 1)
        layout.addWidget(button("Close", self.accept, "primary"), 0, Qt.AlignRight)
        self.jumping = False
        self.topics.currentRowChanged.connect(self.jump)
        self.text.verticalScrollBar().valueChanged.connect(self.follow)
        self.topics.setCurrentRow(0)

    def section_tops(self):
        document = self.text.document()
        layout = document.documentLayout()
        tops, block = [], document.begin()
        while block.isValid():
            if block.blockFormat().headingLevel() == 2:
                tops.append(round(layout.blockBoundingRect(block).top()))
            block = block.next()
        return tops

    def jump(self, row):
        tops = self.section_tops()
        if 0 <= row < len(tops):
            self.jumping = True
            self.text.verticalScrollBar().setValue(0 if row == 0 else tops[row])
            self.jumping = False

    def follow(self, value):
        # Highlight the topic being read. Scrolling never moves the reader.
        if self.jumping:
            return
        tops = self.section_tops()
        bar = self.text.verticalScrollBar()
        if bar.maximum() and value >= bar.maximum():
            row = len(tops) - 1
        else:
            row = max((i for i, top in enumerate(tops) if top <= value + 40), default=0)
        self.topics.blockSignals(True)
        self.topics.setCurrentRow(row)
        self.topics.blockSignals(False)


class PhotoPreview(QLabel):
    def __init__(self):
        super().__init__("Import photos for review")
        self.setObjectName("viewer")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(150,100)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.original = QPixmap()

    def display(self,pix):
        self.original = pix
        if pix.isNull():
            self.setText("Preview unavailable")
        else:
            self.fit()

    def fit(self):
        if not self.original.isNull():
            self.setPixmap(self.original.scaled(self.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit()
