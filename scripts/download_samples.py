"""Download attributed public recordings; never substitute a code licence for media."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIRECTORY = ROOT / "data" / "samples"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(record):
    path = DIRECTORY / record["filename"]
    if path.exists() and sha256(path) == record["sha256"]:
        print(f"Verified: {path.name}", flush=True)
        return path
    temporary = path.with_suffix(path.suffix + ".download")
    request = urllib.request.Request(record["download_url"], headers={"User-Agent": "YellowLineGuard-EducationalMVP/0.1"})
    print(f"Downloading: {path.name}", flush=True)
    try:
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as stream:
            size = 0
            for block in iter(lambda: response.read(1024 * 1024), b""):
                size += len(block)
                if size > record["size_bytes"] + 1024:
                    raise RuntimeError("Unexpected source file size; review the manifest.")
                stream.write(block)
        if sha256(temporary) != record["sha256"]:
            raise RuntimeError("Source checksum differs; do not silently replace the verified recording.")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Also download two challenging camera-motion examples")
    args = parser.parse_args()
    manifest = json.loads((DIRECTORY / "sources.json").read_text())
    records = {r["id"]: r for r in manifest["samples"]}
    original = download(records["slovenia_road"])
    demo = DIRECTORY / records["slovenia_demo"]["filename"]
    if not demo.exists():
        import imageio_ffmpeg
        subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", "40", "-i", str(original), "-t", "20", "-vf", "scale=1280:720",
            "-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(demo),
        ], check=True)
        print(f"Created {demo.name}; codec versions can change derived bytes. SHA256={sha256(demo)}")
    if args.all:
        for record in records.values():
            if record.get("download_url") and record["id"] != "slovenia_road":
                download(record)
    print("Ready. Attribution and licences: data/samples/SOURCES.md")


if __name__ == "__main__":
    main()
