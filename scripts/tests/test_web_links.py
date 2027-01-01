"""LINKS-1: every web address the servers build opens a real screen (`scripts/check_web_links.py`)."""

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_web_links as links

APP = links.RouteMap(
    routes={
        "/": frozenset(),
        "/crm/leads": frozenset({"lead", "tab"}),
        "/eds/drafts/:id": frozenset({"tab"}),
    },
    retired=("/eds/drafts", "/crm/leads?scope", "/crm/leads?lead&tab=card"),
)


class TheRepository(unittest.TestCase):
    def test_every_server_address_opens_a_screen(self) -> None:
        failures = links.check()
        self.assertEqual(failures, [], "\n".join(failures) + "\n\n" + links.HINT)

    def test_the_servers_of_all_four_systems_are_read(self) -> None:
        read = {address.file for address, _ in links.sources(links.ROOT)}
        for directory in ("apps/platform/bff/app", "apps/crm/backend/app", "apps/erp/backend"):
            self.assertTrue(any(f.startswith(directory) for f in read), directory)

    def test_every_exception_is_still_needed(self) -> None:
        found = [address for address, _ in links.sources(links.ROOT)]
        for prefix, allowed in links.NOT_WEB.items():
            self.assertTrue(
                any(a.file.startswith(prefix) and a.text.startswith(allowed) for a in found),
                f"NOT_WEB[{prefix!r}] matches nothing: remove it",
            )


class Matching(unittest.TestCase):
    def test_a_real_screen_with_parameters_it_reads(self) -> None:
        for address in ("/", "/crm/leads?lead=L-{}&tab=lead", "/eds/drafts/{}?tab=approve"):
            self.assertIsNone(links.problem(address, APP), address)

    def test_a_missing_screen(self) -> None:
        for address in ("/leads/{}", "/crm/leads/{}", "/eds/{}"):
            self.assertIn("no such screen", links.problem(address, APP) or "", address)

    def test_a_parameter_the_screen_does_not_read(self) -> None:
        self.assertIn("does not read", links.problem("/crm/leads?customer={}", APP) or "")

    def test_a_retired_address(self) -> None:
        for address in (
            "/eds/drafts",
            "/crm/leads?scope=waiting&lead={}",
            "/crm/leads?lead={}&tab=card",
        ):
            self.assertIn("retired", links.problem(address, APP) or "", address)


class Extraction(unittest.TestCase):
    def found(self, code: str) -> list[str]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "builder.py"
            path.write_text(textwrap.dedent(code), encoding="utf-8")
            return [a.text for a in links.python_addresses(path, "builder.py", {"crm", "eds"})]

    def test_literals_fstrings_templates_and_base_addresses(self) -> None:
        code = """
        PAGE = "/eds/projects"
        TEMPLATE = "/crm/leads?lead=L-{ref:04d}"
        def f(number, base, project):
            Ref(path=f"/eds/drafts/{number}?tab=approve")
            url = f"{base}/crm/clients?view=waiting"
            link = f"{project.path}?focus={number}"
            bad_path = "/nowhere/{id}"
        """
        self.assertCountEqual(
            self.found(code),
            [
                "/eds/projects",
                "/crm/leads?lead=L-{}",
                "/eds/drafts/{}?tab=approve",
                "/crm/clients?view=waiting",
                "?focus={}",
                "/nowhere/{}",
            ],
        )

    def test_requests_to_services_are_not_links(self) -> None:
        code = """
        router = APIRouter(prefix="/eds/signing")
        @router.get("/eds/mine")
        async def f(call, proxy, API, number):
            await call("erp", "GET", f"/eds/{number}")
            await proxy.get(f"{API}/eds/documents")
            url = f"{API}/crm/messages/{number}"
        """
        self.assertEqual(self.found(code), [])

    def test_a_marked_line_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "builder.py"
            path.write_text(
                'PATH = "/nowhere"  # web-links: ignore (an API path)\n', encoding="utf-8"
            )
            self.assertTrue(links.python_addresses(path, "builder.py", set())[0].marked)


if __name__ == "__main__":
    unittest.main()
