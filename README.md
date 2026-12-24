# Homebrew Tap

Install the packages you need. Homebrew fetches this small tap and prebuilt files without cloning the application repositories or compiling locally.

```sh
brew install leo1394/tap/janus
brew install leo1394/tap/agenux
brew install leo1394/tap/ferrie
brew install leo1394/tap/gits
```

[Janus Confidential CLI](https://github.com/leo1394/homebrew-janus) supports macOS 14 or later on Apple Silicon and Intel. Use `janus version` to check the installation and `janus upgrade` to update the CLI and installed plugins. Existing `leo1394/janus/janus` installations can keep their original tap. For Ubuntu or macOS without Homebrew, see the [standalone installation instructions](https://github.com/leo1394/homebrew-janus#ubuntu-quick-start).

Agenux supports Apple Silicon on macOS 15 or later and Linux on ARM64 or x86-64. Update this installation with `brew upgrade leo1394/tap/agenux`. Use the same fully qualified form for Ferrie and Gits. Install only one copy of each tool across taps.

## Distribution

[Update Homebrew packages](https://github.com/leo1394/homebrew-tap/actions/workflows/update.yml) checks public upstreams every 15 minutes. Scheduled runs can be delayed. The upstream publishes a stable GitHub release and needs no credentials for this tap. Gits uses a single script pinned to the commit of its latest stable tag.

1. Discovery compares stable versions and skips unchanged packages. A failed upstream check does not block other projects.
2. A disposable macOS runner verifies asset digests, checks any published SHA256SUMS, installs the candidate and runs `brew test`. Janus also requires notarized universal binaries and gets a bottle built here.
3. A separate job rechecks the release, validates the tested metadata and regenerates the Formula from this repository. It publishes verified bottles under package-specific tags and commits only the affected Formula. It refuses downgrades and changed binaries for a published version.

To retry, run the workflow on main with a package name. Select **refresh** to retest the current version after editing a template, and **dry_run** to preview without publishing. Existing release assets are never overwritten. Review a changed upstream artifact before publishing it as a new version.

## Add a package

Register a public repository in `packages/<name>.json`. For a standalone executable with a stable `vX.Y.Z` release and a `--version` command, use the binary template.

```json
{
  "repository": "owner/example",
  "description": "Inspect example data",
  "license": "MIT",
  "template": "binary",
  "assets": {
    "macos.arm": "example_{version}_darwin_arm64",
    "macos.intel": "example_{version}_darwin_amd64",
    "linux.arm": "example_{version}_linux_arm64",
    "linux.intel": "example_{version}_linux_amd64"
  }
}
```

For custom layouts, add an installation and test fragment under `templates/`. Keep version assertions relative to Homebrew's `version`. Keep generated files in `Formula/` out of manual edits. Private repositories require a separate private distribution channel.

Run `python3 -m unittest discover -s tests` offline. With GitHub CLI authenticated, run `python3 scripts/tap.py discover` to inspect pending updates without writing to GitHub.
