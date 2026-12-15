import base64
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        shutil.copytree(catalog.CHANNEL / "apps", self.root / "apps")
        shutil.copyfile(catalog.CHANNEL / catalog.NAME, self.root / catalog.NAME)

    def test_release_consistency(self):
        target = catalog.build(self.root)
        data = catalog.verified(target)
        self.assertEqual(data["apps"], catalog.entries(self.root))
        self.assertEqual(data["keyId"], catalog.KEY_ID)
        self.assertGreaterEqual(data["sequence"], 1)

    def test_changed_signature_or_manifest_fails(self):
        for file in [self.root / catalog.NAME, self.root / "apps/mediaupload.json"]:
            with self.subTest(path=file):
                original = file.read_bytes()
                value = json.loads(original)
                value["signature"] = base64.b64encode(bytes(64)).decode()
                file.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    catalog.build(self.root)
                file.write_bytes(original)

    def test_next_publication_and_downgrade(self):
        apps = catalog.entries(self.root)
        target = self.root / catalog.NAME
        target.unlink()
        key = self.root / "temporary.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)],
            check=True,
        )
        pub = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])
        with (
            patch.object(catalog, "RELEASE_KEY", pub),
            patch.object(catalog, "KEY_ID", hashlib.sha256(pub).hexdigest()[:16]),
            patch.object(catalog, "entries", return_value=apps),
        ):
            catalog.build(self.root, key)
            self.assertEqual(catalog.verified(target)["sequence"], 1)
            catalog.build(self.root, key)
            self.assertEqual(catalog.verified(target)["sequence"], 1)
            apps[0]["version"] = "42.0.0"
            with self.assertRaises(ValueError):
                catalog.build(self.root)
            catalog.build(self.root, key)
            self.assertEqual(catalog.verified(target)["sequence"], 2)
            before = target.read_bytes()
            apps[0]["version"] = "1.0.0"
            with self.assertRaises(ValueError):
                catalog.build(self.root, key)
            self.assertEqual(target.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
