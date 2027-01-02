"""DEPS-PIN-1: every third-party action in `.github/workflows` is referenced by a full commit sha, and the model
gateway image is built from a base pinned by digest. A tag (`@v4`) can be moved by the action's owner, and the build and deploy
jobs hold registry and server credentials — so what runs there changes only through our own PR.

Reads the files as text, no dependencies; a missing file fails the test. Run: python3 -m unittest discover -s scripts/tests"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
GATEWAY = ROOT / "infra/ai/litellm/Dockerfile"

USES = re.compile(r"^[ \t]*(?:-[ \t]*)?uses:[ \t]*(\S+)", re.M)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
FROM = re.compile(r"^FROM[ \t]+(\S+)", re.M)


class WorkflowPins(unittest.TestCase):
    def test_every_action_is_pinned_by_commit(self) -> None:
        files = sorted(WORKFLOWS.glob("*.yml"))
        self.assertTrue(files, "no workflow files found")
        loose = [
            f"{path.name}: {ref}"
            for path in files
            for ref in USES.findall(path.read_text(encoding="utf-8"))
            if not ref.startswith("./") and not PINNED.match(ref)
        ]
        self.assertEqual(loose, [], "pin by full commit sha and keep the tag in a comment: owner/action@<sha> # v4")

    def test_pinned_action_names_its_tag(self) -> None:
        # the comment is what a person reads when refreshing the pin
        for path in sorted(WORKFLOWS.glob("*.yml")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if re.match(r"^[ \t]*(?:-[ \t]*)?uses:[ \t]*\S+@[0-9a-f]{40}", line):
                    self.assertRegex(line, r"#[ \t]*v\d+", f"{path.name}: {line.strip()}")

    def test_gateway_base_image_is_pinned_by_digest(self) -> None:
        bases = FROM.findall(GATEWAY.read_text(encoding="utf-8"))
        self.assertTrue(bases, "no FROM line in the gateway Dockerfile")
        for base in bases:
            self.assertRegex(base, r"@sha256:[0-9a-f]{64}$", base)


if __name__ == "__main__":
    unittest.main()
