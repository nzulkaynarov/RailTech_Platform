"""The Cabinet image is built from `apps/cabinet` alone (its Docker context).

Cabinet e2e files import the layout rules from the Platform, outside that context. That is fine for Playwright and
breaks the image build once `tsc` in the build reaches the e2e folder (#1357, fixed by #1358) — and PR CI does not
build the image.
"""

import json
import re
import unittest
from pathlib import Path

CABINET = Path(__file__).resolve().parents[2] / "apps" / "cabinet"
# a relative import that climbs out of `apps/cabinet` from `src/`
_IMPORT = re.compile(r"""(?:from|import)\s*\(?\s*['"]((?:\.\./)+[^'"]+)['"]""")


class CabinetImageBuild(unittest.TestCase):
    def test_build_does_not_type_check_the_tests(self) -> None:
        build = json.loads((CABINET / "package.json").read_text(encoding="utf-8"))["scripts"]["build"]
        self.assertIn("tsc -b tsconfig.app.json tsconfig.node.json", build)
        self.assertNotIn("e2e", build)
        for name in ("tsconfig.app.json", "tsconfig.node.json"):
            self.assertNotIn("e2e", (CABINET / name).read_text(encoding="utf-8"), name)

    def test_application_code_imports_nothing_outside_the_context(self) -> None:
        outside = []
        for path in [*(CABINET / "src").rglob("*.ts*"), CABINET / "vite.config.ts"]:
            if re.search(r"\.(test|spec)\.tsx?$", path.name) or "test" in path.parts:
                continue
            for target in _IMPORT.findall(path.read_text(encoding="utf-8")):
                if not (path.parent / target).resolve().is_relative_to(CABINET):
                    outside.append(f"{path.relative_to(CABINET)}: {target}")
        self.assertEqual(outside, [])


if __name__ == "__main__":
    unittest.main()
