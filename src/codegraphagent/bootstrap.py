"""Engine bootstrap downloads, verifies and extracts the pinned engine on first use.

The engine bundle is upstream CodeGraph's own per-platform release archive
(a tarball, or a .zip on Windows) from github.com/colbymchenry/codegraph. The
release manifest pins the version and each archive's SHA-256 (copied from the
release's SHA256SUMS), so a tampered or partial download is refused before it
is ever run.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import urllib.error
import urllib.request

from codegraphagent import __version__
from codegraphagent.errors import BootstrapError


_PLATFORM_MAP = {
    ("Darwin", "arm64"): "darwin-arm64",
    ("Darwin", "x86_64"): "darwin-x64",
    ("Linux", "x86_64"): "linux-x64",
    ("Linux", "aarch64"): "linux-arm64",
    ("Windows", "AMD64"): "win32-x64",
    ("Windows", "ARM64"): "win32-arm64",
}
_MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
_MAX_EXTRACTED_BYTES = 512 * 1024 * 1024
_MAX_MEMBERS = 10_000
_RELEASE_PATH = "/colbymchenry/codegraph/releases/download/"
_ASSET_HOST = "release-assets.githubusercontent.com"


class _ReleaseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != _ASSET_HOST:
            fp.close()
            raise BootstrapError("The engine download redirected outside the GitHub release asset host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_download(request):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _ReleaseRedirect())
    return opener.open(request, timeout=15.0)


def platform_tag() -> str:
    """Return the platform tag matching upstream's release asset naming.

    Raises BootstrapError on an unsupported platform.
    """
    key = (platform.system(), platform.machine())
    if key not in _PLATFORM_MAP:
        raise BootstrapError(
            f"Unsupported platform: {key}. "
            f"Supported: {sorted(_PLATFORM_MAP.values())}"
        )
    return _PLATFORM_MAP[key]


def archive_suffix() -> str:
    """Return the archive extension for the current platform."""
    return "zip" if platform_tag().startswith("win32") else "tar.gz"


def _sha256_of(path: Path) -> str:
    """Stream a file through SHA-256 in 64KB chunks. Memory-safe for large
    tarballs (engine bundles are about 60 MB)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_manifest() -> dict:
    """Load the release manifest and resolve the current-platform info.

    Returns dict with keys: engine_version, filename, url, sha256.
    """
    manifest_path = Path(__file__).parent / "release_manifest.json"
    with manifest_path.open() as fh:
        manifest = json.load(fh)

    version = manifest["engine_version"]
    base_url = manifest["base_url"]

    tag = platform_tag()
    if tag not in manifest["platforms"]:
        raise BootstrapError(
            f"Manifest does not list a binary for platform {tag}; "
            f"supported: {sorted(manifest['platforms'])}"
        )
    platform_info = manifest["platforms"][tag]
    return {
        "engine_version": version,
        "filename": platform_info["filename"],
        "url": base_url + platform_info["filename"],
        "sha256": platform_info["sha256"],
    }


def _download_and_verify(*, url: str, dest: Path, expected_sha: str) -> None:
    """Stream-download `url` to `dest`, verifying SHA-256 against
    `expected_sha`. On mismatch, removes the partial file and raises
    BootstrapError carrying both hashes.
    """
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "github.com" or not parsed.path.startswith(_RELEASE_PATH):
        raise BootstrapError("The engine URL must name the pinned GitHub release.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"codegraphagent/{__version__} (https://github.com/Broccolito/biorouter-codegraph)"},
    )
    deadline = time.monotonic() + 120.0
    received = 0
    try:
        with _open_download(req) as resp:
            with dest.open("wb") as fh:
                while True:
                    if time.monotonic() > deadline:
                        raise BootstrapError("The engine download exceeded its transfer time budget.", url=url)
                    chunk = resp.read1(64 * 1024)
                    if time.monotonic() > deadline:
                        raise BootstrapError("The engine download exceeded its transfer time budget.", url=url)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > _MAX_DOWNLOAD_BYTES:
                        raise BootstrapError("The engine archive exceeds the 128 MiB download limit.", url=url)
                    fh.write(chunk)
    except BootstrapError:
        dest.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as exc:
        exc.close()
        dest.unlink(missing_ok=True)
        raise BootstrapError(
            f"Engine download failed: HTTP {exc.code}.",
            url=url,
        ) from exc
    except urllib.error.URLError as exc:
        if dest.exists():
            dest.unlink()
        raise BootstrapError(
            f"Engine download failed: {exc.reason}",
            url=url,
        ) from exc
    except OSError as exc:
        if dest.exists():
            dest.unlink()
        raise BootstrapError(
            f"Engine download failed: {exc}",
            url=url,
        ) from exc

    observed = _sha256_of(dest)
    if observed != expected_sha:
        dest.unlink(missing_ok=True)
        raise BootstrapError(
            "Engine SHA-256 mismatch. Refusing to install a tampered or "
            "corrupt bundle. Re-running may help if the download was truncated.",
            url=url,
            expected_sha=expected_sha,
            observed_sha=observed,
        )


def _extract(archive: Path, dest: Path) -> None:
    """Extract `archive` (.tar.gz or .zip) into `dest`, atomically.

    Extracts into a sibling temp dir first, then swaps it into place so a
    partial extraction can't leave `dest` in a broken half-state.
    """
    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".cga-extract-", dir=parent) as staging:
        staging_path = Path(staging)
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                members = zf.infolist()
                _check_archive_size(len(members), sum(member.file_size for member in members))
                for member in members:
                    _check_member(staging_path, member.filename)
                    mode = member.external_attr >> 16
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR) or mode & 0o7000:
                        raise BootstrapError("Engine archive contains an unsupported member type or mode.")
                zf.extractall(staging_path)
        else:
            with tarfile.open(archive, "r:*") as tf:
                members = []
                size = 0
                for member in tf:
                    _check_member(staging_path, member.name)
                    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE) or member.mode & 0o7000:
                        raise BootstrapError("Engine archive contains an unsupported member type or mode.")
                    members.append(member)
                    size += member.size
                    _check_archive_size(len(members), size)
                if hasattr(tarfile, "data_filter"):
                    tf.extractall(staging_path, members=members, filter="data")
                else:
                    tf.extractall(staging_path, members=members)

        if dest.exists():
            old_dest = parent / f".{dest.name}.old"
            if old_dest.exists():
                shutil.rmtree(old_dest)
            dest.rename(old_dest)
            try:
                staging_path.rename(dest)
            except OSError:
                old_dest.rename(dest)
                raise
            shutil.rmtree(old_dest)
        else:
            staging_path.rename(dest)


def _check_archive_size(count: int, size: int) -> None:
    if count > _MAX_MEMBERS or size > _MAX_EXTRACTED_BYTES:
        raise BootstrapError("Engine archive exceeds the extraction limits.")


def _check_member(root: Path, name: str) -> None:
    """Refuse an archive entry that would land outside ``root``."""
    if any(part == ".." or ":" in part for part in PurePosixPath(name).parts) or "\\" in name:
        raise BootstrapError("Engine archive has an unsafe member path.")
    target = (root / name).resolve()
    if target != root.resolve() and root.resolve() not in target.parents:
        raise BootstrapError(f"Engine archive has an unsafe path: {name}")


def _install_dir() -> Path:
    """Return the per-platform install dir inside the extension package."""
    return Path(__file__).parent / "engine"


def _launcher_path(install_dir: Path) -> Path:
    """Return the platform-correct launcher path inside an extracted bundle.

    The tarball extracts with a top-level directory named after the platform
    (e.g. ``codegraph-darwin-arm64/``), so the actual launcher sits at
    ``<install_dir>/codegraph-<tag>/bin/codegraph``.
    """
    tag = platform_tag()
    name = "codegraph.cmd" if tag.startswith("win32") else "codegraph"
    return install_dir / f"codegraph-{tag}" / "bin" / name


def cached_launcher() -> Path | None:
    """Return the launcher path if a matching engine is already installed,
    else None. Read-only — never downloads.

    Order of preference matches ``ensure_engine``:
    1. ``$CODEGRAPH_ENGINE_PATH`` set → return its launcher path (no version check).
    2. Local install dir present and ``VERSION`` matches the pinned manifest →
       return its launcher path.
    3. Otherwise → None.
    """
    override = os.environ.get("CODEGRAPH_ENGINE_PATH")
    if override:
        return _launcher_path(Path(override))

    manifest = _load_manifest()
    install = _install_dir()
    version_file = install / "VERSION"
    if (
        install.exists()
        and version_file.exists()
        and version_file.read_text().strip() == manifest["engine_version"]
    ):
        launcher = _launcher_path(install)
        if launcher.exists():
            return launcher
    return None


def ensure_engine() -> Path:
    """Ensure the engine bundle is present locally and return its launcher.

    Order of preference:
    1. $CODEGRAPH_ENGINE_PATH → use as-is (no download, no verification).
    2. Existing install dir with VERSION matching pinned manifest → reuse.
    3. Download + verify + extract.

    Raises BootstrapError on any failure.
    """
    override = os.environ.get("CODEGRAPH_ENGINE_PATH")
    if override:
        return _launcher_path(Path(override))

    manifest = _load_manifest()
    install = _install_dir()
    version_file = install / "VERSION"
    if (
        install.exists()
        and version_file.exists()
        and version_file.read_text().strip() == manifest["engine_version"]
    ):
        launcher = _launcher_path(install)
        if launcher.exists():
            return launcher

    with tempfile.TemporaryDirectory(prefix=".cga-dl-") as tmp:
        archive = Path(tmp) / manifest["filename"]
        _download_and_verify(
            url=manifest["url"],
            dest=archive,
            expected_sha=manifest["sha256"],
        )
        _extract(archive, install)

    version_file.write_text(manifest["engine_version"] + "\n")
    launcher = _launcher_path(install)
    if not launcher.exists():
        raise BootstrapError(
            f"Extracted bundle is missing the launcher at {launcher}. "
            "The release artifact may be malformed.",
            url=manifest["url"],
        )
    if not launcher.name.endswith(".cmd"):
        launcher.chmod(0o755)
    return launcher
