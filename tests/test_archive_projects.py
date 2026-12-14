import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.archive_projects import (
    PAGE_SIZE,
    fetch_comments,
    fetch_pages,
    project_asset_names,
    write_sb3,
)


class ArchiveProjectsTests(unittest.TestCase):
    def test_asset_names_include_costumes_and_sounds_once(self):
        project = {
            "targets": [
                {
                    "costumes": [{"md5ext": "a" * 32 + ".svg"}],
                    "sounds": [{"assetId": "b" * 32, "dataFormat": "wav"}],
                },
                {"costumes": [{"md5ext": "a" * 32 + ".svg"}], "sounds": []},
            ]
        }
        self.assertEqual(
            project_asset_names(project),
            ["a" * 32 + ".svg", "b" * 32 + ".wav"],
        )

    def test_sb3_contains_project_and_all_media(self):
        project = {
            "targets": [
                {"costumes": [{"md5ext": "a" * 32 + ".svg"}], "sounds": []}
            ]
        }
        asset = b"<svg></svg>"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "project.sb3"
            with patch("scripts.archive_projects.fetch_bytes", return_value=asset):
                write_sb3(project, output)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(set(archive.namelist()), {"project.json", "a" * 32 + ".svg"})
                self.assertEqual(json.loads(archive.read("project.json")), project)
                self.assertEqual(archive.read("a" * 32 + ".svg"), asset)

    def test_asset_names_reject_paths(self):
        project = {
            "targets": [
                {"costumes": [{"md5ext": "../" + "a" * 32 + ".svg"}], "sounds": []}
            ]
        }
        with self.assertRaises(ValueError):
            project_asset_names(project)

    def test_fetch_pages_continues_until_a_short_page(self):
        first_page = [{"id": number} for number in range(PAGE_SIZE)]
        last_page = [{"id": PAGE_SIZE}]
        with patch(
            "scripts.archive_projects.fetch_json",
            side_effect=[first_page, last_page],
        ) as fetch:
            result = fetch_pages("https://example.test/projects")
        self.assertEqual(len(result), PAGE_SIZE + 1)
        self.assertIn("offset=0", fetch.call_args_list[0].args[0])
        self.assertIn(f"offset={PAGE_SIZE}", fetch.call_args_list[1].args[0])

    def test_fetch_comments_keeps_replies(self):
        root = {"id": 10, "parent_id": None}
        reply = {"id": 11, "parent_id": 10}
        with patch(
            "scripts.archive_projects.fetch_pages",
            side_effect=[[root], [reply]],
        ):
            comments = fetch_comments("123")
        self.assertEqual(comments[0]["replies"], [reply])


if __name__ == "__main__":
    unittest.main()
