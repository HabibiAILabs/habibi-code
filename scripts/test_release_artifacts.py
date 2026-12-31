#!/usr/bin/env python3
"""Hermetic release provenance, selection, and archive validation tests."""
import copy
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import release_artifacts as release

REPO = "HabibiAILabs/habibi-code"
SHA = "a" * 40
RUN = {
    "id": 10, "workflow_id": 20, "path": ".github/workflows/ci.yml",
    "head_sha": SHA, "status": "completed", "conclusion": "success",
    "event": "push", "head_branch": "main",
    "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
}
ARTIFACTS = [
    {"id": i, "name": name, "expired": False, "size_in_bytes": 100,
     "workflow_run": {"head_sha": SHA}}
    for i, name in enumerate((f"habibi-{target}" for target in release.TARGETS), start=1)
]


class ReleaseTests(unittest.TestCase):
    def test_tag_must_be_stable_and_match_manifest(self):
        blood = 'Package {\n    version: "1.2.3"\n}'
        release.validate_tag("v1.2.3", blood)
        with self.assertRaisesRegex(ValueError, "Blood package"):
            release.validate_tag("v1.2.3", blood + '\nversion: "1.2.3"\n')
        for tag in ("v1.2.4", "v1.2.3-rc1", "1.2.3", "v1.2.3\n"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                release.validate_tag(tag, blood)

    def test_checkout_versions_agree(self):
        root = Path(__file__).resolve().parents[1]
        tag = (root / "RELEASE_NOTES.md").read_text().splitlines()[0].removeprefix("# Habibi ")
        release.validate_tag(tag, (root / "blood/package.blood").read_text())

    def test_only_trusted_successful_exact_commit_main_runs(self):
        self.assertTrue(release.trusted_run(RUN, REPO, SHA, 20))
        for key, value in (
            ("head_sha", "b" * 40), ("workflow_id", 21),
            ("path", ".github/workflows/other.yml"), ("status", "in_progress"),
            ("conclusion", "failure"), ("event", "pull_request"),
            ("event", "pull_request_target"), ("head_branch", "feature"),
            ("repository", {"full_name": "attacker/repo"}),
            ("head_repository", {"full_name": "attacker/repo"}),
        ):
            with self.subTest(key=key):
                self.assertFalse(release.trusted_run({**RUN, key: value}, REPO, SHA, 20))
        self.assertTrue(release.trusted_run({**RUN, "event": "workflow_dispatch"}, REPO, SHA, 20))

    def test_artifacts_must_be_complete_unexpired_and_commit_bound(self):
        self.assertEqual(set(release.artifact_ids(ARTIFACTS, SHA).split(",")), {"1", "2", "3"})
        cases = [ARTIFACTS[:-1], ARTIFACTS + [ARTIFACTS[0]]]
        for key, value in (("expired", True), ("size_in_bytes", 0),
                           ("workflow_run", {"head_sha": "b" * 40})):
            case = copy.deepcopy(ARTIFACTS)
            case[0][key] = value
            cases.append(case)
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                release.artifact_ids(case, SHA)

    def test_selection_uses_complete_exact_commit_run_not_latest(self):
        expired = copy.deepcopy(ARTIFACTS)
        expired[0]["expired"] = True
        responses = [
            {"id": 20},
            [{"workflow_runs": [{**RUN, "id": 12, "head_sha": "b" * 40}, {**RUN, "id": 11}]},
             {"workflow_runs": [RUN]}],
            [{"artifacts": expired}],
            [{"artifacts": ARTIFACTS[:2]}, {"artifacts": ARTIFACTS[2:]}],
        ]
        with patch.object(release, "api", side_effect=responses) as api:
            run_id, _ = release.select_run(REPO, SHA)
        self.assertEqual(run_id, 10)
        self.assertIn("head_sha=" + SHA, api.call_args_list[1].args[0])
        self.assertIn("/runs/11/artifacts", api.call_args_list[2].args[0])
        self.assertIn("/runs/10/artifacts", api.call_args_list[3].args[0])
        with patch.object(release, "api", side_effect=[{"id": 20}, [{"workflow_runs": []}]]):
            with self.assertRaisesRegex(ValueError, "No successful trusted"):
                release.select_run(REPO, SHA)

    def test_archive_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def write_archive(path, binary="habibi", bad_member=None, wrong_arch=False):
                if "apple" in path.name:
                    header = bytes.fromhex("cffaedfe 0c000001 00000000 02000000")
                else:
                    machine = 62 if "x86_64" in path.name else 183
                    header = b"\x7fELF\x02\x01" + bytes(12) + bytes([machine, 0])
                if wrong_arch:
                    header = b"\x7fELF\x02\x01" + bytes(12) + bytes([3, 0])
                with tarfile.open(path, "w:gz") as archive:
                    names = [binary, "README.md", "docs/pi-secure-LICENSE", "QuickJS-LICENSE"]
                    for name in names:
                        info = tarfile.TarInfo(name)
                        info.mode = 0o755 if name == binary else 0o644
                        data = header if name == binary else b"abc"
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
                    if bad_member:
                        archive.addfile(tarfile.TarInfo(bad_member))

            for target in release.TARGETS:
                write_archive(root / f"habibi-v1.2.3-{target}.tar.gz")
            release.validate_archives(root, "v1.2.3")
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.4")
            (root / "unexpected").touch()
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.3")
            (root / "unexpected").unlink()
            for path in root.glob("habibi-v*.tar.gz"):
                write_archive(path, wrong_arch=True)
                with self.assertRaisesRegex(ValueError, "architecture"):
                    release.validate_archives(root, "v1.2.3")
                write_archive(path)
            archive = next(root.glob("habibi-v*.tar.gz"))
            write_archive(archive, "habibi-blood")
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.3")
            write_archive(archive, bad_member="../../unexpected")
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.3")
            # Reject symlink entries even when their names look legitimate.
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("habibi", "README.md", "docs/pi-secure-LICENSE", "QuickJS-LICENSE"):
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.SYMTYPE
                    info.linkname = "/etc/passwd"
                    tar.addfile(info)
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.3")
            archive.unlink()
            with self.assertRaises(ValueError):
                release.validate_archives(root, "v1.2.3")


if __name__ == "__main__":
    unittest.main()
