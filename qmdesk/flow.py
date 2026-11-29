"""A layout that lays its widgets out in rows and starts a new row when the next one would not fit: filter chips and
tool rows that read on a wide laptop screen and on the same screen turned on its side."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QSizePolicy


class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing=6, line_spacing=6):
        super().__init__(parent)
        self._items = []
        self._h, self._v = spacing, line_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._lay(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._lay(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _lay(self, rect, test):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = area.x(), area.y(), 0
        row = []

        def place(row, y, line):
            # A widget that asks to grow takes what is left of its row.
            grow = [r for r in row if r[0].widget() and r[0].widget().sizePolicy().horizontalPolicy() in (
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)]
            spare = area.right() + 1 - (row[-1][1] + row[-1][2].width()) if row else 0
            extra = spare // len(grow) if grow and spare > 0 else 0
            shift = 0
            for item, ix, hint in row:
                w = hint.width() + (extra if any(item is g[0] for g in grow) else 0)
                if not test:
                    item.setGeometry(QRect(QPoint(ix + shift, y + (line - hint.height()) // 2), QSize(w, hint.height())))
                shift += w - hint.width()

        for item in self._items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            hint.setWidth(min(hint.width(), area.width()))
            if row and x + hint.width() > area.right() + 1:
                place(row, y, line)
                y += line + self._v
                x, line, row = area.x(), 0, []
            row.append((item, x, hint))
            x += hint.width() + self._h
            line = max(line, hint.height())
        if row:
            place(row, y, line)
        return y + line - rect.y() + m.bottom()
