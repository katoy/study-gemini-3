"""gui/help_markdown.py (ヘルプ本文の組み立てと検索) のテスト。"""

import unittest
from unittest.mock import MagicMock, patch

from nhk_radio.gui import help_markdown
from tests.factories import make_program


class HelpMarkdownTest(unittest.TestCase):
    def test_genre_markdown_contains_english_and_japanese(self):
        rendered = help_markdown._render_genre_list_markdown()
        self.assertIn("- `language`: 語学", rendered)
        self.assertIn("- `variety`: バラエティ", rendered)

    def test_corner_markdown_deduplicates_loaded_programs(self):
        programs = [
            make_program(site_id="AAA", corner_id="01", corner_name="入門ビジネス英語"),
            make_program(site_id="AAA", corner_id="01", corner_name="入門ビジネス英語"),
            make_program(site_id="BBB", corner_id="02", corner_name="ニュースで学ぶ現代英語"),
        ]
        rendered = help_markdown._render_corner_list_markdown(programs)
        self.assertIn("- `AAA_01`: 入門ビジネス英語", rendered)
        self.assertIn("- `BBB_02`: ニュースで学ぶ現代英語", rendered)
        self.assertEqual(rendered.count("AAA_01"), 1)

    def test_build_help_markdown_replaces_template_placeholders(self):
        markdown = help_markdown.build_help_markdown(
            [make_program(site_id="AAA", corner_id="01", corner_name="入門ビジネス英語")]
        )
        self.assertIn("# NHK ラジオ 聞き逃し ヘルプ", markdown)
        self.assertIn("- `language`: 語学", markdown)
        self.assertIn("- `AAA_01`: 入門ビジネス英語", markdown)
        self.assertNotIn("{{GENRE_LIST}}", markdown)
        self.assertNotIn("{{CORNER_LIST}}", markdown)
        # 操作説明や説明書検索・CLI・保存先の章が含まれ、検索対象リファレンスより先頭に配置されている
        self.assertIn("## 説明書の検索と目次移動", markdown)
        self.assertIn("## コマンドライン (CLI) の使い方", markdown)
        self.assertIn("## 保存先と設定ファイルの場所", markdown)
        self.assertLess(markdown.index("## 基本操作の流れ"), markdown.index("## 検索対象の一覧"))

    def test_split_inline_markdown_detects_strong_and_code(self):
        segments = help_markdown._split_inline_markdown("**重要** と `Ctrl/Cmd + F` を確認")
        self.assertEqual(
            segments,
            [("strong", "重要"), ("text", " と "), ("code", "Ctrl/Cmd + F"), ("text", " を確認")],
        )

    def test_find_help_matches_supports_nfkc_casefold_and_multiple_hits(self):
        text = "Ｆ１キーで Help を開く\nhelp の設定と ﬁle 確認\n"
        self.assertEqual(help_markdown.find_help_matches(text, ""), [])
        self.assertEqual(help_markdown.find_help_matches("", "help"), [])
        self.assertEqual(help_markdown.find_help_matches(text, "見つからない語"), [])

        f1_matches = help_markdown.find_help_matches(text, "f1")
        self.assertEqual(f1_matches, [("1.0", "1.2")])

        help_matches = help_markdown.find_help_matches(text, "HELP")
        self.assertEqual(help_matches, [("1.6", "1.10"), ("2.0", "2.4")])

        ligature_matches = help_markdown.find_help_matches(text, "file")
        self.assertEqual(ligature_matches, [("2.10", "2.13")])


class HelpMarkdownExtendedTest(unittest.TestCase):
    def test_render_corner_list_empty(self):
        rendered = help_markdown._render_corner_list_markdown([])
        self.assertIn("(no loaded corner_name data)", rendered)

    def test_render_corner_list_invalid_data(self):
        programs = [
            make_program(site_id="", corner_id="01", corner_name="A"),  # site_id missing
            make_program(site_id="S", corner_id="", corner_name="A"),  # corner_id missing
            make_program(site_id="S", corner_id="01", corner_name=""),  # corner_name missing
        ]
        rendered = help_markdown._render_corner_list_markdown(programs)
        self.assertIn("(no loaded corner_name data)", rendered)

    def test_render_help_markdown_full_flow(self):
        # Mocking Text widget and its dependencies
        text_widget = MagicMock()
        palette = {
            "surface": "#111", "text": "#eee", "selected_bg": "#333", "selected_fg": "#fff",
            "accent": "#00f", "accent_dark": "#008", "accent_soft": "#eef", "surface_alt": "#222",
            "primary": "#0af",
        }
        fonts = {
            "body": ("sans", 10), "strong": ("sans", 10, "bold"), "mono": ("mono", 10),
            "h1": ("sans", 16), "h2": ("sans", 14), "h3": ("sans", 12)
        }

        markdown = """# H1 Title
## **H2** `Subtitle`
### H3 Small

- Bullet item
1. Numbered item

```
code block line 1
code block line 2
```

Normal paragraph with **strong** and `code`.
"""

        sections = help_markdown.render_help_markdown(text_widget, markdown, palette, fonts)

        # Basic verification of calls
        self.assertTrue(text_widget.insert.called)

        # Verify extracted sections and line indices
        self.assertEqual(
            sections,
            [
                help_markdown.HelpSection(level=1, title="H1 Title", index="1.0"),
                help_markdown.HelpSection(level=2, title="H2 Subtitle", index="3.0"),
                help_markdown.HelpSection(level=3, title="H3 Small", index="5.0"),
            ],
        )

        # Check H1
        text_widget.insert.assert_any_call("end", "H1 Title", ("h1",))
        # Check Bullet
        text_widget.insert.assert_any_call("end", "• ", ("bullet_marker",))
        # Check Numbered
        text_widget.insert.assert_any_call("end", "1. ", ("bullet_marker",))
        # Check Code Block
        text_widget.insert.assert_any_call("end", "code block line 1\ncode block line 2\n\n", ("codeblock",))
        # Check Paragraph inline
        text_widget.insert.assert_any_call("end", "strong", ("strong",))
        text_widget.insert.assert_any_call("end", "code", ("inline_code",))

    def test_apply_help_search_highlights(self):
        text_widget = MagicMock()
        self.assertIsNone(help_markdown.apply_help_search_highlights(text_widget, [], 0))
        text_widget.tag_remove.assert_any_call("search_match", "1.0", "end")
        text_widget.tag_remove.assert_any_call("search_current", "1.0", "end")

        matches = [("1.0", "1.4"), ("3.2", "3.6")]
        selected = help_markdown.apply_help_search_highlights(text_widget, matches, 3)
        self.assertEqual(selected, ("3.2", "3.6"))
        text_widget.tag_add.assert_any_call("search_match", "1.0", "1.4")
        text_widget.tag_add.assert_any_call("search_match", "3.2", "3.6")
        text_widget.tag_add.assert_any_call("search_current", "3.2", "3.6")
        text_widget.tag_raise.assert_called_once_with("search_current", "search_match")
        text_widget.see.assert_called_once_with("3.2")

    def test_render_help_markdown_empty_lines(self):
        text_widget = MagicMock()
        palette = MagicMock()
        fonts = MagicMock()

        markdown = "\n\n\n"
        help_markdown.render_help_markdown(text_widget, markdown, palette, fonts)
        text_widget.insert.assert_any_call("end", "\n")

    def test_render_help_markdown_multi_line_paragraph(self):
        text_widget = MagicMock()
        palette = MagicMock()
        fonts = MagicMock()

        markdown = "Line 1\nLine 2\nLine 3"
        help_markdown.render_help_markdown(text_widget, markdown, palette, fonts)
        # "Line 1 Line 2 Line 3" as a single call to _insert_inline_segments
        text_widget.insert.assert_any_call("end", "Line 1 Line 2 Line 3", ("body",))

    def test_split_inline_markdown_fallback(self):
        # Current regex (\*\*.+?\*\*|`.+?`) always starts/ends with markers,
        # but if it matched something else, the else branch would be hit.
        # We can't easily hit it with the current regex, but we can test the function logic.
        with patch("re.compile") as compile_mock:
            # Mock match to return something not starting with ** or `
            match_mock = MagicMock()
            match_mock.span.return_value = (0, 5)
            match_mock.group.return_value = "dummy"

            pattern_mock = MagicMock()
            pattern_mock.finditer.return_value = [match_mock]
            compile_mock.return_value = pattern_mock

            segments = help_markdown._split_inline_markdown("dummy")
            self.assertEqual(segments, [("text", "dummy")])

    def test_render_help_markdown_paragraph_break_on_heading(self):
        """段落が見出しで中断されることをテスト（行 112 の break）"""
        text_widget = MagicMock()
        palette = MagicMock()
        fonts = MagicMock()

        # 段落テキスト + 見出しで構成
        markdown = "Line 1\nLine 2\n## Heading"
        help_markdown.render_help_markdown(text_widget, markdown, palette, fonts)
        # "Line 1 Line 2" で段落が終了し、見出しで break されることを確認
        text_widget.insert.assert_any_call("end", "Line 1 Line 2", ("body",))

    def test_render_help_markdown_unclosed_code_block(self):
        """閉じる ``` が無いコードブロックは、文末までをコードとして描画する。"""
        text_widget = MagicMock()

        markdown = "```\nprint(1)\nprint(2)"
        sections = help_markdown.render_help_markdown(text_widget, markdown, MagicMock(), MagicMock())

        text_widget.insert.assert_any_call("end", "print(1)\nprint(2)\n\n", ("codeblock",))
        self.assertEqual(sections, [])
