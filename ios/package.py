"""Build a resources ZIP with manifest.json at the root."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

if __name__ == "__main__":
    root = Path(__file__).parent / "extension"
    files = ["manifest.json", "icon.png", "page.js", "panel.html", "panel.css", "panel.js"]
    target = Path(sys.argv[1])
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(root / name, name)
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("manifest.json"))["action"]["default_popup"] in files
        print(target.name, target.stat().st_size, archive.namelist())
