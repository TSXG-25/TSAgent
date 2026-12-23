"""Static preflight only. Browser evidence is collected separately."""
from html.parser import HTMLParser
from pathlib import Path
import subprocess


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline = False
        self.scripts = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if "id" in fields:
            self.ids.add(fields["id"])
        if tag == "script":
            assert "src" not in fields, "Single-file delivery requires inline scripts"
            self.inline = True

    def handle_data(self, data):
        if self.inline:
            self.scripts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline = False


doc = Document()
doc.feed(Path("index.html").read_text(encoding="utf-8"))
doc.close()
assert not doc.inline and doc.scripts
assert {"seed-input", "hand-zone", "btn-endturn", "combo-preview"} <= doc.ids
for script in doc.scripts:
    subprocess.run(["node", "--check", "-"], input=script, text=True, check=True)
print("Inline JavaScript parses; seed, hand, end-turn and combo controls present. Gameplay not tested here.")
