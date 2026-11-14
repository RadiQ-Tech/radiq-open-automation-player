"""The Files tab (the PC's folders, to find music and add it to the queue) and the tables that drag files
out (Files, Library) or take them in (the queue)."""
import os
import threading
from pathlib import Path

from PyQt6.QtCore import QDir, QMimeData, QObject, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QFileSystemModel, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSplitter, QStyledItemDelegate,
                             QTableWidget, QTableWidgetItem, QTreeView, QVBoxLayout, QWidget)

import theme

AUDIO = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".mp4", ".aiff", ".aif", ".wma", ".opus"}
PLAYLISTS = {".m3u", ".m3u8", ".pls"}
SEARCH_LIMIT = 1000


def is_audio(name, playlists=True):
    suffix = Path(name).suffix.lower()
    return suffix in AUDIO or (playlists and suffix in PLAYLISTS)


def local_paths(mime):
    """The local files and folders in dragged data."""
    if not mime.hasUrls():
        return []
    return [os.path.normpath(url.toLocalFile()) for url in mime.urls() if url.isLocalFile() and url.toLocalFile()]


class PathTable(QTableWidget):
    """A table whose rows drag out as files: each row's path is in column 0's UserRole."""

    def __init__(self, rows, columns, parent=None):
        super().__init__(rows, columns, parent)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, items):
        rows = sorted({item.row() for item in items})
        paths = [self.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows if self.item(row, 0)]
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(p) for p in paths if p])
        return data


class RowFill(QStyledItemDelegate):
    """Paints a cell's background over its whole rectangle (the stylesheet's item padding would leave a gap
    around it), so a coloured row, such as the song on air, is one band."""

    def paint(self, painter, option, index):
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if background is not None:
            painter.fillRect(option.rect, background)
        super().paint(painter, option, index)


class QueueTable(QTableWidget):
    """The queue: takes files and folders dropped on it (from Files, the Library or Windows Explorer) and
    says where they go with `dropped(paths, row)`: they go before `row` (the table's row count: at the end).
    A line shows where while dragging."""

    dropped = pyqtSignal(list, int)

    def __init__(self, rows, columns, parent=None):
        super().__init__(rows, columns, parent)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setItemDelegate(RowFill(self))
        self.drop_row = None

    def row_for(self, position):
        row = self.rowAt(position.y())
        if row < 0:
            return self.rowCount()
        rect = self.visualRect(self.model().index(row, 0))
        return row + 1 if position.y() > rect.center().y() else row

    def dragEnterEvent(self, event):
        if local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not local_paths(event.mimeData()):
            event.ignore()
            return
        self.drop_row = self.row_for(event.position().toPoint())
        self.viewport().update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.drop_row = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        paths = local_paths(event.mimeData())
        row = self.row_for(event.position().toPoint())
        self.drop_row = None
        self.viewport().update()
        if paths:
            event.acceptProposedAction()
            self.dropped.emit(paths, row)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.drop_row is None:
            return
        if self.drop_row < self.rowCount():
            y = self.visualRect(self.model().index(self.drop_row, 0)).top()
        elif self.rowCount():
            y = self.visualRect(self.model().index(self.rowCount() - 1, 0)).bottom()
        else:
            y = 2
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(theme.CYAN), 2))
        painter.drawLine(0, y, self.viewport().width(), y)


class Searcher(QObject):
    """Searches a folder and its subfolders for audio files whose name has every word typed, in a thread;
    results come back in batches (`found`), then `finished`."""

    found = pyqtSignal(int, list)
    finished = pyqtSignal(int, int, bool)

    def __init__(self):
        super().__init__()
        self.generation = 0

    def start(self, folder, words):
        self.generation += 1
        generation = self.generation
        threading.Thread(target=self.run, args=(generation, folder, words), daemon=True).start()
        return generation

    def stop(self):
        self.generation += 1

    def run(self, generation, folder, words):
        batch, count = [], 0
        for root, dirs, files in os.walk(folder):
            if generation != self.generation:
                return
            dirs.sort(key=str.lower)
            for name in sorted(files, key=str.lower):
                lower = name.lower()
                if is_audio(name) and all(w in lower for w in words):
                    batch.append(os.path.join(root, name))
                    count += 1
                    if count >= SEARCH_LIMIT:
                        self.found.emit(generation, batch)
                        self.finished.emit(generation, count, True)
                        return
            if len(batch) >= 50:
                self.found.emit(generation, batch)
                batch = []
        if batch:
            self.found.emit(generation, batch)
        self.finished.emit(generation, count, False)


class FileBrowser(QWidget):
    """The PC's folders (drives at the top), the audio files of the one chosen, and a search through it and
    its subfolders. Files go to the queue by double-click, the buttons, or dragged onto it."""

    add = pyqtSignal(list, bool)          # paths, play next
    folder_changed = pyqtSignal(str)

    def __init__(self, folder="", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search this folder and its subfolders…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(theme.icon("search", theme.TEXT_DIM), QLineEdit.ActionPosition.LeadingPosition)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(400)
        self.search_timer.timeout.connect(self.run_search)
        self.search.textChanged.connect(lambda _: self.search_timer.start())
        layout.addWidget(self.search)
        self.where = QLabel("")
        self.where.setObjectName("muted")
        self.where.setWordWrap(True)
        layout.addWidget(self.where)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)
        self.model.setRootPath("")
        self.tree = QTreeView()
        self.tree.setObjectName("bordered")
        self.tree.setModel(self.model)
        for column in (1, 2, 3):
            self.tree.hideColumn(column)
        self.tree.setHeaderHidden(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.setToolTip("Drag a folder onto the queue to add all its songs")
        self.tree.selectionModel().currentChanged.connect(lambda index, _: self.open_folder(self.model.filePath(index)))
        split.addWidget(self.tree)

        self.files = PathTable(0, 2)
        self.files.setObjectName("bordered")
        self.files.setHorizontalHeaderLabels(["Name", "Folder"])
        header = self.files.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.files.setColumnWidth(1, 120)
        self.files.setColumnHidden(1, True)
        self.files.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.files.setShowGrid(False)
        self.files.setWordWrap(False)
        self.files.verticalHeader().hide()
        self.files.verticalHeader().setDefaultSectionSize(28)
        self.files.setAlternatingRowColors(True)
        self.files.doubleClicked.connect(lambda _: self.add_selected(False))
        split.addWidget(self.files)
        split.setSizes([200, 320])
        layout.addWidget(split, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        for text, icon_name, next_up in (("Add to queue", "plus", False), ("Play next", "play-next", True)):
            button = QPushButton("  " + text)
            button.setIcon(theme.icon(icon_name, theme.TEXT_SOFT))
            button.setIconSize(QSize(15, 15))
            button.clicked.connect(lambda _, n=next_up: self.add_selected(n))
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

        self.searcher = Searcher()
        self.searcher.found.connect(self.search_found)
        self.searcher.finished.connect(self.search_finished)
        self.searching = None
        self.folder = ""
        self.pending = None
        self.model.directoryLoaded.connect(self.show_in_tree)
        if folder and os.path.isdir(folder):
            QTimer.singleShot(0, lambda: self.go_to(folder))
        else:
            self.where.setText("Choose a folder, or search in it once chosen. Double-click a song, or drag songs "
                               "or a folder onto the queue.")

    def go_to(self, folder):
        # the tree knows folders by their long names (not C:\Users\ABBASI~1)
        try:
            folder = str(Path(folder).resolve())
        except OSError:
            pass
        self.pending = folder
        self.show_in_tree()
        self.open_folder(folder)

    def show_in_tree(self, _loaded=None):
        """Opens the tree down to the folder asked for: the tree reads folders as they are needed, so this
        is tried again as each one along the way is read."""
        if not self.pending:
            return
        index = self.model.index(self.pending)
        if not index.isValid():
            return
        parent = index.parent()
        while parent.isValid():
            self.tree.expand(parent)
            parent = parent.parent()
        self.tree.selectionModel().blockSignals(True)
        self.tree.setCurrentIndex(index)
        self.tree.selectionModel().blockSignals(False)
        self.tree.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        if self.model.filePath(index).lower() == self.pending.replace("\\", "/").lower() or                 os.path.normcase(self.model.filePath(index)) == os.path.normcase(self.pending):
            QTimer.singleShot(300, lambda: self.tree.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter))
            self.pending = None

    def open_folder(self, folder):
        if not folder or not os.path.isdir(folder) or folder == self.folder:
            return
        self.folder = folder
        self.folder_changed.emit(folder)
        if self.search.text().strip():
            self.run_search()
        else:
            self.list_folder()

    def list_folder(self):
        self.searcher.stop()
        self.files.setColumnHidden(1, True)
        try:
            names = sorted((e.name for e in os.scandir(self.folder) if e.is_file() and is_audio(e.name)), key=str.lower)
        except OSError as error:
            names = []
            self.where.setText(f"⚠ {error}")
        else:
            self.where.setText(f"{self.folder}  ·  {len(names)} audio file(s)" if names else
                               f"{self.folder}  ·  no audio files here (search to look in its subfolders)")
        self.files.setRowCount(0)
        self.add_rows([os.path.join(self.folder, n) for n in names])

    def add_rows(self, paths):
        start = self.files.rowCount()
        self.files.setRowCount(start + len(paths))
        for offset, path in enumerate(paths):
            name = QTableWidgetItem(Path(path).name)
            name.setData(Qt.ItemDataRole.UserRole, path)
            name.setToolTip(path)
            name.setIcon(theme.icon("music", theme.TEXT_DIM))
            folder = QTableWidgetItem(Path(path).parent.name)
            folder.setToolTip(str(Path(path).parent))
            folder.setForeground(QColor(theme.TEXT_DIM))
            self.files.setItem(start + offset, 0, name)
            self.files.setItem(start + offset, 1, folder)

    def run_search(self):
        words = self.search.text().lower().split()
        if not self.folder:
            self.where.setText("Choose a folder to search in.")
            return
        if not words:
            self.list_folder()
            return
        self.files.setRowCount(0)
        self.files.setColumnHidden(1, False)
        self.where.setText(f"Searching {self.folder}…")
        self.searching = self.searcher.start(self.folder, words)

    def search_found(self, generation, paths):
        if generation == self.searching:
            self.add_rows(paths)
            self.where.setText(f"Searching {self.folder}…  {self.files.rowCount()} found")

    def search_finished(self, generation, count, cut):
        if generation != self.searching:
            return
        more = f" (the first {count}: type more to narrow)" if cut else ""
        self.where.setText(f"{count} found in {self.folder} and its subfolders{more}" if count else
                           f"Nothing found in {self.folder} and its subfolders")

    def selected_paths(self):
        rows = sorted({index.row() for index in self.files.selectedIndexes()})
        return [self.files.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows if self.files.item(r, 0)]

    def add_selected(self, next_up):
        paths = self.selected_paths()
        if paths:
            self.add.emit(paths, next_up)
