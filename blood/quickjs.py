"""Build the embedded JavaScript engine. No Rust toolchain or JS runtime required."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import subprocess
import tarfile
import tempfile
import urllib.request


root = Path(__file__).resolve().parent / ".deps"
crate = "rquickjs-sys-0.14.0"
checksum = "cee271d0eeba64f0915b846cb7ae02e16faf3dfdffdca91731101d9d30fe3423"
cache = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")) / "registry/cache"
source = next(cache.glob(f"*/{crate}.crate"), None)
if source:
    data = source.read_bytes()
else:
    url = f"https://static.crates.io/crates/rquickjs-sys/{crate}.crate"
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(16 << 20)
if sha256(data).hexdigest() != checksum:
    raise SystemExit("Unexpected QuickJS source archive checksum")

root.mkdir(exist_ok=True)
sources = ["quickjs.c", "libregexp.c", "libunicode.c", "dtoa.c"]
with tempfile.TemporaryDirectory(dir=root) as tmp, tarfile.open(fileobj=BytesIO(data)) as archive:
    for entry in archive:
        path = Path(entry.name)
        if entry.isfile() and path.parent.as_posix() == f"{crate}/quickjs" and (
            path.suffix == ".h" or path.name in sources or path.name == "LICENSE"
        ):
            (Path(tmp) / path.name).write_bytes(archive.extractfile(entry).read())
    subprocess.run([os.getenv("CC", "cc"), "-std=gnu11", "-O2", "-DNDEBUG", "-D_GNU_SOURCE",
                    "-fPIC", "-c", *sources], cwd=tmp, check=True)
    subprocess.run(["ar", "rcs", "libhabibi_js.a", *[p.stem + ".o" for p in map(Path, sources)]],
                   cwd=tmp, check=True)
    for file in ("libhabibi_js.a", "quickjs.h", "LICENSE"):
        (Path(tmp) / file).replace(root / file)
