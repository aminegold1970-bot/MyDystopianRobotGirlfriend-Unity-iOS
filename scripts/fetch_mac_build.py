#!/usr/bin/env python3
"""Download and extract the pinned macOS Mono build of MDRG 0.97.12.

The itch.io download endpoint requires a session cookie and CSRF token; the
signed R2 URL is then downloaded and extracted with ditto.
"""

import http.cookiejar
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

GAME_PAGE = "https://incontinentcell.itch.io/factorial-omega"
MAC_UPLOAD_ID = "9678137"
EXPECTED_ZIP_SIZE = 586962048
ZIP_PATH = "mdrg-mac.zip"
APP_REL = "My Dystopian Robot Girlfriend.app"
REQUIRED = [
    f"{APP_REL}/Contents/Resources/Data/Managed/GameAssembly.dll",
    f"{APP_REL}/Contents/Resources/Data/level0",
    f"{APP_REL}/Contents/Resources/Data/StreamingAssets/aa/catalog.bin",
    f"{APP_REL}/Contents/MonoBleedingEdge/etc/mono/config",
]


def signed_url():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [
        ("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15")
    ]
    html = opener.open(GAME_PAGE, timeout=60).read().decode("utf-8", "replace")
    match = re.search(r'name="csrf_token" value="([^"]+)"', html) or re.search(
        r'<meta name="csrf_token" value="([^"]+)"', html
    )
    if not match:
        raise RuntimeError("CSRF token not found on game page")
    csrf = match.group(1)
    body = urllib.parse.urlencode({"csrf_token": csrf}).encode()
    request = urllib.request.Request(
        f"{GAME_PAGE}/file/{MAC_UPLOAD_ID}?source=game_download",
        data=body,
        headers={
            "Referer": GAME_PAGE,
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    response = json.loads(opener.open(request, timeout=60).read())
    url = response.get("url")
    if not url:
        raise RuntimeError(f"Download response has no url: {response}")
    return url


def download(url, destination):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"},
    )
    with urllib.request.urlopen(request, timeout=120) as response, open(destination + ".part", "wb") as out:
        total = 0
        length_header = response.headers.get("Content-Length")
        expected = int(length_header) if length_header else None
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
            if total % (32 * 1024 * 1024) < 1024 * 1024:
                print(f"  downloaded {total / 1048576:.1f} MiB", flush=True)
    if expected is not None and total != expected:
        raise RuntimeError(f"truncated download: got {total}, expected {expected}")
    os.replace(destination + ".part", destination)
    print(f"Downloaded {total} bytes to {destination}", flush=True)
    return total


def main():
    out_root = sys.argv[1] if len(sys.argv) > 1 else "input"
    workdir = os.path.abspath(os.path.dirname(out_root) or ".")
    zip_path = os.path.join(workdir, ZIP_PATH)
    os.makedirs(out_root, exist_ok=True)

    if not os.path.isfile(zip_path) or os.path.getsize(zip_path) != EXPECTED_ZIP_SIZE:
        print("Requesting signed download URL from itch.io...", flush=True)
        url = signed_url()
        print("Downloading macOS build (upload %s)..." % MAC_UPLOAD_ID, flush=True)
        size = download(url, zip_path)
        if size != EXPECTED_ZIP_SIZE:
            raise RuntimeError(f"Unexpected zip size {size}, expected {EXPECTED_ZIP_SIZE}")
    else:
        print("Using cached zip", flush=True)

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
