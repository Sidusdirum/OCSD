from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QFrame,
    QCompleter, QSizePolicy, QMessageBox, QTreeView, QScrollArea,
    QCheckBox
)
from PySide6.QtCore import Qt, QStringListModel, QTimer, QModelIndex, Signal
from PySide6.QtGui import QDoubleValidator, QIntValidator

from src.gui.dialogs.new_bpc import NewBPCDialog
from src.gui.models.tree_model import ProductionTreeModel
from src.db.db_manager import (
    find_manufacturable_products,
    list_user_bpcs_for_bp_with_source,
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
)
from src.db.market import get_prices_bulk
from src.core.bpc_management import (
    create_scenario,
    get_scenario_by_id,
    get_strategy_map_for_scenario,
    set_component_strategy,
    delete_plan
)
from src.core.blueprints import create_t2_plan_with_invention
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit
from src.core.invention import calculate_invention_cost, derive_plan_volume
from src.gui.theme import PALETTE

MARGIN = 24


def _debug(msg: str):
    """Debug line for the Run console (and later - the debug panel)."""
    print(f"[editor] {msg}", flush=True)


class ScenarioEditorPage(QWidget):

    scenario_deleted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_scenario_id = None
        self.current_product_id = None
        self.current_bp_typeid = None
        self.current_user_bpc_id = None

        # {display_name: (product_typeid, blueprint_typeid)}
        self._product_map = {}

        # Selected BPC params. For T2 products this is the T1 BPC
        # (the invention source); the production BPC is the VIRTUAL T2 BPC
        # derived from the invention result.
        self._bpc_data: dict = {}

        # Local strategy (works before save)
        self.local_strategy = {}

        self._is_updating_tree = False

        # T2 invention state: detected per product; the single BPC combo
        # selects the T1 BPC in T2 mode.
        self._invention: dict | None = None

        # Signature of the parameters the VISUAL tree was built with,
        # used to detect when it must be rebuilt (e.g. run count changed).
        self._tree_sig = None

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
        # The whole page content lives in a scroll area: the right side
        # scrolls as one unit. The app header (black bar) stays put.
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

        # 1. Header
        header_layout = QHBoxLayout()
        header_layout.setSpacing(15)
        self.lbl_scenario_name = QLabel("Scenario name:")
        self.lbl_scenario_name.setFixedWidth(110)
        self.input_scenario_name = QLineEdit("New scenario")
        # Fixed (shorter) width: the row now also hosts the pool checkbox,
        # so the name field no longer stretches - the header width is kept.
        self.input_scenario_name.setFixedWidth(280)
        self.chk_pool = QCheckBox("Include in pool")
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

        # 2. Form
        form_layout = QGridLayout()
        form_layout.setSpacing(10)
        form_layout.setColumnStretch(1, 1)

        form_layout.addWidget(QLabel("Produce:"), 0, 0)
        self.input_produce = QLineEdit()
        self.input_produce.setPlaceholderText("Type at least 2 letters, e.g. Gila")
        form_layout.addWidget(self.input_produce, 0, 1, 1, 3)

        # Single BPC field: T2 products list T1 BPCs here (invention source)
        self.lbl_bpc_field = QLabel("BPC:")
        form_layout.addWidget(self.lbl_bpc_field, 1, 0)
        self.combo_bpc = QComboBox()
        form_layout.addWidget(self.combo_bpc, 1, 1, 1, 3)

        # Structure ME bonus (plan property): percent resolved from settings
        form_layout.addWidget(QLabel("Structure ME bonus:"), 2, 0)
        self.combo_struct_bonus = QComboBox()
        for _key, _label in STRUCTURE_ME_BONUS_OPTIONS:
            self.combo_struct_bonus.addItem(_label, userData=_key)
        self.combo_struct_bonus.setToolTip(
            "Structure ME bonus applied after the BPC ME "
            "to the root product's materials."
        )
        self.combo_struct_bonus.currentIndexChanged.connect(
            self._trigger_realtime_update)
        form_layout.addWidget(self.combo_struct_bonus, 2, 1, 1, 3)

        self.lbl_bpc_hint = QLabel("Select BPC or create new")
        self.lbl_bpc_hint.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_bpc_hint, 3, 1, 1, 3)

        # Row: Runs (input) + derived items hint
        self.lbl_run_count = QLabel("Runs:")
        form_layout.addWidget(self.lbl_run_count, 4, 0)
        self.input_run_count = QLineEdit("1")
        self.input_run_count.setValidator(QIntValidator(1, 100000, self))
        form_layout.addWidget(self.input_run_count, 4, 1)
        self.input_run_count.textChanged.connect(self._update_derived_info)
        self.input_run_count.textChanged.connect(self._trigger_realtime_update)

        self.lbl_items_hint = QLabel("→ items will be produced: —")
        self.lbl_items_hint.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_items_hint, 4, 2, 1, 2)

        # Row: Run price (work cost of ONE run)
        self.lbl_run_price = QLabel("Run price:")
        form_layout.addWidget(self.lbl_run_price, 5, 0)
        self.input_cost = QLineEdit("0.00")
        self.input_cost.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        form_layout.addWidget(self.input_cost, 5, 1)
        self.input_cost.textChanged.connect(self._trigger_realtime_update)

        # Row: Invention job cost (T2 only; price of ONE invention job)
        self.lbl_inv_run_price = QLabel("Invention run price:")
        self.lbl_inv_run_price.setVisible(False)
        form_layout.addWidget(self.lbl_inv_run_price, 6, 0)
        self.input_inv_run_price = QLineEdit("0.00")
        self.input_inv_run_price.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        self.input_inv_run_price.setVisible(False)
        form_layout.addWidget(self.input_inv_run_price, 6, 1)
        self.input_inv_run_price.textChanged.connect(self._trigger_realtime_update)

        self.lbl_form_hint = QLabel(
            "Runs = number of blueprint passes to run;\n"
            "Run price = work cost of ONE run (linear with runs)."
        )
        self.lbl_form_hint.setProperty("class", "HintText")
        form_layout.addWidget(self.lbl_form_hint, 5, 2, 1, 2)

        # Row: BPC-derived info (read-only)
        self.lbl_bpc_info = QLabel("")
        self.lbl_bpc_info.setProperty("class", "InfoText")
        form_layout.addWidget(self.lbl_bpc_info, 7, 1, 1, 3)

        # --- Invention block (T2 products only): decryptor + preview ---
        self.wid_invention = QFrame()
        self.wid_invention.setVisible(False)
        inv_layout = QGridLayout(self.wid_invention)
        inv_layout.setContentsMargins(0, 0, 0, 0)
        inv_layout.setSpacing(10)

        self.lbl_invention_title = QLabel("Invention (T2)")
        self.lbl_invention_title.setProperty("class", "InfoTitle")
        inv_layout.addWidget(self.lbl_invention_title, 0, 0)

        inv_layout.addWidget(QLabel("Decryptor:"), 1, 0)
        self.combo_decryptor = QComboBox()
        inv_layout.addWidget(self.combo_decryptor, 1, 1, 1, 2)
        self.combo_decryptor.currentIndexChanged.connect(self._trigger_realtime_update)

        self.lbl_invention_info = QLabel("")
        self.lbl_invention_info.setProperty("class", "HintText")
        inv_layout.addWidget(self.lbl_invention_info, 2, 1, 1, 2)

        form_layout.addWidget(self.wid_invention, 8, 0, 1, 4)

        main_layout.addLayout(form_layout)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setProperty("class", "Separator")
        main_layout.addWidget(line)

        # 3. Economy block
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
        #    the page scroll area handles scrolling)
        self.tree_view = QTreeView()
        self.tree_view.setAlternatingRowColors(True)
        self.tree_view.setEditTriggers(QTreeView.NoEditTriggers)
        self.tree_view.setSelectionMode(QTreeView.SingleSelection)
        self.tree_view.setVisible(False)
        self.tree_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        headers = ["Item", "Quantity", "Buy price (ISK)", "Sell price (ISK)", "Produce price (ISK)"]
        self.tree_model = ProductionTreeModel(headers, self)
        self.tree_view.setModel(self.tree_model)

        self.tree_view.setColumnWidth(0, 350)
        self.tree_view.setColumnWidth(1, 100)
        self.tree_view.setColumnWidth(2, 120)
        self.tree_view.setColumnWidth(3, 120)
        self.tree_view.setColumnWidth(4, 120)

        main_layout.addWidget(self.tree_view)

        self.lbl_tree_placeholder = QLabel("Select a product and a BPC to display the tree")
        self.lbl_tree_placeholder.setProperty("class", "PlaceholderText")
        self.lbl_tree_placeholder.setAlignment(Qt.AlignCenter)
        self.lbl_tree_placeholder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        main_layout.addWidget(self.lbl_tree_placeholder, stretch=1)

        # 5. Signals
        self.combo_bpc.currentIndexChanged.connect(self._on_bpc_changed)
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
        scrolls everything as one unit."""
        if not self.tree_view.isVisible():
            return
        root = self.tree_model.root_node
        rows = self._count_visible_rows(root)
        row_h = self.tree_view.sizeHintForRow(0) or 30
        header_h = self.tree_view.header().height() or 30
        height = max(rows, 1) * row_h + header_h + 10
        self.tree_view.setFixedHeight(height)

    # ==========================================
    # Invention (T2) volume model
    # ==========================================
    # Run count = full launches of the T1 BPC. Each launch performs
    # T1 max_runs invention attempts. Successful attempts (chance) yield
    # virtual T2 BPCs (floor - conservative). Production volume =
    # T2 BPCs × virtual runs × product_quantity.

    def _current_t1_bp_typeid(self):
        """T1 BPC selected in the single BPC combo (T2 mode), or None."""
        data = self.combo_bpc.currentData()
        return data['bp_typeid'] if isinstance(data, dict) else None

    def _select_t1_bpc(self, t1_runs=None):
        """Selects a T1 BPC in the combo when loading a saved T2 plan:
        best match by runs-per-copy, otherwise the first available T1 BPC.
        Falls back to the placeholder if there are no T1 BPCs."""
        target = None
        fallback = None
        for i in range(self.combo_bpc.count()):
            data = self.combo_bpc.itemData(i)
            if not isinstance(data, dict):
                continue
            if fallback is None:
                fallback = i
            if t1_runs is not None and int(data.get('max_runs', 0) or 0) == int(t1_runs):
                target = i
                break
        if target is None:
            target = fallback
        self.combo_bpc.setCurrentIndex(target if target is not None else 0)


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
            bpc_me=int(self._bpc_data.get('me_current', 0) or 0))

    def _invention_numbers(self):
        """{attempts, chance, t2_bpcs, virtual} or None (not computable)."""
        if not self._invention:
            return None
        vol = self._plan_volume()
        if vol is None:
            return None
        return {
            "attempts": vol.attempts,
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
        sde = get_blueprint_row(self.current_bp_typeid)
        return (sde['product_quantity'] or 1) if sde else 1

    def _parse_run_count(self) -> int:
        try:
            return max(1, int(self.input_run_count.text() or 1))
        except ValueError:
            return 1

    def _update_form_labels(self):
        """Switches field labels between T1 and T2 modes."""
        if self._invention:
            self.lbl_bpc_field.setText("T1 BPC:")
            self.lbl_run_count.setText("Invention runs:")
            self.lbl_run_price.setText("T2 run price:")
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
            self.lbl_inv_run_price.setVisible(False)
            self.input_inv_run_price.setVisible(False)
            self.lbl_form_hint.setText(
                "Runs = number of blueprint passes to run;\n"
                "Run price = work cost of ONE run (linear with runs)."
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
        self.lbl_invention_info.setText(
            f"Chance {nums['chance'] * 100:.1f}%   |   "
            f"Virtual BPC: runs {v.runs}, ME {v.me}, TE {v.te}   |   "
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
        self.wid_invention.setVisible(False)
        self.lbl_invention_info.setText("")

        if not self.current_product_id:
            self._update_form_labels()   # reset labels to T1 mode
            return
        info = get_invention_info_for_t2_product(self.current_product_id)
        if not info:
            self._update_form_labels()   # not an invention product -> T1 mode
            return

        self._invention = info
        self.wid_invention.setVisible(True)

        # T1 product typeid (for the T1 item job cost)
        t1_sde = get_blueprint_row(info['t1_bp_typeid'])
        info['t1_product_typeid'] = t1_sde['product_typeid'] if t1_sde else None

        # Decryptors
        self.combo_decryptor.clear()
        self.combo_decryptor.addItem("None", userData=None)
        for d in list_decryptors():
            self.combo_decryptor.addItem(d['name'], userData=d['typeid'])

        # Default invention job cost: stored job cost of the T1 item
        t1_item = info.get('t1_product_typeid')
        self.input_inv_run_price.setText(
            f"{get_run_price(t1_item):.2f}" if t1_item else "0.00"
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
            products = find_manufacturable_products(text.strip(), limit=15)
            names = [(p['name_ru'] or p['name_en']) for p in products]
            self._product_map = {
                (p['name_ru'] or p['name_en']): (p['typeid'], p['blueprint_typeid'])
                for p in products
            }
            self._completer_model.setStringList(names)
            _debug(f"found {len(names)} products: {names[:5]}")
            # Force the popup open (robust against Qt popup quirks)
            if names:
                self._completer.complete()
        except Exception as exc:
            _debug(f"ERROR in _on_produce_text_edited: {exc!r}")

    def _on_product_activated(self, text):
        _debug(f"product activated: {text!r}, in map: {text in self._product_map}")
        try:
            self._select_product(text)
        except Exception as exc:
            _debug(f"ERROR in _on_product_activated: {exc!r}")

    def _select_product(self, display_name: str):
        """Common product-selection path (completer activation)."""
        if display_name not in self._product_map:
            _debug(f"'{display_name}' not in product map - ignored")
            return
        self.input_produce.setText(display_name)
        self.current_product_id, self.current_bp_typeid = self._product_map[display_name]
        self.local_strategy = {}   # reset strategy for a new product

        # Changing the product "forgets" the loaded plan: Save must create a
        # NEW plan instead of overwriting the one that was open.
        self.current_scenario_id = None
        self.current_user_bpc_id = None
        self._invention = None
        self._tree_sig = None
        self.input_scenario_name.setText("New scenario")
        self.chk_pool.setChecked(False)
        self.btn_delete.setEnabled(False)

        _debug(f"product selected: id={self.current_product_id} bp={self.current_bp_typeid}")

        # Load the stored job cost for this item's job
        self.input_cost.setText(f"{get_run_price(self.current_product_id):.2f}")

        self._detect_invention()
        self._load_bpcs_for_product()

    # ==========================================
    # BPC combo
    # ==========================================

    def _apply_bpc_fields(self, bpc: dict | None):
        """Stores the selected BPC params; refreshes derived labels."""
        self._bpc_data = bpc or {}
        self._update_derived_info()
        self._refresh_invention_info()

    def _load_bpcs_for_product(self):
        """Loads the BPC combo. In T2 mode this lists T1 BPCs (invention
        source); otherwise BPCs of the product's own blueprint."""
        if not self.current_bp_typeid:
            return
        try:
            source_bp = (
                self._invention['t1_bp_typeid'] if self._invention
                else self.current_bp_typeid
            )
            self.combo_bpc.blockSignals(True)
            self.combo_bpc.clear()
            self.combo_bpc.addItem("Select BPC...", userData=None)

            bpcs = list_user_bpcs_for_bp_with_source(source_bp)
            for b in bpcs:
                source = b.get('source_type', 'copy')
                cost = b.get('base_cost', 0)
                label = f"{b['label']} ({source}, {cost:,.0f} ISK)"
                self.combo_bpc.addItem(label, userData=b)

            self.combo_bpc.addItem("-- Create new BPC --", userData="__new__")
            self.combo_bpc.setCurrentIndex(0)
            self.combo_bpc.blockSignals(False)

            _debug(f"BPCs loaded for bp={source_bp}: {len(bpcs)} "
                   f"({'T1/invention' if self._invention else 'own'})")

            if bpcs:
                self.lbl_bpc_hint.setText(
                    f"Found {len(bpcs)} T1 BPC(s) for invention."
                    if self._invention else
                    f"Found {len(bpcs)} BPC(s). Select one."
                )
            else:
                self.lbl_bpc_hint.setText("No BPCs found. Create new?")

            self._apply_bpc_fields(None)
        except Exception as exc:
            self.combo_bpc.blockSignals(False)
            _debug(f"ERROR in _load_bpcs_for_product: {exc!r}")

    def _on_bpc_changed(self, index: int):
        if index < 0:
            return
        data = self.combo_bpc.currentData()

        if data is None:  # "Select BPC..."
            self.lbl_bpc_hint.setText(
                "Select T1 BPC for invention" if self._invention
                else "Select BPC or create new"
            )
            self.current_user_bpc_id = None
            self._apply_bpc_fields(None)
            self.economy_widget.setVisible(False)
            self.tree_view.setVisible(False)
            self.lbl_tree_placeholder.setVisible(True)
            return

        if data == "__new__":
            if self._invention:
                # New T1 BPC (invention source)
                t1_bp = self._invention['t1_bp_typeid']
                t1_sde = get_blueprint_row(t1_bp)
                t1_name = get_item_name(t1_sde['product_typeid']) if t1_sde else ""
                dialog = NewBPCDialog(t1_name, t1_bp, self)
                if dialog.exec():
                    self._load_bpcs_for_product()
                    self.lbl_bpc_hint.setText("T1 BPC saved. Select it in the list.")
                else:
                    self.combo_bpc.blockSignals(True)
                    self.combo_bpc.setCurrentIndex(0)
                    self.combo_bpc.blockSignals(False)
                    self.lbl_bpc_hint.setText("BPC creation cancelled")
                self._trigger_realtime_update()
                return
            if not self.current_bp_typeid:
                self.lbl_bpc_hint.setText("Select a product first!")
                return
            product_name = self.input_produce.text().strip()
            dialog = NewBPCDialog(product_name, self.current_bp_typeid, self)

            if dialog.exec():
                created_id = dialog.result_bpc_id
                self._load_bpcs_for_product()
                for i in range(self.combo_bpc.count()):
                    item_data = self.combo_bpc.itemData(i)
                    if isinstance(item_data, dict) and item_data['id'] == created_id:
                        self.combo_bpc.setCurrentIndex(i)
                        break
                self.lbl_bpc_hint.setText("BPC saved/selected")
            else:
                self.combo_bpc.blockSignals(True)
                self.combo_bpc.setCurrentIndex(0)
                self.combo_bpc.blockSignals(False)
                self.lbl_bpc_hint.setText("BPC creation cancelled")
        elif isinstance(data, dict):
            self.current_user_bpc_id = data['id']
            self._apply_bpc_fields(data)
            self.lbl_bpc_hint.setText(
                "T1 BPC selected (invention source)" if self._invention
                else "Existing BPC selected"
            )
            _debug(f"BPC selected: {data.get('label')}")
            self._rebuild_visual_tree()
            self._calculate_and_show_economy(update_tree=False)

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
            _debug(f"ERROR in timer update: {exc!r}")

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

        # Always update the local strategy
        self.local_strategy[typeid] = expanded

        # Persist collapse state in the model so it survives tree rebuilds
        self.tree_model.update_expanded_state(typeid, expanded)

        # Mirror to DB when the scenario is saved
        if self.current_scenario_id:
            set_component_strategy(self.current_scenario_id, typeid, produce_self=expanded)

        # Resize tree to its visible content, then recalculate
        self._resize_tree_view()
        self._calculate_and_show_economy(update_tree=False)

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
            bp_row = get_blueprint_row(self.current_bp_typeid)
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
                        strategy_map={},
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
                    strategy_map={},
                    depth_limit=6,
                    jobs_root_override=jobs_root,
                    structure_me_bonus=self._structure_bonus_percent(),
                )

            self._is_updating_tree = True
            self.tree_model.set_tree_data(tree)
            self._apply_strategy_visual_state(self.local_strategy)
            self._is_updating_tree = False

            # Remember what we built so the timer can detect staleness
            self._tree_sig = self._tree_signature()
            self._resize_tree_view()

        except Exception as exc:
            self._is_updating_tree = False
            _debug(f"ERROR in _rebuild_visual_tree: {exc!r}")

    def _apply_strategy_visual_state(self, strategy_map):
        """Expands/collapses branches according to the strategy."""
        def traverse(node, parent_index):
            for i, child in enumerate(node.children):
                child_index = self.tree_model.index(i, 0, parent_index)
                typeid = child.data.get("typeid")

                if strategy_map.get(typeid) is False:
                    self.tree_view.setExpanded(child_index, False)
                else:
                    self.tree_view.setExpanded(child_index, True)
                    traverse(child, child_index)

        # Iterate ALL top-level nodes; a collapsed outer branch (= buying it)
        # must survive a reload, so respect the strategy at the top level too.
        for i, top_node in enumerate(self.tree_model.root_node.children):
            top_index = self.tree_model.index(i, 0, QModelIndex())
            typeid = top_node.data.get("typeid")
            if strategy_map.get(typeid) is False:
                self.tree_view.setExpanded(top_index, False)
            else:
                self.tree_view.setExpanded(top_index, True)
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
                "Select T1 BPC in the list." if self._invention
                else "Select a BPC from the list."
            )
            return

        try:
            run_price = float(self.input_cost.text() or 0.0)
        except ValueError:
            QMessageBox.warning(self, "Error", "Check the Run price field.")
            return

        run_count = self._parse_run_count()

        try:
            if self._invention:
                # --- T2 plan with invention block ---
                # Run model: run_count = invention runs (attempts);
                # derive_plan_volume turns them into T2 BPCs.
                t1_bp = self._current_t1_bp_typeid()
                if t1_bp is None:
                    QMessageBox.warning(
                        self, "Error", "Select a T1 BPC first."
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
                    "t1_bpc_runs": int(bpc.get('max_runs', 1) or 1),
                    "t1_invention_run_price": self._parse_inv_run_price(),
                    "t2_manufacturing_run_price": run_price,
                    "datacore_a_typeid": dc_ids[0],
                    "datacore_a_qty": int(materials[dc_ids[0]]),
                    "datacore_b_typeid": dc_ids[1],
                    "datacore_b_qty": int(materials[dc_ids[1]]),
                    "decryptor_typeid": self.combo_decryptor.currentData(),
                    "t2_bp_typeid": inv['t2_bp_typeid'],
                    "t2_product_typeid": self.current_product_id,
                }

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

                # Save local strategy to DB
                for tid, produce in self.local_strategy.items():
                    set_component_strategy(self.current_scenario_id, tid, produce)

                QMessageBox.information(self, "Success", message)

            elif self.current_scenario_id is None:
                new_id = create_scenario(
                    bp_typeid=self.current_bp_typeid,
                    label=label,
                    run_count=run_count,
                    user_bpc_id=bpc['id'],
                    run_price=run_price,
                )
                update_production_plan(
                    new_id,
                    structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                )
                self.current_scenario_id = new_id
                self.btn_delete.setEnabled(True)
                self.input_scenario_name.setReadOnly(False)

                # Save local strategy to DB
                for tid, produce in self.local_strategy.items():
                    set_component_strategy(self.current_scenario_id, tid, produce)

                QMessageBox.information(
                    self, "Success",
                    f"Scenario created (ID: {new_id}).\n"
                    f"Will produce {self._total_items():,} items."
                )
            else:
                # Existing plan: Save must UPDATE, not only create.
                # - job cost is an item property (run_costs);
                # - run_count / label are production_plan fields.
                set_run_price(self.current_product_id, run_price)

                update_production_plan(
                    self.current_scenario_id,
                    run_count=run_count,
                    label=label,
                    structure_me_bonus_key=self.combo_struct_bonus.currentData(),
                )
                # Save local strategy to DB (was missing in this branch)
                for tid, produce in self.local_strategy.items():
                    set_component_strategy(self.current_scenario_id, tid, produce)
                _debug(
                    f"plan #{self.current_scenario_id} updated: "
                    f"run_count={run_count}, run_price={run_price:.2f}"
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
            QMessageBox.warning(self, "Error", str(e))
        except Exception as e:
            _debug(f"ERROR in _on_save_scenario: {e!r}")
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
            self.local_strategy = {}
            self._bpc_data = {}
            self._invention = None
            self._tree_sig = None
            self.input_scenario_name.setText("New scenario")
            self.input_scenario_name.setReadOnly(False)
            self.chk_pool.setChecked(False)
            self.btn_delete.setEnabled(False)
            self.input_produce.clear()
            self.combo_bpc.clear()
            self.combo_decryptor.clear()
            self.wid_invention.setVisible(False)
            self.lbl_bpc_field.setText("BPC:")
            self.lbl_run_count.setText("Runs:")
            self.lbl_run_price.setText("Run price:")
            self.lbl_inv_run_price.setVisible(False)
            self.input_inv_run_price.setVisible(False)
            self.lbl_bpc_hint.setText("Select BPC or create new")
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

            bp_row = get_blueprint_row(self.current_bp_typeid)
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
                    f"<b>Invention:</b> <span style='color: #d94848;'>{err}</span>"
                )
                self.economy_widget.setVisible(True)
                return

            runs_per_copy = vol.runs_per_copy
            me = vol.me
            total_qty = vol.total_items
            jobs_root = vol.jobs_root
            attempts = vol.attempts if vol.is_invention else None

            if total_qty < 1:
                # Invention produced 0 T2 BPCs - nothing to manufacture
                self.lbl_eco_stats.setText(
                    "<b>Invention:</b> <span style='color: #d94848;'>"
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
                strategy_map=self.local_strategy,  # local strategy wins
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
                run_price=cost,   # live override for the ROOT job cost
                user_bpc_id=None if self._invention else self._bpc_data.get('id'),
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
            note_style = "font-size: 8pt; font-style: italic;"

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
                    <td align='right' style='{note_style} color: {tax_green};'>
                        Broker's fee ({broker_pct:g}%):
                    </td>
                    <td align='right' style='{note_style} color: {tax_green};'>
                        -{report.broker_fee_sales_isk:,.0f} ISK
                    </td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right' style='{note_style} color: {tax_green};'>
                        Sales tax ({sales_tax_pct:g}%):
                    </td>
                    <td align='right' style='{note_style} color: {tax_green};'>
                        -{report.sales_tax_isk:,.0f} ISK
                    </td>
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
                    <td align='right' style='{note_style} color: {tax_red};'>
                        Broker's fee ({broker_pct:g}%):
                    </td>
                    <td align='right' style='{note_style} color: {tax_red};'>
                        -{report.broker_fee_purchase_isk:,.0f} ISK
                    </td>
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
                    <td align='right' style='font-size: 14pt;'><b>PROFIT:</b></td>
                    <td align='right' style='font-size: 14pt; font-weight: bold; color: {color};'>
                        {profit:,.0f} ISK ({margin:.1f}%)
                    </td>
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
            _debug(f"ERROR in _calculate_and_show_economy: {exc!r}")


    # ==========================================
    # Loading an existing scenario
    # ==========================================

    def load_scenario(self, scenario_id: int):
        """Loads an existing scenario into the form."""
        scenario = get_scenario_by_id(scenario_id)
        if not scenario:
            return

        self.current_scenario_id = scenario_id
        self.btn_delete.setEnabled(True)
        self.input_scenario_name.setReadOnly(False)
        self.input_scenario_name.setText(scenario['label'])
        self.chk_pool.setChecked(bool(scenario.get('is_active')))

        # Structure ME bonus (plan property)
        bonus_key = scenario.get('structure_me_bonus_key', 'none')
        for i in range(self.combo_struct_bonus.count()):
            if self.combo_struct_bonus.itemData(i) == bonus_key:
                self.combo_struct_bonus.setCurrentIndex(i)
                break

        # Load strategy from DB into local state
        self.local_strategy = get_strategy_map_for_scenario(scenario_id)

        bp_row = get_blueprint_row(scenario['bp_typeid'])
        if bp_row:
            self.current_product_id = bp_row['product_typeid']
            self.current_bp_typeid = scenario['bp_typeid']
            self.input_produce.setText(get_item_name(self.current_product_id))

            # Run count and job cost from the plan / item properties
            self.input_run_count.setText(str(scenario.get('run_count', 1)))
            self.input_cost.setText(f"{scenario['run_price']:.2f}")

            self._detect_invention()
            self._load_bpcs_for_product()

            if self._invention:
                # Restore the invention block saved in plan_invention.
                inv = get_plan_invention(scenario_id)
                if inv:
                    # 1) Decryptor
                    dec = inv.get('decryptor_typeid')
                    if dec is not None:
                        for i in range(self.combo_decryptor.count()):
                            if self.combo_decryptor.itemData(i) == dec:
                                self.combo_decryptor.setCurrentIndex(i)
                                break
                    # 2) Invention job cost + T2 job cost
                    self.input_inv_run_price.setText(
                        f"{inv.get('t1_invention_run_price', 0.0):.2f}"
                    )
                    self.input_cost.setText(
                        f"{inv.get('t2_manufacturing_run_price', 0.0):.2f}"
                    )
                    # 3) T1 BPC (match by runs-per-copy, else first available)
                    self._select_t1_bpc(inv.get('t1_bpc_runs'))
            elif scenario['user_bpc_id']:
                for i in range(self.combo_bpc.count()):
                    data = self.combo_bpc.itemData(i)
                    if isinstance(data, dict) and data['id'] == scenario['user_bpc_id']:
                        self.combo_bpc.setCurrentIndex(i)
                        break

        self._update_derived_info()
        self._rebuild_visual_tree()
        self._calculate_and_show_economy(update_tree=False)