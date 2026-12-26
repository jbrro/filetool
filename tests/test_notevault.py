import unittest

from notevault.parser import parse_frontmatter


class ParserTests(unittest.TestCase):
    def test_frontmatter(self):
        fields, body = parse_frontmatter(
            '---\r\ntitle: "Field: Notes"\r\ndate: 2026-12-26\r\n'
            "tags: [Birds, '#Sea', birds]\r\nother: ignore\r\n---\r\n# Dawn\r\n"
        )
        self.assertEqual(fields, {"title": "Field: Notes", "date": "2026-12-26",
                                  "tags": ["birds", "sea"]})
        self.assertEqual(body, "# Dawn\r\n")

    def test_list_and_plain_tags(self):
        fields, body = parse_frontmatter("---\ntags:\n  - Sea\n  - Birds\ndate: '2026-01-01'\n---")
        self.assertEqual(fields, {"tags": ["birds", "sea"], "date": "2026-01-01"})
        self.assertEqual(body, "")
        self.assertEqual(parse_frontmatter("---\ntags: sky, Sea\n---")[0]["tags"], ["sea", "sky"])

    def test_incomplete_or_noninitial_frontmatter_is_body(self):
        for text in ("---\ntitle: Draft\n", "Hello\n---\ntitle: Story\n---\n"):
            self.assertEqual(parse_frontmatter(text), ({}, text))
