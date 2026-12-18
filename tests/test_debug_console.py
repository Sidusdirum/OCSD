"""Step 8-infra tests: debug console handler plumbing (no real window)."""
import sys
import logging
from pathlib import Path

import pytest

qt_widgets = pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not installed")

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from PySide6.QtWidgets import QApplication
from src.gui_flat.debug_console import DebugConsole, QtLogHandler


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def console(qapp):
    return DebugConsole()


def test_handler_routes_records(console):
    handler = QtLogHandler(console)
    logger = logging.getLogger("ocsd.test.module")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

    logger.info("привет %s", 42)
    logger.warning("предупреждение")

    text = console.text.toPlainText()
    assert "[INF]" in text
    assert "test" in text or "module" in text  # короткое имя логгера
    assert "привет 42" in text
    assert "предупреждение" in text

    logger.removeHandler(handler)


def test_disabled_checkbox_drops_records(console):
    handler = QtLogHandler(console)
    logger = logging.getLogger("ocsd.test.off")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

    console.chk_enabled.setChecked(False)
    logger.error("не должно появиться")
    assert "не должно появиться" not in console.text.toPlainText()

    console.chk_enabled.setChecked(True)
    logger.error("должно появиться")
    assert "должно появиться" in console.text.toPlainText()

    logger.removeHandler(handler)


def test_min_level_filter(console):
    handler = QtLogHandler(console)
    logger = logging.getLogger("ocsd.test.level")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

    console.combo_level.setCurrentText("WARNING")
    logger.info("тихо")
    logger.warning("громко")
    text = console.text.toPlainText()
    assert "тихо" not in text
    assert "громко" in text

    logger.removeHandler(handler)


def test_long_message_truncated(console):
    handler = QtLogHandler(console)
    logger = logging.getLogger("ocsd.test.long")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

    logger.info("x" * 10000)
    text = console.text.toPlainText()
    assert "[truncated]" in text

    logger.removeHandler(handler)