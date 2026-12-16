#!/usr/bin/env python3
"""
Build the native 4K (1644x3840) static RRO APKs for Sony Xperia 1 V (Android 15):
  1. X1VInf4kFrameworkOverlay.apk  (android:integer/config_maxUiWidth = 0)
  2. X1VInf4kSettingsOverlay.apk   (com.android.settings:xml/somc_add_display_settings,
                                    linked with --package-id 0x7e so AssetManager2 keeps
                                    mAppAsLib=false and preserves 0x7f04xxxx attr IDs)

Usage:
  python3 tools/build_4k_overlays.py \
      --framework-res /path/to/framework-res.apk \
      --settings-apk  /path/to/Settings.apk \
      [--build-tools /path/to/Android/Sdk/build-tools/35.0.0] \
      [--keystore /path/to/key.jks]
"""

import argparse
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OVERLAY_SRC = REPO_ROOT / "modules" / "x1v-inf-core" / "overlays"
OVERLAY_OUT = REPO_ROOT / "modules" / "x1v-inf-core" / "system" / "product" / "overlay"


def find_build_tools(explicit: Path | None) -> Path:
    if explicit:
        return explicit
    sdk_roots = [
        Path(os.environ.get("ANDROID_HOME", "")) if os.environ.get("ANDROID_HOME") else None,
        Path(os.environ.get("ANDROID_SDK_ROOT", "")) if os.environ.get("ANDROID_SDK_ROOT") else None,
        Path.home() / "Android" / "Sdk",
    ]
    for root in sdk_roots:
        if not root or not (root / "build-tools").is_dir():
            continue
        versions = sorted((root / "build-tools").iterdir(), reverse=True)
        for v in versions:
            if (v / "aapt2").is_file() and (v / "zipalign").is_file() and (v / "apksigner").is_file():
                return v
    raise SystemExit("ERROR: Android SDK build-tools (aapt2, zipalign, apksigner) not found; pass --build-tools")


def read_arsc_package_id(apk_path: Path) -> int:
    with zipfile.ZipFile(apk_path, "r") as zf:
        arsc = zf.read("resources.arsc")
    p = 12
    while p + 8 <= len(arsc):
        ct, _hs, sz = struct.unpack_from("<HHI", arsc, p)
        if ct == 0x0200:
            pkg_id, = struct.unpack_from("<I", arsc, p + 8)
            return pkg_id
        p += sz
    raise RuntimeError(f"No RES_TABLE_PACKAGE_TYPE found in {apk_path}")


def ensure_keystore(ks_path: Path, store_pass: str, alias: str) -> None:
    if ks_path.is_file():
        return
    ks_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "keytool", "-genkeypair", "-noprompt",
            "-keystore", str(ks_path),
            "-storepass", store_pass, "-keypass", store_pass,
            "-alias", alias,
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=X1V-INF,O=x1vinf,C=US",
        ],
        check=True,
    )


def build_apk(
    *,
    name: str,
    src_dir: Path,
    out_apk: Path,
    build_tools: Path,
    includes: list[Path],
    extra_link_args: list[str],
    keystore: Path,
    store_pass: str,
    key_alias: str,
    expected_pkg_id: int,
) -> None:
    aapt2 = build_tools / "aapt2"
    zipalign = build_tools / "zipalign"
    apksigner = build_tools / "apksigner"

    with tempfile.TemporaryDirectory(prefix=f"x1v_rro_{name}_") as td:
        td_path = Path(td)
        res_zip = td_path / "res.zip"
        unaligned = td_path / "unaligned.apk"
        aligned = td_path / "aligned.apk"

        subprocess.run([str(aapt2), "compile", "--dir", str(src_dir / "res"), "-o", str(res_zip)], check=True)
        link_cmd = [str(aapt2), "link", "-o", str(unaligned)]
        for inc in includes:
            link_cmd += ["-I", str(inc)]
        link_cmd += extra_link_args
        link_cmd += ["--manifest", str(src_dir / "AndroidManifest.xml"), str(res_zip)]
        subprocess.run(link_cmd, check=True)

        subprocess.run([str(zipalign), "-f", "4", str(unaligned), str(aligned)], check=True)
        subprocess.run(
            [
                str(apksigner), "sign",
                "--ks", str(keystore),
                "--ks-key-alias", key_alias,
                "--ks-pass", f"pass:{store_pass}",
                "--key-pass", f"pass:{store_pass}",
                "--v1-signing-enabled", "true",
                "--v2-signing-enabled", "true",
                "--v3-signing-enabled", "true",
                str(aligned),
            ],
            check=True,
        )
        subprocess.run([str(apksigner), "verify", str(aligned)], check=True)

        pkg_id = read_arsc_package_id(aligned)
        if pkg_id != expected_pkg_id:
            raise SystemExit(
                f"ERROR: {name} built with package_id=0x{pkg_id:02x}, expected 0x{expected_pkg_id:02x}"
            )

        out_apk.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(aligned, out_apk)
        os.chmod(out_apk, 0o644)
        print(f"[OK] Built {out_apk.relative_to(REPO_ROOT)} ({out_apk.stat().st_size} B, pkg_id=0x{pkg_id:02x})")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build Xperia 1 V native 4K RRO APKs")
    ap.add_argument("--framework-res", type=Path, required=True, help="API 35 framework-res.apk or android.jar")
    ap.add_argument("--settings-apk", type=Path, required=True, help="Stock Sony Android 15 Settings.apk")
    ap.add_argument("--build-tools", type=Path, default=None, help="Android SDK build-tools directory")
    ap.add_argument("--keystore", type=Path, default=Path(tempfile.gettempdir()) / "x1vinf_rro_key.jks")
    ap.add_argument("--store-pass", default="android")
    ap.add_argument("--key-alias", default="x1vinf")
    args = ap.parse_args()

    bt = find_build_tools(args.build_tools)
    ensure_keystore(args.keystore, args.store_pass, args.key_alias)

    build_apk(
        name="framework",
        src_dir=OVERLAY_SRC / "framework-res4k",
        out_apk=OVERLAY_OUT / "X1VInf4kFrameworkOverlay.apk",
        build_tools=bt,
        includes=[args.framework_res],
        extra_link_args=[],
        keystore=args.keystore,
        store_pass=args.store_pass,
        key_alias=args.key_alias,
        expected_pkg_id=0x7F,
    )

    build_apk(
        name="settings",
        src_dir=OVERLAY_SRC / "settings-res4k",
        out_apk=OVERLAY_OUT / "X1VInf4kSettingsOverlay.apk",
        build_tools=bt,
        includes=[args.framework_res, args.settings_apk],
        extra_link_args=["--allow-reserved-package-id", "--package-id", "0x7e"],
        keystore=args.keystore,
        store_pass=args.store_pass,
        key_alias=args.key_alias,
        expected_pkg_id=0x7E,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
