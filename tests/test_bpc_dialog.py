"""Тесты диалога BPC (Global-tree-plus, шаг 3): ключевая логика offscreen.

Сид-мир (как test_blueprint_browser + новые предметы):
- 888 ← BP 777 и 778 (manufacturing) — мультипличность;
- 555 ← BP 900 (reaction);
- 666 ← BP 850 (manufacturing) — БЕЗ пользовательской записи (чистое
  создание);
- 999 ← BP 790 (manufacturing) — T2-ПРОДУКТ (инвент-строка 800 → 790);
  гард: не создаётся как запись BPC;
- записи: 777 (bpc, me=5, te=2, runs=10, bpc_cost=100), 900 (reaction,
  runs=20);
- run_costs: 888=123.0 (manufacturing), 555=456.0 (reaction).
"""
import sys
from pathlib import Path

import pytest

qt_widgets = pytest.importorskip("PySide6.QtWidgets",
                                 reason="PySide6 not installed")

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from PySide6.QtWidgets import QApplication

import src.db.db_manager as dbm
from src.gui_flat.dialogs.new_bpc import BpcDialog


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _seed(db, record_777=True):
    from tests.db_helpers import connect_test_db
    conn = connect_test_db(db)
    conn.execute("INSERT INTO sde.item_categories VALUES (6, 'Ships')")
    conn.execute(
        "INSERT INTO sde.item_categories VALUES (9, 'Advanced Components')")
    conn.execute("INSERT INTO sde.item_groups VALUES (100, 6, 'Ships')")
    conn.execute(
        "INSERT INTO sde.item_groups VALUES (200, 9, 'Advanced components')")
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (888, 'Test Product', 'Тест Продукт', 100)")
    conn.execute(
        "INSERT INTO sde.items VALUES (111, 'Test Comp', 'Тест Комп', 200)")
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (555, 'Test Reaction Product', 'Тест Реакт', 200)")
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (666, 'Test New Item', 'Тест Новый', 200)")
    # T2-продукт 999: BP 790 (manufacturing) — продукт инвент-строки 800
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (999, 'Test T2 Product', 'Тест Т2 Продукт', 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (778, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (850, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (790, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (800, 100)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities "
        "VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities "
        "VALUES (778, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities "
        "VALUES (900, 'reaction', 0.0, 0)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities "
        "VALUES (850, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities "
        "VALUES (790, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (778, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (900, 'reaction', 555, 3, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (850, 'manufacturing', 666, 5, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (790, 'manufacturing', 999, 10, NULL)")
    # T1 BP 800 из которого инвентится T2 BP 790
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (800, 'invention', 790, 10, 0.34)")
    conn.commit()
    conn.close()

    if record_777:
        dbm.upsert_blueprint(777, "bpc", me=5, te=2, max_runs=10,
                             bpc_cost=100.0)
    dbm.upsert_blueprint(900, "reaction", max_runs=20)
    dbm.set_run_price(888, 123.0)
    dbm.set_run_price(555, 456.0, activity="reaction")


@pytest.fixture()
def seeded(db):
    _seed(db)
    return db


def test_has_run_price(db):
    assert dbm.has_run_price(888) is False
    dbm.set_run_price(888, 0.0)
    assert dbm.has_run_price(888) is True


def test_resolve_multiplicity_and_reaction(qapp, seeded):
    dialog = BpcDialog(None, mode="create")
    result = dialog._resolve_item_selection(888)
    assert result is None
    assert dialog.bp_typeid == 777  # первый по typeid
    assert dialog.kind == "bpc"
    # мультипличность — неблокирующее предупреждение
    assert not dialog.lbl_warning.isHidden()
    assert "multiple blueprints" in dialog.lbl_warning.text()
    assert dialog.btn_save.isEnabled()

    #reaction-предмет: me/te скрыты, kind определяется активностью
    result = dialog._resolve_item_selection(555)
    assert result is None
    assert dialog.kind == "reaction"
    assert dialog.input_me.isHidden()
    assert dialog.lbl_me.isHidden()


def test_resolve_existing_other_bp_blocks(qapp, db):
    _seed(db, record_777=False)
    # запись на ДРУГОМ BP того же предмета 888
    dbm.upsert_blueprint(778, "bpc", max_runs=5)
    dialog = BpcDialog(None, mode="create")
    result = dialog._resolve_item_selection(888)
    assert result == "existing_record"
    assert not dialog.btn_save.isEnabled()
    assert "already exists" in dialog.lbl_warning.text()


def test_edit_prefill_and_save(qapp, seeded):
    dialog = BpcDialog(None, mode="edit", bp_typeid=777, kind="bpc")
    assert dialog.input_runs.text() == "10"
    assert dialog.input_me.text() == "5"
    assert dialog.input_te.text() == "2"
    assert dialog.input_run_price.text() == "123.00"

    dialog.input_runs.setText("20")
    dialog._on_save()

    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry["max_runs"] == 20
    # существующие значения passing-ом (known issue #6)
    assert entry["bpc_cost"] == 100.0
    assert dialog.result_bp_typeid == 777


def test_reaction_edit_save(qapp, seeded):
    dialog = BpcDialog(None, mode="edit", bp_typeid=900, kind="reaction")
    assert dialog.input_me.isHidden()
    assert dialog.input_run_price.text() == "456.00"

    dialog.input_run_price.setText("500.00")
    dialog._on_save()

    assert dbm.get_run_price(555, activity="reaction") == 500.0
    # runs не изменились (поле предзаполнено 20)
    assert dbm.get_blueprint_entry(900, "reaction")["max_runs"] == 20


def test_create_new_item_no_run_price_row(qapp, seeded):
    # 666 ← BP 850: нет записи, нет строки run_costs
    dialog = BpcDialog(None, mode="create")
    result = dialog._resolve_item_selection(666)
    assert result is None
    assert dialog.bp_typeid == 850
    assert dialog.kind == "bpc"
    # дефолты создания
    assert dialog.input_runs.text() == "1"
    assert dialog.input_me.text() == "0"
    assert dialog.input_run_price.text() == "0.00"

    dialog._on_save()

    entry = dbm.get_blueprint_entry(850, "bpc")
    assert entry is not None
    assert entry["max_runs"] == 1
    # run_price=0 и строки нет → строка НЕ создана («не задано», браузер «—»)
    assert dbm.has_run_price(666) is False


def test_create_bpc_cost_source_market(qapp, seeded):
    # 666 ← BP 850: чистое создание; BPC cost > 0 → source='market'
    dialog = BpcDialog(None, mode="create")
    assert dialog._resolve_item_selection(666) is None
    dialog.input_bpc_cost.setText("500.00")
    dialog._on_save()
    entry = dbm.get_blueprint_entry(850, "bpc")
    assert entry["bpc_cost"] == 500.0
    assert entry["source"] == "market"


def test_create_default_source_copy(qapp, seeded):
    dialog = BpcDialog(None, mode="create")
    assert dialog._resolve_item_selection(666) is None
    dialog._on_save()  # дефолты: bpc_cost 0
    entry = dbm.get_blueprint_entry(850, "bpc")
    assert entry["bpc_cost"] == 0.0
    assert entry["source"] == "copy"


def test_edit_prefill_bpc_cost(qapp, seeded):
    dialog = BpcDialog(None, mode="edit", bp_typeid=777, kind="bpc")
    assert dialog.input_bpc_cost.text() == "100.00"
    dialog.input_bpc_cost.setText("0.00")
    dialog._on_save()
    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry["bpc_cost"] == 0.0
    assert entry["source"] == "copy"


def test_reaction_bpc_cost_hidden(qapp, seeded):
    dialog = BpcDialog(None, mode="edit", bp_typeid=900, kind="reaction")
    assert dialog.input_bpc_cost.isHidden()
    assert dialog.lbl_bpc_cost.isHidden()
    assert dialog.lbl_bpc_cost_hint.isHidden()


def test_resolve_t2_product_blocked(qapp, seeded):
    """T2-гард: T2-продукт не создаётся как запись BPC.

    T2 BPC виртуален (производится инвентом внутри плана), поэтому запись
    на T2-продукт не заводится: резолв блокируется с сообщением.
    """
    assert dbm.get_invention_info_for_t2_product(999) is not None
    dialog = BpcDialog(None, mode="create")
    result = dialog._resolve_item_selection(999)
    assert result == "t2_product"
    assert not dialog.btn_save.isEnabled()
    assert "invention" in dialog.lbl_warning.text()
