"""Check filesystem targets of inline Markdown links, not heading IDs or URLs."""

from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]
DOC_FILES = ("README.md", "DESIGN.md", "scripts/CLI.md")
DOC_DIRS = ("rules", "agents", "playbooks", "skills")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
# This is a check for the repo's single-line inline link syntax, not a full
# Markdown parser (e.g. reference-style links and raw HTML are out of scope).
INLINE_LINK = re.compile(
    r"(?<!\\)\[[^\]\n]+\]\(\s*"
    r"(?:<(?P<angled>[^<>]+)>|(?P<plain>(?:[^()\s<>]|\([^()\s]*\))+))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?\s*\)"
)
NON_RELATIVE = re.compile(r"^(?:/|[a-zA-Z][a-zA-Z0-9+.-]*:)")


def missing_links(doc):
    fence = None
    for line_number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
        marker = FENCE.match(line)
        if fence:
            if marker:
                run, tail = marker.groups()
                if run[0] == fence[0] and len(run) >= len(fence) and not tail.strip():
                    fence = None
            continue
        if marker:
            run, tail = marker.groups()
            if run[0] == "~" or "`" not in tail:
                fence = run
                continue
        for link in INLINE_LINK.finditer(INLINE_CODE.sub("`code`", line)):
            destination = link["angled"] or link["plain"]
            path = re.split(r"[?#]", destination, maxsplit=1)[0]
            if path and not NON_RELATIVE.match(path):
                target = doc.parent / unquote(path)
                if not target.exists():
                    yield line_number, destination


class DocLinksTests(unittest.TestCase):
    def test_relative_links_resolve(self):
        docs = [ROOT / name for name in DOC_FILES]
        for name in DOC_DIRS:
            directory = ROOT / name
            self.assertTrue(directory.is_dir(), f"Missing documentation directory: {name}")
            docs.extend(sorted(directory.rglob("*.md")))
        broken = []
        for doc in docs:
            source = doc.relative_to(ROOT)
            self.assertTrue(doc.is_file(), f"Missing documentation file: {source}")
            broken.extend(
                f"{source}:{line}: missing link target {destination!r}"
                for line, destination in missing_links(doc)
            )
        self.assertFalse(broken, "Broken relative Markdown links:\n" + "\n".join(broken))

    def test_missing_link_is_reported_but_examples_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "has space.md").touch()
            docs = root / "docs"
            docs.mkdir()
            doc = docs / "fixture.md"
            doc.write_text(
                '[`existing`](../has%20space.md?raw=1#heading "title") [dir](../docs/)\n'
                '[existing](<../has space.md>) [anchor](#heading)\n'
                '[external](https://example.invalid/foo) [rooted](/not-relative)\n'
                '`[inline example](inline-missing.md)`\n'
                '```markdown\n'
                '[fenced example](fenced-missing.md)\n'
                '```\n'
                '[broken](../missing.md#heading)\n',
                encoding="utf-8",
            )
            self.assertEqual(list(missing_links(doc)), [(8, "../missing.md#heading")])
