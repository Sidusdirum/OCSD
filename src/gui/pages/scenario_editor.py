from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QFrame,
    QCompleter, QSizePolicy, QMessageBox, QTreeView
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
    get_job_cost,
    set_job_cost,
)
from src.core.bpc_management import (
    create_scenario,
    get_scenario_by_id,
    get_strategy_map_for_scenario,
    set_component_strategy,
    delete_plan
)
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit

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

        # Selected BPC params (ME/runs per copy) - read-only in the form,
        # edited only in the BPC creation dialog.
        self._bpc_data: dict = {}

        # Local strategy (works before save)
        self.local_strategy = {}

        self._is_updating_tree = False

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
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        main_layout.setSpacing(20)

        # 1. Header
        header_layout = QHBoxLayout()
        header_layout.setSpacing(15)
        self.lbl_scenario_name = QLabel("Scenario name:")
        self.lbl_scenario_name.setFixedWidth(110)
        self.input_scenario_name = QLineEdit("New scenario")
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("class", "primary")
        self.btn_save.setFixedWidth(100)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setProperty("class", "danger")
        self.btn_delete.setFixedWidth(100)
        self.btn_delete.setEnabled(False)

        header_layout.addWidget(self.lbl_scenario_name)
        header_layout.addWidget(self.input_scenario_name, stretch=1)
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

        form_layout.addWidget(QLabel("BPC:"), 1, 0)
        self.combo_bpc = QComboBox()
        form_layout.addWidget(self.combo_bpc, 1, 1, 1, 3)

        self.lbl_bpc_hint = QLabel("Select BPC or create new")
        self.lbl_bpc_hint.setStyleSheet("color: #888888; font-style: italic;")
        form_layout.addWidget(self.lbl_bpc_hint, 2, 1, 1, 3)

        ro_style = "background-color: #121218; color: #999999;"

        # Row: Run count (input) + derived items hint
        form_layout.addWidget(QLabel("Run count:"), 3, 0)
        self.input_run_count = QLineEdit("1")
        self.input_run_count.setValidator(QIntValidator(1, 100000, self))
        form_layout.addWidget(self.input_run_count, 3, 1)
        self.input_run_count.textChanged.connect(self._update_derived_info)
        self.input_run_count.textChanged.connect(self._trigger_realtime_update)

        self.lbl_items_hint = QLabel("→ items will be produced: —")
        self.lbl_items_hint.setStyleSheet("color: #888888; font-size: 9pt;")
        form_layout.addWidget(self.lbl_items_hint, 3, 2, 1, 2)

        # Row: Job cost (price of ONE FULL job)
        form_layout.addWidget(QLabel("Job cost:"), 4, 0)
        self.input_cost = QLineEdit("0.00")
        self.input_cost.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        form_layout.addWidget(self.input_cost, 4, 1)
        self.input_cost.textChanged.connect(self._trigger_realtime_update)

        lbl_form_hint = QLabel(
            "Run count = how many times the BPC is launched fully;\n"
            "Job cost = price of ONE full job (all runs of that job)."
        )
        lbl_form_hint.setStyleSheet("color: #666666; font-size: 9pt; font-style: italic;")
        form_layout.addWidget(lbl_form_hint, 4, 2, 1, 2)

        # Row: BPC-derived info (read-only)
        self.lbl_bpc_info = QLabel("")
        self.lbl_bpc_info.setStyleSheet("color: #6a9fb5; font-size: 9pt;")
        form_layout.addWidget(self.lbl_bpc_info, 5, 1, 1, 3)

        main_layout.addLayout(form_layout)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: #2a2a35;")
        main_layout.addWidget(line)

        # 3. Economy block
        self.economy_widget = QFrame()
        self.economy_widget.setObjectName("EconomyWidget")
        self.economy_widget.setVisible(False)

        eco_layout = QVBoxLayout(self.economy_widget)
        eco_layout.setContentsMargins(20, 20, 20, 20)
        eco_layout.setSpacing(10)

        lbl_eco_title = QLabel("\U0001F4B0 Production economy")
        lbl_eco_title.setStyleSheet("font-size: 14pt; font-weight: bold; color: #ffffff;")
        eco_layout.addWidget(lbl_eco_title)

        self.lbl_eco_stats = QLabel("")
        self.lbl_eco_stats.setStyleSheet("font-size: 11pt; color: #dcdcdc;")
        eco_layout.addWidget(self.lbl_eco_stats)

        main_layout.addWidget(self.economy_widget)

        # 4. Materials tree
        self.tree_view = QTreeView()
        self.tree_view.setAlternatingRowColors(True)
        self.tree_view.setEditTriggers(QTreeView.NoEditTriggers)
        self.tree_view.setSelectionMode(QTreeView.SingleSelection)
        self.tree_view.setVisible(False)

        headers = ["Item", "Quantity", "Buy price (ISK)", "Sell price (ISK)", "Produce price (ISK)"]
        self.tree_model = ProductionTreeModel(headers, self)
        self.tree_view.setModel(self.tree_model)

        self.tree_view.setColumnWidth(0, 350)
        self.tree_view.setColumnWidth(1, 100)
        self.tree_view.setColumnWidth(2, 120)
        self.tree_view.setColumnWidth(3, 120)
        self.tree_view.setColumnWidth(4, 120)

        main_layout.addWidget(self.tree_view, stretch=1)

        self.lbl_tree_placeholder = QLabel("Select a product and a BPC to display the tree")
        self.lbl_tree_placeholder.setStyleSheet("color: #888888; font-size: 12pt;")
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
    # Derived volume helpers
    # ==========================================

    def _runs_per_copy(self) -> int:
        """Runs executed by ONE full launch of the selected BPC."""
        return int(self._bpc_data.get('max_runs', 1) or 1)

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

    def _total_items(self) -> int:
        """Derived: run_count * runs_per_copy * product_quantity."""
        return self._parse_run_count() * self._runs_per_copy() * self._product_quantity()

    def _update_derived_info(self):
        """Updates 'items will be produced' and BPC info labels."""
        if self._bpc_data:
            rc = self._parse_run_count()
            items = self._total_items()
            self.lbl_items_hint.setText(f"→ items will be produced: {items:,}")
            self.lbl_bpc_info.setText(
                f"Runs per copy: {self._runs_per_copy()}   |   "
                f"Items per job: {self._runs_per_copy() * self._product_quantity():,}"
            )
        else:
            self.lbl_items_hint.setText("→ items will be produced: —")
            self.lbl_bpc_info.setText("")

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
        _debug(f"product selected: id={self.current_product_id} bp={self.current_bp_typeid}")

        # Load the stored job cost for this item's job
        self.input_cost.setText(f"{get_job_cost(self.current_product_id):.2f}")

        self._load_bpcs_for_product()

    # ==========================================
    # BPC combo
    # ==========================================

    def _apply_bpc_fields(self, bpc: dict | None):
        """Stores the selected BPC params; refreshes derived labels."""
        self._bpc_data = bpc or {}
        self._update_derived_info()

    def _load_bpcs_for_product(self):
        if not self.current_bp_typeid:
            return
        try:
            self.combo_bpc.blockSignals(True)
            self.combo_bpc.clear()
            self.combo_bpc.addItem("Select BPC...", userData=None)

            bpcs = list_user_bpcs_for_bp_with_source(self.current_bp_typeid)
            for b in bpcs:
                source = b.get('source_type', 'copy')
                cost = b.get('base_cost', 0)
                label = f"{b['label']} ({source}, {cost:,.0f} ISK)"
                self.combo_bpc.addItem(label, userData=b)

            self.combo_bpc.addItem("-- Create new BPC --", userData="__new__")
            self.combo_bpc.setCurrentIndex(0)
            self.combo_bpc.blockSignals(False)

            _debug(f"BPCs loaded for bp={self.current_bp_typeid}: {len(bpcs)}")

            if bpcs:
                self.lbl_bpc_hint.setText(f"Found {len(bpcs)} BPC(s). Select one.")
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
            self.lbl_bpc_hint.setText("Select BPC or create new")
            self.current_user_bpc_id = None
            self._apply_bpc_fields(None)
            self.economy_widget.setVisible(False)
            self.tree_view.setVisible(False)
            self.lbl_tree_placeholder.setVisible(True)
            return

        if data == "__new__":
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
            self.lbl_bpc_hint.setText("Existing BPC selected")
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

        # Mirror to DB when the scenario is saved
        if self.current_scenario_id:
            set_component_strategy(self.current_scenario_id, typeid, produce_self=expanded)

        # Recalculate numbers only (tree untouched)
        self._calculate_and_show_economy(update_tree=False)

    def _rebuild_visual_tree(self):
        """Builds the FULL tree for rendering."""
        if not self.current_bp_typeid:
            return

        try:
            run_count = self._parse_run_count()
            runs_per_copy = self._runs_per_copy()
            me = self._bpc_data.get('me_current', 0)

            bp_row = get_blueprint_row(self.current_bp_typeid)
            if not bp_row:
                return

            # Jobs of the root = run_count (the BPC is always run fully)
            tree = build_scenario_tree(
                bp_typeid=self.current_bp_typeid,
                total_product_qty=self._total_items(),
                me=me,
                bpc_max_runs=runs_per_copy,
                strategy_map={},
                depth_limit=6,
                jobs_root_override=run_count,
            )

            self._is_updating_tree = True
            self.tree_model.set_tree_data(tree)
            self._apply_strategy_visual_state(self.local_strategy)
            self._is_updating_tree = False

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

        root_index = self.tree_model.index(0, 0, QModelIndex())
        self.tree_view.setExpanded(root_index, True)
        if self.tree_model.root_node.children:
            root_node = self.tree_model.root_node.children[0]
            traverse(root_node, root_index)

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
            QMessageBox.warning(self, "Error", "Select a BPC from the list.")
            return

        try:
            job_cost = float(self.input_cost.text() or 0.0)
        except ValueError:
            QMessageBox.warning(self, "Error", "Check the Job cost field.")
            return

        run_count = self._parse_run_count()

        try:
            if self.current_scenario_id is None:
                new_id = create_scenario(
                    bp_typeid=self.current_bp_typeid,
                    label=label,
                    run_count=run_count,
                    user_bpc_id=bpc['id'],
                    job_cost_per_job=job_cost,
                )
                self.current_scenario_id = new_id
                self.btn_delete.setEnabled(True)
                self.input_scenario_name.setReadOnly(True)

                # Save local strategy to DB
                for tid, produce in self.local_strategy.items():
                    set_component_strategy(self.current_scenario_id, tid, produce)

                QMessageBox.information(
                    self, "Success",
                    f"Scenario created (ID: {new_id}).\n"
                    f"Will produce {self._total_items():,} items."
                )
            else:
                # Existing scenario: update the item's job cost
                set_job_cost(self.current_product_id, job_cost)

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
            self.input_scenario_name.setText("New scenario")
            self.input_scenario_name.setReadOnly(False)
            self.btn_delete.setEnabled(False)
            self.input_produce.clear()
            self.combo_bpc.clear()
            self.lbl_bpc_hint.setText("Select BPC or create new")
            self.input_run_count.setText("1")
            self.input_cost.setText("0.00")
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
            runs_per_copy = self._runs_per_copy()
            me = self._bpc_data.get('me_current', 0)
            try:
                cost = float(self.input_cost.text() or 0.0)
            except ValueError:
                cost = 0.0
            run_count = self._parse_run_count()
            total_qty = self._total_items()

            bp_row = get_blueprint_row(self.current_bp_typeid)
            if not bp_row:
                return

            if update_tree:
                self._rebuild_visual_tree()

            # Use saved run_count from DB when the scenario is saved
            if self.current_scenario_id:
                scenario_data = get_scenario_by_id(self.current_scenario_id)
                if scenario_data:
                    run_count = scenario_data.get('run_count', run_count)
                    total_qty = scenario_data['total_product_qty']  # derived

            # Build the calc tree using the LOCAL strategy
            calc_tree = build_scenario_tree(
                bp_typeid=self.current_bp_typeid,
                total_product_qty=total_qty,
                me=me,
                bpc_max_runs=runs_per_copy,
                strategy_map=self.local_strategy,  # local strategy wins
                depth_limit=6,
                jobs_root_override=run_count,
            )

            report = calculate_profit(
                tree=calc_tree,
                total_product_qty=total_qty,
                product_typeid=bp_row['product_typeid'],
                scenario_id=self.current_scenario_id,
                price_mode="default",
                job_cost_per_job=cost,   # live override for the ROOT job cost
                user_bpc_id=self._bpc_data.get('id'),
                bpc_max_runs=runs_per_copy,
                is_invention_scenario=False,
            )

            product_name = report.product_name
            profit = report.profit
            margin = report.margin_percent
            color = "#4caf50" if profit >= 0 else "#d94848"

            text = f"""
            <table width='100%' cellspacing='5'>
                <tr>
                    <td><b>Product:</b></td>
                    <td>{product_name} (x{total_qty:,})</td>
                    <td align='right'><b>Revenue:</b></td>
                    <td align='right' style='color: #dcdcdc;'>{report.revenue_net_default:,.0f} ISK</td>
                </tr>
                <tr>
                    <td><b>Jobs:</b></td>
                    <td>{run_count} x {runs_per_copy} runs</td>
                    <td align='right'><b>Materials:</b></td>
                    <td align='right' style='color: #888888;'>{report.cost_materials:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right'><b>BPC cost:</b></td>
                    <td align='right' style='color: #888888;'>{report.cost_bpc:,.0f} ISK</td>
                </tr>
                <tr>
                    <td></td>
                    <td></td>
                    <td align='right'><b>Job costs:</b></td>
                    <td align='right' style='color: #888888;'>{report.cost_jobs:,.0f} ISK</td>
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
        self.input_scenario_name.setReadOnly(True)
        self.input_scenario_name.setText(scenario['label'])

        # Load strategy from DB into local state
        self.local_strategy = get_strategy_map_for_scenario(scenario_id)

        bp_row = get_blueprint_row(scenario['bp_typeid'])
        if bp_row:
            self.current_product_id = bp_row['product_typeid']
            self.current_bp_typeid = scenario['bp_typeid']
            self.input_produce.setText(get_item_name(self.current_product_id))

            # Run count and job cost from the plan / item properties
            self.input_run_count.setText(str(scenario.get('run_count', 1)))
            self.input_cost.setText(f"{scenario['job_cost_per_run']:.2f}")

            self._load_bpcs_for_product()

            if scenario['user_bpc_id']:
                for i in range(self.combo_bpc.count()):
                    data = self.combo_bpc.itemData(i)
                    if isinstance(data, dict) and data['id'] == scenario['user_bpc_id']:
                        self.combo_bpc.setCurrentIndex(i)
                        break

        self._update_derived_info()
        self._rebuild_visual_tree()
        self._calculate_and_show_economy(update_tree=False)