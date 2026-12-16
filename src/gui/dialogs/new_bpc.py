"""BPC dialog (create/edit) — native API (Global-tree-plus, step 3).

Режимы:
- create + поиск: поиск предмета по части названия (find_producible_items);
  при выборе резолвится производящий BP (первый по blueprint_typeid —
  концепция «1 БПЦ на предмет»). Блок-сообщение при мультипличности BP
  (find_production_blueprints > 1); если запись на предмет уже существует
  на ДРУГОМ BP — создание блокируется.
- T2-гард: T2-продукты (есть инвент-источник) исключены из поиска
  (find_producible_items) и блокируются при резолве — T2 BPC виртуален,
  производится инвентом внутри плана (16.12.2026).
- create + предвыбор: product_name + bp_typeid переданы (flow
  scenario_editor).
- edit: значения предзаполняются из записи (blueprint + run_costs).
  Delete с проверкой ссылок (find_blueprint_references).

Поля: имя предмета (поиск / read-only), runs (max_runs), run_price, me, te,
BPC cost (цена acquisition копии; у реакций me/te и BPC cost скрыты —
has_me=0). source-вывод: bpc_cost > 0 → 'market', иначе 'copy'.
quantity НЕ выставляется (дефолт 1; passing-ом существующего значения —
upsert затирает необязательные поля дефолтами, known issue #6).
Колонка переименована base_cost → bpc_cost (15.12.2026): это цена
acquisition копии BPC («BPC cost»), а не «base cost».

Сохранение: upsert_blueprint + set_run_price — только если run_price > 0
или строка уже существует (сохраняет семантику «не задано»; браузер
показывает «—»).
"""
import logging

from PySide6.QtCore import Qt, QStringListModel
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QCompleter, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout,
)

from src.core.blueprints import delete_user_blueprint
from src.db.db_manager import (
    find_blueprint_references,
    find_production_blueprints,
    find_producible_items,
    find_record_for_item,
    get_blueprint_entry,
    get_blueprint_row,
    get_invention_info_for_t2_product,
    get_item_name,
    get_run_price,
    has_run_price,
    set_run_price,
    upsert_blueprint,
)
from src.gui.theme import PALETTE

log = logging.getLogger("ocsd.gui.new_bpc")


class BpcDialog(QDialog):
    """Создание/редактирование записи пользовательского чертежа (BPC/reaction)."""

    def __init__(self, parent=None, mode="create", bp_typeid=None,
                 kind="bpc", product_typeid=None, product_name=None):
        super().__init__(parent)
        self.mode = mode
        self.bp_typeid = bp_typeid
        self.kind = kind
        self.product_typeid = product_typeid
        self.product_name = product_name
        self.result_bp_typeid = None
        self._entry = None
        self._warnings = []

        if mode == "edit":
            self._load_edit_context()
        elif bp_typeid is not None:
            self._entry = get_blueprint_entry(bp_typeid, kind)
            if product_typeid is None:
                sde = get_blueprint_row(bp_typeid, self._activity())
                if sde is not None:
                    self.product_typeid = sde["product_typeid"]
                    if product_name is None:
                        self.product_name = get_item_name(self.product_typeid)

        title = "Create BPC" if mode == "create" else "Edit BPC"
        self.setWindowTitle(f"{title}: {self.product_name}"
                            if self.product_name else title)
        self.setModal(True)
        self.setObjectName("NewBPCDialog")  # QSS-идентификатор (main.qss)

        self._setup_ui()
        self._prefill()

    # --- Context ---

    def _activity(self) -> str:
        return "reaction" if self.kind == "reaction" else "manufacturing"

    def _load_edit_context(self) -> None:
        """Edit mode: запись + продукт из БД (единый источник)."""
        entry = get_blueprint_entry(self.bp_typeid, self.kind)
        if entry is None:
            raise ValueError(
                f"No blueprint record {self.bp_typeid} ({self.kind})")
        sde = get_blueprint_row(self.bp_typeid, self._activity())
        if sde is None:
            raise ValueError(
                f"No SDE product for blueprint {self.bp_typeid}")
        self._entry = entry
        self.product_typeid = sde["product_typeid"]
        self.product_name = get_item_name(self.product_typeid)

    # --- UI ---

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        form = QGridLayout()
        form.setSpacing(10)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)

        # Item (поиск в create-режиме без предвыбора, иначе read-only)
        form.addWidget(self._make_label("Item:"), 0, 0)
        self.input_item = QLineEdit()
        if self.mode == "create" and self.bp_typeid is None:
            self.input_item.setPlaceholderText("Type an item name to search...")
            self._setup_item_completer()
        else:
            self.input_item.setReadOnly(True)
            self.input_item.setText(self.product_name or "")
            self.input_item.setStyleSheet(
                f"color: {PALETTE['TextSecondary']};")
        form.addWidget(self.input_item, 0, 1, 1, 3)

        # Блок-предупреждение (мультипличность BP / существующая запись)
        self.lbl_warning = QLabel("")
        self.lbl_warning.setWordWrap(True)
        self.lbl_warning.setVisible(False)
        form.addWidget(self.lbl_warning, 1, 0, 1, 4)

        # Runs / Run price
        form.addWidget(self._make_label("Runs:"), 2, 0)
        self.input_runs = QLineEdit("1")
        self.input_runs.setValidator(QIntValidator(1, 999999, self))
        form.addWidget(self.input_runs, 2, 1)

        form.addWidget(self._make_label("Run price:"), 2, 2)
        self.input_run_price = QLineEdit("0.00")
        self.input_run_price.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        form.addWidget(self.input_run_price, 2, 3)

        # ME / TE (у реакций скрыты)
        self.lbl_me = self._make_label("ME:")
        form.addWidget(self.lbl_me, 3, 0)
        self.input_me = QLineEdit("0")
        self.input_me.setValidator(QIntValidator(0, 20, self))
        form.addWidget(self.input_me, 3, 1)

        self.lbl_te = self._make_label("TE:")
        form.addWidget(self.lbl_te, 3, 2)
        self.input_te = QLineEdit("0")
        self.input_te.setValidator(QIntValidator(0, 20, self))
        form.addWidget(self.input_te, 3, 3)

        # BPC cost (цена acquisition копии; у реакций скрыт)
        self.lbl_bpc_cost = self._make_label("BPC cost:")
        form.addWidget(self.lbl_bpc_cost, 4, 0)
        self.input_bpc_cost = QLineEdit("0.00")
        self.input_bpc_cost.setValidator(QDoubleValidator(0.0, 1e15, 2, self))
        form.addWidget(self.input_bpc_cost, 4, 1)
        self.lbl_bpc_cost_hint = QLabel(
            "Copy acquisition price; > 0 → source 'market'")
        self.lbl_bpc_cost_hint.setProperty("class", "HintText")
        form.addWidget(self.lbl_bpc_cost_hint, 4, 2, 1, 2)

        layout.addLayout(form)

        # Кнопки
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setProperty("class", "danger")
        self.btn_delete.setFixedWidth(100)
        self.btn_delete.clicked.connect(self._on_delete)
        if self.mode == "edit":
            btn_layout.addWidget(self.btn_delete)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setFixedWidth(100)
        self.btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("class", "primary")
        self.btn_save.setFixedWidth(120)
        self.btn_save.clicked.connect(self._on_save)
        btn_layout.addWidget(self.btn_save)

        layout.addLayout(btn_layout)

        self._update_reaction_hidden_fields()

    @staticmethod
    def _make_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return label

    def _setup_item_completer(self):
        self._product_map = {}
        self._completer_model = QStringListModel(self)
        self._completer = QCompleter(self._completer_model, self)
        self._completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchContains)
        self._completer.setMaxVisibleItems(15)
        self.input_item.setCompleter(self._completer)
        self.input_item.textChanged.connect(self._on_item_text_edited)
        self._completer.activated.connect(self._on_item_activated)

    def _on_item_text_edited(self, text: str):
        try:
            if len(text.strip()) < 2:
                self._completer_model.setStringList([])
                return
            items = find_producible_items(text.strip(), limit=15)
            names = [(i['name_ru'] or i['name_en']) for i in items]
            self._product_map = {
                (i['name_ru'] or i['name_en']): i['typeid'] for i in items
            }
            self._completer_model.setStringList(names)
            if names:
                self._completer.complete()
        except Exception as exc:
            log.exception("[bpc-dialog] item search error: %r", exc)

    def _on_item_activated(self, name):
        typeid = self._product_map.get(name)
        if typeid is not None:
            self._resolve_item_selection(typeid)

    # --- Selection logic (тестируемая ядра) ---

    def _resolve_item_selection(self, typeid: int):
        """Резолвит производящий BP для предмета + проверки концепции.

        Возвращает None (ок) или код ошибки (создание заблокировано).
        Предупреждения аккумулируются в _warnings и рендерятся одним
        блоком (иначе одно затирает другое): мультипличность BP —
        неблокирующая; запись на ДРУГОМ BP — блокировка (1 БПЦ на
        предмет); запись на том же BP — инфо (Save обновит); отсутствие
        BP — блокировка.
        """
        self._warnings = []
        try:
            # T2-гард: T2-продукты (есть инвент-источник) не являются
            # кандидатами на запись BPC — T2 BPC виртуален, производится
            # инвентом внутри плана (16.12.2026). Поиск обычно их не
            # показывает (find_producible_items исключает); это защитный
            # гард для прямого пути выбора.
            if get_invention_info_for_t2_product(typeid) is not None:
                self._add_warning(
                    f"{get_item_name(typeid)}: T2 product — produced via "
                    f"invention (virtual T2 BPC); no BPC record is created "
                    f"for it.")
                self._render_warnings(block=True)
                return "t2_product"

            bps = find_production_blueprints(typeid)
            if not bps:
                self._add_warning(
                    f"No production blueprint for item {typeid}.")
                self._render_warnings(block=True)
                return "no_blueprint"

            mfg = [b for b in bps if b["activity"] == "manufacturing"]
            chosen = mfg[0] if mfg else bps[0]
            self.bp_typeid = chosen["blueprint_typeid"]
            self.kind = "reaction" if chosen["activity"] == "reaction" else "bpc"
            self.product_typeid = typeid
            self.product_name = get_item_name(typeid)
            self.input_item.setText(self.product_name)

            if len(bps) > 1:
                ids = ", ".join(str(b["blueprint_typeid"]) for b in bps)
                self._add_warning(
                    f"This item is produced by multiple blueprints ({ids}). "
                    f"Using BP {self.bp_typeid} (first by typeid — "
                    f"1-BPC-per-item rule).")

            existing = find_record_for_item(typeid)
            if existing is not None:
                if existing["bp_typeid"] != self.bp_typeid:
                    self._add_warning(
                        f"A record for this item already exists "
                        f"(BP {existing['bp_typeid']}, {existing['kind']}). "
                        f"1 BPC per item — creation blocked.")
                    self._render_warnings(block=True)
                    return "existing_record"
                # тот же BP — существующую запись обновляем (prefill)
                self._entry = get_blueprint_entry(self.bp_typeid, self.kind)
                self._prefill_values()
                self._add_warning(
                    f"A record for BP {self.bp_typeid} already exists — "
                    f"Save will update it.")
            else:
                self._entry = None
                self._reset_values_to_defaults()
            self._render_warnings(block=False)
            self._update_reaction_hidden_fields()
            return None
        except Exception as exc:
            log.exception("[bpc-dialog] resolve error: %r", exc)
            self._warnings = [f"Error: {exc!r}"]
            self._render_warnings(block=True)
            return "error"

    # --- Prefill / warnings ---

    def _prefill(self):
        if self._entry is not None:
            self._prefill_values()
        else:
            self._reset_values_to_defaults()
        self._update_reaction_hidden_fields()

    def _prefill_values(self):
        entry = self._entry
        self.input_runs.setText(str(entry.get("max_runs", 1)))
        self.input_me.setText(str(entry.get("me", 0)))
        self.input_te.setText(str(entry.get("te", 0)))
        price = get_run_price(self.product_typeid, self._activity())
        self.input_run_price.setText(f"{price:.2f}")
        self.input_bpc_cost.setText(
            f"{(entry.get('bpc_cost', 0.0) or 0.0):.2f}")

    def _reset_values_to_defaults(self):
        self.input_runs.setText("1")
        self.input_me.setText("0")
        self.input_te.setText("0")
        self.input_run_price.setText("0.00")
        self.input_bpc_cost.setText("0.00")

    def _update_reaction_hidden_fields(self):
        is_reaction = self.kind == "reaction"
        for widget in (self.lbl_me, self.input_me, self.lbl_te, self.input_te,
                       self.lbl_bpc_cost, self.input_bpc_cost,
                       self.lbl_bpc_cost_hint):
            widget.setVisible(not is_reaction)

    def _add_warning(self, text: str):
        self._warnings.append(text)

    def _render_warnings(self, block: bool = False):
        if self._warnings:
            self.lbl_warning.setText("\n".join(self._warnings))
            self.lbl_warning.setVisible(True)
            self.lbl_warning.setStyleSheet(
                f"color: {PALETTE['AccentColorOrange']}; font-weight: bold;")
        else:
            self.lbl_warning.setVisible(False)
        self.btn_save.setEnabled(not block)

    # --- Save / Delete ---

    def _on_save(self):
        try:
            if self.bp_typeid is None or self.product_typeid is None:
                QMessageBox.warning(self, "Error", "Select an item first.")
                return
            runs = int(self.input_runs.text() or 0)
            run_price = float(self.input_run_price.text() or 0.0)
            if runs <= 0:
                QMessageBox.warning(self, "Error",
                                    "Runs must be greater than 0.")
                return
            if self.kind == "reaction":
                # у реакций ME/TE не применяются (has_me=0) — храним как есть
                me = int((self._entry or {}).get("me", 0))
                te = int((self._entry or {}).get("te", 0))
            else:
                me = int(self.input_me.text() or 0)
                te = int(self.input_te.text() or 0)

            # 1 БПЦ на предмет: запись на другом BP блокирует создание
            if self.mode == "create":
                existing = find_record_for_item(self.product_typeid)
                if existing is not None and \
                        existing["bp_typeid"] != self.bp_typeid:
                    QMessageBox.warning(
                        self, "Error",
                        f"A record for this item already exists "
                        f"(BP {existing['bp_typeid']}, {existing['kind']}). "
                        f"1 BPC per item.")
                    return

            bpc_cost = float(self.input_bpc_cost.text() or 0.0)
            # source-вывод: куплен на рынке (bpc_cost > 0) vs своя копия
            source = "market" if bpc_cost > 0 else "copy"
            entry = self._entry or {}
            # upsert затирает необязательные поля дефолтами — quantity
            # passing-ом существующего значения (known issue #6);
            # bpc_cost и source — из полей (источник истины)
            upsert_blueprint(
                bp_typeid=self.bp_typeid,
                kind=self.kind,
                me=me,
                te=te,
                max_runs=runs,
                source=source,
                bpc_cost=bpc_cost,
                quantity=entry.get("quantity", 1) or 1,
            )
            # run_price пишем только если задан (>0) или строка уже есть —
            # иначе теряется семантика «не задано» (браузер: «—»)
            if run_price > 0 or has_run_price(self.product_typeid,
                                              self._activity()):
                set_run_price(self.product_typeid, run_price,
                              activity=self._activity())

            self.result_bp_typeid = self.bp_typeid
            log.info(
                "[bpc-dialog] saved: bp=%s kind=%s runs=%s run_price=%s "
                "me=%s te=%s bpc_cost=%s source=%s",
                self.bp_typeid, self.kind, runs, run_price, me, te,
                bpc_cost, source)
            self.accept()
        except Exception as exc:
            log.exception("[bpc-dialog] save error: %r", exc)
            QMessageBox.warning(self, "Error", f"Failed to save: {exc}")

    def _on_delete(self):
        try:
            refs = find_blueprint_references(self.bp_typeid, self.kind)
            if refs["plans"] or refs["inventions"]:
                answer = QMessageBox.question(
                    self, "Delete BPC",
                    f"This blueprint is used by plans {refs['plans']} "
                    f"and invention plans {refs['inventions']}.\n"
                    f"Delete anyway? Those plans will lose the blueprint.",
                    QMessageBox.Yes | QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
                delete_user_blueprint(self.bp_typeid, self.kind, force=True)
            else:
                delete_user_blueprint(self.bp_typeid, self.kind)
            log.info("[bpc-dialog] deleted: bp=%s kind=%s",
                     self.bp_typeid, self.kind)
            self.accept()
        except Exception as exc:
            log.exception("[bpc-dialog] delete error: %r", exc)
            QMessageBox.warning(self, "Error", f"Failed to delete: {exc}")
