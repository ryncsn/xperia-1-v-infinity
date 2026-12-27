#!/usr/bin/env python3
"""
Surgical Patcher & Delta Generator for Sony Xperia 1 V Main / 48mm (2x) IMX888
Spectra 780 Chromatix V3.5.1 ISP:
  /vendor/lib64/camera/com.sony.tuned.maunakea_imx888.bin

Usage:
  python3 tools/patch_imx888.py --src /path/to/com.sony.tuned.maunakea_imx888.bin \
      --delta-out modules/x1v-inf-core/isp/maunakea_imx888.delta [--bin-out patched.bin]
"""

import struct

from patch_chromatix import ChromatixV3, check, run_cli

EXPECTED_STOCK_SHA256 = "05863768e5b9846227c30e30168a41c05364d2af301a72545dbd915964b7788c"
EXPECTED_PATCHED_SHA256 = "ffa8743ebcad0ef4f3600f6e730bd7e469523a55fb881ff74377e3c6f75e4bb2"

BPC_RULES = {
    0x07D379: 0.85,  # 1x ISO 800 / 2x ISO 400 (handheld <2s only)
    0x07D525: 0.85,  # 1x ISO 1600 / 2x ISO 800 (handheld <2s only)
    0x07D6D1: 0.80,  # 1x Single/Night ISO 3200 / 2x Single ISO 1600 (handheld <=1/8s only)
    0x0A941D: 0.88,  # 1x 1600 / 2x 800
    0x0A95C9: 0.80,  # 1x LL 3200 / 2x LL/18f 800-1600
    0x120DBD: 0.80,  # 1x 6f 3200 / 2x 6f 1600
    0x0A9775: 0.68,  # 1x LL/18f 6400 / 2x LL/18f 3200-6400
    0x121115: 0.76,  # 1x 6f 6400 / 2x 6f 6400
}

# (doff, flat_thresh, mid_thresh, mid_sc, edge_sc) — flat-sky/smooth-shadow bins stay 100% stock
HNR_RULES = (
    (0x09AF41, 32.0, None, None, 1.28),  # 1x ISO 400 / 2x ISO 100-200
    (0x09B411, 32.0, 40.0, 1.25, 1.25),  # 1x ISO 800 / 2x ISO 400-800
    (0x09B8E1, 24.0, 32.0, 1.30, 1.32),  # 1x ISO 1600-3200 / HDR
    (0x09BDB1, 16.0, 32.0, 1.25, 1.28),  # 1x/2x Single/Night ISO 3200+
    (0x0CF5F5, 16.0, 32.0, 1.20, 1.25),  # 1x/2x MFNR L4=12 ISO 6400+
    (0x0E004D, 56.0, None, None, 1.15),  # 1x/2x MFNR L4=13 ISO 6400 / 2x 3200
    (0x141C49, 32.0, None, None, 1.22),  # 1x/2x L1=2/102 L4=13 ISO 800-1600
    (0x142119, 32.0, None, None, 1.22),  # 1x/2x L1=2/102 L4=13 ISO 1600-3200
    (0x1425E9, 24.0, None, None, 1.28),  # 1x/2x L1=2/102 L4=13 ISO 3200+
)

# Tight midtone luma gate (0.82..0.88x) + bin-0 shadow protection (0.92..1.05x) + shadow chroma boost (1.25..1.50x)
TF22_RULES = {
    0x0AD84D: ((0.92, 0.82), (1.25, 1.05)),  # 2x 400 / 1x 800
    0x0AEDAD: ((0.92, 0.84), (1.25, 1.05)),  # 2x 800 / 1x 1600
    0x0B030D: ((0.94, 0.84), (1.40, 1.10)),  # 2x 800-1600 / 1x 3200
    0x100295: ((0.94, 0.84), (1.45, 1.10)),  # 2x-only L1=101/104 ISO 3200
    0x0B186D: ((1.05, 0.88), (1.50, 1.10)),  # 2x/1x ISO 6400 (bin-0 >1.0x for clean night sky)
}

# doff: (gp, gn, l2g, l2c, cul, cll) — +0xCA0 contrast floor stays 100% stock
ASF35_RULES = {
    # 1x Main (24mm) Still
    0x094391: (2.65, 2.55, 0.25, None, 28.0, -48.0),  # 1x Single daylight ISO 25-50
    0x095499: (2.65, 2.55, 0.25, None, 28.0, -48.0),  # 1x Single daylight ISO 100
    0x0DC8D5: (2.55, 2.35, 0.64, None, 28.0, -48.0),  # 1x MFNR ISO 100-800
    0x0965A1: (1.95, 1.85, 0.30, 4.0,  28.0, -48.0),  # 1x MFNR ISO 1600+ & Single/Night ISO 200+
    # 2x (48mm) & zoomed+SR2 Still
    0x0977B1: (1.55, 1.45, 0.24, None, 28.0, -48.0),  # 1006=1 zoomed+SR Single daylight ISO 25-100
    0x0988B9: (1.60, 1.50, 0.24, 4.0,  28.0, -48.0),  # 1006=1 zoomed+SR ISO>=1600 MFNR / >=200 SGL
    0x0DDA85: (1.70, 1.60, 0.38, None, 28.0, -48.0),  # 1006=1 zoomed+SR ISO 100-800 MFNR
    0x113CED: (3.50, 3.20, 0.70, None, 28.0, -48.0),  # 2x-only 1006=0 L1=101 ISO 400
    0x114DF5: (3.50, 3.20, 0.70, 4.0,  28.0, -48.0),  # 2x-only 1006=0 L1=101/104 ISO 800-3200
    0x13DCD9: (3.50, 3.20, 0.90, None, 28.0, -48.0),  # 2x-only 1006=0 L1=102 ISO 100-400
    0x13EDE1: (3.50, 3.20, 0.90, 4.0,  28.0, -48.0),  # 2x-only 1006=0 L1=102 ISO 800
    0x13FEE9: (3.40, 3.10, 0.45, 4.0,  28.0, -48.0),  # 2x-only 1006=0 L1=102 ISO 1600-3200
    0x0F181D: (3.50, 3.20, None, None, 28.0, -48.0),  # 2x-only 1006=0 Single ISO 25
    0x0F2925: (3.50, 3.20, None, 4.0,  28.0, -48.0),  # 2x-only 1006=0 Single ISO 50-100
    0x0F3A2D: (2.50, 2.30, None, 4.0,  28.0, -48.0),  # 2x-only 1006=0 Single ISO 200-3200
}


def patch_imx888(stock_bytes: bytes) -> tuple[bytes, dict]:
    c = ChromatixV3(stock_bytes)
    stats = {}

    for doff, sc in BPC_RULES.items():
        check(struct.unpack_from("<f", c.orig, c.off1 + doff + 0x1C)[0] < 500.0, f"Thermal safeguard at {hex(doff)}")
        c.scale_floats_from_orig(doff, 0x1C, 65, sc, lo=0.0, hi=511.0, round_int=True)
    stats["bpcabf41"] = len(BPC_RULES)

    # anr14_ipe_v2 (luma-only; fast linear-Y ramp_end=3 with bin-0 shadow protection; chroma untouched)
    c.scale_luma_ramp(0x08DE11, 0x3C0, 17, 0.90, 0.62, ramp_end=3)          # 1x Single/Night 3200 / 2x Single 1600
    c.scale_luma_ramp(0x08DE11, 0x858 + 0x3C0, 17, 0.92, 0.70, ramp_end=3)
    c.scale_luma_ramp(0x0C8F35, 0x3C0, 17, 0.90, 0.62, ramp_end=3)
    c.scale_luma_ramp(0x0C8F35, 0x858 + 0x3C0, 17, 0.92, 0.68, ramp_end=3)
    c.scale_luma_ramp(0x0CB095, 0x3C0, 17, 0.92, 0.50, ramp_end=3)
    c.scale_luma_ramp(0x0CB095, 0x858 + 0x3C0, 17, 0.95, 0.62, ramp_end=3)
    c.scale_floats_from_orig(0x10F93D, 0x3C0, 17, 0.60, lo=0.0, hi=255.0)
    c.scale_luma_ramp(0x10F93D, 0x858 + 0x3C0, 17, 0.85, 0.35, ramp_end=3)
    c.scale_floats_from_orig(0x15BC19, 0x3C0, 17, 0.60, lo=0.0, hi=255.0)
    c.set_floats(0x1398F9, 0x858 + 0x3C0, [6.0] * 17)
    stats["anr14"] = 6

    for doff, fth, mth, msc, esc in HNR_RULES:
        c.scale_hnr_edge_only(doff, fth, esc, mid_thresh=mth, mid_sc=msc)
    stats["hnr11"] = len(HNR_RULES)

    for doff, (y_sc, c_sc) in TF22_RULES.items():
        c.apply_tf22_region(doff, y_sc, c_sc, ramp_end=3.0)
    stats["tf22"] = len(TF22_RULES)

    c.apply_asf35_rules(ASF35_RULES)
    stats["asf35"] = len(ASF35_RULES)

    # mf12_sw_v2: raise L1=1/101/104 (12->24) and L1=2/102 (6->24) so 12f/18f stacks are never clamped
    check(struct.unpack_from("<f", c.orig, c.off1 + 0xB43ED + 4)[0] == 12.0, "Unexpected Main mf12 L1=1/101/104")
    check(struct.unpack_from("<f", c.orig, c.off1 + 0x123181 + 4)[0] == 6.0, "Unexpected Main mf12 L1=2/102")
    c.set_floats(0xB43ED, 4, [24.0])
    c.set_floats(0x123181, 4, [24.0])
    stats["mf12_sw"] = 2

    # ltm20_ipe_v2: Still-only natural HDR (zero Preview / Video overlap)
    ltm_regs, ltm_tids = c.apply_still_ltm20_hdr(sh_night=520.0, sh_day=480.0)
    stats["ltm20_hdr"] = (len(ltm_regs), ltm_tids)

    # demosaic36 + 1 VII hardware CAC23 (global Bayer/IPE calibration)
    c.apply_demosaic36_sharp(0x000B06)
    c.enable_cac23(0x43A9A1, 0x013C3E)
    stats["demosaic36"], stats["cac23"] = 1, 1

    vid_touched, vid_no_prev, vid_stats = c.apply_pure_video_tuning(bpc_hi_sc=0.80)
    stats.update(vid_stats)

    still_touched = (
        set(BPC_RULES)
        | {0x08DE11, 0x0C8F35, 0x0CB095, 0x10F93D, 0x15BC19, 0x1398F9}
        | {r[0] for r in HNR_RULES}
        | {0xB43ED, 0x123181}
        | set(TF22_RULES)
        | set(ASF35_RULES)
        | ltm_regs
    )
    out = c.finalize_and_verify(still_touched, vid_touched, vid_no_prev, set(ASF35_RULES))
    return out, stats


if __name__ == "__main__":
    raise SystemExit(run_cli("maunakea_imx888.bin", EXPECTED_STOCK_SHA256, EXPECTED_PATCHED_SHA256, patch_imx888))
