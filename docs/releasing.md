# Releasing Habibi

1. Update `version` in `blood/package.blood`, `app_version()` in `blood/main.blood`
   and the website. Prepend `# Habibi vX.Y.Z` and release notes to `RELEASE_NOTES.md`,
   ending the section with a separate `---` line. Only the first section is published.
2. Run the build and tests in the [guide](../blood/README.md) and the
   `scripts/test_*.py` checks. Review the installer with `sh -n scripts/install.sh`.
3. Push to `main` and wait for CI on Linux x86-64, Linux ARM64 and Apple Silicon.
   Check the exact commit and the [Pages deployment](https://habibiailabs.github.io/habibi-code/install.sh).
4. Tag the tested commit. For example, from a clean, up-to-date `main`:

   ```sh
   git tag -a v0.11.0 -m 'Habibi v0.11.0'
   git push origin v0.11.0
   ```

5. Watch **Release**. Verify the release contains the three archives,
   `install.sh` and `SHA256SUMS`. Check the digests and run the live installer
   with a temporary `HABIBI_INSTALL_DIR`. Verify `habibi --version`.

CI verifies the Blood toolchain and QuickJS source hashes, checks the package,
runs tests and lint, and exercises each release binary on its native platform.
The x86-64 job also checks compatibility with the pinned v0.10.0 executable.
The HTML screenshot test requires Chrome or Chromium and is skipped on Linux
ARM64 runners without a browser.

Release selects artifacts only from a successful `main` push or manual run
in this repository for the exact tag commit. PR runs, other branches and
expired artifacts are ineligible. If artifacts have expired, run CI again on
the same `main` commit before retrying Release. Release never rebuilds the
executable or replaces an already published version.

Each `habibi-vX.Y.Z-TARGET.tar.gz` contains `habibi`, the terminal guide,
`QuickJS-LICENSE` and `docs/pi-secure-LICENSE`. Targets:

- `x86_64-unknown-linux-gnu`
- `aarch64-unknown-linux-gnu`
- `aarch64-apple-darwin`

The macOS executable uses system frameworks and is not notarized.
