#!/usr/bin/env python3
"""Download and extract the pinned macOS Mono build of MDRG 0.98.2.

The source is the public pixeldrain file from the official 0.98.2 release
list (https://pixeldrain.com/l/ScFT3smR). The zip is verified by exact size
and SHA-256 before extraction with ditto.
"""

import hashlib
import os
import subprocess
import sys
import urllib.request

BUILD_VERSION = "0.98.2"
DOWNLOAD_URL = "https://pixeldrain.com/api/file/wpdBkezM?download"
EXPECTED_ZIP_SIZE = 586642293
EXPECTED_ZIP_SHA256 = "b98c4d0cec67b5aeb4a903514879e90dd12b67853f3f2198935612dc377a3050"
ZIP_PATH = "mdrg-mac.zip"
APP_REL = "My Dystopian Robot Girlfriend.app"
REQUIRED = [
    f"{APP_REL}/Contents/Resources/Data/Managed/GameAssembly.dll",
    f"{APP_REL}/Contents/Resources/Data/level0",
    f"{APP_REL}/Contents/Resources/Data/StreamingAssets/aa/catalog.bin",
    f"{APP_REL}/Contents/MonoBleedingEdge/etc/mono/config",
]


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url, destination):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"},
    )
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=120) as response, open(destination + ".part", "wb") as out:
        total = 0
        length_header = response.headers.get("Content-Length")
        expected = int(length_header) if length_header else None
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
            total += len(chunk)
            if total % (32 * 1024 * 1024) < 1024 * 1024:
                print(f"  downloaded {total / 1048576:.1f} MiB", flush=True)
    if expected is not None and total != expected:
        raise RuntimeError(f"truncated download: got {total}, expected {expected}")
    if total != EXPECTED_ZIP_SIZE:
        raise RuntimeError(f"Unexpected zip size {total}, expected {EXPECTED_ZIP_SIZE}")
    actual_sha = digest.hexdigest()
    if actual_sha != EXPECTED_ZIP_SHA256:
        raise RuntimeError(f"Unexpected zip sha256 {actual_sha}, expected {EXPECTED_ZIP_SHA256}")
    os.replace(destination + ".part", destination)
    print(f"Downloaded {total} bytes to {destination} (sha256 ok)", flush=True)
    return total


def main():
    out_root = sys.argv[1] if len(sys.argv) > 1 else "input"
    workdir = os.path.abspath(os.path.dirname(out_root) or ".")
    zip_path = os.path.join(workdir, ZIP_PATH)
    os.makedirs(out_root, exist_ok=True)

    cached = False
    if os.path.isfile(zip_path) and os.path.getsize(zip_path) == EXPECTED_ZIP_SIZE:
        print("Checking cached zip sha256...", flush=True)
        cached = sha256_file(zip_path) == EXPECTED_ZIP_SHA256
    if not cached:
        print(f"Downloading MDRG {BUILD_VERSION} macOS build from pixeldrain...", flush=True)
        download(DOWNLOAD_URL, zip_path)
    else:
        print("Using verified cached zip", flush=True)

    app_path = os.path.join(out_root, APP_REL)
    if not all(os.path.exists(os.path.join(out_root, rel)) for rel in REQUIRED):
        print("Extracting zip with ditto...", flush=True)
        subprocess.run(["/usr/bin/ditto", "-x", "-k", zip_path, out_root], check=True)
    else:
        print("Extracted app already present", flush=True)

    missing = [rel for rel in REQUIRED if not os.path.exists(os.path.join(out_root, rel))]
    if missing:
        raise RuntimeError("Missing expected files after extraction: %s" % ", ".join(missing))
    print("Mac build ready at", app_path, flush=True)


if __name__ == "__main__":
    main()
