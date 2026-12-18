"""Юнит-тесты отображенной логики ProductionTreeModel (offscreen).

Сводка BPC для произведённых компонентов с записью: раны (джобы × ранов
за джоб), ME/TE копии, цена рана. Проверка условий показа (produced /
has_own_bp / has_bpc_record). QApplication не требуется (статический
хелпер + импорт QColor).
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.gui_flat.models.tree_model import ProductionTreeModel, _format_isd


def test_format_isd():
    """Цены — до сотых, даже если 00 (запрос 18.12.2026)."""
    assert _format_isd(1234.5) == "1,234.50"
    assert _format_isd(0) == "0.00"
    assert _format_isd(1234567) == "1,234,567.00"
    assert _format_isd(None) == ""
    assert _format_isd("x") == ""


def _node(**over):
    data = {
        "name": "Comp", "produce": True, "has_own_bp": True,
        "has_bpc_record": True, "jobs_needed": 3, "actual_runs": 60,
        "max_runs": 20, "me": 5, "te": 20, "run_price": 50000.0,
        "qty": 600, "children": [],
    }
    data.update(over)
    return data


def test_bpc_summary_format():
    # сводка для узла с записью BPC (раскрытие не важно — 18.12.2026)
    summary = ProductionTreeModel._bpc_summary(_node())
    assert summary == ("60 runs = 3 jobs × 20; ME 5, TE 20; "
                       "50,000 ISK/run")


def test_bpc_summary_zero_run_price():
    summary = ProductionTreeModel._bpc_summary(_node(run_price=0.0))
    assert summary.endswith("0 ISK/run")


def test_bpc_summary_conditions():
    # сводка НЕ зависит от раскрытия ветки (18.12.2026): производимый
    # компонент со сводкой и в свёрнутом виде (синий + сводка)
    assert ProductionTreeModel._bpc_summary(_node()) is not None
    # нет своего BP (реакция / закупной лист) — сводки нет
    assert ProductionTreeModel._bpc_summary(
        _node(has_own_bp=False)) is None
    # нет записи BPC в базе — сводки нет
    assert ProductionTreeModel._bpc_summary(
        _node(has_bpc_record=False)) is None
    # поля отсутствуют (дефолтные узлы) — сводки нет
    assert ProductionTreeModel._bpc_summary({}) is None


def test_bpc_summary_reaction():
    """Сводка реакции: раны + цена рана (ME/TE у реакций нет)."""
    rxn = {
        "produce": True, "activity": "reaction", "has_bpc_record": True,
        "actual_runs": 5, "jobs_needed": 5, "run_price": 12.0,
    }
    assert ProductionTreeModel._bpc_summary(rxn) == "5 runs; 12 ISK/run"
    # нет записи реакции — сводки нет
    assert ProductionTreeModel._bpc_summary(
        {**rxn, "has_bpc_record": False}) is None