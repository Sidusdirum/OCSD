"""Scenario editor (волна 1) — порт src/gui/pages/scenario_editor.py.

Логика как есть (полный функционал и философия: realtime-пересчёт с
debounce, дерево с ценами (tree_model — gui_flat.models, перенесён при
снятии старого GUI), экономическая сводка, строка BPC (1 BPC на предмет),
T2/инвент, реакции). Стратегия сворачивания выведена (увод
18.12.2026): сворачивание/разворачивание дерева — чисто визуальное,
не сохраняется и не влияет на расчёт; производство управляется
созданием планов (produced = есть план).

Адаптации порта (стилевая дисциплина + новый дизайн):
- PALETTE/BpcDialog — из gui_flat (style.theme, dialogs.new_bpc);
- _debug (print) → logging (панель отладки); ERROR-ветки → log.exception;
- два hex-литерала #d94848 в экономике → ссылки на PALETTE; размеры
  шрифтов HTML → константы theme (HTML_NOTE_SIZE / HTML_PROFIT_SIZE);
- заголовок страницы «Scenarios» (уровень «OCSD Flow» — шапки в новом
  GUI нет);
- чек-лист фич — docs/archive/9_New_gui.md §«Чек-лист фич редактора».
"""
import logging

from PySide6.QtCore import Qt, QStringListModel, QTimer, QModelIndex, Signal
from PySide6.QtGui import QCursor, QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QFrame,
    QCompleter, QSizePolicy, QMessageBox, QTreeView, QScrollArea,
    QCheckBox, QHeaderView
)

from src.gui_flat.dialogs.new_bpc import BpcDialog
from src.gui_flat.models.tree_model import ProductionTreeModel, FlowingTextDelegate
from src.db.db_manager import (
    find_manufacturable_products,
    find_plan_products,
    find_record_for_item,
    get_blueprint_entry,
    blueprint_label,
    get_blueprint_row,
    get_item_name,
    get_run_price,
    set_run_price,
    update_production_plan,
    set_plan_active,
    get_invention_info_for_t2_product,
    get_materials_for_blueprint,
    get_app_settings,
    resolve_structure_me_bonus,
    STRUCTURE_ME_BONUS_OPTIONS,
    list_decryptors,
    save_plan_invention,
    get_plan_invention,
    get_production_plan,
)
from src.db.market import get_prices_bulk
from src.core.blueprints import (
    create_t2_plan_with_invention,
    create_plan,
    delete_plan,
)
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit
from src.core.invention import calculate_invention_cost, derive_plan_volume
from src.gui_flat.style.theme import (
    PALETTE, HTML_NOTE_SIZE, HTML_PROFIT_SIZE,
)

log = logging.getLogger("ocsd.gui_flat.editor")

MARGIN = 24
# Косметика (18.12.2026, запросы пользователя):
# - Scenario name +30% (280 → 364); Produce и Structure ME bonus —
#   той же длины;
# - колонка меток HEADER_LABEL_WIDTH: метка шапки = колонка 0 сетки,
#   spacing одинаковый (FORM_SPACING) → поля сетки выравниваются с
#   полем Scenario name;
# - подсказки — word wrap + ограничение ширины (не распирают окно).
SCENARIO_NAME_WIDTH = 364
FORM_FIELD_WIDTH = 140
DECRYPTOR_FIELD_WIDTH = 210  # +50% к FORM_FIELD_WIDTH (запрос 18.12.2026)
HEADER_LABEL_WIDTH = 160
FORM_SPACING = 8


def _debug(msg: str):
    """Debug line for the debug panel (logging)."""
    log.debug("[editor] %s", msg)


class ScenarioEditorPage(QWidget):

    scenario_deleted = Signal()
    # Стрелка «←» перед заголовком → вкладка Netting.
    navigate_to_netting = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_scenario_id = None
        self.current_product_id = None
        self.current_bp_typeid = None
        self.current_user_bpc_id = None
        # Активность текущего предмета: 'manufacturing' (вкл. T2) или
        # 'reaction' — реакция-продукты планируются reaction-планом.
        self.current_activity = 'manufacturing'

        # {display_name: (product_typeid, blueprint_typeid, activity)}
        self._product_map = {}

        # Selected BPC params. For T2 products this is the T1 BPC
        # (the invention source); the production BPC is the VIRTUAL T2 BPC
        # derived from the invention result.
        self._bpc_data: dict = {}

        self._is_updating_tree = False

        # T2 invention state: detected per product; the single BPC combo
        # selects the T1 BPC in T2 mode.
        self._invention: dict | None = None

        # Signature of the parameters the VISUAL tree was built with,
        # used to detect when it must be rebuilt (e.g. run count changed).
        self._tree_sig = None

        # Coalescing flag for the deferred toggle recalculation
        # (heavy work runs outside QTreeView's expansion signal).
        self._toggle_recalc_pending = False

        self.update_timer = QTimer(self)
        self.update_timer.setSingleShot(True)
        self.update_timer.setInterval(300)
        self.update_timer.timeout.connect(self._on_timer_update)

        self._setup_ui()
        self._setup_completer()

        self.btn_save.clicked.connect(self._on_save_scenario)
        self.btn_delete.clicked.connect(self._on_delete_scenario)

    # ==========================================
    # UI setup
    # ==========================================

    def _setup_ui(self):
        # The whole page content lives in a scroll area: the page scrolls
        # as one unit (tree has no own scrollbar). Шапки в новом GUI нет —
        # заголовок страницы на уровне «OCSD Flow».
        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_layout.addWidget(self.scroll_area)

        content = QWidget()
        self.scroll_area.setWidget(content)

        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        main_layout.setSpacing(20)

        # 0. Page title (уровень «OCSD Flow») + стрелка назад → Netting
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.btn_back = QPushButton("←")
        self.btn_back.setProperty("class", "BackButton")
        self.btn_back.setToolTip("Back to Netting")
        self.btn_back.clicked.connect(self.navigate_to_netting.emit)
        title_row.addWidget(self.btn_back)
        title = QLabel("Plan editor")
        title.setProperty("class", "PageTitle")
        title_row.addWidget(title)
        title_row.addStretch(1)
        main_layout.addLayout(title_row)

        # 1. Строка шапки (ОДНА строка — запрос 18.12.2026): Scenario
        # name + Include in pool (сразу после поля) + Save/Delete (правый
        # край окна). Ширина колонки меток = колонка 0 сетки формы
        # (HEADER_LABEL_WIDTH), spacing одинаковый (FORM_SPACING) →
        # поля сетки ниже выравниваются с полем Scenario name.
        header_layout = QHBoxLayout()
        header_layout.setSpacing(FORM_SPACING)
        # Отступ Save/Delete от правого края (запрос 18.12.2026:
        # кнопки «слишком липнут к краю окна»).
        header_layout.setContentsMargins(0, 0, 12, 0)
        self.lbl_scenario_name = QLabel("Scenario name:")
        self.lbl_scenario_name.setFixedWidth(HEADER_LABEL_WIDTH)
        self.input_scenario_name = QLineEdit("New scenario")
        self.input_scenario_name.setFixedWidth(SCENARIO_NAME_WIDTH)
        self.chk_pool = QCheckBox("Include in pool")
        self.chk_pool.setChecked(True)  # новые планы по умолчанию в пуле
        self.chk_pool.setToolTip(
            "Include this plan in the Overview production pool (is_active)."
        )
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("class", "primary")
        self.btn_save.setFixedWidth(100)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setProperty("class", "danger")
        self.btn_delete.setFixedWidth(100)
        self.btn_delete.setEnabled(False)

        header_layout.addWidget(self.lbl_scenario_name)
        header_layout.addWidget(self.input_scenario_name)
        header_layout.addWidget(self.chk_pool)
        header_layout.addStretch(1)
        header_layout.addWidget(self.btn_save)
        header_layout.addWidget(self.btn_delete)
        main_layout.addLayout(header_layout)

        # 2. Форма — gridsheet из ДВУХ колонок: метки в колонке 0
        # (ширина HEADER_LABEL_WIDTH + Fixed policy — не раздувается
        # свободным местом), ВСЕ поля и заметки в колонке 1 (AlignLeft)
        # → левые края всех полей (Decryptor включительно) — на линии
        # поля Scenario name (шапки). Заметки — под связанными полями,
        # без word wrap: колонка 1 расширяется под самую длинную заметку
        # (длина окна позволяет — все заметки в одну строку).
        form_layout = QGridLayout()
        form_layout.setSpacing(FORM_SPACING)
        form_layout.setColumnMinimumWidth(0, HEADER_LABEL_WIDTH)

        # Row: Produce (поле = длине Scenario name)
        form_layout.addWidget(QLabel("Produce:"), 0, 0)
        self.input_produce = QLineEdit()
        self.input_produce.setPlaceholderText("Type at least 2 letters, e.g. Gila")
        self.input_produce.setFixedWidth(SCENARIO_NAME_WIDTH)
        form_layout.addWidget(self.input_produce, 0, 1, Qt.AlignLeft)

        # Single BPC row (1 BPC per item): record label (clickable → edit)
        # or "BPC not found" (TextSecondary) + "Create" сразу после (через
        # пробел). T2: T1 BPC (invention source) lives here.
        self.lbl_bpc_field = QLabel("BPC:")
        form_layout.addWidget(self.lbl_bpc_field, 1, 0)
        self.wid_bpc_row = QWidget()
        bpc_row_layout = QHBoxLayout(self.wid_bpc_row)
        bpc_row_layout.setContentsMargins(0, 0, 0, 0)
        bpc_row_layout.setSpacing(4)
        self.lbl_bpc_value = QLabel("—")
        self.lbl_bpc_value.setProperty("class", "ScenarioLink")
        self.lbl_bpc_value.setCursor(QCursor(Qt.PointingHandCursor))
        self.lbl_bpc_value.mousePressEvent = (
            lambda event: self._on_bpc_value_clicked())
        bpc_row_layout.addWidget(self.lbl_bpc_value)
        self.lbl_bpc_create = QLabel("Create")
        self.lbl_bpc_create.setProperty("class", "ScenarioLink")
        self.lbl_bpc_create.setCursor(QCursor(Qt.PointingHandCursor))
        self.lbl_bpc_create.setVisible(False)
        self.lbl_bpc_create.mousePressEvent = (
            lambda event: self._on_bpc_create_clicked())
        bpc_row_layout.addWidget(self.lbl_bpc_create)
        bpc_row_layout.addStretch(1)
        form_layout.addWidget(self.wid_bpc_row, 1, 1, Qt.AlignLeft)

        # Row: Structure ME bonus (поле = длине Scenario name)
        form_layout.addWidget(QLabel("Structure ME bonus:"), 2, 0)
        self.combo_struct_bonus = QComboBox()
        self.combo_struct_bonus.setFixedWidth(SCENARIO_NAME_WIDTH)
        for _key, _label in STRUCTURE_ME_BONUS_OPTIONS:
            self.combo_struct_bonus.addItem(_label, userData=_key)
        self.combo_struct_bonus.setToolTip(
            "Structure ME bonus applied after the BPC ME "
            "to the root product's materials."
        )
        self.combo_struct_bonus.currentIndexChanged.connect(
            self._trigger_realtime_update)
        form_layout.addWidget(self.combo_struct_bonus, 2, 1, Qt.AlignLeft)

        # Row 3 — пустая (разделитель секции продукт/BPC и секции объёма)

        # Row: Runs (input) — заметка о выпуске ПОД полем (запрос
        # 18.12.2026: серые заметки — под связанными полями, по образцу
        # заметки под Decryptor)
        self.lbl_run_count = QLabel("Runs:")
        form_layout.addWidget(self.lbl_run_count, 4, 0)
        self.input_run_count = QLineEdit("1")
        self.input_run_count.setValidator(QIntValidator(1, 100000, self))
        self.input_run_count.setFixedWidth(FORM_FIELD_WIDTH)
        form_layout.addWidget(self.input_run_count, 4, 1, Qt.AlignLeft)
        self.input_run_count.textChanged.connect(self._update_derived_info)
        self.input_run_count.textChanged.connect(self._trigger_realtime_update)

        self.lbl_items_hint = QLabel("→ items will be produced: —")
        self.lbl_items_hint.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_items_hint, 5, 1, Qt.AlignLeft)

        # Row: Run price (work cost of ONE run). T1: поле скрыто — цена рана
        # есть свойство BPC (run_costs, BpcDialog); отображается только в
        # T2-режиме («T2 run price»).
        self.lbl_run_price = QLabel("Run price:")
        form_layout.addWidget(self.lbl_run_price, 6, 0)
        self.input_cost = QLineEdit("0.00")
        self.input_cost.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        self.input_cost.setFixedWidth(FORM_FIELD_WIDTH)
        form_layout.addWidget(self.input_cost, 6, 1, Qt.AlignLeft)
        self.input_cost.textChanged.connect(self._trigger_realtime_update)
        self.lbl_run_price.setVisible(False)
        self.input_cost.setVisible(False)

        # Заметка про Runs / Run price — под полями объёма
        self.lbl_form_hint = QLabel(
            "Runs = number of blueprint passes to run;\n"
            "Run price = work cost of ONE run (linear with runs)."
        )
        self.lbl_form_hint.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_form_hint, 7, 1, Qt.AlignLeft)

        # Row: Invention job cost (T2 only; price of ONE invention job)
        self.lbl_inv_run_price = QLabel("Invention run price:")
        self.lbl_inv_run_price.setVisible(False)
        form_layout.addWidget(self.lbl_inv_run_price, 8, 0)
        self.input_inv_run_price = QLineEdit("0.00")
        self.input_inv_run_price.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        self.input_inv_run_price.setFixedWidth(FORM_FIELD_WIDTH)
        self.input_inv_run_price.setVisible(False)
        form_layout.addWidget(self.input_inv_run_price, 8, 1,
                              Qt.AlignLeft)
        self.input_inv_run_price.textChanged.connect(self._trigger_realtime_update)

        # Row: BPC-derived info (read-only)
        self.lbl_bpc_info = QLabel("")
        self.lbl_bpc_info.setProperty("class", "InfoText")
        form_layout.addWidget(self.lbl_bpc_info, 9, 1, Qt.AlignLeft)

        # --- Invention block (T2 products only): строки ТОЙ ЖЕ сетки —
        # Decryptor в колонке 1 → в одной линии с остальными полями;
        # заметка инвента — под полем Decryptor. Видимость — по виджетам
        # (строки со скрытыми сворачиваются). Заметки БЕЗ word wrap:
        # колонка 1 расширяется под самую длинную заметку — все заметки
        # в одну строку (длина окна позволяет; wrap в узкой колонке
        # резал их на две строки без необходимости).
        self.lbl_invention_title = QLabel("Invention (T2)")
        self.lbl_invention_title.setProperty("class", "InfoTitle")
        form_layout.addWidget(self.lbl_invention_title, 10, 1, Qt.AlignLeft)

        self.lbl_decryptor = QLabel("Decryptor:")
        form_layout.addWidget(self.lbl_decryptor, 11, 0)
        self.combo_decryptor = QComboBox()
        self.combo_decryptor.setFixedWidth(DECRYPTOR_FIELD_WIDTH)
        form_layout.addWidget(self.combo_decryptor, 11, 1, Qt.AlignLeft)
        self.combo_decryptor.currentIndexChanged.connect(self._trigger_realtime_update)

        self.lbl_invention_info = QLabel("")
        self.lbl_invention_info.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_invention_info, 12, 1, Qt.AlignLeft)

        self._invention_widgets = (
            self.lbl_invention_title, self.lbl_decryptor,
            self.combo_decryptor, self.lbl_invention_info,
        )
        self._set_invention_visible(False)

        # Метки не растут: Fixed policy (иначе QGridLayout раздувает
        # колонку меток свободным местом и поля уезжают вправо).
        for row in range(form_layout.rowCount()):
            item = form_layout.itemAtPosition(row, 0)
            if item is not None and item.widget() is not None:
                item.widget().setSizePolicy(QSizePolicy.Fixed,
                                            QSizePolicy.Preferred)

        main_layout.addLayout(form_layout)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setProperty("class", "Separator")
        main_layout.addWidget(line)

        # 3. Economy block — привязан к ширине редактора (запрос
        # 18.12.2026): без фикс-ширины, VBox растягивает блок на
        # ширину контента; HTML-таблица width='100%' заполняет его.
        self.economy_widget = QFrame()
        self.economy_widget.setObjectName("EconomyWidget")
        self.economy_widget.setVisible(False)

        eco_layout = QVBoxLayout(self.economy_widget)
        eco_layout.setContentsMargins(20, 20, 20, 20)
        eco_layout.setSpacing(10)

        lbl_eco_title = QLabel("\U0001F4B0 Production economy")
        lbl_eco_title.setProperty("class", "CardTitle")
        eco_layout.addWidget(lbl_eco_title)

        self.lbl_eco_stats = QLabel("")
        self.lbl_eco_stats.setProperty("class", "EcoStats")
        eco_layout.addWidget(self.lbl_eco_stats)

        main_layout.addWidget(self.economy_widget)

        # 4. Materials tree (no own scrollbar: sized to its content,
        #    the page scroll area handles scrolling). NoFrame: дерево —
        #    часть страницы, не «блок».
        self.tree_view = QTreeView()
        self.tree_view.setFrameShape(QFrame.NoFrame)
        self.tree_view.setAlternatingRowColors(True)
        self.tree_view.setEditTriggers(QTreeView.NoEditTriggers)
        self.tree_view.setSelectionMode(QTreeView.SingleSelection)
        self.tree_view.setVisible(False)
        self.tree_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        # Колонки: Item / Quantity / Buy price (запрос 18.12.2026:
        # Sell price и Produce price из дерева убраны).
        headers = ["Item", "Quantity", "Buy price (ISK)"]
        self.tree_model = ProductionTreeModel(headers, self)
        self.tree_view.setModel(self.tree_model)
        # Сводка BPC идёт дальше по строке (текст длиннее колонки Item).
        self.tree_view.setItemDelegate(FlowingTextDelegate(self.tree_view))

        # Дерево — на всю ширину редактора. ПРАВИЛО (18.12.2026):
        # колонки цен/количеств — всегда вправо (данные + заголовки).
        # QHeaderView умеет только один alignment на все секции →
        # заголовки вправо (defaultAlignment), колонка Item — по
        # содержимому (заголовок у правого края своей колонки),
        # последняя (Buy price) тянется до правого края дерева — её
        # заголовок стоит ровно над правыми ценами.
        header_view = self.tree_view.header()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for col in range(1, len(headers) - 1):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header_view.setStretchLastSection(True)
        header_view.setDefaultAlignment(Qt.AlignRight | Qt.AlignVCenter)

        main_layout.addWidget(self.tree_view)

        self.lbl_tree_placeholder = QLabel("Select a product and a BPC to display the tree")
        self.lbl_tree_placeholder.setProperty("class", "PlaceholderText")
        self.lbl_tree_placeholder.setAlignment(Qt.AlignCenter)
        self.lbl_tree_placeholder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        main_layout.addWidget(self.lbl_tree_placeholder, stretch=1)

        # 5. Signals
        self.input_produce.textEdited.connect(self._on_produce_text_edited)

        self.tree_view.expanded.connect(self._on_tree_expanded)
        self.tree_view.collapsed.connect(self._on_tree_collapsed)

    def _setup_completer(self):
        """Product search completer (rebuilt on every text edit)."""
        self._completer_model = QStringListModel(self)
        self._completer = QCompleter(self._completer_model, self)
        self._completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchContains)
        self._completer.setMaxVisibleItems(15)
        self.input_produce.setCompleter(self._completer)
        self._completer.activated.connect(self._on_product_activated)
        _debug("completer initialized")

    # ==========================================
    # Tree sizing (no own scrollbar)
    # ==========================================

    def _count_visible_rows(self, node) -> int:
        """Rows of the tree currently visible (respects collapsed branches)."""
        rows = 0
        for child in node.children:
            rows += 1
            if child.is_expanded:
                rows += self._count_visible_rows(child)
        return rows

    def _resize_tree_view(self):
        """Sizes the tree to its visible content so the page scroll area
        scrolls everything as one unit (no own scrolling, nothing clipped).

        Rows are uniform (the model has no sizeHintRole): one per-row hint
        fits all rows; padded so font/DPI variance never clips the last
        row. The tree has no frame (QSS) — it is part of the page, not a
        separate field.
        """
        if not self.tree_view.isVisible():
            return
        root = self.tree_model.root_node
        rows = self._count_visible_rows(root)
        row_h = max(self.tree_view.sizeHintForRow(0) or 30, 30) + 2
        header_h = self.tree_view.header().height() or 30
        height = max(rows, 1) * row_h + header_h + 16
        # Менять высоту только если она реально изменилась — лишние
        # setFixedHeight перекладывают страницу (дёрганье UI при toggling).
        if height != self.tree_view.height():
            self.tree_view.setFixedHeight(height)

    # ==========================================
    # Invention (T2) volume model
    # ==========================================
    # Run count = full launches of the T1 BPC. Each launch performs
    # T1 max_runs invention attempts. Successful attempts (chance) yield
    # virtual T2 BPCs (floor - conservative). Production volume =
    # T2 BPCs × virtual runs × product_quantity.

    def _current_t1_bp_typeid(self):
        """T1 BPC record bp_typeid (T2 mode), or None."""
        return self._bpc_data.get('bp_typeid') if self._bpc_data else None

    def _parse_inv_run_price(self) -> float:
        try:
            return float(self.input_inv_run_price.text() or 0.0)
        except ValueError:
            return 0.0

    def _structure_bonus_percent(self) -> float:
        """Structure ME bonus (percent) for the current form state."""
        return resolve_structure_me_bonus(self.combo_struct_bonus.currentData())

    def _safe_virtual_t2(self):
        """Virtual T2 BPC for the current form state; None if not computable."""
        if not self._invention:
            return None
        t1_bp = self._current_t1_bp_typeid()
        if t1_bp is None:
            return None
        try:
            return calculate_invention_cost(
                t1_bp_typeid=t1_bp,
                decryptor_typeid=self.combo_decryptor.currentData(),
                invention_run_price=self._parse_inv_run_price(),
            )
        except ValueError as exc:
            _debug(f"invention not computable: {exc}")
            return None

    def _plan_volume(self):
        """Single source of truth for the current form's production volume.

        Returns a PlanVolume, or None in T2 mode when the invention cannot
        be computed (no T1 BPC selected / chance <= 0).
        """
        run_count = self._parse_run_count()
        pq = self._product_quantity()
        if self._invention:
            virtual = self._safe_virtual_t2()
            if virtual is None:
                return None
            return derive_plan_volume(
                run_count=run_count, product_quantity=pq, virtual=virtual)
        return derive_plan_volume(
            run_count=run_count, product_quantity=pq,
            bpc_max_runs=int(self._bpc_data.get('max_runs', 1) or 1),
            bpc_me=int(self._bpc_data.get('me', 0) or 0))

    def _invention_numbers(self):
        """{attempts, chance, t2_bpcs, virtual} or None (not computable)."""
        if not self._invention:
            return None
        vol = self._plan_volume()
        if vol is None:
            return None
        return {
            "attempts": vol.invention_attempts,
            "chance": vol.success_chance,
            "t2_bpcs": vol.t2_bpcs,
            "virtual": vol.virtual,
        }

    def _invention_input_nodes(self, nums):
        """
        Synthetic DISPLAY-ONLY nodes for invention inputs (datacores +
        decryptor): spent per attempt, qty = per-attempt × attempts.
        They are already included in the BPC cost via the invention calc
        (attempt_cost), so they must NOT enter the tree passed to
        calculate_profit - only the visual tree.
        """
        inv = self._invention
        if not inv:
            return []
        attempts = nums["attempts"]

        materials = get_materials_for_blueprint(inv['t1_bp_typeid'], 'invention')
        typeids = list(materials.keys())
        dec_typeid = self.combo_decryptor.currentData()
        if dec_typeid:
            typeids.append(dec_typeid)
        prices = get_prices_bulk(typeids) if typeids else {}

        nodes = []
        for tid, qty_each in materials.items():
            unit = (prices.get(tid) or {}).get('max_buy_price')
            qty = int(qty_each) * attempts
            nodes.append({
                "typeid": tid,
                "name": f"{get_item_name(tid)} (invention input)",
                "produce": False,
                "has_own_bp": False,
                "activity": "invention",
                "qty": qty,
                "buy_price": unit if unit else None,
                "sell_price": None,
                "produce_price": None,
                "children": [],
                "me": 0,
                "max_runs": 1,
                "product_quantity": 1,
                "jobs_needed": 0,
                "actual_runs": 0,
                "qty_per_job": 0,
            })
        if dec_typeid:
            unit = (prices.get(dec_typeid) or {}).get('max_buy_price')
            nodes.append({
                "typeid": dec_typeid,
                "name": f"{get_item_name(dec_typeid)} (invention input)",
                "produce": False,
                "has_own_bp": False,
                "activity": "invention",
                "qty": attempts,
                "buy_price": unit if unit else None,
                "sell_price": None,
                "produce_price": None,
                "children": [],
                "me": 0,
                "max_runs": 1,
                "product_quantity": 1,
                "jobs_needed": 0,
                "actual_runs": 0,
                "qty_per_job": 0,
            })
        return nodes

    def _runs_per_copy(self) -> int:
        """Runs per FULL launch of the production BPC (via derive_plan_volume)."""
        vol = self._plan_volume()
        return vol.runs_per_copy if vol else 1

    def _effective_me(self) -> int:
        """ME of the production BPC (via derive_plan_volume)."""
        vol = self._plan_volume()
        return vol.me if vol else 0

    def _total_items(self) -> int:
        """Derived production volume (via derive_plan_volume)."""
        vol = self._plan_volume()
        return vol.total_items if vol else 0

    def _invention_override(self):
        """Invention params for calculate_profit (live calc before Save)."""
        if not self._invention:
            return None
        t1_bp = self._current_t1_bp_typeid()
        if t1_bp is None:
            return None
        return {
            "t1_bp_typeid": t1_bp,
            "decryptor_typeid": self.combo_decryptor.currentData(),
            "t1_invention_run_price": self._parse_inv_run_price(),
        }

    # ==========================================
    # Derived volume helpers
    # ==========================================

    def _product_quantity(self) -> int:
        """pq of the root product (items produced per run)."""
        if not self.current_bp_typeid:
            return 1
        sde = get_blueprint_row(
            self.current_bp_typeid, self.current_activity)
        return (sde['product_quantity'] or 1) if sde else 1

    def _parse_run_count(self) -> int:
        try:
            return max(1, int(self.input_run_count.text() or 1))
        except ValueError:
            return 1

    def _set_invention_visible(self, visible: bool):
        """Показ/скрытие invention-блока: это строки gridsheet'а, поэтому
        переключаются виджеты поштучно (строки со скрытыми виджетами
        сворачиваются в нулевую высоту)."""
        for w in self._invention_widgets:
            w.setVisible(visible)

    def _update_form_labels(self):
        """Switches field labels between T1 and T2 modes."""
        if self._invention:
            self.lbl_bpc_field.setText("T1 BPC:")
            self.lbl_run_count.setText("Invention runs:")
            self.lbl_run_price.setText("T2 run price:")
            self.lbl_run_price.setVisible(True)
            self.input_cost.setVisible(True)
            self.lbl_inv_run_price.setVisible(True)
            self.input_inv_run_price.setVisible(True)
            self.lbl_form_hint.setText(
                "Invention runs = number of T1 BPC runs\n"
                "(each run = 1 invention attempt, see chance above);\n"
                "T2 run price = manufacturing work cost per T2 run;\n"
                "Invention run price = invention work cost per T1 run."
            )
        else:
            self.lbl_bpc_field.setText("BPC:")
            self.lbl_run_count.setText("Runs:")
            self.lbl_run_price.setText("Run price:")
            # T1: цена рана — свойство BPC (run_costs, BpcDialog);
            # поле в редакторе скрыто (атавизм убран).
            self.lbl_run_price.setVisible(False)
            self.input_cost.setVisible(False)
            self.lbl_inv_run_price.setVisible(False)
            self.input_inv_run_price.setVisible(False)
            self.lbl_form_hint.setText(
                "Runs = number of blueprint passes to run\n"
                "(BPC always runs in full launches);\n"
                "Run price = T1 BPC property (set in the BPC dialog)."
            )

    def _update_derived_info(self):
        """Updates 'items will be produced' and BPC info labels."""
        if not self._bpc_data:
            self.lbl_items_hint.setText("→ items will be produced: —")
            self.lbl_bpc_info.setText("")
            return

        if self._invention:
            nums = self._invention_numbers()
            if nums:
                v = nums["virtual"]
                self.lbl_items_hint.setText(
                    f"→ {nums['attempts']} attempts → T2 BPCs: {nums['t2_bpcs']} "
                    f"(floor, chance {nums['chance'] * 100:.1f}%) → "
                    f"items: {self._total_items():,}"
                )
                self.lbl_bpc_info.setText(
                    f"Virtual T2 BPC: runs {v.runs}, ME {v.me}, TE {v.te}   |   "
                    f"Items per BPC: {v.runs * self._product_quantity():,}"
                )
            else:
                self.lbl_items_hint.setText("→ items will be produced: — (select T1 BPC)")
                self.lbl_bpc_info.setText("")
        else:
            self.lbl_items_hint.setText(f"→ items will be produced: {self._total_items():,}")
            self.lbl_bpc_info.setText(
                f"Runs per copy: {self._runs_per_copy()}   |   "
                f"Items per launch: {self._runs_per_copy() * self._product_quantity():,}"
            )

    def _tree_signature(self):
        """All parameters that affect the VISUAL tree structure/quantities."""
        return (
            self.current_bp_typeid,
            self.current_user_bpc_id,
            self._parse_run_count(),
            self._runs_per_copy(),
            self._effective_me(),
            self.combo_decryptor.currentData() if self._invention else None,
            self._structure_bonus_percent(),
        )

    def _refresh_invention_info(self):
        """Live invention preview line in the form."""
        if not self._invention:
            return
        if self._current_t1_bp_typeid() is None:
            self.lbl_invention_info.setText("Select T1 BPC for invention preview")
            return
        nums = self._invention_numbers()
        if not nums:
            self.lbl_invention_info.setText("Invention impossible (chance <= 0)")
            return
        v = nums["virtual"]
        # Параметры виртуального T2 BPC (runs/ME/TE) — в lbl_bpc_info
        # (строка выше); здесь только invent-итоги — без дубля, иначе
        # заметка не влезает в одну строку в окне 1200px.
        self.lbl_invention_info.setText(
            f"Chance {nums['chance'] * 100:.1f}%   |   "
            f"attempts: {nums['attempts']} → T2 BPCs: {nums['t2_bpcs']}   |   "
            f"expected BPC cost: {v.expected_cost:,.0f} ISK"
        )

    # ==========================================
    # Invention detection
    # ==========================================

    def _detect_invention(self):
        """Detects T2 invention for the selected product; switches the form
        to single-BPC (T1) mode."""
        self._invention = None
        self._set_invention_visible(False)
        self.lbl_invention_info.setText("")

        if not self.current_product_id:
            self._update_form_labels()   # reset labels to T1 mode
            return
        info = get_invention_info_for_t2_product(self.current_product_id)
        if not info:
            self._update_form_labels()   # not an invention product -> T1 mode
            return

        self._invention = info
        self._set_invention_visible(True)

        # T1 product typeid (for the T1 item job cost)
        t1_sde = get_blueprint_row(info['t1_bp_typeid'])
        info['t1_product_typeid'] = t1_sde['product_typeid'] if t1_sde else None

        # Decryptors
        self.combo_decryptor.clear()
        self.combo_decryptor.addItem("None", userData=None)
        for d in list_decryptors():
            self.combo_decryptor.addItem(d['name'], userData=d['typeid'])

        # Default invention job cost: run_costs of the T1 item, activity
        # 'invention' (item property; решение №2).
        t1_item = info.get('t1_product_typeid')
        self.input_inv_run_price.setText(
            f"{get_run_price(t1_item, activity='invention'):.2f}"
            if t1_item else "0.00"
        )

        skills_pct = float(
            get_app_settings().get('skills_implants_invention_bonus', 0.0) or 0.0)
        self.lbl_invention_title.setText(
            f"Invention (T2): base chance {info['probability']}, "
            f"skills bonus {skills_pct}%"
        )
        self._update_form_labels()
        _debug(
            f"invention detected: t1_bp={info['t1_bp_typeid']} "
            f"t2_bp={info['t2_bp_typeid']} prob={info['probability']}"
        )

    # ==========================================
    # Product search
    # ==========================================

    def _on_produce_text_edited(self, text: str):
        _debug(f"textEdited: {text!r}")
        try:
            if len(text.strip()) < 2:
                self._completer_model.setStringList([])
                return
            products = find_plan_products(text.strip(), limit=15)
            # Дедуп по имени (один предмет — один чертёж): при нескольких
            # активностях одного предмета сохраняем первую (ORDER BY).
            self._product_map = {}
            names = []
            for p in products:
                name = p['name_ru'] or p['name_en']
                if name in self._product_map:
                    continue
                self._product_map[name] = (
                    p['typeid'], p['blueprint_typeid'], p['activity'])
                names.append(name)
            self._completer_model.setStringList(names)
            _debug(f"found {len(names)} products: {names[:5]}")
            # Force the popup open (robust against Qt popup quirks)
            if names:
                self._completer.complete()
        except Exception as exc:
            log.exception("[editor] _on_produce_text_edited failed: %r", exc)

    def _on_product_activated(self, text):
        _debug(f"product activated: {text!r}, in map: {text in self._product_map}")
        try:
            self._select_product(text)
        except Exception as exc:
            log.exception("[editor] _on_product_activated failed: %r", exc)

    def _select_product(self, display_name: str):
        """Common product-selection path (completer activation)."""
        if display_name not in self._product_map:
            _debug(f"'{display_name}' not in product map - ignored")
            return
        self.input_produce.setText(display_name)
        (self.current_product_id, self.current_bp_typeid,
         self.current_activity) = self._product_map[display_name]

        # Changing the product "forgets" the loaded plan: Save must create a
        # NEW plan instead of overwriting the one that was open.
        self.current_scenario_id = None
        self.current_user_bpc_id = None
        self._invention = None
        self._tree_sig = None
        # имя плана автоподставляется из имени предмета (поле редактируемо)
        self.input_scenario_name.setText(display_name)
        self.chk_pool.setChecked(True)
        self.btn_delete.setEnabled(False)

        _debug(f"product selected: id={self.current_product_id} bp={self.current_bp_typeid}")

        # Load the stored job cost for this item's job (цена рана — свойство
        # предмета в run_costs; для реакции — активность 'reaction').
        self.input_cost.setText(
            f"{get_run_price(self.current_product_id, activity=self.current_activity):.2f}")

        self._detect_invention()
        self._refresh_bpc_row()

    # ==========================================
    # BPC row (1 BPC per item)
    # ==========================================

    def _apply_bpc_fields(self, bpc: dict | None):
        """Stores the selected BPC params; refreshes derived labels."""
        self._bpc_data = bpc or {}
        self._update_derived_info()
        self._refresh_invention_info()

    def _refresh_bpc_row(self):
        """Resolves the single BPC record for the product (1 BPC per item).

        In T2 mode this is the T1 BPC (invention source); otherwise the
        product's own BPC. Updates the row, current_user_bpc_id and derived
        labels. No record → "BPC not found" + Create; economy/tree hidden
        until a BPC exists.
        """
        self._bpc_data = {}
        self.current_user_bpc_id = None

        product_tid = None
        if self._invention:
            t1_bp = self._invention['t1_bp_typeid']
            sde = get_blueprint_row(t1_bp)
            product_tid = sde['product_typeid'] if sde else None
        elif self.current_product_id:
            product_tid = self.current_product_id

        record = find_record_for_item(product_tid) if product_tid else None
        if record is not None:
            entry = get_blueprint_entry(record['bp_typeid'], record['kind'])
            if entry is not None:
                self._bpc_data = entry
                self.current_user_bpc_id = entry['bp_typeid']

        self._update_bpc_row_ui()
        self._apply_bpc_fields(self._bpc_data or None)

        if self._bpc_data:
            self._rebuild_visual_tree()
            self._calculate_and_show_economy(update_tree=False)
        else:
            self.economy_widget.setVisible(False)
            self.tree_view.setVisible(False)
            self.lbl_tree_placeholder.setVisible(True)

    def _update_bpc_row_ui(self):
        """Renders the BPC row: record label (accent, clickable) or
        «BPC not found» (TextSecondary) + «Create» сразу после."""
        has_product = bool(self._invention or self.current_bp_typeid)
        if self._bpc_data:
            source = self._bpc_data.get('source') or 'copy'
            cost = self._bpc_data.get('bpc_cost') or 0
            self.lbl_bpc_value.setText(
                f"{blueprint_label(self._bpc_data)} "
                f"({source}, {cost:,.0f} ISK)"
            )
            self.lbl_bpc_create.setVisible(False)
            self._set_bpc_value_style(found=True)
        else:
            self.lbl_bpc_value.setText("BPC not found")
            self.lbl_bpc_create.setVisible(has_product)
            self._set_bpc_value_style(found=False)

    def _set_bpc_value_style(self, found: bool):
        """Found → accent-ссылка (кликабельна); not found → TextSecondary.
        Смена динамического свойства класса требует re-polish (QSS)."""
        lbl = self.lbl_bpc_value
        lbl.setProperty("class", "ScenarioLink" if found else "MutedText")
        lbl.setCursor(QCursor(Qt.PointingHandCursor if found
                                else Qt.ArrowCursor))
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _on_bpc_value_clicked(self):
        """Click on the BPC label → edit dialog (1 BPC per item)."""
        if not self._bpc_data:
            return
        try:
            dialog = BpcDialog(
                self, mode="edit",
                bp_typeid=self._bpc_data['bp_typeid'],
                kind=self._bpc_data['kind'])
            if dialog.exec():
                self._refresh_bpc_row()
        except Exception as exc:
            log.exception("[editor] _on_bpc_value_clicked failed: %r", exc)

    def _on_bpc_create_clicked(self):
        """Click on 'Create' → create dialog preselected with the product."""
        bp_typeid = (
            self._invention['t1_bp_typeid'] if self._invention
            else self.current_bp_typeid
        )
        if not bp_typeid:
            return
        try:
            if self._invention:
                t1_sde = get_blueprint_row(bp_typeid)
                product_name = (
                    get_item_name(t1_sde['product_typeid']) if t1_sde else "")
            else:
                product_name = self.input_produce.text().strip()
            dialog = BpcDialog(
                self, mode="create", bp_typeid=bp_typeid,
                kind=('reaction' if self.current_activity == 'reaction'
                      else 'bpc'),
                product_name=product_name)
            if dialog.exec():
                self._refresh_bpc_row()
        except Exception as exc:
            log.exception("[editor] _on_bpc_create_clicked failed: %r", exc)

    # ==========================================
    # Tree & strategy
    # ==========================================

    def _trigger_realtime_update(self):
        if self.current_bp_typeid:
            self.update_timer.start()

    def _on_timer_update(self):
        try:
            self._update_derived_info()
            # Rebuild the VISUAL tree when its parameters changed
            # (e.g. Run count edited) - economy recalculates anyway.
            if self._tree_sig is not None and self._tree_sig != self._tree_signature():
                _debug("tree parameters changed - rebuilding visual tree")
                self._rebuild_visual_tree()
            self._calculate_and_show_economy(update_tree=False)
        except Exception as exc:
            log.exception("[editor] timer update failed: %r", exc)

    def _on_tree_expanded(self, index):
        if self._is_updating_tree:
            return
        self._handle_tree_toggle(index, expanded=True)

    def _on_tree_collapsed(self, index):
        if self._is_updating_tree:
            return
        self._handle_tree_toggle(index, expanded=False)

    def _handle_tree_toggle(self, index, expanded: bool):
        """Updates the local strategy and recalculates."""
        node = index.internalPointer()
        if not node or "typeid" not in node.data:
            return

        typeid = node.data["typeid"]

        # Гард (16.12.2026): ветка без записи не разворачивается —
        # производство требует записи (компонент: BPC, реакция:
        # reaction-запись; создай в браузере/диалоге).
        # Свернутое состояние придёт сигналом collapsed через setExpanded.
        node_data = node.data
        is_production_node = node_data.get("has_own_bp") or \
            node_data.get("activity") == "reaction"
        if expanded and is_production_node \
                and not node_data.get("has_bpc_record"):
            _debug(f"expand blocked: no record for {typeid}")
            self.tree_view.setExpanded(index, False)
            return

        # чисто визуальное состояние (стратегия выведена 18.12.2026):
        # живой вариант отображения (модель перерисует строку: сводка BPC
        # vs qty/цены)
        self.tree_model.set_live_expanded(typeid, expanded)

        # Resize — ОТЛОЖЕН в следующую итерацию цикла событий: внутри
        # сигнала раскрытия QTreeView он даёт второй layout-проход поверх
        # внутреннего обновления вида → всплеск скролла «вверх и
        # обратно». Быстрые toggles склеиваются флагом. Экономика от
        # toggles больше не зависит (стратегия выведена).
        self._toggle_recalc_pending = True
        QTimer.singleShot(0, self._on_toggle_recalc)

    def _on_toggle_recalc(self):
        """Отложенный resize после toggling ветвей (склеивается)."""
        if not self._toggle_recalc_pending:
            return
        self._toggle_recalc_pending = False
        self._resize_tree_view()

    def _rebuild_visual_tree(self):
        """Builds the FULL tree for rendering.

        T2 mode: production tree covers the WHOLE invention output (all
        virtual T2 BPCs, jobs_root = number of T2 BPCs, params from the
        virtual BPC) and is extended with display-only invention input
        nodes (datacores + decryptor).
        """
        if not self.current_bp_typeid:
            return

        try:
            bp_row = get_blueprint_row(
                self.current_bp_typeid, self.current_activity)
            if not bp_row:
                return

            if self._invention:
                nums = self._invention_numbers()
                if not nums:
                    self._is_updating_tree = True
                    self.tree_model.set_tree_data([])
                    self._is_updating_tree = False
                    self._tree_sig = None
                    return

                v = nums["virtual"]
                if nums["t2_bpcs"] >= 1:
                    runs_per_copy = v.runs
                    me = v.me
                    jobs_root = nums["t2_bpcs"]
                    total = jobs_root * runs_per_copy * self._product_quantity()
                    tree = build_scenario_tree(
                        bp_typeid=self.current_bp_typeid,
                        total_product_qty=total,
                        me=me,
                        bpc_max_runs=runs_per_copy,
                        depth_limit=6,
                        jobs_root_override=jobs_root,
                        structure_me_bonus=self._structure_bonus_percent(),
                    )
                else:
                    # 0 T2 BPCs - no production, but inputs were spent
                    tree = []
                # Display-only invention inputs (NOT in the calc tree)
                tree = tree + self._invention_input_nodes(nums)
            else:
                # Same source as the calc tree: PlanVolume. run_count is
                # RUNS; jobs_root = ceil(run_count / runs_per_job) comes
                # from derive_plan_volume. (Passing run_count directly as
                # jobs_root is the pre-run-model semantics — it rendered
                # the tree as if every run were a full launch.)
                vol = self._plan_volume()
                runs_per_copy = vol.runs_per_copy
                me = vol.me
                jobs_root = vol.jobs_root
                total = vol.total_items
                tree = build_scenario_tree(
                    bp_typeid=self.current_bp_typeid,
                    total_product_qty=total,
                    me=me,
                    bpc_max_runs=runs_per_copy,
                    depth_limit=6,
                    jobs_root_override=jobs_root,
                    structure_me_bonus=self._structure_bonus_percent(),
                )

            self._is_updating_tree = True
            self.tree_model.set_tree_data(tree)
            self._expand_all_tree()
            self._is_updating_tree = False

            # Remember what we built so the timer can detect staleness
            self._tree_sig = self._tree_signature()
            self._resize_tree_view()

        except Exception as exc:
            self._is_updating_tree = False
            log.exception("[editor] _rebuild_visual_tree failed: %r", exc)

    def _expand_all_tree(self):
        """Раскрывает все ветви дерева (дефолтное состояние вида).

        Стратегия выведена (18.12.2026): сворачивание/разворачивание —
        чисто визуальное и не сохраняется. Синхронизирует И вид
        (setExpanded), И живой флаг модели (TreeNode.is_expanded): от
        него зависят высота дерева (счёт видимых строк — иначе дочерние
        строки обрезаются без скроллбара) и вариант отображения строки
        (сводка BPC vs qty/цены).
        """
        def traverse(node, parent_index):
            for i, child in enumerate(node.children):
                child_index = self.tree_model.index(i, 0, parent_index)
                self.tree_view.setExpanded(child_index, True)
                child.is_expanded = True
                traverse(child, child_index)

        for i, top_node in enumerate(self.tree_model.root_node.children):
            top_index = self.tree_model.index(i, 0, QModelIndex())
            self.tree_view.setExpanded(top_index, True)
            top_node.is_expanded = True
            traverse(top_node, top_index)

    # ==========================================
    # Save / Delete
    # ==========================================

    def _on_save_scenario(self):
        if not self.current_product_id or not self.current_bp_typeid:
            QMessageBox.warning(self, "Error", "Select a product and a BPC first.")
            return

        label = self.input_scenario_name.text().strip()
        if not label:
            QMessageBox.warning(self, "Error", "Enter a scenario name.")
            return

        bpc = self._bpc_data
        if not bpc:
            QMessageBox.warning(
                self, "Error",
                "Create a T1 BPC first." if self._invention
                else "Create a BPC first."
            )
            return

        run_count = self._parse_run_count()

        try:
            if self._invention:
                # T2 run price: редактируемое поле (свойство предмета T2-продукта;
                # на Save пишется в run_costs). T1-режим поля не имеет — цена
                # рана T1 есть свойство BPC (run_costs, BpcDialog).
                try:
                    run_price = float(self.input_cost.text() or 0.0)
                except ValueError:
                    QMessageBox.warning(
                        self, "Error", "Check the Run price field.")
                    return
                # --- T2 plan with invention block ---
                # Run model: run_count = invention runs (attempts);
                # derive_plan_volume turns them into T2 BPCs.
                t1_bp = self._current_t1_bp_typeid()
                if t1_bp is None:
                    QMessageBox.warning(
                        self, "Error", "Create a T1 BPC first."
                    )
                    return

                inv = self._invention
                materials = get_materials_for_blueprint(t1_bp, 'invention')
                dc_ids = sorted(materials.keys())
                if len(dc_ids) != 2:
                    QMessageBox.warning(
                        self, "Error",
                        f"Expected 2 datacores for invention, got {len(dc_ids)}."
                    )
                    return

                inv_params = {
                    "t1_bp_typeid": t1_bp,
                    "datacore_a_typeid": dc_ids[0],
                    "datacore_a_qty": int(materials[dc_ids[0]]),
                    "datacore_b_typeid": dc_ids[1],
                    "datacore_b_qty": int(materials[dc_ids[1]]),
                    "decryptor_typeid": self.combo_decryptor.currentData(),
                    "t2_bp_typeid": inv['t2_bp_typeid'],
                    "t2_product_typeid": self.current_product_id,
                }

                # Run prices = item properties (run_costs, решение №2,
                # 16.12.2026): T2 manufacturing + invention — редактор
                # пишет их при Save (зеркало T1-пути); plan_invention
                # хранит только структурные параметры.
                set_run_price(self.current_product_id, run_price,
                              activity="manufacturing")
                t1_product = inv.get('t1_product_typeid')
                if t1_product:
                    set_run_price(t1_product, self._parse_inv_run_price(),
                                  activity="invention")

                if self.current_scenario_id is None:
                    # New T2 plan: create plan + invention block.
                    new_id = create_t2_plan_with_invention(
                        label=label,
                        t2_product_typeid=self.current_product_id,
                        t2_bp_typeid=inv['t2_bp_typeid'],
                        run_count=run_count,
                        invention_params=inv_params,
                    )
                    update_production_plan(
                        new_id,
                        structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                    )
                    self.current_scenario_id = new_id
                    self.btn_delete.setEnabled(True)
                    _debug(f"T2 plan #{new_id} created")
                    message = (
                        f"T2 plan created with invention (ID: {new_id}).\n"
                        f"Will produce {self._total_items():,} items."
                    )
                else:
                    # Existing T2 plan: UPDATE (never create a duplicate).
                    update_production_plan(
                        self.current_scenario_id,
                        run_count=run_count,
                        label=label,
                        structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                    )
                    save_plan_invention(self.current_scenario_id, inv_params)
                    _debug(
                        f"T2 plan #{self.current_scenario_id} updated: "
                        f"run_count={run_count}"
                    )
                    message = (
                        f"T2 plan #{self.current_scenario_id} updated.\n"
                        f"Will produce {self._total_items():,} items."
                    )

                QMessageBox.information(self, "Success", message)

            elif self.current_scenario_id is None:
                # T1: нативный API планов; run_costs не трогаем — цена рана
                # есть свойство BPC (run_costs, BpcDialog); план цену не
                # владеет (решение №2). BPC-запись уже существует ( Save
                # требует запись; её создаёт BpcDialog).
                new_id = create_plan(
                    label=label,
                    product_typeid=self.current_product_id,
                    run_count=run_count,
                    blueprint_bp_typeid=bpc['bp_typeid'],
                    blueprint_kind=('reaction'
                                    if self.current_activity == 'reaction'
                                    else 'bpc'),
                    activity=self.current_activity,
                )
                update_production_plan(
                    new_id,
                    structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                )
                self.current_scenario_id = new_id
                self.btn_delete.setEnabled(True)
                self.input_scenario_name.setReadOnly(False)

                QMessageBox.information(
                    self, "Success",
                    f"Scenario created (ID: {new_id}).\n"
                    f"Will produce {self._total_items():,} items."
                )
            else:
                # Existing plan: Save must UPDATE, not only create.
                # - цена рана T1 — свойство BPC (run_costs, BpcDialog):
                #   T1-save её не трогает;
                # - run_count / label — поля production_plan.
                update_production_plan(
                    self.current_scenario_id,
                    run_count=run_count,
                    label=label,
                    structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                )
                _debug(
                    f"plan #{self.current_scenario_id} updated: "
                    f"run_count={run_count}"
                )

                QMessageBox.information(
                    self, "Success",
                    f"Scenario #{self.current_scenario_id} updated.\n"
                    f"Will produce {self._total_items():,} items."
                )

            # Pool membership (is_active) is a plan property, not an item one.
            set_plan_active(self.current_scenario_id, self.chk_pool.isChecked())

            self._rebuild_visual_tree()
            self._calculate_and_show_economy(update_tree=False)

        except ValueError as e:
            log.warning("[editor] save validation error: %s", e)
            QMessageBox.warning(self, "Error", str(e))
        except Exception as e:
            log.exception("[editor] _on_save_scenario failed: %r", e)
            QMessageBox.critical(self, "Error", f"Failed to save: {e}")

    def _on_delete_scenario(self):
        if self.current_scenario_id is None:
            return

        reply = QMessageBox.question(
            self, "Delete",
            f"Are you sure you want to delete scenario #{self.current_scenario_id}?",
            QMessageBox.Yes | QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            delete_plan(self.current_scenario_id)

            self.current_scenario_id = None
            self._bpc_data = {}
            self._invention = None
            self._tree_sig = None
            self.input_scenario_name.setText("New scenario")
            self.input_scenario_name.setReadOnly(False)
            self.chk_pool.setChecked(True)  # новый план по умолчанию в пуле
            self.btn_delete.setEnabled(False)
            self.input_produce.clear()
            self.current_product_id = None
            self.current_bp_typeid = None
            self.current_user_bpc_id = None
            self._update_bpc_row_ui()
            self.combo_decryptor.clear()
            self._set_invention_visible(False)
            self.lbl_bpc_field.setText("BPC:")
            self.lbl_run_count.setText("Runs:")
            self.lbl_run_price.setText("Run price:")
            self.lbl_run_price.setVisible(False)
            self.input_cost.setVisible(False)
            self.lbl_inv_run_price.setVisible(False)
            self.input_inv_run_price.setVisible(False)
            self.input_run_count.setText("1")
            self.input_cost.setText("0.00")
            self._update_form_labels()
            self._apply_bpc_fields(None)
            self.economy_widget.setVisible(False)
            self.tree_view.setVisible(False)
            self.lbl_tree_placeholder.setVisible(True)
            QMessageBox.information(self, "Deleted", "Scenario deleted successfully.")
            self.scenario_deleted.emit()

    # ==========================================
    # Economy calculation
    # ==========================================

    def _calculate_and_show_economy(self, update_tree=False):
        if not self.current_bp_typeid:
            return

        try:
            try:
                cost = float(self.input_cost.text() or 0.0)
            except ValueError:
                cost = 0.0

            bp_row = get_blueprint_row(
                self.current_bp_typeid, self.current_activity)
            if not bp_row:
                return

            if update_tree:
                self._rebuild_visual_tree()

            # Single source of truth for the production volume (T1 and T2).
            vol = self._plan_volume()
            inv_override = self._invention_override()

            if vol is None or (self._invention and inv_override is None):
                # T2 mode but invention not computable (no T1 selected / chance<=0)
                err = "Select T1 BPC to calculate invention"
                if self._current_t1_bp_typeid() is not None:
                    err = "Invention impossible (chance <= 0)"
                self.lbl_eco_stats.setText(
                    "<b>Invention:</b> "
                    f"<span style='color: {PALETTE['AccentColorRed']};'>{err}</span>"
                )
                self.economy_widget.setVisible(True)
                return

            runs_per_copy = vol.runs_per_copy
            me = vol.me
            total_qty = vol.total_items
            jobs_root = vol.jobs_root
            attempts = vol.invention_attempts if vol.is_invention else None

            if total_qty < 1:
                # Invention produced 0 T2 BPCs - nothing to manufacture
                self.lbl_eco_stats.setText(
                    "<b>Invention:</b> "
                    f"<span style='color: {PALETTE['AccentColorRed']};'>"
                    "0 T2 BPCs produced — no production to calculate</span>"
                )
                self.economy_widget.setVisible(True)
                return

            # Build the calc tree using the LOCAL strategy
            # (invention inputs are NOT here - display-only)
            calc_tree = build_scenario_tree(
                bp_typeid=self.current_bp_typeid,
                total_product_qty=total_qty,
                me=me,
                bpc_max_runs=runs_per_copy,
                depth_limit=6,
                jobs_root_override=jobs_root,
                structure_me_bonus=self._structure_bonus_percent(),
            )

            report = calculate_profit(
                tree=calc_tree,
                total_product_qty=total_qty,
                product_typeid=bp_row['product_typeid'],
                scenario_id=self.current_scenario_id,
                price_mode="default",
                # T2: live override из поля; T1: без override — экономика
                # берёт цену рана из run_costs (свойство BPC, решение №2).
                # Реакция: override из поля —calculate_profit берёт цену
                # рана с активностью manufacturing по умолчанию, а для
                # реакции она в run_costs под 'reaction' (иначе root run
                # cost = 0).
                run_price=cost if (self._invention
                                   or self.current_activity == 'reaction')
                else None,
                user_bpc_id=None if self._invention else self._bpc_data.get('bp_typeid'),
                bpc_max_runs=runs_per_copy,
                is_invention_scenario=bool(self._invention),
                root_product_quantity=self._product_quantity(),
                invention_params=inv_override,
                invention_total_attempts=attempts,
                plan_volume=vol,
            )

            product_name = report.product_name
            profit = report.profit
            margin = report.margin_percent
            color = (PALETTE["AccentColorGreen"] if profit >= 0
                     else PALETTE["AccentColorRed"])

            # Tax breakdown rows (rates from app_settings, amounts from the report)
            settings = get_app_settings()
            broker_pct = float(settings.get("broker_fee_percent", 0.0))
            sales_tax_pct = float(settings.get("sales_tax_percent", 0.0))
            tax_green = PALETTE["AccentColorGreen_dark"]   # sale-side taxes
            tax_red = PALETTE["AccentColorRed_dark"]       # purchase-side tax
            sell_green = PALETTE["AccentColorGreen"]       # sale prices
            buy_red = PALETTE["AccentColorRed"]            # purchase prices
            bpc_blue = PALETTE["AccentColorBlue"]          # BPC
            jobs_orange = PALETTE["AccentColorOrange"]     # production jobs
            note_style = f"font-size: {HTML_NOTE_SIZE}; font-style: italic;"
            profit_style = f"font-size: {HTML_PROFIT_SIZE};"

            # Все ячейки — single-line: Qt rich text иначе трактует
            # переносы строк/отступы внутри <td> (содержимое на отдельной
            # строке с отступом давало сдвиг суммы PROFIT относительно
            # других сумм — запрос 18.12.2026).
            text = f"""
            <table width='100%' cellspacing='5'>
                <tr>
                    <td><b>Product:</b></td>
                    <td>{product_name} (x{total_qty:,})</td>
                    <td align='right' style='color: {sell_green};'><b>Sell price:</b></td>
                    <td align='right' style='color: {sell_green};'>{report.revenue_gross_default:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='{note_style} color: {tax_green};'>Broker's fee ({broker_pct:g}%):</td>
                    <td align='right' style='{note_style} color: {tax_green};'>-{report.broker_fee_sales_isk:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='{note_style} color: {tax_green};'>Sales tax ({sales_tax_pct:g}%):</td>
                    <td align='right' style='{note_style} color: {tax_green};'>-{report.sales_tax_isk:,.0f} ISK</td>
                </tr>
                <tr>
                    <td><b>Launches:</b></td>
                    <td>{jobs_root} x {runs_per_copy} runs</td>
                    <td align='right' style='color: {buy_red};'><b>Materials (buy price):</b></td>
                    <td align='right' style='color: {buy_red};'>{report.cost_materials:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='{note_style} color: {tax_red};'>Broker's fee ({broker_pct:g}%):</td>
                    <td align='right' style='{note_style} color: {tax_red};'>-{report.broker_fee_purchase_isk:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='color: {bpc_blue};'><b>BPC cost:</b></td>
                    <td align='right' style='color: {bpc_blue};'>{report.cost_bpc:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='color: {jobs_orange};'><b>Run costs:</b></td>
                    <td align='right' style='color: {jobs_orange};'>{report.cost_runs:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='{profit_style} font-weight: bold;'><b>PROFIT:</b></td>
                    <td align='right' style='{profit_style} font-weight: bold; color: {color};'>{profit:,.0f} ISK ({margin:.1f}%)</td>
                </tr>
            </table>
            """
            self.lbl_eco_stats.setText(text)
            self.economy_widget.setVisible(True)
            self.tree_view.setVisible(True)
            self.lbl_tree_placeholder.setVisible(False)
            self._resize_tree_view()
            self._refresh_invention_info()

        except Exception as exc:
            self._is_updating_tree = False
            log.exception("[editor] _calculate_and_show_economy failed: %r", exc)

    # ==========================================
    # Loading / resetting
    # ==========================================

    def reset_to_new(self):
        """Сбрасывает форму в новый план (кнопка «Add plan» на вкладке
        Production вкладки Netting)."""
        self.current_scenario_id = None
        self.current_product_id = None
        self.current_bp_typeid = None
        self.current_user_bpc_id = None
        self.current_activity = 'manufacturing'
        self._bpc_data = {}
        self._invention = None
        self._tree_sig = None
        self._product_map = {}
        self._completer_model.setStringList([])
        self.input_scenario_name.setText("New scenario")
        self.input_scenario_name.setReadOnly(False)
        self.chk_pool.setChecked(True)
        self.btn_delete.setEnabled(False)
        self.input_produce.clear()
        self.combo_decryptor.clear()
        self._set_invention_visible(False)
        self.input_run_count.setText("1")
        self.input_cost.setText("0.00")
        self._update_form_labels()
        self._update_bpc_row_ui()
        self._apply_bpc_fields(None)
        self._is_updating_tree = True
        self.tree_model.set_tree_data([])
        self._is_updating_tree = False
        self.economy_widget.setVisible(False)
        self.tree_view.setVisible(False)
        self.lbl_tree_placeholder.setVisible(True)

    def load_scenario(self, scenario_id: int):
        """Loads an existing scenario into the form (native plan API)."""
        plan = get_production_plan(scenario_id)
        if not plan:
            return

        self.current_scenario_id = scenario_id
        self.btn_delete.setEnabled(True)
        self.input_scenario_name.setReadOnly(False)
        self.input_scenario_name.setText(plan['label'])
        self.chk_pool.setChecked(bool(plan.get('is_active')))

        # Structure ME bonus (plan property)
        bonus_key = plan.get('structure_me_bonus_key', 'none')
        for i in range(self.combo_struct_bonus.count()):
            if self.combo_struct_bonus.itemData(i) == bonus_key:
                self.combo_struct_bonus.setCurrentIndex(i)
                break

        # Активность плана (manufacturing/reaction) — для реакция-планов
        # get_blueprint_row должен искать продукт под активной реакция-BP.
        self.current_activity = plan.get('activity', 'manufacturing')
        bp_row = get_blueprint_row(
            plan['blueprint_bp_typeid'], self.current_activity)
        if bp_row:
            self.current_product_id = bp_row['product_typeid']
            self.current_bp_typeid = plan['blueprint_bp_typeid']
            self.input_produce.setText(get_item_name(self.current_product_id))

            # Run count and job cost from the plan / item properties
            # (цена рана — свойство предмета в run_costs, решение №2)
            self.input_run_count.setText(str(plan.get('run_count', 1)))
            self.input_cost.setText(
                f"{get_run_price(plan['product_typeid'], activity=self.current_activity):.2f}")

            self._detect_invention()

            if self._invention:
                # Restore the invention block saved in plan_invention
                # (structural only). Run prices are item properties in
                # run_costs (решение №2): input_cost is loaded above
                # (get_run_price(product)); the invention price is loaded
                # in _detect_invention (run_costs, activity='invention').
                inv = get_plan_invention(scenario_id)
                if inv:
                    dec = inv.get('decryptor_typeid')
                    if dec is not None:
                        for i in range(self.combo_decryptor.count()):
                            if self.combo_decryptor.itemData(i) == dec:
                                self.combo_decryptor.setCurrentIndex(i)
                                break

            # The BPC row resolves the single record for the item
            # (1 BPC per item — no selection by runs-per-copy needed).
            self._refresh_bpc_row()

        self._update_derived_info()
        self._rebuild_visual_tree()
        self._calculate_and_show_economy(update_tree=False)