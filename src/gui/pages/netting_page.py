"""Netting page: глобальный неттинг активного пула (фаза 7, шаг 1).

Две таблицы: ПРОИЗВОДСТВО (produce_list: потребность / ёмкость / излишек /
раны + ISK с разбивкой цена производства / цена материалов) и ЗАКУПКА
(buy_list: количество / цена / ISK). Группировка — по категориям SDE
(сортировка категория → имя). Фильтров пока нет (переезд в новый UI).

Данные — compute_global_netting (пересчёт из per-plan деревьев).
"""
import logging

from PySide6.QtGui import QBrush, QColor
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

import src.db.db_manager as dbm
from src.core.global_netting import compute_global_netting
from src.db.market import DEFAULT_REGION_ID
from src.gui.theme import PALETTE

log = logging.getLogger("ocsd.gui.netting")

MARGIN = 24

PRODUCE_COLS = (
    "Категория", "Компонент", "Ур.", "Потребность", "Ёмкость",
    "Излишек", "ISK излишка", "Раны", "ISK произв.", "ISK мат.", "ISK итого",
)
BUY_COLS = (
    "Категория", "Компонент", "Ур.", "Кол-во", "Цена", "ISK итого",
)
# План-излишки (MRP, Фаза A): выпуск плана сверх потребности компонентов.
PLAN_SURPLUS_COLS = (
    "Категория", "Компонент", "Выпуск плана", "Внутр. потребление",
    "Излишек (на продажу)", "ISK излишка",
)


def _fmt_isks(value: float) -> str:
    return f"{value:,.0f}"


class NettingPage(QWidget):
    """Глобальный неттинг пула: что производить и что закупать."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self.refresh()

    # --- UI ---

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        layout.setSpacing(12)

        title = QLabel("Netting")
        title.setProperty("class", "PageTitle")
        layout.addWidget(title)

        hint = QLabel(
            "Глобальный неттинг активного пула: потребность пулится между "
            "планами, излишек = ёмкость − потребность. Производство — "
            "компоненты с записью, закупка — сырьё без записи."
        )
        hint.setProperty("class", "HintText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.lbl_empty = QLabel(
            "Нет активных планов. Добавьте и активируйте план в Scenarios."
        )
        self.lbl_empty.setProperty("class", "PlaceholderText")
        self.lbl_empty.setVisible(False)
        layout.addWidget(self.lbl_empty)

        splitter = QSplitter(Qt.Vertical)

        prod_section = QWidget()
        prod_layout = QVBoxLayout(prod_section)
        prod_layout.setContentsMargins(0, 0, 0, 0)
        prod_layout.setSpacing(6)
        prod_header = QHBoxLayout()
        prod_label = QLabel("Производство")
        prod_label.setProperty("class", "CardTitle")
        prod_header.addWidget(prod_label)
        prod_header.addStretch()
        self.lbl_surplus_total = QLabel("")
        self.lbl_surplus_total.setProperty("class", "HintText")
        prod_header.addWidget(self.lbl_surplus_total)
        prod_layout.addLayout(prod_header)
        self.prod_table = self._make_table(PRODUCE_COLS)
        prod_layout.addWidget(self.prod_table)
        splitter.addWidget(prod_section)

        buy_section = QWidget()
        buy_layout = QVBoxLayout(buy_section)
        buy_layout.setContentsMargins(0, 0, 0, 0)
        buy_layout.setSpacing(6)
        buy_label = QLabel("Закупка")
        buy_label.setProperty("class", "CardTitle")
        buy_layout.addWidget(buy_label)
        self.buy_table = self._make_table(BUY_COLS)
        buy_layout.addWidget(self.buy_table)
        splitter.addWidget(buy_section)

        ps_section = QWidget()
        ps_layout = QVBoxLayout(ps_section)
        ps_layout.setContentsMargins(0, 0, 0, 0)
        ps_layout.setSpacing(6)
        ps_label = QLabel("План-выпуска (на продажу)")
        ps_label.setProperty("class", "CardTitle")
        ps_layout.addWidget(ps_label)
        self.plan_surplus_table = self._make_table(PLAN_SURPLUS_COLS)
        ps_layout.addWidget(self.plan_surplus_table)
        splitter.addWidget(ps_section)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 1)
        layout.addWidget(splitter, 1)

    def _make_table(self, cols):
        table = QTableWidget(self)
        table.setColumnCount(len(cols))
        table.setHorizontalHeaderLabels(cols)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        hv = table.horizontalHeader()
        hv.setSectionResizeMode(0, QHeaderView.ResizeToContents)   # Категория
        hv.setSectionResizeMode(1, QHeaderView.Stretch)            # Компонент
        for col in range(2, len(cols)):
            hv.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        table.verticalHeader().setVisible(False)
        return table

    # --- Data ---

    def refresh(self):
        """Пересчитать неттинг и заполнить таблицы."""
        try:
            report = compute_global_netting(DEFAULT_REGION_ID)
        except Exception as exc:
            log.exception("[netting] compute failed: %r", exc)
            report = None

        if report is None or (not report.produce_list and not report.buy_list
                              and not report.plan_surplus_list):
            self.prod_table.setRowCount(0)
            self.buy_table.setRowCount(0)
            self.plan_surplus_table.setRowCount(0)
            self.lbl_surplus_total.setText("")
            self.lbl_empty.setVisible(True)
            return
        self.lbl_empty.setVisible(False)

        self._fill_produce(report)
        self._fill_buy(report)
        self._fill_plan_surplus(report)
        self.lbl_surplus_total.setText(
            f"Склад (sold − налоги): "
            f"{report.total_surplus_value_isks:,.0f} ISK")

    def _category_name(self, typeid: int) -> str:
        try:
            cat = dbm.get_item_category(typeid)
        except Exception:
            cat = None
        return (cat or {}).get("name") or "—"

    def _fill_produce(self, report):
        items = sorted(
            report.produce_list,
            key=lambda p: (self._category_name(p.typeid), p.name.lower()))
        self.prod_table.setRowCount(len(items))
        accent_qty = QColor(PALETTE["AccentColorGreen"])
        accent_val = QColor(PALETTE["AccentColorMint"])
        for row, p in enumerate(items):
            surplus_item = QTableWidgetItem(str(p.surplus))
            if p.surplus > 0:
                surplus_item.setForeground(QBrush(accent_qty))
            value_item = QTableWidgetItem(_fmt_isks(p.surplus_value_isks))
            if p.surplus_value_isks > 0:
                value_item.setForeground(QBrush(accent_val))
            values = (
                self._category_name(p.typeid),
                p.name,
                str(p.level),
                str(p.demand),
                str(p.capacity),
                None,  # 5: излишек (особая раскраска)
                None,  # 6: ISK излишка (особая раскраска)
                str(p.runs),
                _fmt_isks(p.run_cost_isks),
                _fmt_isks(p.material_cost_isks),
                _fmt_isks(p.total_isks),
            )
            for col, val in enumerate(values):
                if col == 5:
                    item = surplus_item
                elif col == 6:
                    item = value_item
                else:
                    item = QTableWidgetItem(val)
                item.setTextAlignment(
                    (Qt.AlignRight if col >= 2 else Qt.AlignLeft)
                    | Qt.AlignVCenter)
                self.prod_table.setItem(row, col, item)

    def _fill_buy(self, report):
        items = sorted(
            report.buy_list,
            key=lambda b: (self._category_name(b.typeid), b.name.lower()))
        self.buy_table.setRowCount(len(items))
        for row, b in enumerate(items):
            values = (
                self._category_name(b.typeid),
                b.name,
                str(b.level),
                str(b.qty),
                _fmt_isks(b.unit_price),
                _fmt_isks(b.total_isks),
            )
            for col, val in enumerate(values):
                item = QTableWidgetItem(val)
                item.setTextAlignment(
                    (Qt.AlignRight if col >= 2 else Qt.AlignLeft)
                    | Qt.AlignVCenter)
                self.buy_table.setItem(row, col, item)

    def _fill_plan_surplus(self, report):
        """План-излишки (MRP): выпуск плана сверх потребности компонентов."""
        items = sorted(
            report.plan_surplus_list,
            key=lambda p: (self._category_name(p.typeid), p.name.lower()))
        self.plan_surplus_table.setRowCount(len(items))
        accent = QColor(PALETTE["AccentColorMint"])
        for row, p in enumerate(items):
            surplus_item = QTableWidgetItem(str(p.surplus))
            if p.surplus > 0:
                surplus_item.setForeground(QBrush(accent))
            values = (
                self._category_name(p.typeid),
                p.name,
                str(p.receipt),
                str(p.covered),
                None,  # 4: излишек (особая раскраска)
                _fmt_isks(p.surplus_value_isks),
            )
            for col, val in enumerate(values):
                item = surplus_item if col == 4 else QTableWidgetItem(val)
                item.setTextAlignment(
                    (Qt.AlignRight if col >= 2 else Qt.AlignLeft)
                    | Qt.AlignVCenter)
                self.plan_surplus_table.setItem(row, col, item)