#!/bin/sh
# Installs a checksum-verified release. Requires curl, tar, and sha256sum or shasum.
set -eu
fail() { printf 'habibi: %s\n' "$*" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || fail 'curl is required'
command -v tar >/dev/null 2>&1 || fail 'tar is required'
if command -v sha256sum >/dev/null 2>&1; then hash_command=sha256sum
elif command -v shasum >/dev/null 2>&1; then hash_command=shasum
else fail 'sha256sum or shasum is required'; fi

case "$(uname -s)" in
    Linux) platform=unknown-linux-gnu ;;
    Darwin) platform=apple-darwin ;;
    *) fail 'supported systems: Linux and macOS' ;;
esac
case "$(uname -m)" in
    x86_64|amd64) arch=x86_64 ;;
    arm64|aarch64) arch=aarch64 ;;
    *) fail 'supported architectures: x86-64 and ARM64' ;;
esac
repo=https://github.com/habibiailabs/habibi-code
fetch() { curl --proto '=https' --tlsv1.2 --connect-timeout 10 --max-time 120 --retry 2 -fsSL "$@"; }
version=${HABIBI_VERSION:-}
if [ -z "$version" ]; then
    url=$(fetch -I -o /dev/null -w '%{url_effective}' "$repo/releases/latest") || fail 'cannot find the latest release'
    version=${url##*/}
fi
case "$version" in *[!v0-9.]*) fail 'Invalid release tag' ;; esac
printf '%s\n' "$version" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' || fail 'HABIBI_VERSION must be a stable tag such as v0.11.0'
binary=habibi
login=chatgpt
case "$version" in
    v0.[0-9].*|v0.10.*)
        # Pinned legacy releases and the transition before v0.11.0 goes live.
        case "${HABIBI_VARIANT:-rust}" in
            rust)
                if [ "$platform" = unknown-linux-gnu ]; then platform=unknown-linux-musl; fi
                login=codex ;;
            blood)
                [ "$platform" = unknown-linux-gnu ] && [ "$version" = v0.10.0 ] || fail 'The separate Blood build was published for Linux in v0.10.0'
                binary=habibi-blood ;;
            *) fail 'Unknown legacy variant' ;;
        esac ;;
    *)
        case "${HABIBI_VARIANT:-blood}" in
            blood) ;;
            rust) fail 'Use HABIBI_VERSION=v0.10.0 for the last Rust release' ;;
            *) fail 'Unknown variant' ;;
        esac
        if [ "$platform" = apple-darwin ] && [ "$arch" = x86_64 ]; then
            [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ] || fail 'macOS requires Apple Silicon. Intel Macs can pin HABIBI_VERSION=v0.10.0.'
            arch=aarch64
        fi ;;
esac
archive="$binary-$version-$arch-$platform.tar.gz"
base="$repo/releases/download/$version"
install_dir=${HABIBI_INSTALL_DIR:-${HOME:?HOME is required}/.local/bin}
case "$install_dir" in /*) ;; *) fail 'HABIBI_INSTALL_DIR must be an absolute path' ;; esac
work=$(mktemp -d) || fail 'cannot create temporary directory'
staged=
cleanup() { rm -rf "$work"; if [ -n "$staged" ]; then rm -f "$staged"; fi; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
printf 'Downloading %s %s for %s-%s…\n' "$binary" "$version" "$arch" "$platform"
fetch "$base/$archive" -o "$work/archive.tar.gz" || fail 'release download failed; this platform/version may not be published yet'
fetch "$base/SHA256SUMS" -o "$work/SHA256SUMS" || fail 'checksum download failed'
expected=$(awk -v file="$archive" '$2 == file { print $1; count++ } END { if (count != 1) exit 1 }' "$work/SHA256SUMS") || fail 'missing or duplicate archive checksum'
printf '%s\n' "$expected" | grep -Eq '^[a-f0-9]{64}$' || fail 'invalid checksum format'
if [ "$hash_command" = sha256sum ]; then actual=$(sha256sum "$work/archive.tar.gz" | awk '{print $1}')
else actual=$(shasum -a 256 "$work/archive.tar.gz" | awk '{print $1}'); fi
[ "$actual" = "$expected" ] || fail 'checksum mismatch; nothing installed'
tar -xzf "$work/archive.tar.gz" -C "$work" "$binary" || fail 'invalid release archive'
[ -f "$work/$binary" ] && [ ! -L "$work/$binary" ] || fail "release does not contain a regular $binary binary"
mkdir -p "$install_dir" || fail 'cannot create install directory'
staged=$(mktemp "$install_dir/.$binary.XXXXXX") || fail 'cannot stage installation'
cat "$work/$binary" > "$staged"
chmod 755 "$staged"
if [ "$login" = chatgpt ]; then
    [ "$("$staged" --version)" = "$binary ${version#v}" ] || fail 'Cannot run this release. Check Linux glibc, libcurl.so.4 and libcrypto.so.3 or macOS 15+ on Apple Silicon. Existing installation unchanged.'
fi
mv -f "$staged" "$install_dir/$binary"
staged=
printf 'Installed %s/%s (%s).\n' "$install_dir" "$binary" "$version"
case ":${PATH:-}:" in *":$install_dir:"*) ;; *) printf 'Add to your shell profile: export PATH="%s:$PATH"\n' "$install_dir" ;; esac
printf 'Next: %s login %s   # then: %s --provider %s\n' "$binary" "$login" "$binary" "$login"
