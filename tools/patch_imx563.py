#!/usr/bin/env python3
"""
Still + Pure Video Surgical Patcher & Delta Generator for Sony Xperia 1 V
Ultrawide (16mm) IMX563 Spectra 780 Chromatix V3.5.1 ISP:
  /vendor/lib64/camera/com.sony.tuned.maunakea_imx563.bin

Usage:
  python3 tools/patch_imx563.py --src /path/to/com.sony.tuned.maunakea_imx563.bin \
      --delta-out modules/x1v-inf-core/isp/maunakea_imx563.delta [--bin-out patched.bin]
"""

import struct

from patch_chromatix import ChromatixV3, check, run_cli

EXPECTED_STOCK_SHA256 = "de2f107179d6f819f6e363ec08f39b1933a52af6ac09ed5d24cd4bd61dfecbd9"
EXPECTED_PATCHED_SHA256 = "06d7d2b0a53e052af9a7e7c5579651bb41655ac2064b59da2e3fd0c6dc15f4c9"

BPC_RULES = {
    0x080821: 0.85,  # ISO 400 (handheld <2s only)
    0x0809CD: 0.85,  # ISO 800
    0x081245: 0.80,  # ISO 1600
    0x0813F1: 0.72,  # ISO 3200 (shared with >=2s tripod on IMX563)
    0x08159D: 0.68,  # ISO 6400+ (shared with >=2s tripod)
    0x082E11: 0.72,  # ISO 3200+ (L1=0/1/4/200, shared with >=2s tripod)
    0x0A9A11: 0.80,  # MFNR L4=11 ISO 1600
    0x111019: 0.75,  # MFNR L1=2 L4=11 ISO 3200+
}

ANR_RULES = {
    0x08F0AD: ((0.95, 0.68), None),          # Single ISO 1600
    0x09120D: ((0.95, 0.62), (0.95, 0.68)),  # Single ISO 3200+
    0x0C60E1: ((0.95, 0.55), (1.00, 0.72)),  # MFNR L1=1/4 L4=12 ISO 1600
    0x0C8241: ((0.95, 0.52), (0.95, 0.58)),  # MFNR L1=1/4 L4=12 ISO 3200+
    0x0D4421: ((0.90, 0.50), None),          # MFNR L1=1 L4=13 ISO 3200+
    0x1298BD: ((0.95, 0.60), (0.95, 0.65)),  # MFNR L1=2 L4=12 ISO 3200+
}

# Edge-only multiplicative hnr11 scaling: (flat_thresh, edge_sc)
HNR_RULES = {
    0x099EE5: (56.0, 1.18),  # Single ISO 64
    0x09A3B5: (24.0, 1.25),  # Single ISO 100
    0x09A885: (24.0, 1.28),  # Single ISO 200
    0x09AD55: (32.0, 1.22),  # Single/L1=2 ISO 400
    0x09B225: (24.0, 1.25),  # Single/L1=2 ISO 800
    0x09B6F5: (16.0, 1.25),  # Single ISO 1600
    0x09BBC5: (16.0, 1.28),  # Single/L1=2 ISO 1600+
    0x0CC879: (32.0, 1.22),  # MFNR L1=1 L4=12 ISO 400
    0x0CCD49: (12.0, 1.32),  # MFNR L1=1 L4=12 ISO 800 / HDR
    0x0CD219: (12.0, 1.30),  # MFNR L1=1/4 L4=12 ISO 1600+ / HDR
    0x0DB289: (48.0, 1.18),  # MFNR L1=1 L4=13 ISO 800
    0x0DB759: (24.0, 1.18),  # MFNR L1=1 L4=13 ISO 1600
    0x0DBC29: (24.0, 1.18),  # MFNR L1=1 L4=13 ISO 3200+
    0x138585: (32.0, 1.18),  # MFNR L1=2 L4=13 ISO 800
    0x138A55: (32.0, 1.18),  # MFNR L1=2 L4=13 ISO 1600+
}

# Deep-shadow-protected luma (1.30..1.65x bin-0 -> 0.88..0.92x midtones over i/5) + shadow chroma boost
TF22_RULES = {
    0x0AE3AD: ((1.30, 0.88), (1.35, 1.10)),  # MFNR L1=1/2 ISO 800
    0x0AF90D: ((1.45, 0.90), (1.45, 1.15)),  # MFNR L1=1/2/4 ISO 1600
    0x0B0E6D: ((1.65, 0.92), (1.55, 1.18)),  # MFNR L1=1/4 ISO 3200+
    0x1144F5: ((1.50, 0.92), (1.45, 1.15)),  # MFNR L1=2 ISO 3200+
}

# doff: (gp, gn, l2g, l2c, cul, cll) — +0xCA0 stays 100% stock for clean night sky
ASF35_RULES = {
    0x0956BD: (2.30, 2.55, 0.25, None, 28.0, -48.0),  # Single daylight ISO 64-100
    0x0967C5: (1.85, 1.80, 0.24, 3.0,  28.0, -48.0),  # Still ISO 1600+ MFNR / 200+ Single
    0x0979BD: (1.55, 1.50, 0.20, None, 28.0, -48.0),  # Single zoomed/SR ISO 64-100
    0x098AC5: (1.45, 1.40, 0.18, 3.0,  28.0, -48.0),  # Still zoomed/SR ISO 1600+ MFNR / 200+ Single
    0x0D8879: (2.35, 2.20, 0.54, None, 28.0, -48.0),  # MFNR L4=13 ISO 100-800
    0x0D9A29: (1.65, 1.55, 0.34, None, 28.0, -48.0),  # MFNR L4=13 zoomed/SR ISO 100-800
}


def patch_imx563(stock_bytes: bytes) -> tuple[bytes, dict]:
    c = ChromatixV3(stock_bytes)
    stats = {}

    for doff, sc in BPC_RULES.items():
        check(struct.unpack_from("<f", c.orig, c.off1 + doff + 0x1C)[0] < 500.0, f"Thermal safeguard at {hex(doff)}")
        c.scale_floats_from_orig(doff, 0x1C, 65, sc, lo=0.0, hi=511.0, round_int=True)
    stats["bpcabf41"] = len(BPC_RULES)

    for doff, (p0_r, p1_r) in ANR_RULES.items():
        if p0_r is not None:
            c.scale_luma_ramp(doff, 0x3C0, 17, p0_r[0], p0_r[1], ramp_end=5)
        if p1_r is not None:
            c.scale_luma_ramp(doff, 0x858 + 0x3C0, 17, p1_r[0], p1_r[1], ramp_end=5)
    stats["anr14"] = len(ANR_RULES)

    for doff, (fth, esc) in HNR_RULES.items():
        c.scale_hnr_edge_only(doff, fth, esc)
    stats["hnr11"] = len(HNR_RULES)

    for doff, (y_sc, c_sc) in TF22_RULES.items():
        c.apply_tf22_region(doff, y_sc, c_sc, ramp_end=5.0)
    stats["tf22"] = len(TF22_RULES)

    c.apply_asf35_rules(ASF35_RULES)
    stats["asf35"] = len(ASF35_RULES)

    # mf12_sw_v2: raise UW L1=1 (12->24) and L1=2 (6->24) so 12f/18f/20f stacks are never clamped
    check(struct.unpack_from("<f", c.orig, c.off1 + 0x0B3AC5 + 4)[0] == 12.0, "Unexpected UW mf12 L1=1")
    check(struct.unpack_from("<f", c.orig, c.off1 + 0x115B45 + 4)[0] == 6.0, "Unexpected UW mf12 L1=2")
    c.set_floats(0x0B3AC5, 4, [24.0])
    c.set_floats(0x115B45, 4, [24.0])
    stats["mf12_sw"] = 2

    # ltm20_ipe_v2: Still-only natural HDR (zero Preview / Video overlap)
    ltm_regs, ltm_tids = c.apply_still_ltm20_hdr(sh_night=420.0, sh_day=400.0)
    stats["ltm20_hdr"] = (len(ltm_regs), ltm_tids)

    # demosaic36 + 1 VII hardware CAC23 (global Bayer/IPE calibration)
    c.apply_demosaic36_sharp(0x000B06)
    c.enable_cac23(0x2E4B8D, 0x01723E)
    stats["demosaic36"], stats["cac23"] = 1, 1

    vid_touched, vid_no_prev, vid_stats = c.apply_pure_video_tuning(bpc_hi_sc=0.80, bpc_flat_sc=0.68)
    stats.update(vid_stats)

    still_touched = set(BPC_RULES) | set(ANR_RULES) | set(HNR_RULES) | set(TF22_RULES) | set(ASF35_RULES) | {0x0B3AC5, 0x115B45} | ltm_regs
    out = c.finalize_and_verify(still_touched, vid_touched, vid_no_prev, set(ASF35_RULES))
    return out, stats


if __name__ == "__main__":
    raise SystemExit(run_cli("maunakea_imx563.bin", EXPECTED_STOCK_SHA256, EXPECTED_PATCHED_SHA256, patch_imx563))
