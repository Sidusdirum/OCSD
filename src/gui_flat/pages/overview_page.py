"""Overview — временная страница на период миграции (волна 1).

Минимум функциональности (решение пользователя, 9_New_gui.md §Решения 4):
сводка маржинальности пула (Net revenue / Total cost / Profit / Margin —
PoolReport) + строки планов (клик по названию → редактор). Карточки
закупок/инвентов/джоб и группировка по продуктам — НЕ переносим.

Агрегация тяжёлая (деревья + цены на план), поэтому только в
refresh_data() — никогда в live-пути.
"""
import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QFrame, QScrollArea,
)

from src.core.aggregate import aggregate_active_plans, resolve_plan_volume
from src.db.db_manager import get_item_name, list_plans, get_plan_invention

log = logging.getLogger("ocsd.gui_flat.overview")

MARGIN = 24


def _isk(value: float) -> str:
    return f"{value:,.0f}"


class OverviewPage(QWidget):
    """Сводка маржи пула + строки планов (вход в редактор)."""

    scenario_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.scroll)

        content = QWidget()
        self.scroll.setWidget(content)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        self.content_layout.setSpacing(12)
        # Хвостовой stretch добавляется в конце refresh_data (очистка +
        # повторный add) — при инициализации layout остаётся пустым.

    # --- Data ---

    def refresh_data(self):
        """Загружает пул и планы, перерисовывает страницу."""
        # Полная очистка (включая stretch): хвостовой stretch добавляется в
        # конце метода. Паттерн «keep last item» (count > 1) на повторных
        # обновлениях оставлял хвостовую строку плана сверху layout'а.
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        title = QLabel("Overview")
        title.setProperty("class", "PageTitle")
        self.content_layout.addWidget(title)

        # --- пул (тяжёлый вызов; ошибка не роняет страницу) ---
        pool = None
        try:
            pool = aggregate_active_plans()
            log.info("pool report built: %d active plan(s)", pool.plans_count)
        except Exception as exc:  # noqa: BLE001
            log.exception("pool aggregation failed")
            warn = QLabel(f"⚠️ Не удалось собрать пул: {exc}")
            warn.setProperty("class", "NegValue")
            self.content_layout.addWidget(warn)

        if pool is not None and pool.plans_count > 0:
            self.content_layout.addWidget(self._summary_card(pool))

        # --- все сохранённые планы (строки, вход в редактор) ---
        plans = list_plans()
        if not plans:
            placeholder = QLabel("У вас пока нет сохранённых сценариев.")
            placeholder.setProperty("class", "PlaceholderText")
            placeholder.setAlignment(Qt.AlignCenter)
            self.content_layout.addWidget(placeholder)
            self.content_layout.addStretch(1)
            return

        section = QLabel("Сценарии")
        section.setProperty("class", "CardTitle")
        self.content_layout.addWidget(section)
        for plan in plans:
            self.content_layout.addWidget(self._scenario_row(plan, pool))
        self.content_layout.addStretch(1)

    # --- виджеты ---

    def _summary_card(self, pool):
        card = QFrame()
        card.setProperty("class", "SummaryCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        head = QLabel(f"Пул производства — {pool.plans_count} план(ов)")
        head.setProperty("class", "CardTitle")
        layout.addWidget(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(30)
        grid.setVerticalSpacing(6)
        pos_cls = "PosValue" if pool.profit >= 0 else "NegValue"
        rows = (
            ("Net revenue", _isk(pool.revenue_net), "SummaryValue"),
            ("Total cost", _isk(pool.cost_total), "SummaryValue"),
            ("Profit", _isk(pool.profit), pos_cls),
            ("Margin", f"{pool.margin_percent:.1f}%", pos_cls),
        )
        for r, (label, value, cls) in enumerate(rows):
            lbl = QLabel(label)
            lbl.setProperty("class", "SummaryLabel")
            grid.addWidget(lbl, r, 0)
            val = QLabel(value)
            val.setProperty("class", cls)
            grid.addWidget(val, r, 1)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)
        return card

    def _scenario_row(self, plan, pool):
        row = QFrame()
        row.setProperty("class", "ScenarioRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(10, 8, 10, 8)

        is_active = "✅" if plan['is_active'] else "  "
        type_str = "Инвент" if get_plan_invention(plan['id']) else "BPC"

        # Клик по названию → открыть в редакторе
        lbl_name = QLabel(plan['label'])
        lbl_name.setProperty("class", "ScenarioLink")
        lbl_name.setCursor(QCursor(Qt.PointingHandCursor))
        lbl_name.mousePressEvent = (
            lambda event, sid=plan['id']: self.scenario_selected.emit(sid)
        )

        # Прибыль по плану из пул-отчёта (только для активных)
        profit_str = ""
        if pool is not None:
            report = pool.reports.get(plan['id'])
            if report is not None:
                profit_str = f" | Profit: {_isk(report.profit)}"

        # Объём — единый источник (resolve_plan_volume); T2: виртуальный BPC
        vol = resolve_plan_volume(plan)
        if vol is not None:
            qty_str = f"{vol.total_items:,}"
            me_str = f"{vol.me}%"
            runs_str = str(vol.runs_per_copy)
        else:
            qty_str = me_str = runs_str = "—"

        info = QLabel(
            f"{is_active} | ME: {me_str} | Qty: {qty_str} | "
            f"BPC Runs: {runs_str} | Type: {type_str}{profit_str}"
        )
        info.setProperty("class", "SummaryLabel")

        row_layout.addWidget(lbl_name)
        row_layout.addWidget(info, stretch=1)
        return row