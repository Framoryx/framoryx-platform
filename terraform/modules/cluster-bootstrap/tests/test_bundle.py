import hashlib
import io
import os
from pathlib import Path
import re
import stat
import tarfile
import tempfile
import textwrap
import unittest
from unittest.mock import patch


class BootstrapBundleTests(unittest.TestCase):
    def source(self, root):
        text = (Path(__file__).parents[1] / "buildspec.tf").read_text()
        body = re.search(r"bundle_command = <<-PYTHON\n(.*?)\n\s*PYTHON", text, re.S)[1]
        shell = textwrap.dedent(body)
        self.assertTrue(shell.startswith("python3 - <<'PY'\n"))
        self.assertTrue(shell.endswith("\nPY"))
        return compile(shell.split("\n", 1)[1][:-3].replace("/tmp/platform-bundle.tar.gz", str(root / "bundle.tar.gz")).replace("/tmp/platform", str(root / "platform")), "bundle-command", "exec")

    def archive(self, members):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for name, data, kind in members:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.REGTYPE:
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
                else:
                    info.linkname = "../outside"
                    archive.addfile(info)
        return output.getvalue()

    def execute(self, root, payload, **overrides):
        env = dict(BUNDLE_KEY="bootstrap/run/bundle.tar.gz", BUNDLE_VERSION="version-fixed", BUNDLE_SHA256=hashlib.sha256(payload).hexdigest(), ARTIFACT_BUCKET="sample-private-artifacts")
        env.update(overrides)
        calls = []
        self.download_calls = calls

        def download(arguments, **kwargs):
            calls.append(arguments)
            Path(arguments[-1]).write_bytes(payload)

        with patch.dict(os.environ, env), patch("subprocess.run", side_effect=download):
            exec(self.source(root), {})
        return calls

    def test_versioned_archive_is_verified_and_extracted_privately(self):
        payload = self.archive([("scripts/bootstrap-kubernetes.py", b"print('fixture')", tarfile.REGTYPE)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = self.execute(root, payload)
            self.assertEqual(calls[0][calls[0].index("--version-id") + 1], "version-fixed")
            self.assertEqual(calls[0][calls[0].index("--key") + 1], "bootstrap/run/bundle.tar.gz")
            extracted = root / "platform/scripts/bootstrap-kubernetes.py"
            self.assertEqual(extracted.read_bytes(), b"print('fixture')")
            self.assertEqual(stat.S_IMODE(extracted.stat().st_mode), 0o600)
            self.assertFalse((root / "bundle.tar.gz").exists())

    def test_invalid_bundle_identity_is_rejected_before_download(self):
        payload = self.archive([])
        cases = [dict(BUNDLE_KEY="other/bundle.tar.gz"), dict(BUNDLE_KEY="bootstrap/../state.tar.gz"), dict(BUNDLE_VERSION=""), dict(BUNDLE_VERSION="null"), dict(BUNDLE_SHA256="invalid")]
        for overrides in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(SystemExit):
                    self.execute(Path(directory), payload, **overrides)
                self.assertEqual(self.download_calls, [])

    def test_checksum_mismatch_does_not_extract(self):
        payload = self.archive([("entry.py", b"fixture", tarfile.REGTYPE)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(SystemExit):
                self.execute(root, payload, BUNDLE_SHA256="0" * 64)
            self.assertFalse((root / "platform").exists())

    def test_absolute_and_parent_paths_are_rejected(self):
        for name in ["../outside", "/absolute", "scripts/../../outside"]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                payload = self.archive([(name, b"fixture", tarfile.REGTYPE)])
                with self.assertRaises(SystemExit):
                    self.execute(root, payload)
                self.assertFalse((root / "outside").exists())

    def test_links_and_special_files_are_rejected(self):
        for kind in [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE]:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                payload = self.archive([("unsafe", b"", kind)])
                with self.assertRaises(SystemExit):
                    self.execute(root, payload)
                self.assertFalse((root / "platform/unsafe").exists())

    def test_duplicate_entries_are_rejected(self):
        payload = self.archive([("entry.py", b"first", tarfile.REGTYPE), ("entry.py", b"second", tarfile.REGTYPE)])
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(SystemExit):
            self.execute(Path(directory), payload)


if __name__ == "__main__":
    unittest.main()
