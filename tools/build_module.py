#!/usr/bin/env python3
"""
Deterministic Magisk module validator and packager for Xperia 1 V Infinity.

Usage:
  python3 tools/build_module.py --verify modules/x1v-inf-core
  python3 tools/build_module.py --package modules/x1v-inf-core -o dist/
"""

import argparse
import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

EXCLUDE_TOP_DIRS = {"jni", "overlays", "__pycache__", ".git"}
EXCLUDE_NAMES = {".gitignore", ".gitattributes", ".DS_Store", "AGENTS.md", "README.md"}
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

# Official Magisk module_installer.sh & updater-script; required by Magisk <= v28.1
# and custom recoveries, safely ignored (-x 'META-INF/*') by Magisk v29+/KernelSU/APatch.
META_UPDATE_BINARY = b"""#!/sbin/sh
umask 022
ui_print() { echo "$1"; }
require_new_magisk() {
  ui_print "*******************************"
  ui_print " Please install Magisk v20.4+! "
  ui_print "*******************************"
  exit 1
}
OUTFD=$2
ZIPFILE=$3
mount /data 2>/dev/null
[ -f /data/adb/magisk/util_functions.sh ] || require_new_magisk
. /data/adb/magisk/util_functions.sh
[ $MAGISK_VER_CODE -lt 20400 ] && require_new_magisk
install_module
exit 0
"""
META_UPDATER_SCRIPT = b"#MAGISK\n"


def parse_module_prop(prop_path: Path) -> dict:
    props = {}
    for line in prop_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        props[k.strip()] = v.strip()
    return props


def iter_payload_files(mod_dir: Path):
    files = []
    for root, dirs, filenames in os.walk(mod_dir):
        rel_root = Path(root).relative_to(mod_dir)
        # Prune excluded top-level dirs
        dirs[:] = sorted(
            d for d in dirs
            if not (rel_root == Path(".") and d in EXCLUDE_TOP_DIRS)
            and d not in {".git", "__pycache__"}
        )
        for fn in sorted(filenames):
            if fn in EXCLUDE_NAMES or fn.endswith(".zip"):
                continue
            p = Path(root) / fn
            files.append(p)
    return sorted(files, key=lambda p: p.relative_to(mod_dir).as_posix())


def verify_module(mod_dir: Path) -> dict:
    prop_path = mod_dir / "module.prop"
    if not prop_path.is_file():
        raise SystemExit(f"ERROR: missing {prop_path}")
    props = parse_module_prop(prop_path)
    for req in ("id", "name", "version", "versionCode", "author", "description"):
        if not props.get(req):
            raise SystemExit(f"ERROR: {prop_path} missing required field '{req}'")
    if not props["versionCode"].isdigit():
        raise SystemExit(f"ERROR: {prop_path} versionCode must be an integer")

    payload = iter_payload_files(mod_dir)
    for p in payload:
        rel = p.relative_to(mod_dir).as_posix()
        # 1. Shell syntax & LF line-ending check (skip vendor QTI mksh script if host sh is dash/strict POSIX)
        if p.suffix == ".sh":
            if b"\r" in p.read_bytes():
                raise SystemExit(f"ERROR: CRLF line ending in {p}")
            if rel == "system/vendor/bin/init.kernel.post_boot.sh":
                # Uses QTI mkshisms (function, let, ${var:16:8}); check with bash -n on Linux host
                subprocess.run(["bash", "-n", str(p)], check=True)
            else:
                subprocess.run(["sh", "-n", str(p)], check=True)
        # 2. XML well-formedness check
        elif p.suffix == ".xml":
            ET.parse(p)
        # 2b. sepolicy.rule & system.prop sanity checks
        elif p.name == "sepolicy.rule":
            raw = p.read_bytes()
            if b"\r" in raw:
                raise SystemExit(f"ERROR: CRLF line ending in {p}")
            for ln in raw.decode("utf-8").splitlines():
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if s.endswith(";"):
                    raise SystemExit(f"ERROR: trailing semicolon in {p} (breaks Magisk 31 magiskpolicy): {s}")
        elif p.name == "system.prop":
            raw = p.read_bytes()
            if b"\r" in raw:
                raise SystemExit(f"ERROR: CRLF line ending in {p}")
            for ln in raw.decode("utf-8").splitlines():
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if "=" not in s:
                    raise SystemExit(f"ERROR: malformed prop line in {p}: {s}")
        # 3. 1 VI neural model / ISP delta sanity checks
        elif p.name.startswith("file_zunda_") and p.suffix == ".dat":
            if p.stat().st_size != 92672:
                raise SystemExit(f"ERROR: unexpected Zunda model size in {p} ({p.stat().st_size} != 92672)")
        elif p.name == "file_autoexposure.dat":
            if p.stat().st_size != 277584:
                raise SystemExit(f"ERROR: unexpected Aerial AI-AE model size in {p} ({p.stat().st_size} != 277584)")
        elif p.suffix == ".delta":
            raw = p.read_bytes()
            if b"\r" in raw:
                raise SystemExit(f"ERROR: CRLF line ending in {p}")
            lines = [ln for ln in raw.decode("ascii").splitlines() if ln.strip()]
            if not lines:
                raise SystemExit(f"ERROR: empty delta file {p}")
            for ln in lines:
                parts = ln.split(" ")
                if len(parts) != 2 or not parts[0].isdigit() or not re.fullmatch(r"(?:\\[0-7]{3})+", parts[1]):
                    raise SystemExit(f"ERROR: malformed delta line in {p}: {ln[:40]}")
        # 4. Zygisk ELF check
        elif rel.startswith("zygisk/") and p.suffix == ".so":
            dyn = subprocess.check_output(["readelf", "-d", str(p)], text=True)
            for bad in ("libc++_shared.so", "libstdc++.so", "(RPATH)", "(RUNPATH)", "com.termux"):
                if bad in dyn:
                    raise SystemExit(f"ERROR: {p} contains disallowed dynamic entry {bad}")
            syms = subprocess.check_output(["nm", "-D", str(p)], text=True)
            if " T zygisk_module_entry" not in syms:
                raise SystemExit(f"ERROR: {p} does not export zygisk_module_entry")
            if "__cxa_guard_" in syms:
                raise SystemExit(f"ERROR: {p} has undefined __cxa_guard_* symbol")
            raw_so = p.read_bytes()
            if mod_dir.name == "x1v-inf-core" and b"com.sonymobile.photopro\x00" not in raw_so:
                raise SystemExit(f"ERROR: {p} missing com.sonymobile.photopro target string")
        # 5. Static RRO overlay APK check
        elif rel.startswith("system/product/overlay/") and p.suffix == ".apk":
            raw = p.read_bytes()
            if b"APK Sig Block 42" not in raw:
                raise SystemExit(f"ERROR: {p} missing APK Signature Scheme v2/v3 block")
            with zipfile.ZipFile(p, "r") as azf:
                bad = azf.testzip()
                if bad is not None:
                    raise SystemExit(f"ERROR: corrupted entry {bad} in {p}")
                names = set(azf.namelist())
                for req_entry in ("AndroidManifest.xml", "resources.arsc"):
                    if req_entry not in names:
                        raise SystemExit(f"ERROR: {p} missing {req_entry}")
                arsc = azf.read("resources.arsc")
            pkg_id = None
            off = 12
            while off + 8 <= len(arsc):
                ct, _hs, sz = struct.unpack_from("<HHI", arsc, off)
                if ct == 0x0200:
                    pkg_id, = struct.unpack_from("<I", arsc, off + 8)
                    break
                off += sz
            if pkg_id is None:
                raise SystemExit(f"ERROR: {p} resources.arsc missing package chunk")
            if p.name == "X1VInf4kSettingsOverlay.apk" and pkg_id != 0x7E:
                raise SystemExit(
                    f"ERROR: {p} must use package_id 0x7e (got 0x{pkg_id:02x}) so AssetManager2 keeps mAppAsLib=false"
                )

    print(f"[OK] Verified {mod_dir.name} (id={props['id']} v{props['version']} code={props['versionCode']}, {len(payload)} files)")
    return props


def git_head_info(repo_root: Path) -> tuple[str, bool]:
    try:
        sha = subprocess.check_output(["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(["git", "-C", str(repo_root), "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL).strip())
        return sha, dirty
    except Exception:
        return "uncommitted", True


def package_module(mod_dir: Path, out_dir: Path, allow_dirty: bool = False) -> Path:
    props = verify_module(mod_dir)
    repo_root = mod_dir.resolve().parent.parent
    sha, dirty = git_head_info(repo_root)
    if dirty and not allow_dirty:
        raise SystemExit("ERROR: git worktree is dirty (commit first, or pass --allow-dirty for local test zips)")

    out_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{mod_dir.name}-v{props['version']}.zip"
    zip_path = out_dir / zip_name
    payload = iter_payload_files(mod_dir)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.comment = (f"{sha}-dirty" if dirty else sha).encode("ascii")
        entries = {
            p.relative_to(mod_dir).as_posix(): (p.read_bytes(), 0o755 if (p.suffix == ".sh" or os.access(p, os.X_OK)) else 0o644)
            for p in payload
        }
        entries.setdefault("META-INF/com/google/android/update-binary", (META_UPDATE_BINARY, 0o755))
        entries.setdefault("META-INF/com/google/android/updater-script", (META_UPDATER_SCRIPT, 0o644))
        for rel, (data, mode) in entries.items():
            zi = zipfile.ZipInfo(rel, date_time=FIXED_ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (stat.S_IFREG | mode) << 16
            zf.writestr(zi, data)

    # Integrity test
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"ERROR: corrupted entry {bad} in {zip_path}")
        names = zf.namelist()
        comment = zf.comment.decode("ascii", errors="replace")

    h = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    print(f"[PKG] {zip_path} ({zip_path.stat().st_size} bytes, {len(names)} files)")
    print(f"      sha256 : {h}")
    print(f"      comment: {comment}")
    for n in names:
        print(f"        - {n}")
    return zip_path


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify and package Xperia 1 V Infinity Magisk modules")
    ap.add_argument("module_dir", type=Path)
    ap.add_argument("--verify", action="store_true", help="Verify module files only")
    ap.add_argument("--package", action="store_true", help="Verify and build release zip")
    ap.add_argument("-o", "--out-dir", type=Path, default=Path("dist"))
    ap.add_argument("--allow-dirty", action="store_true", help="Allow packaging from an uncommitted worktree")
    args = ap.parse_args()

    mod_dir = args.module_dir.resolve()
    if args.package:
        package_module(mod_dir, args.out_dir, allow_dirty=args.allow_dirty)
    else:
        verify_module(mod_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
