from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from aircheck import APP_DISPLAY_NAME, __version__
from aircheck.core.config import (
    UI_SCALE_OPTIONS,
    AppSettings,
    default_save_dir,
    record_save_dir_history,
)
from aircheck.core.models import SaveTarget
from aircheck.gui.widgets.mac_controls import SectionHeader
from aircheck.gui.widgets.path_bar import MacPathBar
from aircheck.services.gdrive import validate_gdrive_folder_path


def _existing_dialog_start_dir(path_str: str) -> str:
    """フォルダ選択ダイアログの初期位置として存在する最寄りの親ディレクトリを返す。"""
    p = Path(path_str).expanduser()
    for candidate in (p, *p.parents):
        if candidate.is_dir():
            return str(candidate)
    return str(Path.home())  # pragma: no cover


class SettingsTab(QWidget):
    """タブ 4: 3 セクション構成の設定画面。"""

    settings_saved = Signal(object, object)  # (AppSettings, radiko_password | None)
    radiko_login_test_requested = Signal(str, str)  # (email, password)
    gdrive_auth_requested = Signal()
    gdrive_disconnect_requested = Signal()

    def __init__(
        self,
        settings: AppSettings,
        radiko_password: str = "",
        parent: QWidget | None = None,
        gdrive_connected: bool = False,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        # 表示倍率に追従させる固定幅ウィジェットと、倍率 100% 時の基準幅（px）
        self._scaled_widths: list[tuple[QWidget, int]] = []
        self._ui_scale = 1.0
        self._gdrive_connected = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(8)

        # Section 1: ファイル保存場所
        layout.addWidget(SectionHeader("ファイル保存場所", bold=False, font_size=13))

        target_row = QHBoxLayout()
        target_row.setContentsMargins(16, 2, 0, 2)
        target_row.setSpacing(16)

        self.rb_local = QRadioButton("ローカルフォルダ", self)
        self.rb_gdrive = QRadioButton("Google Drive（直接アップロード）", self)
        self.target_group = QButtonGroup(self)
        self.target_group.addButton(self.rb_local)
        self.target_group.addButton(self.rb_gdrive)
        if settings.save_target_enum == SaveTarget.GDRIVE:
            self.rb_gdrive.setChecked(True)
        else:
            self.rb_local.setChecked(True)
        self.rb_local.toggled.connect(self._on_target_toggled)
        target_row.addWidget(self.rb_local)
        target_row.addWidget(self.rb_gdrive)
        target_row.addStretch()
        layout.addLayout(target_row)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(16, 2, 0, 2)
        save_row.setSpacing(10)

        self.change_dir_btn = QPushButton("変更")
        self._set_scaled_width(self.change_dir_btn, 56)
        self.change_dir_btn.clicked.connect(self._browse_save_dir)
        save_row.addWidget(self.change_dir_btn)

        self.path_bar = MacPathBar(settings.save_dir, self)
        save_row.addWidget(self.path_bar, stretch=1)
        layout.addLayout(save_row)

        path_text_row = QHBoxLayout()
        path_text_row.setContentsMargins(16, 0, 0, 2)
        path_text_row.setSpacing(8)

        path_lbl = QLabel("現在のパス")
        self._set_scaled_width(path_lbl, 96)
        path_text_row.addWidget(path_lbl)

        self.save_path_edit = QLineEdit(settings.save_dir, self)
        self.save_path_edit.setReadOnly(True)
        self.save_path_edit.setToolTip(settings.save_dir)
        path_text_row.addWidget(self.save_path_edit, stretch=1)

        self.reset_dir_btn = QPushButton("既定に戻す", self)
        self._set_scaled_width(self.reset_dir_btn, 84)
        self.reset_dir_btn.clicked.connect(self._reset_default_save_dir)
        path_text_row.addWidget(self.reset_dir_btn)
        layout.addLayout(path_text_row)

        history_row = QHBoxLayout()
        history_row.setContentsMargins(16, 0, 0, 6)
        history_row.setSpacing(8)

        history_lbl = QLabel("保存先履歴")
        self._set_scaled_width(history_lbl, 96)
        history_row.addWidget(history_lbl)

        self.save_history_combo = QComboBox(self)
        self.save_history_combo.setMinimumWidth(260)
        self._save_dir_history = list(settings.save_dir_history)
        self._refresh_save_history_combo(settings.save_dir)
        self.save_history_combo.currentIndexChanged.connect(self._on_save_history_selected)
        history_row.addWidget(self.save_history_combo, stretch=1)
        layout.addLayout(history_row)

        # Google Drive 直接アップロード設定（rclone 連携: ボタン 1 回でブラウザログイン）
        self._folder_row = folder_row = QHBoxLayout()
        folder_row.setContentsMargins(16, 2, 0, 0)
        folder_row.setSpacing(8)

        self._folder_lbl = folder_lbl = QLabel("Drive フォルダ")
        self._set_scaled_width(folder_lbl, 96)
        folder_row.addWidget(folder_lbl)

        self.gdrive_folder_edit = QLineEdit(settings.gdrive_folder_name, self)
        self._set_scaled_width(self.gdrive_folder_edit, 180)
        self.gdrive_folder_edit.setPlaceholderText("AirCheck")
        self.gdrive_folder_edit.editingFinished.connect(self._on_gdrive_folder_edited)
        folder_row.addWidget(self.gdrive_folder_edit)

        self.gdrive_auth_btn = QPushButton("Google Drive に接続", self)
        self.gdrive_auth_btn.clicked.connect(self._on_gdrive_auth_clicked)
        folder_row.addWidget(self.gdrive_auth_btn)

        self.gdrive_disconnect_btn = QPushButton("解除", self)
        self._set_scaled_width(self.gdrive_disconnect_btn, 56)
        self.gdrive_disconnect_btn.clicked.connect(self._on_gdrive_disconnect_clicked)
        folder_row.addWidget(self.gdrive_disconnect_btn)

        self.gdrive_status_label = QLabel("", self)
        folder_row.addWidget(self.gdrive_status_label)
        folder_row.addStretch()
        layout.addLayout(folder_row)

        self._keep_row = keep_row = QHBoxLayout()
        keep_row.setContentsMargins(120, 0, 0, 14)
        self.gdrive_keep_local_cb = QCheckBox("アップロード後にローカルの録音ファイルも残す", self)
        self.gdrive_keep_local_cb.setChecked(settings.gdrive_keep_local)
        self.gdrive_keep_local_cb.toggled.connect(lambda _checked: self._emit_settings_saved())
        keep_row.addWidget(self.gdrive_keep_local_cb)
        keep_row.addStretch()
        layout.addLayout(keep_row)

        self.set_gdrive_connected(gdrive_connected)

        # Section 2: 表示
        layout.addWidget(SectionHeader("表示", bold=False, font_size=13))

        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(20, 4, 0, 14)
        scale_row.setSpacing(12)

        scale_lbl = QLabel("表示倍率")
        self._set_scaled_width(scale_lbl, 130)
        scale_row.addWidget(scale_lbl)

        self.ui_scale_combo = QComboBox(self)
        self.ui_scale_combo.setMinimumWidth(140)
        selected_scale_idx = 0
        closest_diff = float("inf")
        for idx, opt in enumerate(UI_SCALE_OPTIONS):
            pct = int(round(opt * 100))
            label = f"{pct}%（標準）" if opt == 1.0 else f"{pct}%"
            self.ui_scale_combo.addItem(label, opt)
            diff = abs(opt - settings.ui_scale)
            if diff < closest_diff:
                closest_diff = diff
                selected_scale_idx = idx
        self.ui_scale_combo.setCurrentIndex(selected_scale_idx)
        self.ui_scale_combo.currentIndexChanged.connect(self._on_ui_scale_changed)
        scale_row.addWidget(self.ui_scale_combo)
        scale_row.addStretch()
        layout.addLayout(scale_row)

        # Section 3: バージョン
        layout.addWidget(SectionHeader(f"{APP_DISPLAY_NAME} バージョン", bold=False, font_size=13))

        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(20, 4, 0, 0)
        ver_row.setSpacing(12)

        ver_title = QLabel("現在のバージョン")
        self._set_scaled_width(ver_title, 130)
        ver_row.addWidget(ver_title)

        self.version_label = QLabel(__version__)
        ver_row.addWidget(self.version_label)
        ver_row.addStretch()

        layout.addLayout(ver_row)

        self.version_status_label = QLabel("")
        self.version_status_label.setContentsMargins(22, 0, 0, 18)
        layout.addWidget(self.version_status_label)

        # Section 3: ラジコプレミアムサービス会員設定
        layout.addWidget(SectionHeader("ラジコプレミアムサービス会員設定", bold=False, font_size=13))

        email_row = QHBoxLayout()
        email_row.setContentsMargins(20, 4, 0, 0)
        email_row.setSpacing(12)

        email_lbl = QLabel("登録メールアドレス")
        self._set_scaled_width(email_lbl, 135)
        email_row.addWidget(email_lbl)

        self.email_edit = QLineEdit(settings.radiko_email)
        self._set_scaled_width(self.email_edit, 200)
        email_row.addWidget(self.email_edit)
        email_row.addStretch()

        self.premium_check_btn = QPushButton("設定 ＆ 確認")
        self._set_scaled_width(self.premium_check_btn, 112)
        self.premium_check_btn.clicked.connect(self._on_save_and_test_login)
        email_row.addWidget(self.premium_check_btn)
        layout.addLayout(email_row)

        pwd_row = QHBoxLayout()
        pwd_row.setContentsMargins(20, 2, 0, 0)
        pwd_row.setSpacing(12)

        pwd_lbl = QLabel("パスワード")
        self._set_scaled_width(pwd_lbl, 135)
        pwd_row.addWidget(pwd_lbl)

        self.password_edit = QLineEdit(radiko_password)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._set_scaled_width(self.password_edit, 200)
        pwd_row.addWidget(self.password_edit)
        pwd_row.addStretch()
        layout.addLayout(pwd_row)

        layout.addStretch()

    def _set_scaled_width(self, widget: QWidget, base: int) -> None:
        """倍率 100% 時の基準幅で固定幅を設定し、表示倍率変更時の再計算対象に登録する。"""
        self._scaled_widths.append((widget, base))
        widget.setFixedWidth(base)

    def set_ui_scale(self, scale: float) -> None:
        """表示倍率に合わせて固定幅・パスバー・接続状態の文字を更新し、拡大した文字の見切れを防ぐ。

        ボタンの左右余白は倍率によらず一定のため、固定幅は 100% 未満でも基準幅より縮めない。

        Args:
            scale: 表示倍率（1.0 が 100%）。
        """
        self._ui_scale = float(scale)
        self.path_bar.set_ui_scale(scale)
        self.set_gdrive_connected(self._gdrive_connected)
        factor = max(1.0, self._ui_scale)
        for widget, base in self._scaled_widths:
            widget.setFixedWidth(int(round(base * factor)))
        # チェックボックスの字下げを「Drive フォルダ」ラベルの右端（入力欄の左端）に揃える
        indent = (
            self._folder_row.contentsMargins().left()
            + self._folder_lbl.maximumWidth()
            + self._folder_row.spacing()
        )
        margins = self._keep_row.contentsMargins()
        self._keep_row.setContentsMargins(indent, margins.top(), margins.right(), margins.bottom())

    def set_version_message(self, message: str) -> None:
        self.version_status_label.setText(message)

    def set_gdrive_connected(self, connected: bool) -> None:
        self._gdrive_connected = connected
        font_px = int(round(12 * self._ui_scale))
        if connected:
            self.gdrive_status_label.setText("接続済み")
            self.gdrive_status_label.setStyleSheet(f"color: #2e7d32; font-size: {font_px}px;")
        else:
            self.gdrive_status_label.setText("未接続")
            self.gdrive_status_label.setStyleSheet(f"color: palette(mid); font-size: {font_px}px;")
        self.gdrive_disconnect_btn.setEnabled(connected)

    def _on_target_toggled(self, _checked: bool) -> None:
        self._emit_settings_saved()

    def _on_ui_scale_changed(self, _index: int) -> None:
        self._emit_settings_saved()

    def selected_ui_scale(self) -> float:
        val = self.ui_scale_combo.currentData()
        return float(val) if isinstance(val, (int, float)) else 1.0

    def _refresh_save_history_combo(self, current_path: str) -> None:
        default_dir = str(default_save_dir())
        entries = list(self._save_dir_history)
        if default_dir not in entries:
            entries.append(default_dir)

        self.save_history_combo.blockSignals(True)
        self.save_history_combo.clear()
        selected_idx = 0
        for idx, path_str in enumerate(entries):
            label = f"{path_str}（デフォルト）" if path_str == default_dir else path_str
            self.save_history_combo.addItem(label, path_str)
            if path_str == current_path:
                selected_idx = idx
        self.save_history_combo.setCurrentIndex(selected_idx)
        self.save_history_combo.blockSignals(False)

    def _apply_save_dir(self, new_dir: str) -> None:
        cleaned = new_dir.strip()
        if not cleaned:
            return
        self._save_dir_history = record_save_dir_history(self._save_dir_history, cleaned)
        self.path_bar.set_path(cleaned)
        self.save_path_edit.setText(cleaned)
        self.save_path_edit.setToolTip(cleaned)
        self._refresh_save_history_combo(cleaned)
        self._emit_settings_saved()

    def _on_save_history_selected(self, index: int) -> None:
        chosen = self.save_history_combo.itemData(index)
        if isinstance(chosen, str) and chosen and chosen != self.path_bar.path():
            self._apply_save_dir(chosen)

    def _reset_default_save_dir(self) -> None:
        self._apply_save_dir(str(default_save_dir()))

    def _browse_save_dir(self) -> None:
        start_dir = _existing_dialog_start_dir(self.path_bar.path())
        chosen = QFileDialog.getExistingDirectory(self, "保存先選択", start_dir)
        if not chosen:
            return
        self._apply_save_dir(chosen)

    def _on_gdrive_folder_edited(self) -> None:
        raw = self.gdrive_folder_edit.text().strip()
        try:
            valid = validate_gdrive_folder_path(raw)
        except ValueError as exc:
            QMessageBox.warning(self, "フォルダ名が不正です", str(exc))
            self.gdrive_folder_edit.setText(self._settings.gdrive_folder_name or "AirCheck")
            return
        if valid != raw:
            self.gdrive_folder_edit.setText(valid)
        self._emit_settings_saved()

    def _on_gdrive_auth_clicked(self) -> None:
        self._on_gdrive_folder_edited()
        self.gdrive_auth_btn.setEnabled(False)
        self.gdrive_auth_requested.emit()

    def _on_gdrive_disconnect_clicked(self) -> None:
        self.gdrive_disconnect_requested.emit()

    def show_gdrive_auth_result(self, ok: bool, detail: str = "") -> None:
        self.gdrive_auth_btn.setEnabled(True)
        self.set_gdrive_connected(ok)
        if ok:
            QMessageBox.information(
                self,
                "Google Drive に接続しました",
                "録音完了後、指定した Google Drive フォルダへ自動的にアップロードされます。",
            )
        else:
            QMessageBox.warning(
                self,
                "Google Drive に接続できませんでした",
                detail or "Google Drive へのログインを完了できませんでした。",
            )

    def _build_settings(self) -> AppSettings:
        target = SaveTarget.GDRIVE.value if self.rb_gdrive.isChecked() else SaveTarget.LOCAL.value
        raw_folder = self.gdrive_folder_edit.text().strip() or "AirCheck"
        try:
            folder_name = validate_gdrive_folder_path(raw_folder)
        except ValueError:
            folder_name = self._settings.gdrive_folder_name or "AirCheck"
        return AppSettings(
            save_dir=self.path_bar.path().strip(),
            save_dir_history=list(self._save_dir_history),
            save_target=target,
            gdrive_folder_name=folder_name,
            gdrive_keep_local=self.gdrive_keep_local_cb.isChecked(),
            output_format=self._settings.output_format,
            player_backend=self._settings.player_backend,
            ui_scale=self.selected_ui_scale(),
            radiko_email=self.email_edit.text().strip(),
            ffmpeg_path=self._settings.ffmpeg_path,
            ffplay_path=self._settings.ffplay_path,
            vlc_path=self._settings.vlc_path,
            rclone_path=self._settings.rclone_path,
            table_column_widths=dict(self._settings.table_column_widths),
        )

    def _emit_settings_saved(self, *, include_password: bool = False) -> None:
        updated = self._build_settings()
        self._settings = updated
        pwd: str | None = self.password_edit.text() if include_password else None
        self.settings_saved.emit(updated, pwd)

    def _on_save_and_test_login(self) -> None:
        self.premium_check_btn.setEnabled(False)
        self._emit_settings_saved(include_password=True)
        self.radiko_login_test_requested.emit(self.email_edit.text().strip(), self.password_edit.text())

    def show_login_result(self, ok: bool, detail: str = "") -> None:
        self.premium_check_btn.setEnabled(True)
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
