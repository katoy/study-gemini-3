"""UI Theme and Style management decoupled from main logic."""

from __future__ import annotations

import logging
from typing import Any

from .. import config
from .toolkit import tk, ttk
from .ui_settings import UiSettingsModel

logger = logging.getLogger(__name__)


class ThemeManager:
    """Manages UI themes, colors, and fonts."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.style = ttk.Style(root)
        self.settings = config.load_ui_settings()
        # テーマと文字サイズの状態はここだけで持つ (G9)
        self.ui_settings = UiSettingsModel.from_settings(self.settings)

        self.palette = self._get_palette(self.ui_settings.theme)
        self.font_profile = self._get_font_profile(self.ui_settings.font_size)

    def save_settings(self, search_history: list[str]):
        """表示中のテーマと文字サイズを、検索履歴と一緒に保存する。"""
        theme = self.ui_settings.theme
        font_size = self.ui_settings.font_size
        self.palette = self._get_palette(theme)

        config.save_ui_settings(theme, font_size, search_history)
        self.settings = {
            **self.settings,
            "theme": theme,
            "font_size_pt": font_size,
            "program_search_history": search_history,
        }
        self.ui_settings.mark_saved()

    def save_search_history(self, search_history: list[str]):
        """検索履歴を保存する。保存していない表示設定は書き込まない (G8)。"""
        theme, font_size = self.ui_settings.persisted_values()
        config.save_ui_settings(theme, font_size, search_history)
        self.settings["program_search_history"] = list(search_history)

    def save_favorite_programs(self, favorites: list[str]) -> None:
        """お気に入り番組キー一覧を永続化する。"""
        config.save_favorite_programs(favorites)
        self.settings["favorite_programs"] = list(favorites)

    def apply_theme(self):
        """表示中のテーマと文字サイズの配色と文字を、ttk.Style とメインウィンドウに適用する。"""
        self.palette = self._get_palette(self.ui_settings.theme)
        self.font_profile = self._get_font_profile(self.ui_settings.font_size)

        p = self.palette
        f = self.font_profile

        self.root.configure(background=p["bg"])
        self.style.theme_use("clam")
        # フォーカス枠は既定の黒だと暗いテーマで見えないため、本文色で描く (アクセシビリティレビュー B6)
        self.style.configure(
            ".",
            background=p["bg"],
            foreground=p["text"],
            font=f["ui_base"],
            focuscolor=p["text"],
        )
        self.style.configure("TFrame", background=p["bg"])
        self.style.configure(
            "TLabel", background=p["bg"], foreground=p["text"], font=f["ui_base"]
        )

        self._configure_cards(p, f)
        self._configure_treeviews(p, f)
        self._configure_buttons(p, f)
        self._configure_inputs(p, f)
        self._configure_labels(p, f)
        self._configure_progressbars(p, f)

    def _get_palette(self, theme_name: str) -> dict[str, str]:
        # 選択行は行の背景と 3:1 以上の差を付け、矢印キーで動いた位置が見えるようにする (アクセシビリティレビュー A2)
        # input_border は入力欄の枠。背景と 3:1 以上の差を付ける (C4)
        if theme_name == "high_contrast":
            # 黒地に白文字。選択は Windows のハイコントラストに近い水色、操作部品は黄色 (C6)
            return {
                "bg": "#000000",
                "surface": "#000000",
                "surface_alt": "#000000",
                "text": "#FFFFFF",
                "text_sub": "#E6E6E6",
                "primary": "#FFFF00",
                "accent": "#FFFF00",
                "accent_soft": "#000000",
                "accent_dark": "#FFD200",
                "border": "#FFFFFF",
                "border_strong": "#FFFFFF",
                "head_bg": "#1A1A1A",
                "selected_bg": "#1AEBFF",
                "selected_fg": "#000000",
                "row_odd": "#000000",
                "dl_even": "#000000",
                "dl_odd": "#000000",
                "input_bg": "#000000",
                "input_border": "#FFFFFF",
                "on_accent": "#000000",
                "error_bg": "#000000",
                "error_fg": "#FFB3B3",
            }
        if theme_name == "dark":
            return {
                "bg": "#121212",
                "surface": "#1E1E1E",
                "surface_alt": "#242424",
                "text": "#E0E0E0",
                "text_sub": "#AAAAAA",
                "primary": "#4dabf7",
                "accent": "#ff922b",
                "accent_soft": "#2C2014",
                "accent_dark": "#D97706",
                "border": "#333333",
                "border_strong": "#404040",
                "head_bg": "#252525",
                "selected_bg": "#4dabf7",
                "selected_fg": "#000000",
                "row_odd": "#1A1A1A",
                "dl_even": "#121212",
                "dl_odd": "#1A1A1A",
                "input_bg": "#2D2D2D",
                "input_border": "#9E9A91",
                "on_accent": "#000000",
                "error_bg": "#450A0A",
                "error_fg": "#FECACA",
            }
        return {
            "bg": "#F8F9FA",
            "surface": "#FFFFFF",
            "surface_alt": "#F1F3F5",
            "text": "#212529",
            "text_sub": "#495057",
            "primary": "#1971C2",
            "accent": "#C44102",
            "accent_soft": "#FFF4E6",
            "accent_dark": "#A33702",
            "border": "#DEE2E6",
            "border_strong": "#CED4DA",
            "head_bg": "#E9ECEF",
            "selected_bg": "#1971C2",
            "selected_fg": "#FFFFFF",
            "row_odd": "#F1F3F5",
            "dl_even": "#F8F9FA",
            "dl_odd": "#F1F3F5",
            "input_bg": "#FFFFFF",
            "input_border": "#868E96",
            "on_accent": "#FFFFFF",
            "error_bg": "#FEE2E2",
            "error_fg": "#991B1B",
        }

    def _get_font_profile(self, size_pt: int | str) -> dict[str, Any]:
        base = int(size_pt)
        ui = self._resolve_ui_font_family()
        mono = self._resolve_mono_font_family()
        return {
            "ui_base": (ui, base + 1),
            "ui_bold": (ui, base + 1, "bold"),
            "ui_small": (ui, base),
            "mono": (mono, base + 1),
            "app_title": (ui, base + 8, "bold"),
            "heading": (ui, base + 3, "bold"),
            "card_title": (ui, base + 2, "bold"),
            "hero_title": (ui, base + 5, "bold"),
            "popup_title": (ui, base + 2, "bold"),
            "rowheight": base + 20,
        }

    def _resolve_ui_font_family(self) -> str:
        import sys

        if sys.platform == "darwin":
            return ".AppleSystemUIFont"
        if sys.platform == "win32":
            return "Yu Gothic UI"
        return "sans-serif"

    def _resolve_mono_font_family(self) -> str:
        import sys

        if sys.platform == "darwin":
            return "Menlo"
        if sys.platform == "win32":
            return "Consolas"
        return "monospace"

    def _configure_cards(self, p, f):
        self.style.configure(
            "Card.TFrame",
            background=p["surface"],
            relief="solid",
            borderwidth=1,
            bordercolor=p["border"],
        )
        self.style.configure("CardInner.TFrame", background=p["surface"])
        self.style.configure(
            "Sidebar.TFrame",
            background=p["surface_alt"],
            relief="solid",
            borderwidth=1,
            bordercolor=p["border"],
        )
        self.style.configure("SidebarInner.TFrame", background=p["surface_alt"])
        self.style.configure(
            "Hero.TFrame",
            background=p["accent_soft"],
            relief="solid",
            borderwidth=1,
            bordercolor=p["border"],
        )
        self.style.configure("HeroInner.TFrame", background=p["accent_soft"])
        self.style.configure(
            "ErrorBanner.TFrame",
            background=p["error_bg"],
            relief="solid",
            borderwidth=1,
            bordercolor=p["error_fg"],
        )

    def _configure_treeviews(self, p, f):
        self.style.configure(
            "Treeview",
            font=f["ui_base"],
            rowheight=f["rowheight"] + 2,
            background=p["surface"],
            foreground=p["text"],
            fieldbackground=p["surface"],
            borderwidth=0,
            highlightthickness=0,
        )
        # Tk 9 の一覧は、フォーカスのある行を Row スタイルの枠 (既定は黒) で示す。本文色にして暗いテーマでも見せる (A2)
        self.style.configure("Row", focuscolor=p["text"])
        self.style.layout(
            "Treeview.Item",
            [
                (
                    "Treeitem.padding",
                    {
                        "sticky": "nswe",
                        "children": [("Treeitem.text", {"sticky": "nswe"})],
                    },
                )
            ],
        )
        self.style.configure(
            "Treeview.Heading",
            font=f["ui_bold"],
            background=p["surface_alt"],
            foreground=p["text"],
        )
        self.style.map(
            "Treeview",
            background=[("selected", p["selected_bg"])],
            foreground=[("selected", p["selected_fg"])],
        )

    def _configure_buttons(self, p, f):
        self.style.configure(
            "TButton", font=f["ui_base"], padding=(14, 8), relief="flat"
        )
        self.style.configure(
            "Accent.TButton",
            font=f["ui_bold"],
            padding=(16, 9),
            background=p["accent"],
            foreground=p["on_accent"],
        )
        # 無効時も何のボタンか読めるよう、文字色を補足の文字色にする (アクセシビリティレビュー C5)
        self.style.map(
            "Accent.TButton",
            background=[("active", p["accent_dark"]), ("disabled", p["head_bg"])],
            foreground=[("disabled", p["text_sub"])],
        )
        theme = self.ui_settings.theme
        sec_bg = p["accent_soft"] if theme == "light" else p["surface_alt"]
        sec_fg = p["accent_dark"] if theme == "light" else p["text"]
        # 背景と同じ色のボタンでも形が分かるよう、ダーク以外は枠を描く (ハイコントラストは白い枠: C6)
        relief = "flat" if theme == "dark" else "solid"
        for name in [
            "Quiet.TButton",
            "RajiruLink.TButton",
            "Toggle.TButton",
            "FontStep.TButton",
            "DownloadJobAction.TButton",
        ]:
            self.style.configure(
                name, background=sec_bg, foreground=sec_fg, relief=relief
            )
            if theme == "high_contrast":
                self.style.configure(name, bordercolor=p["border"])
        # アクティビティのジョブ行・見出しは行を低く保つため余白を詰める (L7)
        self.style.configure("DownloadJobAction.TButton", padding=(10, 2))

    def _configure_inputs(self, p, f):
        # 入力欄の枠は背景と 3:1 以上の差を付け、フォーカス時は primary で示す (アクセシビリティレビュー B6, C4)
        self.style.configure(
            "TEntry",
            fieldbackground=p["input_bg"],
            foreground=p["text"],
            insertcolor=p["text"],
            bordercolor=p["input_border"],
        )
        # 読み取り専用 (選択セル欄など) でも既定の明るい背景にせず、テーマの配色で読めるようにする
        self.style.map(
            "TEntry",
            fieldbackground=[("readonly", p["input_bg"])],
            foreground=[("readonly", p["text"])],
            bordercolor=[("focus", p["primary"])],
        )
        self.style.configure(
            "TCombobox",
            fieldbackground=p["input_bg"],
            background=p["input_bg"],
            foreground=p["text"],
            arrowcolor=p["text"],
            bordercolor=p["input_border"],
        )
        self.style.map(
            "TCombobox",
            fieldbackground=[("readonly", p["input_bg"])],
            foreground=[("readonly", p["text"])],
            bordercolor=[("focus", p["primary"])],
        )
        self.style.configure(
            "Search.TCombobox",
            fieldbackground=p["input_bg"],
            background=p["input_bg"],
            foreground=p["text"],
            arrowcolor=p["text"],
        )

        self.root.option_add("*TCombobox*Listbox.background", p["input_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", p["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", p["selected_bg"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", p["selected_fg"])

    def _configure_progressbars(self, p, f):
        # 進捗バーの視認性向上: 暗い溝 (trough) に鮮やかなバー (background)
        self.style.configure(
            "TProgressbar",
            troughcolor=p["bg"],
            background=p["primary"],
            borderwidth=1,
            lightcolor=p["primary"],
            darkcolor=p["primary"],
        )

    def _configure_labels(self, p, f):
        self.style.configure(
            "AppTitle.TLabel",
            font=f["app_title"],
            foreground=p["text"],
            background=p["surface"],
        )
        self.style.configure(
            "Heading.TLabel",
            font=f["heading"],
            foreground=p["accent"],
            background=p["bg"],
        )
        self.style.configure(
            "CardTitle.TLabel",
            font=f["card_title"],
            foreground=p["text"],
            background=p["surface"],
        )
        self.style.configure(
            "HeroTitle.TLabel",
            font=f["hero_title"],
            foreground=p["text"],
            background=p["accent_soft"],
        )
        self.style.configure(
            "Status.TLabel",
            font=f["ui_small"],
            foreground=p["text_sub"],
            background=p["bg"],
        )
        # ジョブ行の進捗・状態。文字サイズの設定に従わせる (アクセシビリティレビュー B4)
        self.style.configure("JobMeta.TLabel", font=f["ui_small"])
        self.style.configure(
            "ErrorBanner.TLabel",
            font=f["ui_base"],
            foreground=p["error_fg"],
            background=p["error_bg"],
        )
