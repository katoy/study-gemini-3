from __future__ import annotations

from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from aircheck.core.config import UI_SCALE_MAX, UI_SCALE_MIN


class SectionHeader(QWidget):
    """macOS-style section heading (14pt bold or 13pt regular) + horizontal separator line."""

    def __init__(
        self,
        text: str,
        *,
        bold: bool = True,
        font_size: int = 14,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base_font_size = font_size
        self._bold = bold
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.label = QLabel(text, self)
        self.label.setObjectName("sectionHeaderBold" if bold else "sectionHeaderRegular")
        layout.addWidget(self.label)

        sep = QFrame(self)
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        sep.setFixedHeight(2)
        sep.setObjectName("macSeparator")
        layout.addWidget(sep)


class ActionBarBox(QFrame):
    """macOS NSBox (Primary, height 36px) container for horizontal action buttons."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("actionBarBox")
        self.setMinimumHeight(36)
        self.bar_layout = QHBoxLayout(self)
        self.bar_layout.setContentsMargins(6, 3, 6, 3)
        self.bar_layout.setSpacing(6)


# ロゴ領域の背景色。黒・濃色の局ロゴがダークモードでも見えるよう、テーマに関係なく白にする
LOGO_BACKGROUND = "#ffffff"


def _px(base: float, scale: float, *, minimum: int = 1) -> int:
    return max(minimum, int(round(base * scale)))


def apply_app_style(app: QApplication, scale: float = 1.0) -> None:
    """macOS AppKit 風のスタイルシートを指定倍率でアプリ全体に適用する。"""
    s = max(UI_SCALE_MIN, min(UI_SCALE_MAX, float(scale)))
    base_font = _px(13, s, minimum=9)
    small_font = _px(11, s, minimum=8)
    header_bold_font = _px(14, s, minimum=10)
    header_reg_font = _px(13, s, minimum=9)
    tab_pad_v = _px(4, s, minimum=2)
    tab_pad_h = _px(14, s, minimum=8)
    hdr_pad_v = _px(3, s, minimum=2)
    hdr_pad_h = _px(6, s, minimum=4)
    action_btn_h = _px(22, s, minimum=16)
    table_btn_h = _px(20, s, minimum=16)
    table_row_h = _px(26, s, minimum=20)

    app.setStyleSheet(
        f"""
        QMainWindow, QDialog {{
            font-family: ".AppleSystemUIFont", "Hiragino Sans", "Helvetica Neue", sans-serif;
            font-size: {base_font}px;
        }}
        QLabel, QPushButton, QLineEdit, QComboBox, QRadioButton, QCheckBox {{
            font-size: {base_font}px;
        }}
        QLabel#sectionHeaderBold {{
            font-size: {header_bold_font}px;
            font-weight: bold;
        }}
        QLabel#sectionHeaderRegular {{
            font-size: {header_reg_font}px;
            font-weight: normal;
        }}
        QTabWidget::pane {{
            border: 1px solid palette(mid);
            border-radius: 4px;
            top: -1px;
        }}
        QTabBar::tab {{
            font-size: {base_font}px;
            padding: {tab_pad_v}px {tab_pad_h}px;
        }}
        QFrame#macSeparator {{
            color: palette(mid);
            background-color: palette(mid);
            border: none;
            max-height: 1px;
        }}
        QFrame#actionBarBox {{
            border: 1px solid palette(mid);
            border-radius: 5px;
            background-color: palette(window);
        }}
        QFrame#stationCard {{
            border: 1px solid palette(mid);
            border-radius: 5px;
            background-color: palette(base);
        }}
        QFrame#stationCard:hover {{
            border: 1px solid palette(highlight);
        }}
        QFrame#stationCard[selected="true"] {{
            border: 2px solid palette(highlight);
            background-color: palette(alternate-base);
        }}
        QHeaderView::section {{
            font-size: {small_font}px;
            padding: {hdr_pad_v}px {hdr_pad_h}px;
        }}
        QTableWidget {{
            font-size: {base_font}px;
            gridline-color: transparent;
        }}
        QTableWidget::item {{
            min-height: {table_row_h}px;
        }}
        QPushButton#actionBarBtn {{
            font-size: {small_font}px;
            padding: 2px {_px(8, s, minimum=4)}px;
            min-height: {action_btn_h}px;
        }}
        QPushButton#tableActionBtn {{
            font-size: {small_font}px;
            padding: 1px {_px(4, s, minimum=2)}px;
            min-height: {table_btn_h}px;
        }}
        """
    )
