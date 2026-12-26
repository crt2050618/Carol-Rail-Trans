"""Fetch pinned build tools for Windows x64. Only necessary to rebuild native packages."""
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile
import shutil

CACHE = Path(__file__).resolve().parents[1] / "data/vrs_cache/native-tools"
TOOLS = {
    "java": (
        "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip",
        "bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2"),
    "sdk-build-tools": (
        "https://dl.google.com/android/repository/build-tools_r36_windows.zip",
        "aa1095cb14d83e483818a748a2c06faaeb8e601561b06a356a119a1b2ca280d3"),
    "sdk-platforms": (
        "https://dl.google.com/android/repository/platform-36_r02.zip",
        "37607369a28c5b640b3a7998868d45898ebcb777565a0e85f9acf36f29631d2e"),
    "webview": (
        "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/microsoft.web.webview2.1.0.4402.50.nupkg",
        "ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b"),
    "wix": (
        "https://github.com/wixtoolset/wix3/releases/download/wix3141rtm/wix314-binaries.zip",
        "6ac824e1642d6f7277d0ed7ea09411a508f6116ba6fae0aa5f2c7daa2ff43d31"),
}


def bootstrap():
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in TOOLS.items():
        target = CACHE / (name + ".zip")
        if not target.exists():
            with urlopen(url, timeout=120) as response, target.with_suffix(".part").open("wb") as output:
                shutil.copyfileobj(response, output)
            target.with_suffix(".part").replace(target)
        if sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("Check download integrity for " + name)
        with ZipFile(target) as archive:
            archive.extractall(CACHE / name)
        print("Verified " + name)


if __name__ == "__main__":
    bootstrap()
