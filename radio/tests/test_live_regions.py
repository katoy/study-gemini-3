"""Tests for screen reader live region announcements (accessibility feature)."""

import unittest
from unittest.mock import MagicMock, patch

from nhk_radio.gui.accessibility import (
    AccessibilityPriority,
    announce_to_screen_reader,
    announce_table_update,
    set_explicit_focus_order,
)


class AnnounceToScreenReaderTest(unittest.TestCase):
    """Test screen reader announcements."""

    def setUp(self):
        """Create mock widget for testing."""
        self.mock_widget = MagicMock()
        self.mock_widget.tk = MagicMock()

    def test_announce_with_valid_message(self):
        """Should call tk.accessible with valid message."""
        announce_to_screen_reader(
            self.mock_widget, "エラーが発生しました", AccessibilityPriority.ASSERTIVE
        )
        self.mock_widget.tk.call.assert_called_once_with(
            "tk",
            "accessible",
            "set_acc_description",
            self.mock_widget,
            "エラーが発生しました",
        )

    def test_announce_with_polite_priority(self):
        """Should handle 'polite' priority."""
        announce_to_screen_reader(
            self.mock_widget, "10件のエピソードが見つかりました", AccessibilityPriority.POLITE
        )
        self.mock_widget.tk.call.assert_called_once()
        call_args = self.mock_widget.tk.call.call_args[0]
        self.assertEqual(call_args[2], "set_acc_description")

    def test_announce_ignores_empty_message(self):
        """Should ignore empty or whitespace-only messages."""
        announce_to_screen_reader(self.mock_widget, "", AccessibilityPriority.ASSERTIVE)
        self.mock_widget.tk.call.assert_not_called()

        announce_to_screen_reader(self.mock_widget, "   ", AccessibilityPriority.ASSERTIVE)
        self.mock_widget.tk.call.assert_not_called()

    def test_announce_handles_tcl_error(self):
        """Should handle TclError gracefully (Tk 8.6 or no screen reader)."""
        from nhk_radio.gui.toolkit import tk

        self.mock_widget.tk.call.side_effect = tk.TclError("tk accessible not available")
        # Should not raise
        announce_to_screen_reader(self.mock_widget, "メッセージ", AccessibilityPriority.POLITE)
        self.mock_widget.tk.call.assert_called_once()

    def test_announce_with_unicode_characters(self):
        """Should handle Japanese and other Unicode characters correctly."""
        message = "日本語のメッセージ: 20件取得完了 ✓"
        announce_to_screen_reader(self.mock_widget, message, AccessibilityPriority.ASSERTIVE)
        self.mock_widget.tk.call.assert_called_once_with(
            "tk", "accessible", "set_acc_description", self.mock_widget, message
        )

    def test_announce_with_default_priority(self):
        """Should use POLITE as default priority when not specified."""
        announce_to_screen_reader(self.mock_widget, "デフォルト優先度テスト")
        self.mock_widget.tk.call.assert_called_once()


class AnnounceTableUpdateTest(unittest.TestCase):
    """Test table update announcements for screen readers."""

    def setUp(self):
        """Create mock root window for testing."""
        self.mock_root = MagicMock()
        self.mock_root.tk = MagicMock()

    def _get_message(self):
        """Extract the message string from the last tk.call invocation."""
        return self.mock_root.tk.call.call_args[0][4]

    def test_announce_zero_rows(self):
        """Should announce 'no results found' when filtered_rows is 0."""
        announce_table_update(self.mock_root, 100, 0, 0)
        message = self._get_message()
        self.assertIn("該当するエピソードはありません", message)

    def test_announce_single_selected_row(self):
        """Should announce '1 selected' message when selected_rows is 1."""
        announce_table_update(self.mock_root, 100, 50, 1)
        message = self._get_message()
        self.assertIn("1件を選択", message)
        self.assertIn("50", message)

    def test_announce_multiple_selected_rows(self):
        """Should announce multiple selected rows count."""
        announce_table_update(self.mock_root, 100, 50, 5)
        message = self._get_message()
        self.assertIn("5件を選択", message)
        self.assertIn("50", message)

    def test_announce_no_selection(self):
        """Should announce total visible count when nothing selected."""
        announce_table_update(self.mock_root, 100, 50, 0)
        message = self._get_message()
        self.assertIn("50", message)
        self.assertIn("表示されています", message)

    def test_announce_all_rows_visible(self):
        """Should handle case when filtered count equals total count."""
        announce_table_update(self.mock_root, 50, 50, 10)
        message = self._get_message()
        self.assertIn("50", message)

    def test_announce_handles_tcl_error(self):
        """Should handle TclError gracefully when announcing table updates."""
        from nhk_radio.gui.toolkit import tk

        self.mock_root.tk.call.side_effect = tk.TclError(
            "tk accessible not available"
        )
        # Should not raise
        announce_table_update(self.mock_root, 100, 50, 5)
        self.mock_root.tk.call.assert_called_once()

    def test_announce_all_parameters_logged(self):
        """Should correctly format message with all parameters."""
        announce_table_update(self.mock_root, 200, 75, 3)
        message = self._get_message()
        # Should contain the filtered count (75)
        self.assertIn("75", message)
        # Should contain selection count (3)
        self.assertIn("3", message)


class SetExplicitFocusOrderTest(unittest.TestCase):
    """Test explicit tab order setting for accessibility."""

    def setUp(self):
        """Create mock parent and widgets."""
        self.mock_parent = MagicMock()
        self.mock_parent.tk = MagicMock()
        self.mock_widgets = [MagicMock() for _ in range(3)]

    def test_set_focus_order_with_valid_widgets(self):
        """Should call tk.focus for each widget in order."""
        set_explicit_focus_order(self.mock_parent, self.mock_widgets)
        self.assertEqual(self.mock_parent.tk.call.call_count, 3)

    def test_set_focus_order_ignores_none_widgets(self):
        """Should handle None widgets gracefully."""
        widgets = [self.mock_widgets[0], None, self.mock_widgets[1]]
        set_explicit_focus_order(self.mock_parent, widgets)
        # Should still call tk.focus, but handle None gracefully
        self.assertGreater(self.mock_parent.tk.call.call_count, 0)

    def test_set_focus_order_with_empty_list(self):
        """Should handle empty widget list."""
        set_explicit_focus_order(self.mock_parent, [])
        # Should not call tk.focus
        self.mock_parent.tk.call.assert_not_called()

    def test_set_focus_order_with_single_widget(self):
        """Should handle single widget (focus on itself)."""
        set_explicit_focus_order(self.mock_parent, [self.mock_widgets[0]])
        self.assertEqual(self.mock_parent.tk.call.call_count, 1)

    def test_set_focus_order_handles_tcl_error(self):
        """Should handle TclError gracefully."""
        from nhk_radio.gui.toolkit import tk

        self.mock_parent.tk.call.side_effect = tk.TclError("focus failed")
        # Should not raise
        set_explicit_focus_order(self.mock_parent, self.mock_widgets)
        self.assertGreater(self.mock_parent.tk.call.call_count, 0)

    def test_set_focus_order_logs_completion(self):
        """Should log the number of widgets processed."""
        with patch("nhk_radio.gui.accessibility.logger") as mock_logger:
            set_explicit_focus_order(self.mock_parent, self.mock_widgets)
            # Check that debug logging was called with count
            debug_calls = [
                call for call in mock_logger.debug.call_args_list
                if "タブオーダー設定完了" in str(call)
            ]
            self.assertTrue(len(debug_calls) > 0)

    def test_accessibility_priority_enum_values(self):
        """Should correctly define AccessibilityPriority enum values."""
        self.assertEqual(AccessibilityPriority.ASSERTIVE.value, "assertive")
        self.assertEqual(AccessibilityPriority.POLITE.value, "polite")


if __name__ == "__main__":
    unittest.main()
