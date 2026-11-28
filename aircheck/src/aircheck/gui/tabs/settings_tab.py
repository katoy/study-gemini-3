from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from aircheck import APP_DISPLAY_NAME, __version__
from aircheck.core.config import AppSettings
from aircheck.gui.widgets.mac_controls import SectionHeader
from aircheck.gui.widgets.path_bar import MacPathBar


class SettingsTab(QWidget):
    """タブ 4: 3 セクション構成の設定画面。"""

    settings_saved = Signal(object, str)  # (AppSettings, radiko_password)
    radiko_login_test_requested = Signal(str, str)  # (email, password)

    def __init__(self, settings: AppSettings, radiko_password: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(10)

        # Section 1: ファイル保存場所
        layout.addWidget(SectionHeader("ファイル保存場所", bold=False, font_size=13))

        save_row = QHBoxLayout()
        save_row.setContentsMargins(16, 4, 0, 26)
        save_row.setSpacing(10)

        self.change_dir_btn = QPushButton("変更")
        self.change_dir_btn.setFixedWidth(56)
        self.change_dir_btn.clicked.connect(self._browse_save_dir)
        save_row.addWidget(self.change_dir_btn)

        self.path_bar = MacPathBar(settings.save_dir, self)
        save_row.addWidget(self.path_bar, stretch=1)
        layout.addLayout(save_row)

        # Section 2: バージョン
        layout.addWidget(SectionHeader(f"{APP_DISPLAY_NAME} バージョン", bold=False, font_size=13))

        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(20, 4, 0, 0)
        ver_row.setSpacing(12)

        ver_title = QLabel("現在のバージョン")
        ver_title.setFixedWidth(130)
        ver_row.addWidget(ver_title)

        self.version_label = QLabel(__version__)
        ver_row.addWidget(self.version_label)
        ver_row.addStretch()

        layout.addLayout(ver_row)

        self.version_status_label = QLabel("")
        self.version_status_label.setContentsMargins(22, 0, 0, 28)
        layout.addWidget(self.version_status_label)

        # Section 3: ラジコプレミアムサービス会員設定
        layout.addWidget(SectionHeader("ラジコプレミアムサービス会員設定", bold=False, font_size=13))

        email_row = QHBoxLayout()
        email_row.setContentsMargins(20, 4, 0, 0)
        email_row.setSpacing(12)

        email_lbl = QLabel("登録メールアドレス")
        email_lbl.setFixedWidth(135)
        email_row.addWidget(email_lbl)

        self.email_edit = QLineEdit(settings.radiko_email)
        self.email_edit.setFixedWidth(200)
        email_row.addWidget(self.email_edit)
        email_row.addStretch()

        self.premium_check_btn = QPushButton("設定 ＆ 確認")
        self.premium_check_btn.setFixedWidth(112)
        self.premium_check_btn.clicked.connect(self._on_save_and_test_login)
        email_row.addWidget(self.premium_check_btn)
        layout.addLayout(email_row)

        pwd_row = QHBoxLayout()
        pwd_row.setContentsMargins(20, 2, 0, 0)
        pwd_row.setSpacing(12)

        pwd_lbl = QLabel("パスワード")
        pwd_lbl.setFixedWidth(135)
        pwd_row.addWidget(pwd_lbl)

        self.password_edit = QLineEdit(radiko_password)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setFixedWidth(200)
        pwd_row.addWidget(self.password_edit)
        pwd_row.addStretch()
        layout.addLayout(pwd_row)

        layout.addStretch()

    def set_version_message(self, message: str) -> None:
        self.version_status_label.setText(message)

    def _browse_save_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "保存先選択", self.path_bar.path())
        if not chosen:
            return
        self.path_bar.set_path(chosen)
        self._emit_settings_saved()

    def _build_settings(self) -> AppSettings:
        return AppSettings(
            save_dir=self.path_bar.path().strip(),
            output_format=self._settings.output_format,
            player_backend=self._settings.player_backend,
            radiko_email=self.email_edit.text().strip(),
            ffmpeg_path=self._settings.ffmpeg_path,
            ffplay_path=self._settings.ffplay_path,
            vlc_path=self._settings.vlc_path,
            table_column_widths=dict(self._settings.table_column_widths),
        )

    def _emit_settings_saved(self) -> None:
        updated = self._build_settings()
        self._settings = updated
        self.settings_saved.emit(updated, self.password_edit.text())

    def _on_save_and_test_login(self) -> None:
        self._emit_settings_saved()
        self.radiko_login_test_requested.emit(self.email_edit.text().strip(), self.password_edit.text())

    def show_login_result(self, ok: bool, detail: str = "") -> None:
        if ok:
            QMessageBox.information(
                self,
                "正しい会員設定です。",
                "全国のラジオ局の視聴/録音が可能です。",
            )
        else:
            QMessageBox.warning(
                self,
                "会員設定が正しくありません。",
                detail or "登録メールアドレスとパスワードを再度ご確認ください。",
            )
