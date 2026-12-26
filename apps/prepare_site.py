"""Build a separate, static Cloudflare Pages download site from reviewed artifacts."""
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp
import shutil

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "pages_src" / "download"
RELEASE = "https://github.com/crt2050618/Carol-Rail-Trans/releases/download/v1.0.0/"


def prepare():
    output = Path(mkdtemp(prefix="website-", dir=ROOT / "dist"))
    html = (PUBLIC / "index.html").read_text("utf8")
    for asset in ("mark.svg", "landing.css", "landing.js", "SHA256SUMS.txt"):
        shutil.copyfile(PUBLIC / asset, output / asset)
    checks = (PUBLIC / "SHA256SUMS.txt").read_text("ascii").splitlines()
    if len(checks) != 3:
        raise ValueError("Expected APK, EXE and MSI digests")
    for line in checks:
        digest, filename = line.split()
        if filename not in {"AeroPattern-1.0.0-Android.apk", "AeroPattern-1.0.0-Windows-x64.msi", "AeroPattern-1.0.0-Windows-x64-Setup.exe"}:
            raise ValueError("Unexpected artifact")
        data = (ROOT / "dist" / filename).read_bytes()
        if sha256(data).hexdigest() != digest or RELEASE + filename not in html:
            raise ValueError(filename)
        (output / filename).write_bytes(data)
        html = html.replace(RELEASE + filename, "./" + filename)
    (output / "index.html").write_text(html, encoding="utf8")
    (output / "_headers").write_text("""/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Content-Security-Policy: default-src 'self'; connect-src 'self' https://crt2050618.github.io; frame-ancestors 'none'; base-uri 'none'; object-src 'none'
/*.apk
  Content-Type: application/vnd.android.package-archive
  Content-Disposition: attachment
/*.exe
  Content-Type: application/octet-stream
  Content-Disposition: attachment
/*.msi
  Content-Type: application/octet-stream
  Content-Disposition: attachment
""", encoding="ascii")
    return output


if __name__ == "__main__":
    print(prepare().relative_to(ROOT).as_posix())
