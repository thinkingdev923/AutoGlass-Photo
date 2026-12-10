"""Selection and job drop targets in the photo review workspace."""
from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtCore import Qt, QItemSelectionModel, QMimeData, QPoint, QTimer, QRect, QRectF, Signal
from PySide6.QtGui import QContextMenuEvent, QDrag, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QLabel, QListWidget,
                               QListWidgetItem, QStyle, QStyleOptionViewItem, QStyledItemDelegate)


MIME = "application/x-autoglass-photo-selection"


@dataclass
class PhotoDrag:
    source: object
    indices: tuple
    token: bytes


class PhotoList(QListWidget):
    actions_requested = Signal(QPoint)

    def __init__(self, active_source):
        super().__init__()
        self.active_source = active_source
        self.active_drag = None
        self.setAccessibleName("Photos in shooting order")
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDragDropMode(QAbstractItemView.DragOnly)

    def add_photo(self, index, filename):
        item = QListWidgetItem(f"{index+1:03d}   {filename}")
        item.setData(Qt.UserRole, index)
        item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
        self.addItem(item)

    def selected_indices(self):
        return tuple(i.data(Qt.UserRole) for i in self.selectedItems()[:1])

    def focus_context_photo(self, index):
        self.setCurrentRow(index.row(), QItemSelectionModel.ClearAndSelect)

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Keyboard:
            index = self.currentIndex()
            if self.selectedItems() and not self.selectionModel().isSelected(index):
                index = self.indexFromItem(self.selectedItems()[0])
            point = self.viewport().mapToGlobal(self.visualRect(index).center())
        else:
            point = event.globalPos()
            index = self.indexAt(self.viewport().mapFromGlobal(point))
        if index.isValid():
            self.focus_context_photo(index)
            self.actions_requested.emit(point)
        event.accept()

    def startDrag(self, supported_actions):
        source = self.active_source()
        indices = self.selected_indices()
        if source is None or not indices:
            return
        drag = QDrag(self)
        mime = QMimeData()
        token = uuid4().bytes
        mime.setData(MIME, token)
        drag.setMimeData(mime)
        badge = QLabel(f"Move {len(indices)} {'photo' if len(indices) == 1 else 'photos'}")
        badge.setObjectName("dragBadge")
        badge.ensurePolished()
        badge.adjustSize()
        drag.setPixmap(badge.grab())
        drag.setHotSpot(QPoint(8,8))
        self.active_drag = PhotoDrag(source, indices, token)
        try:
            drag.exec(Qt.MoveAction)
        finally:
            self.active_drag = None
            drag.deleteLater()


class JobDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title, _, detail = index.data(Qt.DisplayRole).partition("\n")
        style = opt.widget.style()
        rect = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget)
        opt.text = ""
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, opt, opt.widget) + 1
        rect.adjust(margin, 0, -margin, 0)
        job = index.data(Qt.UserRole)
        if job is not None and not job.name:
            right = min(option.rect.right(), opt.widget.viewport().rect().right()) - 8
            warning_rect = QRect(0, 0, 18, 18)
            warning_rect.moveCenter(option.rect.center())
            warning_rect.moveRight(right)
            style.standardIcon(QStyle.SP_MessageBoxWarning, opt, opt.widget).paint(painter, warning_rect)
            rect.setRight(min(rect.right(), warning_rect.left() - 9))
        bold = QFont(opt.font)
        bold.setBold(True)
        top = QFontMetrics(bold)
        bottom = QFontMetrics(opt.font)
        y = rect.y() + (rect.height() - top.height() - bottom.height()) // 2
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(opt.palette.text().color())
        painter.setFont(bold)
        painter.drawText(rect.x(), y + top.ascent(), top.elidedText(title, Qt.ElideRight, rect.width()))
        painter.setFont(opt.font)
        painter.drawText(rect.x(), y + top.height() + bottom.ascent(),
                         bottom.elidedText(detail, Qt.ElideRight, rect.width()))
        painter.restore()


class JobList(QListWidget):
    def __init__(self, photos, target_at, commit):
        super().__init__()
        self.photos = photos
        self.target_at = target_at
        self.commit = commit
        self.hot_row = -1
        self.scroll_direction = 0
        self.scroll_timer = QTimer(self)
        self.scroll_timer.setInterval(125)
        self.scroll_timer.timeout.connect(self.scroll_one)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setItemDelegate(JobDelegate(self))
        self.setDropIndicatorShown(False)
        self.setAccessibleName("Vehicle jobs")
        self.setAccessibleDescription("Drop selected photos onto the job that should contain them.")

    def payload(self, event):
        data = self.photos.active_drag
        if (data is not None and event.source() is self.photos
                and event.possibleActions() & Qt.MoveAction
                and bytes(event.mimeData().data(MIME)) == data.token
                and self.photos.active_source() is data.source):
            return data
        return None

    def candidate(self, event):
        data = self.payload(event)
        row = self.indexAt(event.position().toPoint()).row()
        target = self.target_at(row)
        if data and target is not None and target is not data.source:
            return data, row, target
        return None

    def clear_target(self):
        self.scroll_timer.stop()
        self.scroll_direction = 0
        self.hot_row = -1
        self.viewport().update()

    def scroll_one(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self.scroll_direction * bar.singleStep())
        row = self.indexAt(self.hover_point).row()
        self.hot_row = row if self.target_at(row) is not self.photos.active_source() else -1
        self.viewport().update()

    def dragEnterEvent(self, event):
        if self.payload(event):
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.clear_target()
        if not self.payload(event):
            event.ignore()
            return
        point = self.hover_point = event.position().toPoint()
        if point.y() < 23 or point.y() > self.viewport().height()-23:
            self.scroll_direction = -1 if point.y() < 23 else 1
            self.scroll_timer.start()
        candidate = self.candidate(event)
        if candidate:
            self.hot_row = candidate[1]
            self.viewport().update()
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.clear_target()
        event.accept()

    def dropEvent(self, event):
        self.clear_target()
        candidate = self.candidate(event)
        if candidate:
            data, _, target = candidate
            if self.commit(data.source, target, data.indices):
                event.setDropAction(Qt.MoveAction)
                event.accept()
                return
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if 0 <= self.hot_row < self.count():
            rect = self.visualItemRect(self.item(self.hot_row)).adjusted(2,2,-2,-2)
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            color = self.palette().link().color()
            painter.setPen(QPen(color, 2))
            color.setAlpha(38)
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 5, 5)
            painter.end()
