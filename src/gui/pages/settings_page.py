"""Settings page: global application settings (app_settings).

Taxes, structure ME bonuses (percent, applied after BPC ME to the root
product) and the global Skills & Implants invention bonus. Everything is
global (one app_settings row) per the current product decision.
"""
import logging

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QMessageBox, QScrollArea, QFrame,
)
from PySide6.QtGui import QDoubleValidator

from src.db.db_manager import get_app_settings, update_app_settings

log = logging.getLogger("ocsd.gui.settings")

MARGIN = 24


class SettingsPage(QWidget):
    """Form for the global application settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self.refresh()

    def _setup_ui(self):
        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        page_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(MARGIN, 20, MARGIN, 20)
        layout.setSpacing(16)

        title = QLabel("Settings")
        title.setProperty("class", "CardTitle")
        layout.addWidget(title)

        form = QGridLayout()
        form.setSpacing(10)
        form.setColumnStretch(1, 1)

        self._row = 0

        def add_row(label_text, attr, tip=None):
            form.addWidget(QLabel(label_text), self._row, 0)
            edit = QLineEdit("0")
            edit.setValidator(QDoubleValidator(0.0, 1e9, 2, self))
            if tip:
                edit.setToolTip(tip)
            form.addWidget(edit, self._row, 1)
            setattr(self, attr, edit)
            self._row += 1

        # Taxes (global, app_settings)
        add_row("Sales tax (%):", "input_sales_tax")
        add_row("Broker fee (%):", "input_broker_fee")

        # Structure ME bonuses (percent; chosen per plan in the editor)
        add_row(
            "Structure ME bonus — T1 ships & modules (%):",
            "input_bonus_t1",
            "Applied to plans whose Structure ME bonus choice is this group.",
        )
        add_row(
            "Structure ME bonus — Upwell / fuel / cap (%):",
            "input_bonus_upwell",
        )
        add_row(
            "Structure ME bonus — T2 ships & components (%):",
            "input_bonus_t2",
        )
        add_row(
            "Structure ME bonus — Drones & Ammo (%):",
            "input_bonus_drones",
        )

        # Invention
        add_row(
            "Skills and Implants invention bonus (%):",
            "input_invention_bonus",
            "Added to the invention base chance before the decryptor "
            "multiplier.",
        )

        btn_save = QPushButton("Save")
        btn_save.setProperty("class", "primary")
        btn_save.setFixedWidth(100)
        btn_save.clicked.connect(self._on_save)
        layout.addLayout(form)
        layout.addWidget(btn_save)
        layout.addStretch(1)

        self.lbl_status = QLabel("")
        self.lbl_status.setProperty("class", "HintText")
        layout.addWidget(self.lbl_status)

    def refresh(self):
        """Reloads values from app_settings (called on page switch)."""
        try:
            s = get_app_settings()
            self.input_sales_tax.setText(
                f"{float(s.get('sales_tax_percent', 0.0)):.2f}")
            self.input_broker_fee.setText(
                f"{float(s.get('broker_fee_percent', 0.0)):.2f}")
            self.input_bonus_t1.setText(
                f"{float(s.get('structure_me_bonus_t1', 0.0)):.2f}")
            self.input_bonus_upwell.setText(
                f"{float(s.get('structure_me_bonus_upwell', 0.0)):.2f}")
            self.input_bonus_t2.setText(
                f"{float(s.get('structure_me_bonus_t2', 0.0)):.2f}")
            self.input_bonus_drones.setText(
                f"{float(s.get('structure_me_bonus_drones', 0.0)):.2f}")
            self.input_invention_bonus.setText(
                f"{float(s.get('skills_implants_invention_bonus', 0.0)):.2f}")
            self.lbl_status.setText("")
        except Exception as exc:  # GUI slots must never die silently
            log.exception("[settings] refresh failed")
            self.lbl_status.setText(f"Load error: {exc!r}")

    @staticmethod
    def _parse(edit):
        try:
            return float(edit.text() or 0.0)
        except ValueError:
            return None

    def _on_save(self):
        try:
            values = {
                "sales_tax_percent": self._parse(self.input_sales_tax),
                "broker_fee_percent": self._parse(self.input_broker_fee),
                "structure_me_bonus_t1": self._parse(self.input_bonus_t1),
                "structure_me_bonus_upwell": self._parse(self.input_bonus_upwell),
                "structure_me_bonus_t2": self._parse(self.input_bonus_t2),
                "structure_me_bonus_drones": self._parse(self.input_bonus_drones),
                "skills_implants_invention_bonus": self._parse(
                    self.input_invention_bonus),
            }
            bad = [k for k, v in values.items() if v is None or v < 0]
            if bad:
                QMessageBox.warning(
                    self, "Error", f"Check the fields: {', '.join(bad)}")
                return
            update_app_settings(**values)
            self.lbl_status.setText("Saved.")
            log.info("[settings] saved: %s", values)
        except Exception as exc:
            log.exception("[settings] save failed")
            QMessageBox.critical(self, "Error", f"Failed to save: {exc}")