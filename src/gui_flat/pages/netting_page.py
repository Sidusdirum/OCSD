"""Netting page (волна 2, фаза 9): «Потребность по всем планам».

Плоский вид шаблона (gui_flat/sample.py) в новом дизайне, с встроенной
нашей MRP-моделью (produced = есть план). Парадигма ПОТОКА
(9_New_gui.md §Принципы 2): вход — ЗАКУПКА (buy_list), преобразования —
ИЗДЕЛИЯ (карточки планов) + КОМПЛЕКТУЮЩИЕ (produce_list: потребность /
выпуск / излишек), выход — OUTPUT (plan_surpluses → продажа, четвёртая
вкладка по решению пользователя). Склад не нужен: колонок остатков нет.

Данные — compute_global_netting (by_plan экспонируется по предметам:
«используется в планах», shared ●, фильтр по плану). Тяжёлый вызов —
только в refresh() (при переключении вкладки), никогда в live-пути.
"""
import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox,
    QPushButton, QScrollArea, QFrame, QTreeWidget, QTreeWidgetItem,
    QStackedWidget, QHeaderView, QSizePolicy,
)

from src.core.global_netting import compute_global_netting
from src.core.aggregate import resolve_plan_volume
from src.db.db_manager import get_pool_plans, get_plan_invention, get_item_name
from src.db.market import DEFAULT_REGION_ID
from src.gui_flat.style.theme import PALETTE

log = logging.getLogger("ocsd.gui_flat.netting")

MARGIN = 24

# Порядок вкладок == порядок страниц в stack. (2.1: весь текст на
# английском.)
MODES = ("products", "invent", "components", "buy", "output")
MODE_TABS = (
    ("products", "PRODUCTION"),
    ("invent", "INVENT"),
    ("components", "COMPONENTS"),
    ("buy", "BUY"),
    ("output", "OUTPUT"),
)

COMPONENT_COLS = ("Item", "Needed", "Output", "Surplus", "Plans")
BUY_COLS = ("Item", "Qty", "Price", "ISK total", "Plans")
OUTPUT_COLS = ("Item", "Plan output", "Internal use",
               "Surplus (for sale)", "Surplus ISK")
INVENT_COLS = ("Plan / component", "Quantity")


class NettingPage(QWidget):
    """Глобальный неттинг пула: плоский поток вход→преобразование→выход."""

    # Клик по карточке плана (PRODUCTION) → открыть в редакторе.
    scenario_selected = Signal(int)
    # Кнопка «Add plan» (PRODUCTION) → редактор в режиме нового плана.
    add_plan_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._report = None
        self._plan_labels = {}   # plan_id -> label
        self._mode = "products"
        self._tab_buttons = {}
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

        self.lbl_empty = QLabel(
            "No active plans. Add and activate a plan in the Plan editor."
        )
        self.lbl_empty.setProperty("class", "PlaceholderText")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setVisible(False)
        layout.addWidget(self.lbl_empty)

        # Вкладки + фильтры + контент (скрываются при пустом пуле)
        self.body_widget = QWidget()
        body_layout = QVBoxLayout(self.body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)
        layout.addWidget(self.body_widget)

        # --- вкладки ---
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        for mode, text in MODE_TABS:
            btn = QPushButton(text)
            btn.setProperty("class", "TabButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, m=mode: self._set_mode(m))
            self._tab_buttons[mode] = btn
            tabs.addWidget(btn)
        tabs.addStretch()
        body_layout.addLayout(tabs)

        # --- сводка ---
        self.stats = QLabel("")
        self.stats.setProperty("class", "HintText")
        body_layout.addWidget(self.stats)

        # --- фильтры (скрыты в режиме ИЗДЕЛИЯ) ---
        self.filters_widget = QWidget()
        filters = QHBoxLayout(self.filters_widget)
        filters.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search...")
        self.search.textChanged.connect(self._apply_filters)
        filters.addWidget(self.search)

        self.plan_filter = QComboBox()
        self.plan_filter.addItem("All plans")
        self.plan_filter.currentTextChanged.connect(self._apply_filters)
        self.plan_filter.setMaximumWidth(320)
        filters.addWidget(self.plan_filter)

        self.shared_filter = QComboBox()
        self.shared_filter.addItems(["All", "Shared only"])
        self.shared_filter.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self.shared_filter)

        filters.addStretch()
        body_layout.addWidget(self.filters_widget)

        # --- контент: stack (порядок == MODES) ---
        self.content_stack = QStackedWidget()
        body_layout.addWidget(self.content_stack)

        # PRODUCTION: карточки планов (скролл) + кнопка «Add plan» →
        # редактор в режиме нового плана.
        products_page = QWidget()
        p_layout = QVBoxLayout(products_page)
        p_layout.setContentsMargins(0, 0, 0, 0)
        # Кнопка «Add plan» — слева, вместе с карточками планов (запрос
        # 18.12.2026). Stretch ПОСЛЕ кнопки: без него Qt центрирует
        # одиночную фикс-ширина кнопку в строке.
        add_row = QHBoxLayout()
        self.btn_add_plan = QPushButton("Add plan")
        self.btn_add_plan.setProperty("class", "primary")
        self.btn_add_plan.setFixedWidth(110)
        self.btn_add_plan.setToolTip("Open the Plan editor with a new plan")
        self.btn_add_plan.clicked.connect(self.add_plan_requested.emit)
        add_row.addWidget(self.btn_add_plan)
        add_row.addStretch(1)
        p_layout.addLayout(add_row)
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_widget = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_widget)
        self.cards_layout.setSpacing(10)
        self.cards_scroll.setWidget(self.cards_widget)
        p_layout.addWidget(self.cards_scroll)
        self.content_stack.addWidget(products_page)

        # ИНВЕНТ / КОМПЛЕКТУЮЩИЕ / ЗАКУПКА / OUTPUT: деревья
        self.invent_tree = self._make_tree(INVENT_COLS)
        self.components_tree = self._make_tree(COMPONENT_COLS)
        self.buy_tree = self._make_tree(BUY_COLS)
        self.output_tree = self._make_tree(OUTPUT_COLS)
        self.content_stack.addWidget(self.invent_tree)
        self.content_stack.addWidget(self.components_tree)
        self.content_stack.addWidget(self.buy_tree)
        self.content_stack.addWidget(self.output_tree)

        self._set_mode("products")

    def _make_tree(self, cols):
        tree = QTreeWidget()
        tree.setColumnCount(len(cols))
        tree.setHeaderLabels(list(cols))
        tree.setUniformRowHeights(True)
        tree.setSelectionBehavior(QTreeWidget.SelectRows)
        tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        hv = tree.header()
        hv.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(cols)):
            hv.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        return tree

    # --- Режимы / фильтры ---

    def _set_mode(self, mode: str):
        self._mode = mode
        for m, btn in self._tab_buttons.items():
            btn.setChecked(m == mode)
        self.filters_widget.setVisible(mode != "products")
        self.content_stack.setCurrentIndex(MODES.index(mode))
        self._apply_filters()

    def _apply_filters(self):
        """Фильтры деревьев: поиск / план / общие (паттерн шаблона)."""
        text = self.search.text().strip().lower()
        plan_sel = self.plan_filter.currentText()
        shared_only = self.shared_filter.currentIndex() == 1

        def matches(item) -> bool:
            if item.childCount() > 0:
                return False  # группа — видимость по детям
            name = item.text(0).lower()
            if text and text not in name:
                return False
            if shared_only and not getattr(item, "_is_shared", False):
                return False
            if plan_sel != "All plans" and \
                    plan_sel not in getattr(item, "_plan_labels", set()):
                return False
            return True

        def apply(item) -> bool:
            has_visible_child = False
            for j in range(item.childCount()):
                if apply(item.child(j)):
                    has_visible_child = True
            if item.childCount() > 0:
                item.setHidden(not has_visible_child)
            else:
                item.setHidden(not matches(item))
            return not item.isHidden()

        for tree in (self.invent_tree, self.components_tree,
                     self.buy_tree, self.output_tree):
            for i in range(tree.topLevelItemCount()):
                apply(tree.topLevelItem(i))

    # --- Data ---

    def refresh(self):
        """Пересчитать неттинг и заполнить все вкладки."""
        plans = []
        try:
            self._report = compute_global_netting(DEFAULT_REGION_ID)
            plans = get_pool_plans()
        except Exception as exc:  # GUI slots must never die silently
            log.exception("[netting] compute failed: %r", exc)
            self._report = None

        if self._report is None:
            plans = []

        self._plan_labels = {p['id']: p['label'] for p in plans}
        empty = not plans
        self.lbl_empty.setVisible(empty)
        self.body_widget.setVisible(not empty)
        if empty:
            self.stats.setText("")
            return

        # фильтр по плану: актуальный список планов
        current_plan = self.plan_filter.currentText()
        self.plan_filter.blockSignals(True)
        self.plan_filter.clear()
        self.plan_filter.addItem("All plans")
        for label in sorted(self._plan_labels.values()):
            self.plan_filter.addItem(label)
        if current_plan in [self.plan_filter.itemText(i)
                            for i in range(self.plan_filter.count())]:
            self.plan_filter.setCurrentText(current_plan)
        self.plan_filter.blockSignals(False)

        self._populate_products(plans)
        self._populate_invent(plans)
        self._populate_components()
        self._populate_buy()
        self._populate_output()
        self._update_stats()
        self._apply_filters()

    # --- вкладка ИЗДЕЛИЯ ---

    def _populate_products(self, plans):
        # Полная очистка (включая stretch) + хвостовой stretch в конце —
        # иначе на повторных refresh остаётся хвостовая карточка сверху
        # (урок overview-бага, 18.12.2026).
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not plans:
            placeholder = QLabel("No saved scenarios yet.")
            placeholder.setProperty("class", "PlaceholderText")
            placeholder.setAlignment(Qt.AlignCenter)
            self.cards_layout.addWidget(placeholder)
            self.cards_layout.addStretch(1)
            return

        for plan in sorted(plans, key=lambda p: p['label'].lower()):
            self.cards_layout.addWidget(self._plan_card(plan))
        self.cards_layout.addStretch(1)

    def _plan_card(self, plan):
        card = QFrame()
        card.setProperty("class", "SummaryCard")
        h = QHBoxLayout(card)
        h.setContentsMargins(16, 12, 16, 12)

        info = QVBoxLayout()

        # Кликабельное название плана → редактор
        name = QLabel(plan['label'])
        name.setProperty("class", "ScenarioLink")
        name.setCursor(QCursor(Qt.PointingHandCursor))
        name.setToolTip("Open plan")
        name.mousePressEvent = (
            lambda event, pid=plan['id']: self.scenario_selected.emit(pid)
            if event.button() == Qt.LeftButton else None
        )
        info.addWidget(name)

        vol = resolve_plan_volume(plan)
        total = vol.total_items if vol else 0
        type_str = "Invent" if get_plan_invention(plan['id']) else "BPC"
        sub_text = f"output: {total:,} · {type_str}"
        if vol is not None and vol.is_invention and vol.invention_attempts:
            sub_text += f" · ⚗ invent: {vol.invention_attempts} attempts"
        sub = QLabel(sub_text)
        sub.setProperty("class", "HintText")
        info.addWidget(sub)

        h.addLayout(info)
        h.addStretch()
        return card

    # --- вкладка ИНВЕНТ ---

    def _populate_invent(self, plans):
        self.invent_tree.clear()
        for plan in plans:
            inv = get_plan_invention(plan['id'])
            if not inv:
                continue
            vol = resolve_plan_volume(plan)
            attempts = vol.invention_attempts if vol else None
            label = plan['label']

            head = QTreeWidgetItem(self.invent_tree)
            head.setText(0, f"{label} — invention")
            head.setText(1, f"{attempts} attempts" if attempts else "—")
            head.setForeground(0, QBrush(QColor(PALETTE["AccentColorOrange"])))

            def add_row(comp_name: str, qty: int):
                it = QTreeWidgetItem(head)
                it.setText(0, comp_name)
                it.setText(1, f"{qty:,}")
                it._is_shared = False
                it._plan_labels = {label}

            for tid_key, qty_key in (
                    ('datacore_a_typeid', 'datacore_a_qty'),
                    ('datacore_b_typeid', 'datacore_b_qty')):
                tid = inv.get(tid_key)
                if tid:
                    add_row(get_item_name(tid),
                            int(inv.get(qty_key) or 0) * (attempts or 0))
            dec = inv.get('decryptor_typeid')
            if dec:
                add_row(get_item_name(dec), attempts or 0)
        self.invent_tree.expandAll()

    # --- вкладка КОМПЛЕКТУЮЩИЕ ---

    def _populate_components(self):
        self.components_tree.clear()
        report = self._report
        by_plan = report.by_plan

        items = [p for p in report.produce_list if p.demand > 0]
        groups = {}
        for p in items:
            groups.setdefault(report.levels.get(p.typeid, 1), []).append(p)

        for lvl in sorted(groups):
            group = QTreeWidgetItem(self.components_tree)
            group.setText(0, f"L{lvl}  ·  {len(groups[lvl])} items")
            for p in sorted(groups[lvl], key=lambda x: x.name.lower()):
                n_plans = len(by_plan.get(p.typeid, {}))
                shared = n_plans > 1
                it = QTreeWidgetItem(group)
                it.setText(0, p.name + ("  ●" if shared else ""))
                it.setText(1, f"{p.demand:,}")
                it.setText(2, f"{p.capacity:,}")
                it.setText(3, f"{p.surplus:,}")
                it.setText(4, str(n_plans))
                labels = {self._plan_labels.get(pid, str(pid))
                          for pid in by_plan.get(p.typeid, {})}
                it.setToolTip(0, "Used in: " + ", ".join(sorted(labels)))
                it._is_shared = shared
                it._plan_labels = labels
                if shared:
                    it.setForeground(
                        0, QBrush(QColor(PALETTE["AccentColorBlue_light"])))
        self.components_tree.expandAll()

    # --- вкладка ЗАКУПКА ---

    def _populate_buy(self):
        self.buy_tree.clear()
        report = self._report
        by_plan = report.by_plan

        groups = {}
        for b in report.buy_list:
            groups.setdefault(b.level, []).append(b)

        for lvl in sorted(groups):
            group = QTreeWidgetItem(self.buy_tree)
            # Уровень 99 — предметы вне деревьев BOM (инвент-входы пула).
            group.setText(
                0,
                f"L{lvl}  ·  {len(groups[lvl])} items" if lvl < 99
                else f"Invention inputs  ·  {len(groups[lvl])} items")
            for b in sorted(groups[lvl], key=lambda x: x.name.lower()):
                n_plans = len(by_plan.get(b.typeid, {}))
                shared = n_plans > 1
                it = QTreeWidgetItem(group)
                it.setText(0, b.name + ("  ●" if shared else ""))
                it.setText(1, f"{b.qty:,}")
                it.setText(2, f"{b.unit_price:,.2f}")
                it.setText(3, f"{b.total_isks:,.0f}")
                it.setText(4, str(n_plans))
                if n_plans:
                    labels = {self._plan_labels.get(pid, str(pid))
                              for pid in by_plan.get(b.typeid, {})}
                    it.setToolTip(0, "Used in: " + ", ".join(sorted(labels)))
                    it._plan_labels = labels
                else:
                    it.setToolTip(0, "Invention input of the pool")
                    it._plan_labels = set()
                it._is_shared = shared
                if shared:
                    it.setForeground(
                        0, QBrush(QColor(PALETTE["AccentColorBlue_light"])))
        self.buy_tree.expandAll()

    # --- вкладка OUTPUT ---

    def _populate_output(self):
        self.output_tree.clear()
        for ps in self._report.plan_surplus_list:  # уже отсортирован по имени
            it = QTreeWidgetItem(self.output_tree)
            it.setText(0, ps.name)
            it.setText(1, f"{ps.receipt:,}")
            it.setText(2, f"{ps.covered:,}")
            it.setText(3, f"{ps.surplus:,}")
            it.setText(4, f"{ps.surplus_value_isks:,.0f}")
            it.setToolTip(
                3, "Plan output above internal demand — for sale "
                   "(warehouse: sell − taxes)")
            it._is_shared = False
            it._plan_labels = set()

    # --- сводка ---

    def _update_stats(self):
        report = self._report
        n_comp = sum(1 for p in report.produce_list if p.demand > 0)
        n_buy = len(report.buy_list)
        n_out = len(report.plan_surplus_list)
        self.stats.setText(
            f"Plans: {len(self._plan_labels)}  ·  "
            f"Components to produce: {n_comp}  ·  "
            f"Buy positions: {n_buy}  ·  "
            f"For sale: {n_out}  ·  "
            f"Warehouse (sold − taxes): {report.total_surplus_value_isks:,.0f} ISK"
        )