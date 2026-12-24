import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish
import tap


def asset(name, data):
    return {"name": name, "state": "uploaded", "size": len(data), "digest": "sha256:" + tap.sha(data)}


def archive(contents):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as out:
        for name, data in contents.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            out.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Distribution(unittest.TestCase):
    def setUp(self):
        self.c = tap.config("janus")
        self.repo = self.c["repository"]
        self.public = {"visibility": "public", "full_name": self.repo}
        self.name = "janus_1.2.3_darwin_universal.tar.gz"
        self.assets = [asset(self.name, b"upstream")]
        self.release = ("1.2.3", self.assets)
        self.meta = tap.metadata("janus", self.c, self.release)

    def test_all_configs_are_static(self):
        for path in (tap.ROOT / "packages").glob("*.json"):
            c = tap.config(path.stem)
            self.assertNotIn("version", c)
            text = (tap.ROOT / "templates" / (c["template"] + ".rb")).read_text()
            self.assertIn("version", text)
            self.assertNotRegex(text, r"\d+\.\d+\.\d+")
        with self.assertRaises(ValueError):
            tap.config("../test")

    def test_private_and_ineligible(self):
        with patch.object(tap, "api", return_value={"visibility": "private"}):
            with self.assertRaises(ValueError):
                tap.latest(self.c)
        for tag, draft, pre in (("v1.0.0", True, False), ("v1.0.0", False, True),
                                ("v1.0.0-rc.1", False, False), ("v1..0", False, False)):
            r = {"tag_name": tag, "draft": draft, "prerelease": pre}
            with patch.object(tap, "api", side_effect=[self.public, r]), self.assertRaises(ValueError):
                tap.latest(self.c)

    def test_tag_uses_commit(self):
        c = tap.config("gits")
        info = {"visibility": "public", "full_name": c["repository"]}
        tags = [{"name": "v" + v, "commit": {"sha": "a" * 40}} for v in ("0.9.0", "0.10.0", "1.0.0-beta")]
        with patch.object(tap, "api", side_effect=[info, tags]), patch.object(tap, "fetch", return_value=b"script"):
            meta = tap.metadata("gits", c, tap.latest(c))
            self.assertEqual(meta["version"], "0.10.0")
            self.assertIn("a" * 40 + "/bin/gits", meta["files"]["universal"][0])

    def test_missing_and_corrupt_assets(self):
        for assets in ([], self.assets * 2, [dict(self.assets[0], state="pending")],
                       [dict(self.assets[0], digest=None)]):
            with self.assertRaises(ValueError):
                tap.metadata("janus", self.c, ("1.2.3", assets))
        wrong = ("0" * 64 + "  " + self.name + "\n").encode()
        with patch.object(tap, "fetch", return_value=wrong), self.assertRaises(ValueError):
            tap.metadata("janus", self.c, ("1.2.3", self.assets + [asset("SHA256SUMS", wrong)]))

    def test_bottle_integrity(self):
        binaries = {"bin/janus": b"a", "libexec/janus-keychain": b"b", "libexec/janus-keychain-migrate": b"c"}
        source = archive(binaries)
        files = {**binaries, "INSTALL_RECEIPT.json": b'{"source":{"tap":"leo1394/tap"}}',
                 ".brew/janus.rb": tap.render(self.c, self.meta).encode()}
        for change in ({}, {"../unexpected": b"bad"}, {".brew/janus.rb": b"bad"},
                       {"INSTALL_RECEIPT.json": b'{"source":{"tap":"other/tap"}}'}, {"bin/janus": b"evil"}):
            data = archive({"janus/1.2.3/" + k: v for k, v in {**files, **change}.items()})
            if change:
                with self.assertRaises(ValueError):
                    publish.validate_bottle(self.c, self.meta, data, source)
            else:
                publish.validate_bottle(self.c, self.meta, data, source)

    def test_publish_rejects_stale_or_downgrade(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tap, "latest", return_value=self.release):
            d = Path(tmp)
            (d / "metadata.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "changed after testing"):
                publish.publish("janus", d, False, False)
            (d / "metadata.json").write_bytes(tap.canonical(self.meta))
            for v in ("1.2.4", "1.2.3"):
                with patch.object(tap, "installed_version", return_value=v), self.assertRaises(ValueError):
                    publish.publish("janus", d, False, False)

    def test_render(self):
        text = tap.render(self.c, self.meta, ("arm64_sequoia", "1" * 64))
        self.assertIn("leo1394/homebrew-tap/releases/download/janus-v1.2.3", text)
        self.assertEqual(tap.installed_version(text), "1.2.3")
        self.assertNotIn("1.2.3", text.split("test do")[1])


if __name__ == "__main__":
    unittest.main()
