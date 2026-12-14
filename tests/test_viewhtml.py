import os
import re
import unittest

from reviewdesk import viewhtml

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "reviewdesk", "static", "index.html"), encoding="utf-8").read()


def tag(page, pattern):
    return re.search(r"<\w+\b[^>]*" + pattern + r"[^>]*>", page).group(0)


class ViewHtml(unittest.TestCase):
    def test_the_default_view_shows_the_default_panes(self):
        page = viewhtml.apply(PAGE, {})
        self.assertIn("hidden", tag(page, 'id="files-pane"'))
        self.assertNotIn("hidden", tag(page, 'id="left"'))
        self.assertIn("--grow:1.1", tag(page, 'id="left"'))
        self.assertEqual(page.count('class="vsplit"'), 3)

    def test_a_saved_layout_is_rendered(self):
        view = {"layout": {"visible": ["files", "pdf"], "weights": {"pdf": 2, "files": 1.5}},
                "sideTab": "comments", "toggles": {"diffUnderline": True, "comments": False},
                "theme": "dark", "editorFont": 15, "compileLevel": "part"}
        page = viewhtml.apply(PAGE, view)
        self.assertNotIn("hidden", tag(page, 'id="files-pane"'))
        self.assertIn("hidden", tag(page, 'id="left"'))
        self.assertIn("--grow:2", tag(page, 'id="right"'))
        self.assertEqual(page.count('class="vsplit"'), 1)
        self.assertIn('data-left="files" data-right="pdf"', page)
        self.assertIn('aria-pressed="true" aria-controls="files-pane"', page)
        self.assertIn('aria-selected="true"', tag(page, 'data-tab="comments"'))
        self.assertIn("hidden", tag(page, 'id="side-list"'))
        self.assertNotIn("hidden", tag(page, 'id="comments-pane"'))
        self.assertIn('aria-pressed="true"', tag(page, 'id="diff-underline"'))
        self.assertIn('aria-pressed="false"', tag(page, 'id="comments-toggle"'))
        self.assertIn('data-theme="dark"', page)
        self.assertIn("--rd-editor-font:15px", tag(page, 'id="editor"'))
        self.assertIn('value="part" selected', page)


if __name__ == "__main__":
    unittest.main()
