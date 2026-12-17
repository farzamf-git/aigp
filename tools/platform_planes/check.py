"""Prove the restructured page keeps every text fragment of the original.

Usage: python3 check.py ORIGINAL.html NEW.html
Compares multisets of visible text nodes (nav excluded); exits 1 if any is missing.
"""
import sys
from collections import Counter
from html.parser import HTMLParser


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "nav"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("style", "script", "nav"):
            self.skip -= 1

    def handle_data(self, d):
        d = " ".join(d.split())
        if d and not self.skip:
            self.out.append(d)


def texts(path):
    p = Text()
    p.feed(open(path, encoding="utf-8").read())
    return Counter(p.out)


old, new = texts(sys.argv[1]), texts(sys.argv[2])
missing = old - new
assert sum(old.values()) > 500, "parser found too little text"
print(f"original fragments {sum(old.values())}, new {sum(new.values())}, missing {sum(missing.values())}")
for k, v in missing.items():
    print(f"  MISSING x{v}: {k[:120]}")
sys.exit(1 if missing else 0)
