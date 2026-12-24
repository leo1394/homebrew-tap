#!/usr/bin/env python3
"""Write only a reviewed template filled from freshly checked public metadata."""
import argparse
import base64
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import time

import tap
from tap import require


def members(data, prefix=""):
    files = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for m in archive:
            if m.isdir() and m.name == prefix.rstrip("/"):
                continue
            total += m.size
            require(total <= 256 << 20 and m.name.startswith(prefix), "bad archive root or size")
            path = m.name[len(prefix):]
            require(".." not in PurePosixPath(path).parts and not path.startswith("/"), "unsafe path")
            if m.isdir():
                continue
            require(m.isfile() and str(PurePosixPath(path)) == path and path not in files, "bad archive entry")
            files[path] = archive.extractfile(m).read()
    return files


def validate_bottle(c, meta, data, source):
    name, v = meta["name"], meta["version"]
    files = members(data, f"{name}/{v}/")
    require(json.loads(files["INSTALL_RECEIPT.json"])["source"]["tap"] == "leo1394/tap", "wrong bottle owner")
    require(files[f".brew/{name}.rb"] == tap.render(c, meta).encode(), "untested embedded Formula")
    if name == "janus":
        binaries = {"bin/janus", "libexec/janus-keychain", "libexec/janus-keychain-migrate"}
        extra = {"INSTALL_RECEIPT.json", ".brew/janus.rb", "sbom.spdx.json", "share/man/man1/janus.1",
                 "share/zsh/site-functions/_janus", "share/fish/vendor_completions.d/janus.fish",
                 "etc/bash_completion.d/janus"}
        require(set(files) <= binaries | extra, "unexpected bottle files")
        original = members(source)
        for path in binaries:
            require(files[path] == original[path], "bottle replaced " + path)


def gh(*args):
    return subprocess.check_output(["gh", "release", *args, "--repo", tap.TAP], text=True, timeout=240)


def bottle(c, meta, directory, apply):
    name, v = meta["name"], meta["version"]
    tag = f"{name}-v{v}"
    pattern = re.compile(re.escape(f"{name}-{v}.") + r"([a-z0-9_]+)\.bottle\.tar\.gz")
    local, = directory.glob("*.bottle.tar.gz")
    require(pattern.fullmatch(local.name) and not local.is_symlink(), "invalid bottle filename")
    source = tap.fetch(*meta["files"]["universal"])
    validate_bottle(c, meta, local.read_bytes(), source)
    if not apply:
        return pattern.fullmatch(local.name)[1], tap.sha(local.read_bytes())
    # Reuse an already published, verified bottle after a failed Formula commit.
    # Never replace existing release assets.
    releases = tap.api(f"repos/{tap.TAP}/releases?per_page=100")
    existing = next((r for r in releases if r["tag_name"] == tag), None)
    if not existing:
        gh("create", tag, "--draft", "--title", tag, "--target", "main",
           "--notes", f'Homebrew bottle for https://github.com/{c["repository"]}/releases/tag/v{v}')
    def view():
        return json.loads(gh("view", tag, "--json", "assets,isDraft,isPrerelease"))
    release = view()
    require(not release["isPrerelease"], "unexpected prerelease")
    assets = {a["name"]: a for a in release["assets"]}
    names = [n for n in assets if pattern.fullmatch(n)]
    require(len(names) <= 1 and set(assets) <= set(names + ["SHA256SUMS"]), "unexpected release assets")
    if not names:
        require(release["isDraft"] and not assets, "incomplete public bottle release")
        gh("upload", tag, local)
    filename = names[0] if names else local.name
    with tempfile.TemporaryDirectory() as temp:
        gh("download", tag, "--pattern", filename, "--dir", temp)
        uploaded = (Path(temp) / filename).read_bytes()
        validate_bottle(c, meta, uploaded, source)
        digest = tap.sha(uploaded)
        if not names:
            require(digest == tap.sha(local.read_bytes()), "upload digest mismatch")
        manifest = Path(temp) / "SHA256SUMS"
        expected = f"{digest}  {filename}\n"
        if "SHA256SUMS" not in assets:
            require(release["isDraft"], "missing published checksums")
            manifest.write_text(expected)
            gh("upload", tag, manifest)
            manifest.unlink()
        gh("download", tag, "--pattern", "SHA256SUMS", "--dir", temp)
        require(manifest.read_text() == expected, "incorrect bottle checksum")
    if release["isDraft"]:
        gh("edit", tag, "--draft=false", "--latest=false")
    require(not view()["isDraft"], "bottle release is still a draft")
    return pattern.fullmatch(filename)[1], digest


def publish(name, directory, apply, refresh):
    c = tap.config(name)
    current = tap.latest(c)
    meta = tap.metadata(name, c, current)
    require((directory / "metadata.json").read_bytes() == tap.canonical(meta), "release changed after testing")
    v = meta["version"]
    relative = f"Formula/{name}.rb"
    path = tap.ROOT / relative
    old = path.read_text() if path.exists() else ""
    previous = tap.installed_version(old)
    require(tap.version(v) >= tap.version(previous), "downgrade blocked")
    if v == previous:
        require(refresh, "version already installed")
        require(all(d in old for _, d in meta["files"].values()), "refusing changed same-version binaries")
    built = bottle(c, meta, directory, apply) if c.get("bottle") else None
    content = tap.render(c, meta, built)
    subprocess.run(["ruby", "-c"], input=content.encode(), check=True)
    if not apply:
        (directory.parent / f"{name}.candidate.rb").write_text(content)
        return
    require(tap.latest(c)[0] == v, "upstream advanced during publication")
    endpoint = f"repos/{tap.TAP}/contents/{relative}"
    for attempt in range(3):
        listing = tap.api(f"repos/{tap.TAP}/contents/Formula")
        found = next((item for item in listing if item["path"] == relative), None)
        body = {"message": f"Update {name} to {v}", "branch": "main",
                "content": base64.b64encode(content.encode()).decode()}
        if found:
            remote = tap.api(endpoint)
            before = base64.b64decode(remote["content"]).decode()
            if before == content:
                print("Already current", name, v)
                return
            require(before == old, "concurrent Formula change")
            body["sha"] = remote["sha"]
        else:
            require(not old, "Formula removed during test")
        try:
            result = tap.api(endpoint, body)
            break
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            time.sleep(3)
    readback = tap.api(endpoint + "?ref=" + result["commit"]["sha"])
    require(base64.b64decode(readback["content"]) == content.encode(), "Formula readback failed")
    print("Published", name, v, result["commit"]["html_url"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    publish(args.name, args.directory, args.apply, args.refresh)
