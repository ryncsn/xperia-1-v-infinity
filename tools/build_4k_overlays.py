#!/usr/bin/env python3
"""
Build the native 4K (1644x3840) static RRO APKs for Sony Xperia 1 V (Android 15):
  1. X1VInf4kFrameworkOverlay.apk      (android:integer/config_maxUiWidth = 0)
  2. X1VInf4kSettingsOverlay.apk       (com.android.settings:xml/somc_add_display_settings,
                                        linked with --package-id 0x7e so AssetManager2 keeps
                                        mAppAsLib=false and preserves 0x7f04xxxx attr IDs)
  3. X1VInf4kWirelessChargeOverlay.apk (com.sonymobile.wirelesschargemanager:array/wc_position,
                                        1368 in 1096p vs 2052 in 4K via (sw, dpi) bands)
  4. X1VInf4kSystemUIOverlay.apk       (com.android.systemui:dimen/physical_*_location_y,
                                        1243px/1865px for power button + 1865px max-res FPS Y)
  5. X1VInfWifiTcpOverlay.apk         (com.google.android.wifi.resources:string/config_wifi_tcp_buffers,
                                        8 MB rx / 4 MB tx BBR ceiling for Wi-Fi; 5G NR untouched)

Usage:
  python3 tools/build_4k_overlays.py \
      --framework-res /path/to/framework-res.apk \
      [--settings-apk /path/to/Settings.apk] \
      [--wcm-apk      /path/to/WirelessChargeManager-release.apk] \
      [--systemui-apk /path/to/SystemUI.apk] \
      [--wifi-res     /path/to/ServiceWifiResourcesGoogle.apk] \
      [--only         framework|settings|wcm|systemui|wifi] \
      [--build-tools  /path/to/Android/Sdk/build-tools/36.0.0] \
      [--keystore     /path/to/key.jks]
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

# (min_sw_dp, dpi_1096p, dpi_4k) bands separating 1096p (sw * D = 1096 * 160 = 175360) from
# 4K (sw * D = 1644 * 160 = 263040) with zero overlap across every Display Size slider step
# and custom Developer Options smallest width in [240dp..700dp].
RES4K_QUALIFIER_BANDS = (
    (0,   740, 960),
    (300, 600, 760),
    (360, 490, 640),
    (450, 395, 500),
    (560, 315, 420),
)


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


def stage_res_dir(src_dir: Path, dst_res: Path, res4k_bands: bool) -> Path:
    if not res4k_bands:
        return src_dir / "res"

    def copy_xmls(sub: str, target: Path) -> None:
        p = src_dir / sub
        if not p.is_dir():
            return
        target.mkdir(parents=True, exist_ok=True)
        for f in sorted(p.iterdir()):
            if not (f.is_file() and f.suffix == ".xml"):
                continue
            dst = target / f.name
            if dst.exists():
                raise SystemExit(f"ERROR: duplicate resource filename {f.name} in {target.name}")
            shutil.copy2(f, dst)

    val_dir = dst_res / "values"
    copy_xmls("res-common", val_dir)
    copy_xmls("res-1096p", val_dir)
    for sw, d_lo, d_hi in RES4K_QUALIFIER_BANDS:
        pfx = f"values-sw{sw}dp-" if sw else "values-"
        copy_xmls("res-1096p", dst_res / f"{pfx}{d_lo}dpi")
        copy_xmls("res-4k", dst_res / f"{pfx}{d_hi}dpi")
    return dst_res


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
    res4k_bands: bool = False,
) -> None:
    aapt2 = build_tools / "aapt2"
    zipalign = build_tools / "zipalign"
    apksigner = build_tools / "apksigner"

    with tempfile.TemporaryDirectory(prefix=f"x1v_rro_{name}_") as td:
        td_path = Path(td)
        res_dir = stage_res_dir(src_dir, td_path / "res", res4k_bands)
        res_zip = td_path / "res.zip"
        unaligned = td_path / "unaligned.apk"
        aligned = td_path / "aligned.apk"

        subprocess.run([str(aapt2), "compile", "--dir", str(res_dir), "-o", str(res_zip)], check=True)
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
    ap.add_argument("--settings-apk", type=Path, default=None, help="Stock Sony Android 15 Settings.apk")
    ap.add_argument("--wcm-apk", type=Path, default=None, help="Stock Sony WirelessChargeManager-release.apk")
    ap.add_argument("--systemui-apk", type=Path, default=None, help="Stock Sony Android 15 SystemUI.apk")
    ap.add_argument("--wifi-res", type=Path, default=None, help="Google Mainline ServiceWifiResourcesGoogle.apk")
    ap.add_argument("--only", action="append", choices=("framework", "settings", "wcm", "systemui", "wifi"),
                    default=None, help="Build only the specified overlay(s)")
    ap.add_argument("--build-tools", type=Path, default=None, help="Android SDK build-tools directory")
    ap.add_argument("--keystore", type=Path, default=Path(tempfile.gettempdir()) / "x1vinf_rro_key.jks")
    ap.add_argument("--store-pass", default="android")
    ap.add_argument("--key-alias", default="x1vinf")
    args = ap.parse_args()

    bt = find_build_tools(args.build_tools)
    ensure_keystore(args.keystore, args.store_pass, args.key_alias)

    # (name, src_subdir, out_apk_name, flag_name, target_apk, extra_link_args, expected_pkg_id, res4k_bands)
    specs = (
        ("framework", "framework-res4k", "X1VInf4kFrameworkOverlay.apk",      None,             None,              [],                                                   0x7F, False),
        ("settings",  "settings-res4k",  "X1VInf4kSettingsOverlay.apk",       "--settings-apk", args.settings_apk, ["--allow-reserved-package-id", "--package-id", "0x7e"], 0x7E, False),
        ("wcm",       "wcm-res4k",       "X1VInf4kWirelessChargeOverlay.apk", "--wcm-apk",      args.wcm_apk,      [],                                                   0x7F, True),
        ("systemui",  "systemui-res4k",  "X1VInf4kSystemUIOverlay.apk",       "--systemui-apk", args.systemui_apk, [],                                                   0x7F, True),
        ("wifi",      "wifi-tcp",        "X1VInfWifiTcpOverlay.apk",          "--wifi-res",     args.wifi_res,     [],                                                   0x7F, False),
    )
    for name, subdir, apk_name, flag_name, target_apk, extra_args, pkg_id, bands in specs:
        if args.only and name not in args.only:
            continue
        if flag_name and not target_apk:
            if args.only:
                raise SystemExit(f"ERROR: --only {name} requires {flag_name}")
            continue
        includes = [args.framework_res] + ([target_apk] if target_apk else [])
        build_apk(
            name=name,
            src_dir=OVERLAY_SRC / subdir,
            out_apk=OVERLAY_OUT / apk_name,
            build_tools=bt,
            includes=includes,
            extra_link_args=extra_args,
            keystore=args.keystore,
            store_pass=args.store_pass,
            key_alias=args.key_alias,
            expected_pkg_id=pkg_id,
            res4k_bands=bands,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
