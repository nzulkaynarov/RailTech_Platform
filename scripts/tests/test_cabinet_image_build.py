"""The Cabinet image is built from `apps/cabinet` alone (its Docker context).

Cabinet e2e files import the layout rules from the Platform, outside that context. That is fine for Playwright and
breaks the image build once `tsc` in the build reaches the e2e folder (#1357, fixed by #1358). CI job `cabinet-image`
builds the image; this guard names the file and the import without Docker.
"""

import json
import re
import unittest
from pathlib import Path

CABINET = Path(__file__).resolve().parents[2] / "apps" / "cabinet"
# a relative import that climbs up, or one through the `@/` alias of `src/`
_IMPORT = re.compile(r"""(?:from|import)\s*\(?\s*['"]((?:(?:\.\./)+|@/)[^'"]+)['"]""")


def _breaks_build(path: Path, target: str) -> bool:
    """`tsc` of the build reads all of `src/`, tests included: nothing there may lead outside or into `e2e`."""
    base, name = (CABINET / "src", target[2:]) if target.startswith("@/") else (path.parent, target)
    resolved = (base / name).resolve()
    return not resolved.is_relative_to(CABINET) or resolved.is_relative_to(CABINET / "e2e")


class CabinetImageBuild(unittest.TestCase):
    def test_build_does_not_type_check_the_tests(self) -> None:
        build = json.loads((CABINET / "package.json").read_text(encoding="utf-8"))["scripts"]["build"]
        self.assertIn("tsc -b tsconfig.app.json tsconfig.node.json", build)
        self.assertNotIn("e2e", build)
        for name in ("tsconfig.app.json", "tsconfig.node.json"):
            self.assertNotIn("e2e", (CABINET / name).read_text(encoding="utf-8"), name)

    def test_sources_import_nothing_the_image_does_not_have(self) -> None:
        outside = [
            f"{path.relative_to(CABINET)}: {target}"
            for path in [*(CABINET / "src").rglob("*.ts*"), CABINET / "vite.config.ts"]
            for target in _IMPORT.findall(path.read_text(encoding="utf-8"))
            if _breaks_build(path, target)
        ]
        self.assertEqual(outside, [])

    def test_the_guard_sees_each_way_out(self) -> None:
        source = CABINET / "src" / "__tests__" / "x.test.ts"
        for target in ("../../e2e/support/kit", "../../../platform/web/src/x", "@/../../platform/web/src/x"):
            self.assertEqual(_IMPORT.findall(f"import x from '{target}'"), [target])
            self.assertTrue(_breaks_build(source, target), target)
        self.assertFalse(_breaks_build(source, "@/api/client"))
        self.assertFalse(_breaks_build(source, "../../index.html?raw"))


if __name__ == "__main__":
    unittest.main()
