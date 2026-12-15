"""Blueprints page: browser of user BPC/reaction records (Global-tree-plus).

Tree: category → group → record (kind bpc/reaction; bpo not shown).
Row: clickable item name (blue — BPC accent) + runs, run_price, me, te.
Reactions: no me/te (has_me=0). Empty run_price → «—».
"Create BPC" button → dialog (create mode); click on a record → dialog
(edit mode). Dialogs are implemented in step 3; hooks and logging live here.
"""
import logging

from PySide6.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTreeView, QVBoxLayout, QWidget,
)

import src.db.db_manager as dbm
from src.gui.dialogs.new_bpc import BpcDialog
from src.gui.theme import PALETTE

log = logging.getLogger("ocsd.gui.blueprints")

MARGIN = 24
COLS = ("Item", "Runs", "Run cost", "ME", "TE")


class BlueprintsPage(QWidget):
    """Browser of user blueprint records (BPC/reaction)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self.refresh()

    # --- UI ---

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        layout.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Blueprints")
        title.setProperty("class", "PageTitle")
        header.addWidget(title)
        header.addStretch()

        self.btn_create = QPushButton("Create BPC")
        self.btn_create.setProperty("class", "primary")
        self.btn_create.setFixedWidth(130)
        self.btn_create.clicked.connect(self._on_create_clicked)
        header.addWidget(self.btn_create)
        layout.addLayout(header)

        hint = QLabel(
            "Your BPC and reaction records, grouped by category. "
            "Click a name to edit. Reactions have no ME/TE."
        )
        hint.setProperty("class", "HintText")
        layout.addWidget(hint)

        self.lbl_empty = QLabel(
            "No BPC records yet. Click \"Create BPC\" to add one."
        )
        self.lbl_empty.setProperty("class", "PlaceholderText")
        self.lbl_empty.setVisible(False)
        layout.addWidget(self.lbl_empty)

        self.model = QStandardItemModel(self)
        self.model.setColumnCount(len(COLS))
        self.model.setHorizontalHeaderLabels(COLS)

        self.tree = QTreeView(self)
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionBehavior(QTreeView.SelectRows)
        self.tree.setEditTriggers(QTreeView.NoEditTriggers)
        header_view = self.tree.header()
        header_view.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(COLS)):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tree.clicked.connect(self._on_tree_clicked)
        layout.addWidget(self.tree, 1)

    # --- Data ---

    def refresh(self):
        """Reload records from the DB and rebuild the tree."""
        try:
            rows = dbm.list_blueprint_records_full()
        except Exception as exc:
            log.exception("[blueprints] failed to load records: %r", exc)
            rows = []
        self._build_tree(rows)

    def _build_tree(self, rows):
        try:
            self.model.removeRows(0, self.model.rowCount())
            has_records = bool(rows)
            self.tree.setVisible(has_records)
            self.lbl_empty.setVisible(not has_records)
            if not rows:
                return

            categories = {}
            for row in rows:
                cat_name = row.get("category_name") or "Unknown category"
                group_name = row.get("group_name") or "Unknown group"
                if cat_name not in categories:
                    cat_item = QStandardItem(cat_name)
                    cat_item.setEditable(False)
                    categories[cat_name] = (cat_item, {})
                    self.model.appendRow(cat_item)
                cat_item, groups = categories[cat_name]
                if group_name not in groups:
                    group_item = QStandardItem(group_name)
                    group_item.setEditable(False)
                    groups[group_name] = group_item
                    cat_item.appendRow(group_item)
                groups[group_name].appendRow(self._make_record_items(row))
            self.tree.expandAll()
        except Exception as exc:
            log.exception("[blueprints] failed to build tree: %r", exc)

    def _make_record_items(self, row):
        kind = row.get("kind")
        is_reaction = kind == "reaction"
        name = (row.get("product_name_ru") or row.get("product_name_en")
                or f"Unknown ({row.get('product_typeid')})")

        name_item = QStandardItem(name)
        name_item.setEditable(False)
        name_item.setData((row.get("bp_typeid"), kind), Qt.UserRole)
        name_item.setToolTip(f"BP {row.get('bp_typeid')} · {kind}")
        # BPC accent — blue (UI color convention)
        name_item.setForeground(
            QBrush(QColor(PALETTE["AccentColorBlue_light"])))

        run_price = row.get("run_price")
        items = [
            name_item,
            QStandardItem(str(row.get("max_runs", "?"))),
            QStandardItem("—" if run_price is None else f"{run_price:,.2f}"),
            QStandardItem("" if is_reaction else str(row.get("me", 0))),
            QStandardItem("" if is_reaction else str(row.get("te", 0))),
        ]
        for item in items[1:]:
            item.setEditable(False)
        return items

    # --- Slots ---

    def _on_tree_clicked(self, index):
        try:
            if not index.isValid():
                return
            # row item regardless of the clicked column
            item = self.model.itemFromIndex(index.siblingAtColumn(0))
            data = item.data(Qt.UserRole)
            if data is None:
                return  # category/group row, not a record
            bp_typeid, kind = data
            log.debug("[blueprints] record clicked: bp=%s kind=%s",
                      bp_typeid, kind)
            self._open_edit_dialog(bp_typeid, kind)
        except Exception as exc:
            log.exception("[blueprints] tree click error: %r", exc)

    def _on_create_clicked(self):
        log.debug("[blueprints] Create BPC clicked")
        self._open_create_dialog()

    # --- Dialogs ---

    def _open_edit_dialog(self, bp_typeid: int, kind: str):
        try:
            dialog = BpcDialog(self, mode="edit", bp_typeid=bp_typeid,
                               kind=kind)
            if dialog.exec():
                self.refresh()
        except Exception as exc:
            log.exception("[blueprints] edit dialog error: %r", exc)

    def _open_create_dialog(self):
        try:
            dialog = BpcDialog(self, mode="create")
            if dialog.exec():
                self.refresh()
        except Exception as exc:
            log.exception("[blueprints] create dialog error: %r", exc)
