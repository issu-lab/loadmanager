"""Offline package, README and distribution checks."""
from pathlib import Path
from html.parser import HTMLParser
import ast
import json
import re
import struct
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def validate() -> None:
    component = ROOT / "custom_components" / "loadmanager"
    manifest = json.loads((component / "manifest.json").read_text())
    assert list(manifest) == ["domain", "name", *sorted(set(manifest) - {"domain", "name"})]
    assert manifest["domain"] == "loadmanager" and manifest["name"] == "loadManager"
    assert manifest["version"] == (ROOT / "VERSION").read_text().strip() == "0.2.0b11"
    assert manifest["documentation"] == "https://github.com/issu-lab/loadmanager"
    assert manifest["codeowners"] == ["@issu-lab"]
    assert manifest["requirements"] == [] and manifest["config_flow"]
    assert "MIT License" in (ROOT / "LICENSE").read_text()
    for path in component.rglob("*.py"):
        ast.parse(path.read_text(), filename=str(path))
    for path in component.rglob("*.json"):
        json.loads(path.read_text())
    assert (component / "strings.json").read_bytes() == (component / "translations/en.json").read_bytes()
    for language in ("it", "en"):
        labels = json.loads((component / "translations" / f"{language}.json").read_text())
        for section in ("config", "options"):
            message = labels[section]["error"]["invalid_order"]
            assert "1" in message.split() and "100" in message
        assert "remove" not in labels["config"]["step"]["device"]["data"]
        assert "remove" not in labels["options"]["step"]["fix_device"]["data"]
        assert "remove" in labels["options"]["step"]["edit_device"]["data"]
    for name, size in {"loadmanager-banner-light.png": (5120, 1280),
                       "loadmanager-banner-dark.png": (5120, 1280),
                       "loadmanager-social-preview.png": (1280, 640)}.items():
        data = (ROOT / "assets" / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == size
    text = (ROOT / "README.md").read_text()
    base = "https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/"
    assert text.startswith("<picture>") and not re.search(r"^# ", re.sub(r"```.*?```", "", text, flags=re.S), re.M)
    assert '(prefers-color-scheme: dark)' in text and '(prefers-color-scheme: light)' in text
    assert base + "issu-open-homelab-badge.png" in text
    assert "![HACS]" not in text and "[![Marketplace]" in text
    assert "https://my.home-assistant.io/badges/marketplace_repository.svg" in text
    assert "owner=issu-lab&repository=loadmanager&category=integration" in text
    for name, size in {"icon.png": (256, 256), "icon@2x.png": (512, 512)}.items():
        data = (component / "brand" / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == size

    class Images(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "img":
                assert not attrs["src"].startswith("assets/"), "HTML images must use raw URLs"
            for key in ["src", "srcset"]:
                url = attrs.get(key, "")
                if url.startswith(base):
                    assert (ROOT / "assets" / url.removeprefix(base)).is_file()
    for filename, language, other in (("README.md", "en", "README.it.md"),
                                      ("README.it.md", "it", "README.md")):
        document = (ROOT / filename).read_text()
        assert f"]({other})" in document
        assert base + "issu-open-homelab-badge.png" in document
        for theme in ("dark", "light"):
            for layout in ("compact", "full"):
                assert base + f"{layout}-{language}-{theme}.png" in document
        Images().feed(document)
        for url in re.findall(r'(?<!!)\[[^\]]+\]\(([^)]+)\)', document):
            if not re.match(r"\w+://|#|/", url):
                assert (ROOT / url.split("#")[0]).is_file(), url
    # Build twice to check that the distributable is stable and has no extras.
    from scripts.build_release import build
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "a.zip", Path(tmp) / "b.zip"
        build(a); build(b)
        assert a.read_bytes() == b.read_bytes()
        with zipfile.ZipFile(a) as archive:
            expected = {f.relative_to(component).as_posix() for f in component.rglob("*")
                        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"} | {"LICENSE"}
            assert "loadmanager-card.js" in archive.namelist()
            assert set(archive.namelist()) == expected
            for name in archive.namelist():
                assert not name.startswith("/") and ".." not in Path(name).parts
                source = ROOT / "LICENSE" if name == "LICENSE" else component / name
                assert archive.read(name) == source.read_bytes()
    print("Package, README, metadata and reproducible ZIP checks passed.")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT))
    validate()
