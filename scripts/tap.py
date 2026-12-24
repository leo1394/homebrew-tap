#!/usr/bin/env python3
"""Discover public releases, render pinned Formulae and publish tested updates."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TAP = "leo1394/homebrew-tap"
SEMVER = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
HEX = r"[a-f0-9]{64}"
SLUG = r"[a-z][a-z0-9-]*"
PLATFORMS = ("macos.arm", "macos.intel", "linux.arm", "linux.intel")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def api(path, body=None):
    args = ["gh", "api", path]
    if body is not None:
        args += ["--method", "PUT", "--input", "-"]
    return json.loads(subprocess.check_output(args, input=canonical(body) if body else None, timeout=90))


def fetch(url, expected=None):
    # Only fixed, public HTTPS origins. Do not forward GitHub credentials.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "asset"
        subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                        "--retry", "2", "--connect-timeout", "15", "--max-time", "240",
                        "--max-filesize", str(256 << 20), "-o", path, url], check=True)
        data = path.read_bytes()
    require(data and (not expected or sha(data) == expected), f"checksum mismatch: {url}")
    return data


def config(name):
    require(re.fullmatch(SLUG, name), "invalid package name")
    c = json.loads((ROOT / "packages" / (name + ".json")).read_text())
    require(not set(c) - {"repository", "description", "license", "template", "assets", "tag_file", "bottle"},
            "unknown package setting")
    require(re.fullmatch(r"[\w-]+/[\w.-]+", c["repository"], re.ASCII), "invalid repository")
    require(re.fullmatch(SLUG, c["template"]), "invalid template")
    require(isinstance(c.get("bottle", False), bool), "invalid bottle setting")
    require(not c.get("bottle") or name == "janus", "bottle verification unavailable")
    require(bool(c.get("assets")) != bool(c.get("tag_file")), "choose assets or a tag file")
    if "tag_file" in c:
        require(re.fullmatch(r"(?:[\w-]+/)*" + re.escape(name), c["tag_file"]), "invalid tag file")
    else:
        keys = set(c["assets"])
        require(keys == {"universal"} or (keys <= set(PLATFORMS) and "macos.arm" in keys),
                "unsupported platform map")
    return c


def version(v):
    require(re.fullmatch(SEMVER, v), "expected a stable version")
    return tuple(map(int, v.split(".")))


def latest(c):
    repo = c["repository"]
    info = api(f"repos/{repo}")
    require(info["visibility"] == "public" and info["full_name"].lower() == repo.lower(),
            "unavailable public repository")
    if "tag_file" in c:
        tags = api(f"repos/{repo}/tags?per_page=100")
        stable = [t for t in tags if re.fullmatch("v" + SEMVER, t["name"])]
        t = max(stable, key=lambda t: version(t["name"][1:]))
        commit = t["commit"]["sha"]
        require(re.fullmatch("[a-f0-9]{40}", commit), "invalid upstream commit")
        return t["name"][1:], commit
    release = api(f"repos/{repo}/releases/latest")
    tag = release["tag_name"]
    require(not release["draft"] and not release["prerelease"] and re.fullmatch("v" + SEMVER, tag),
            "expected public stable release")
    return tag[1:], release["assets"]


def asset_digest(assets, name):
    rows = [a for a in assets if a["name"] == name]
    require(len(rows) == 1 and rows[0]["state"] == "uploaded" and 0 < rows[0]["size"] <= 256 << 20,
            f"missing or ambiguous asset: {name}")
    digest = rows[0].get("digest") or ""
    require(re.fullmatch("sha256:" + HEX, digest), f"missing GitHub digest: {name}")
    return digest[7:]


def metadata(name, c, release, verify=False, cache=None):
    v, assets = release
    version(v)
    repo = c["repository"]
    files = {}
    if "tag_file" in c:
        url = f"https://raw.githubusercontent.com/{repo}/{assets}/{c['tag_file']}"
        files["universal"] = [url, sha(fetch(url))]
    else:
        base = f"https://github.com/{repo}/releases/download/v{v}/"
        manifest = {}
        if any(a["name"] == "SHA256SUMS" for a in assets):
            for line in fetch(base + "SHA256SUMS", asset_digest(assets, "SHA256SUMS")).decode().splitlines():
                parts = line.split()
                if not parts:
                    continue
                require(len(parts) == 2 and re.fullmatch(HEX, parts[0]), "bad checksum line")
                key = parts[1].lstrip("*")
                require(key not in manifest, "duplicate checksum")
                manifest[key] = parts[0]
        for platform, pattern in c["assets"].items():
            filename = pattern.replace("{version}", v)
            require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", filename), "unsafe asset name")
            digest = asset_digest(assets, filename)
            # Some projects add bottles after publishing their standalone checksums.
            if manifest and not filename.endswith(".bottle.tar.gz"):
                require(filename in manifest, f"missing release checksum: {filename}")
            require(manifest.get(filename, digest) == digest, "release digest disagreement")
            files[platform] = [base + filename, digest]
    if verify:
        for url, digest in files.values():
            data = fetch(url, digest)
            if cache:
                (cache / url.rsplit("/", 1)[1]).write_bytes(data)
    return {"name": name, "version": v, "files": files}


def render(c, meta, bottle=None):
    name, v, files = meta["name"], meta["version"], meta["files"]
    version(v)
    klass = "".join(s.capitalize() for s in name.split("-"))
    lines = ["# Generated by scripts/tap.py. Edit packages/ and templates/.",
             f"class {klass} < Formula", '  desc "' + c["description"] + '"',
             f'  homepage "https://github.com/{c["repository"]}"',
             f'  version "{v}"', f'  license "{c["license"]}"', ""]
    def source(platform, indent):
        url, digest = files[platform]
        option = "" if url.endswith(".tar.gz") else ", using: :nounzip"
        lines.extend([indent + f'url "{url}"{option}', indent + f'sha256 "{digest}"'])
    if "universal" in files:
        source("universal", "  ")
    else:
        for osname in ("macos", "linux"):
            platforms = [p for p in PLATFORMS if p.startswith(osname + ".") and p in files]
            if not platforms:
                continue
            lines.append(f"  on_{osname} do")
            for platform in platforms:
                if len(platforms) == 1:
                    source(platform, "    ")
                else:
                    lines.append(f'    on_{platform.split(".")[1]} do')
                    source(platform, "      ")
                    lines.append("    end")
            lines.append("  end")
    if bottle:
        tag, digest = bottle
        require(re.fullmatch("[a-z0-9_]+", tag) and re.fullmatch(HEX, digest), "invalid bottle metadata")
        lines.extend(["", "  bottle do",
                      f'    root_url "https://github.com/{TAP}/releases/download/{name}-v{v}"',
                      f'    sha256 cellar: :any_skip_relocation, {tag}: "{digest}"', "  end"])
    template = (ROOT / "templates" / (c["template"] + ".rb")).read_text()
    return "\n".join(lines) + "\n\n" + template


def installed_version(text):
    if not text:
        return "0.0.0"
    versions = re.findall(r'^  version "(' + SEMVER + ')"$', text, re.M)
    require(len(versions) == 1, "cannot identify existing Formula version")
    return versions[0]


def discover(selected, refresh):
    require(not selected or re.fullmatch(SLUG, selected), "invalid package name")
    pending, failed = [], []
    for path in sorted((ROOT / "packages").glob("*.json")):
        name = path.stem
        if selected and name != selected:
            continue
        try:
            c = config(name)
            v, _ = latest(c)
            formula = ROOT / "Formula" / (name + ".rb")
            old = installed_version(formula.read_text() if formula.exists() else "")
            require(version(v) >= version(old), "refusing downgrade")
            print(f"{name}: {old} -> {v}", file=sys.stderr)
            if v != old or refresh:
                pending.append({"name": name, "version": v})
        except Exception as error:
            print(f"::error::{name}: {error}", file=sys.stderr)
            failed.append(name)
    if selected:
        require((ROOT / "packages" / (selected + ".json")).is_file(), "unknown package")
    result = json.dumps(pending, separators=(",", ":"))
    print(result)
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("matrix=" + result, file=out)
            print("failed=" + str(bool(failed)).lower(), file=out)
    elif failed:
        raise ValueError("discovery incomplete")


def candidate(name, expected, directory):
    c = config(name)
    release = latest(c)
    require(not expected or release[0] == expected, "release changed after discovery")
    directory.mkdir(parents=True, exist_ok=True)
    meta = metadata(name, c, release, verify=True, cache=directory)
    (directory / "metadata.json").write_bytes(canonical(meta))
    path = directory / (name + ".rb")
    path.write_text(render(c, meta))
    subprocess.run(["ruby", "-c", path], check=True)
    print(name, meta["version"], "verified", len(meta["files"]), "assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["discover", "prepare"])
    parser.add_argument("name", nargs="?", default="")
    parser.add_argument("--expected")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--work", type=Path, default=ROOT / ".work")
    args = parser.parse_args()
    if args.action == "discover":
        discover(args.name, args.refresh)
    else:
        candidate(args.name, args.expected, args.work / args.name)
