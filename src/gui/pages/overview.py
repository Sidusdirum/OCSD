"""Overview page: saved plans list + production pool report (Roadmap Step 4).

Top: aggregate_active_plans() -> PoolReport for every plan with is_active=1
     (sums, purchases, inventions, jobs).
Bottom: all saved plans grouped by product (click a name to open the editor).

The aggregation is a heavy call (builds a tree + fetches market prices per
plan), so it runs only in refresh_data() - never in a live-calc path.
"""
import logging

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QFrame, QScrollArea
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor

from src.core.bpc_management import group_scenarios_by_product
from src.core.aggregate import aggregate_active_plans
from src.db.db_manager import get_item_name
from src.gui.theme import PALETTE

log = logging.getLogger("ocsd.gui.overview")

# --- palette (kept in sync with the rest of the app) ---
_CARD_BG = "#1e1e24"
_CARD_BORDER = "#2a2a35"
_ROW_BG = "#121218"
_MUTED = "#888888"
_SUBTLE = "#aaaaaa"
_POS = "#3fb950"   # profit >= 0
_NEG = "#f85149"   # profit < 0


def _isk(value: float) -> str:
    """Formats an ISK amount with thousand separators."""
    return f"{value:,.2f} ISK"


class OverviewPage(QWidget):
    scenario_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self.refresh_data()

    # ==========================================
    # UI scaffolding
    # ==========================================

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(20)

        header = QLabel("📊 Овервью производства")
        header.setStyleSheet("font-size: 18pt; font-weight: bold; color: #ffffff;")
        layout.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background-color: transparent; }")

        self.scroll_content = QWidget()
        self.scroll_content.setStyleSheet("background-color: transparent;")
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_layout.setSpacing(15)
        self.scroll_layout.addStretch()

        scroll.setWidget(self.scroll_content)
        layout.addWidget(scroll, stretch=1)

    def _add(self, widget):
        """Inserts a widget just before the trailing stretch."""
        self.scroll_layout.insertWidget(self.scroll_layout.count() - 1, widget)

    def _make_card(self, title: str):
        """Returns (card, layout) for a titled card block."""
        card = QFrame()
        card.setObjectName("ProductCard")
        card.setStyleSheet(f"""
            #ProductCard {{
                background-color: {_CARD_BG};
                border: 1px solid {_CARD_BORDER};
                border-radius: 6px;
            }}
        """)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(15, 15, 15, 15)
        card_layout.setSpacing(10)

        lbl = QLabel(title)
        lbl.setStyleSheet(
            "font-size: 14pt; font-weight: bold; color: #ffffff; "
            "background: transparent;"
        )
        card_layout.addWidget(lbl)
        return card, card_layout

    @staticmethod
    def _val(text: str, color: str = "#ffffff", bold: bool = False, size: int = 10) -> QLabel:
        lbl = QLabel(str(text))
        weight = "bold" if bold else "normal"
        lbl.setStyleSheet(
            f"color: {color}; font-size: {size}pt; font-weight: {weight}; "
            "background: transparent;"
        )
        return lbl

    # ==========================================
    # Data refresh
    # ==========================================

    def refresh_data(self):
        """Loads data from the DB and redraws the page."""
        # Clear old widgets (keep the trailing stretch)
        while self.scroll_layout.count() > 1:
            item = self.scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # --- 1. Pool report (heavy: tree build + prices per active plan) ---
        pool = None
        try:
            pool = aggregate_active_plans()
            log.info("pool report built: %d active plan(s)", pool.plans_count)
        except Exception as exc:  # noqa: BLE001 - never let Overview crash
            log.exception("pool aggregation failed")
            warn = QLabel(f"⚠️ Не удалось собрать пул: {exc}")
            warn.setStyleSheet(
                "color: #f85149; font-size: 11pt; background: transparent;"
            )
            self._add(warn)

        # --- 2. Pool sections ---
        if pool is not None and pool.plans_count > 0:
            self._add(self._pool_summary_card(pool))
            if pool.purchases:
                self._add(self._purchases_card(pool))
            if pool.inventions:
                self._add(self._inventions_card(pool))
            if pool.jobs:
                self._add(self._jobs_card(pool))

        # --- 3. All saved plans grouped by product ---
        groups = group_scenarios_by_product()

        if not groups:
            lbl = QLabel("У вас пока нет сохранённых сценариев.")
            lbl.setStyleSheet("color: #888888; font-size: 12pt;")
            lbl.setAlignment(Qt.AlignCenter)
            self._add(lbl)
            return

        for product_id, scenarios in groups.items():
            self._add(self._product_card(product_id, scenarios, pool))

    # ==========================================
    # Pool: summary
    # ==========================================

    def _pool_summary_card(self, pool):
        card, card_layout = self._make_card(
            f"🏭 Пул производства — {pool.plans_count} план(ов)"
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(30)
        grid.setVerticalSpacing(6)

        rows = [
            ("Net revenue", _isk(pool.revenue_net), None),
            ("Total cost", _isk(pool.cost_total), None),
            ("Profit", _isk(pool.profit), _POS if pool.profit >= 0 else _NEG),
            ("Margin", f"{pool.margin_percent:.1f}%", _POS if pool.profit >= 0 else _NEG),
        ]
        for r, (key, value, color) in enumerate(rows):
            grid.addWidget(self._val(key, _MUTED), r, 0)
            grid.addWidget(
                self._val(value, color or "#ffffff", bold=True, size=11), r, 1
            )
        grid.setColumnStretch(2, 1)
        card_layout.addLayout(grid)
        return card

    # ==========================================
    # Pool: purchases
    # ==========================================

    def _purchases_card(self, pool):
        card, card_layout = self._make_card("🛒 Закупки (пул)")

        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(6)

        for c, title in enumerate(("Item", "Qty", "Avg price", "Total")):
            grid.addWidget(self._val(title, _SUBTLE, size=9), 0, c)

        ordered = sorted(pool.purchases.values(), key=lambda p: -p.total_cost)
        for r, p in enumerate(ordered, start=1):
            grid.addWidget(self._val(p.name), r, 0)
            grid.addWidget(self._val(f"{p.qty:,}"), r, 1)
            grid.addWidget(self._val(f"{p.avg_price:,.2f}"), r, 2)
            grid.addWidget(self._val(f"{p.total_cost:,.2f}"), r, 3)

        grid.setColumnStretch(0, 1)
        card_layout.addLayout(grid)
        return card

    # ==========================================
    # Pool: inventions
    # ==========================================

    def _inventions_card(self, pool):
        card, card_layout = self._make_card("🧪 Инвент (пул)")

        for inv in pool.inventions.values():
            bp_name = (
                get_item_name(inv.t2_bp_typeid)
                if inv.t2_bp_typeid
                else "Unknown BP"
            )
            head = QLabel(
                f"{bp_name} — attempts: {inv.attempts:,} | "
                f"expected: {_isk(inv.expected_cost)}"
            )
            head.setStyleSheet(
                "color: #ffffff; font-size: 10pt; background: transparent;"
            )
            card_layout.addWidget(head)

            if inv.datacores:
                parts = [
                    f"{get_item_name(tid)} × {qty:,}"
                    for tid, qty in inv.datacores.items()
                ]
                dc = QLabel("datacores: " + ", ".join(parts))
                dc.setStyleSheet(
                    f"color: {_MUTED}; font-size: 9pt; background: transparent;"
                )
                card_layout.addWidget(dc)
        return card

    # ==========================================
    # Pool: jobs
    # ==========================================

    def _jobs_card(self, pool):
        card, card_layout = self._make_card("⚙️ Работы (пул)")

        grid = QGridLayout()
        grid.setHorizontalSpacing(30)
        grid.setVerticalSpacing(6)
        grid.addWidget(self._val("Activity", _SUBTLE, size=9), 0, 0)
        grid.addWidget(self._val("Runs", _SUBTLE, size=9), 0, 1)
        grid.addWidget(self._val("Cost", _SUBTLE, size=9), 0, 2)

        for r, (activity, group) in enumerate(pool.jobs.items(), start=1):
            grid.addWidget(self._val(activity), r, 0)
            grid.addWidget(self._val(f"{group.runs:,}"), r, 1)
            grid.addWidget(self._val(f"{group.cost:,.2f}"), r, 2)

        grid.setColumnStretch(3, 1)
        card_layout.addLayout(grid)
        return card

    # ==========================================
    # Saved plans (grouped by product)
    # ==========================================

    def _product_card(self, product_id, scenarios, pool):
        product_name = scenarios[0].get('product_name') or get_item_name(product_id)

        card, card_layout = self._make_card(f"📦 {product_name}")

        for s in scenarios:
            card_layout.addWidget(self._scenario_row(s, pool))
        return card

    def _scenario_row(self, s, pool):
        scen_row = QFrame()
        scen_row.setStyleSheet(f"""
            QFrame {{
                background-color: {_ROW_BG};
                border-radius: 4px;
            }}
        """)
        row_layout = QHBoxLayout(scen_row)
        row_layout.setContentsMargins(10, 8, 10, 8)

        status = s['status']
        is_active = "✅" if s['is_active'] else "  "
        type_str = "Инвент" if s['is_invention_scenario'] else "BPC"

        # Clickable scenario name -> open in editor
        lbl_name = QLabel(s['label'])
        color_normal = PALETTE["AccentColorBlueLight"]
        color_hover = PALETTE["AccentColorBlue"]
        lbl_name.setStyleSheet(f"""
            QLabel {{
                color: {color_normal};
                font-weight: bold;
                font-size: 11pt;
                background: transparent;
            }}
            QLabel:hover {{
                color: {color_hover};
            }}
        """)
        lbl_name.setCursor(QCursor(Qt.PointingHandCursor))
        lbl_name.mousePressEvent = (
            lambda event, sid=s['id']: self.scenario_selected.emit(sid)
        )

        # Per-plan profit from the pool report (only for active plans)
        profit_str = ""
        if pool is not None:
            report = pool.reports.get(s['id'])
            if report is not None:
                color = _POS if report.profit >= 0 else _NEG
                profit_str = f" | Profit: {_isk(report.profit)}"

        info_text = (
            f"{is_active} | Status: {status} | ME: {s['me']}% | "
            f"Qty: {s['total_product_qty']} | "
            f"BPC Runs: {s['bpc_max_runs']} | "
            f"Type: {type_str}{profit_str}"
        )
        lbl_info = QLabel(info_text)
        lbl_info.setStyleSheet(
            "color: #888888; font-size: 10pt; background: transparent;"
        )

        row_layout.addWidget(lbl_name)
        row_layout.addWidget(lbl_info, stretch=1)
        return scen_row