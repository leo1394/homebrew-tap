#!/usr/bin/env python3
"""Test a generated candidate in a disposable Homebrew installation."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile

import tap


def command(*args, cwd=None):
    try:
        return subprocess.check_output(args, cwd=cwd, text=True).strip()
    except subprocess.CalledProcessError as error:
        print(error.output, flush=True)
        raise


def verify_janus(path):
    # Verify the signed binaries before Homebrew runs any completion generators.
    with tempfile.TemporaryDirectory() as d, tarfile.open(path, "r:gz") as archive:
        expected = {"bin/janus", "libexec/janus-keychain", "libexec/janus-keychain-migrate"}
        for member in archive:
            tap.require(member.isfile() and member.size <= 128 << 20, "unexpected release member")
            if member.name not in expected:
                tap.require(member.name in {"share/janus/install.sh", "SHA256SUMS"}, "unexpected file")
                continue
            expected.remove(member.name)
            target = Path(d) / Path(member.name).name
            target.write_bytes(archive.extractfile(member).read())
            target.chmod(0o700)
            tap.require(set(command("lipo", "-archs", target).split()) == {"arm64", "x86_64"}, "not universal")
            for arch in ("arm64", "x86_64"):
                command("codesign", "--verify", "--strict", "--arch", arch, "--check-notarization",
                        "-R", '=anchor apple generic and certificate leaf[subject.OU] = "9DL29GTL2M" and notarized',
                        target)
        tap.require(not expected, "missing Janus executable")


def check(name, prefix):
    c = tap.config(name)
    work = tap.ROOT / ".work" / name
    meta = json.loads((work / "metadata.json").read_text())
    version = meta["version"]
    tap.require(meta["name"] == name, "package mismatch")
    tap.version(version)
    system = "macos" if platform.system() == "Darwin" else "linux"
    arch = "arm" if platform.machine() in {"arm64", "aarch64"} else "intel"
    url, expected = meta["files"].get("universal") or meta["files"][system + "." + arch]
    source = work / url.rsplit("/", 1)[1]
    tap.require(tap.sha(source.read_bytes()) == expected, "cache changed")
    if name == "janus":
        verify_janus(source)
    os.environ.update(HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1",
                      HOMEBREW_NO_INSTALL_CLEANUP="1", HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK="1",
                      GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    os.environ.pop("HOMEBREW_NO_INSTALL_FROM_API", None)
    brew = prefix / "bin/brew"
    tap.require(Path(command(brew, "--prefix")).resolve() == prefix.resolve(), "unexpected brew prefix")
    tap.require(not (Path(command(brew, "--cellar")) / name).exists(), "use a clean runner")
    checkout = Path(command(brew, "--repository")) / "Library/Taps/leo1394/homebrew-tap"
    tap.require(not checkout.exists(), "tap exists, use a clean runner")
    (checkout / "Formula").mkdir(parents=True)
    formula = checkout / "Formula" / (name + ".rb")
    formula.write_text(tap.render(c, meta))
    command("git", "init", "-q", checkout)
    command("git", "-C", checkout, "remote", "add", "origin", "https://github.com/" + tap.TAP + ".git")
    command("git", "-C", checkout, "add", "Formula")
    command("git", "-C", checkout, "-c", "user.name=Tap Test", "-c", "user.email=test@localhost",
            "commit", "-qm", "Check candidate")
    pkg = "leo1394/tap/" + name
    if subprocess.run([brew, "help", "trust"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        command(brew, "trust", "--formula", pkg)
    cache = Path(command(brew, "--cache", "--formula", pkg))
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not cache.exists():
        shutil.copyfile(source, cache)
    tap.require(tap.sha(cache.read_bytes()) == expected, "incorrect Homebrew cache entry")
    build = c.get("bottle") and system == "macos"
    command(brew, "install", *(["--build-bottle"] if build else []), "--formula", pkg)
    command(brew, "test", pkg)
    out = work / "tested"
    out.mkdir()
    if build:
        command(brew, "bottle", "--skip-relocation", "--no-rebuild", "--json",
                "--root-url", f"https://github.com/{tap.TAP}/releases/download/{name}-v{version}", pkg, cwd=out)
        result, = out.glob("*.bottle.json")
        data, = json.loads(result.read_text()).values()
        (tag, info), = data["bottle"]["tags"].items()
        filename = f"{name}-{version}.{tag}.bottle.tar.gz"
        tap.require(info["filename"] == filename and Path(info["local_filename"]).name == info["local_filename"],
                    "unexpected bottle filename")
        path = out / info["local_filename"]
        tap.require(tap.sha(path.read_bytes()) == info["sha256"], "local bottle digest mismatch")
        path.rename(out / filename)
        result.unlink()
    (out / "metadata.json").write_bytes(tap.canonical(meta))
    print("PASS", pkg, version, system, arch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--prefix", type=Path, required=True)
    args = parser.parse_args()
    tap.require(os.getenv("GITHUB_ACTIONS") == "true" or args.prefix.resolve().is_relative_to(tap.ROOT / ".work"),
                "local checks require an isolated prefix under .work")
    check(args.name, args.prefix)
