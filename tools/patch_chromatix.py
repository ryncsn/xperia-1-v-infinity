#!/usr/bin/env python3
"""
Dual-Path Still + Pure Video Surgical Patcher & Delta Generator for Sony Xperia 1 V
Telephoto Spectra 780 Chromatix V3.5.1 ISP:
  /vendor/lib64/camera/com.sony.tuned.camino_imx650.bin

Also provides shared ChromatixV3 helpers used by patch_imx888.py and patch_imx563.py.

Usage:
  python3 tools/patch_chromatix.py --src /path/to/com.sony.tuned.camino_imx650.bin \
      --delta-out modules/x1v-inf-core/isp/camino_imx650.delta [--bin-out patched.bin]
"""

import argparse
import hashlib
import math
import struct
import zlib
from pathlib import Path

EXPECTED_STOCK_SHA256 = "6b2fda7caf8ffed4c5819f344470dc4821f460ac57eafa6aa3d8cf1c7b0d2480"
EXPECTED_PATCHED_SHA256 = "18e78f5ffb8d999901397df5377d702609052b528972426458fd73cbbea53f65"

ISP_FINAL_CFG = {
    "bpcabf_mfnr": {100.0: 0.62, 200.0: 0.68, 400.0: 0.65, 800.0: 0.68, 1600.0: 0.72, 3200.0: 0.78, 6400.0: 0.85},
    # Luminance-shaped linear-Y ramp (ramp_end=3): protects deep black shadows (bin 0)
    # while unlocking dark-midtone & midtone real textures.
    "anr14_mfnr": {
        100.0:  ((0.70, 0.45), (1.00, 1.00)),
        200.0:  ((0.72, 0.50), (1.00, 1.00)),
        400.0:  ((0.55, 0.35), (0.70, 0.55)),
        800.0:  ((0.68, 0.42), (0.80, 0.58)),
        1600.0: ((0.72, 0.45), (0.82, 0.58)),
        3200.0: ((0.78, 0.50), (0.86, 0.65)),
        6400.0: ((0.88, 0.62), (0.94, 0.76)),
    },
    # Edge-only multiplicative hnr11 scaling (flat-sky/smooth-shadow bins <= flat_thresh stay stock)
    "hnr11_mfnr": {100.0: 1.25, 200.0: 1.30, 400.0: 1.25, 800.0: 1.25, 1600.0: 1.28, 3200.0: 1.25, 6400.0: 1.15},
    # Tighter luma gate (0.80..0.92x) + shadow-weighted chroma boost (1.20..1.50x)
    "tf22_mfnr": {
        400.0:  ((0.90, 0.80), (1.20, 1.00)),
        800.0:  ((0.88, 0.80), (1.20, 1.00)),
        1600.0: ((0.88, 0.80), (1.35, 1.05)),
        3200.0: ((0.92, 0.82), (1.50, 1.10)),
    },
    "bpcabf_sgl": {32.0: 0.78, 50.0: 0.78, 100.0: 0.78, 200.0: 0.78, 400.0: 0.78, 800.0: 0.90},
    "anr14_sgl":  {800.0: (0.88, 0.92), 1600.0: (0.95, 1.00)},
    "hnr11_sgl":  {32.0: 1.55, 50.0: 1.55, 100.0: 1.65, 200.0: 1.65, 400.0: 1.40, 800.0: 1.20},
    "asf35": {
        "natural_l1":  (1.00, 0.92, 28.0, -48.0),
        "sgl_hi_f0":   (1.50, 1.50, 0.15, 2.0, 28.0, -48.0),
        "sgl_hi_f1":   (0.90, 0.90, 0.09, 2.0, 28.0, -48.0),
        "mfnr_hi_l2c": 4.0,
        "native_l2":   0.65,
        # SR2 (7x Zunda, cvar 1006=1): keep cul=28 (clean bright highlights) + rich dark-edge crispness
        "sr2_tune":    (2.35, 2.55, 0.45, 28.0, -56.0),
    },
}


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise RuntimeError(msg)


def _make_ltm_curve(sh_end: int, sh_peak: float, black_ratio: float, tau: float, ramp_pow: float,
                    hi_start: int, hi_max: float, hi_pow: float) -> list[float]:
    """Build a black-anchored convex Spectra 780 LTM201 scale[0..64] curve inside 10-bit signed DMI bounds ([-2040, +2040])."""
    check(0 < sh_end < hi_start < 64 and sh_peak <= 2040.0 and hi_max <= 2040.0, "Invalid LTM201 curve bounds")
    c = [0.0] * 65
    for i in range(sh_end):
        t = i / float(sh_end)
        ramp = black_ratio + (1.0 - black_ratio) * (1.0 - math.exp(-((i / tau) ** ramp_pow)))
        c[i] = max(1.0, min(2040.0, round(sh_peak * ramp * ((1.0 - t) ** 2.0), 1)))
    span = 63 - (hi_start - 1)
    for i in range(hi_start, 65):
        u = min(1.0, (i - (hi_start - 1)) / float(span))
        c[i] = min(-1.0, max(-2040.0, round(-hi_max * (u ** hi_pow), 1)))
    check(all(0.0 < v <= 2040.0 for v in c[:sh_end]), "LTM201 shadow zone invalid")
    check(all(v == 0.0 for v in c[sh_end:hi_start]), "LTM201 midtone dead-zone invalid")
    check(all(-2040.0 <= v < 0.0 for v in c[hi_start:]), "LTM201 highlight zone invalid")
    return c


class ChromatixV3:
    def __init__(self, buf: bytes):
        self.orig = bytes(buf)
        self.buf = bytearray(buf)
        so, sc = struct.unpack_from("<II", self.buf, 0xA0)
        secs = {
            struct.unpack_from("<I", self.buf, so + i * 12)[0]: struct.unpack_from("<II", self.buf, so + i * 12 + 4)
            for i in range(sc)
        }
        self.off1 = secs[1][0]
        off0, sz0 = secs[0]
        self.recs, self.mods = {}, {}
        for i in range(sz0 // 60):
            p = off0 + i * 60
            rid = struct.unpack_from("<I", self.buf, p)[0]
            nm = bytes(self.buf[p + 4 : p + 44]).split(b"\x00", 1)[0].decode("ascii", "replace")
            mid, doff, dsz, canon = struct.unpack_from("<iIII", self.buf, p + 44)
            self.recs[rid] = (nm, mid, doff, dsz, canon)
            if mid >= 0:
                self.mods.setdefault(nm, []).append((rid, mid, doff, dsz))
        off2, sz2 = secs[2]
        self.modes = {
            struct.unpack_from("<i", self.buf, off2 + i * 20)[0]: struct.unpack_from("<4i", self.buf, off2 + i * 20 + 4)
            for i in range(sz2 // 20)
        }

    def mode_sig(self, mid: int) -> tuple:
        path, cur, seen = [], mid, set()
        while cur in self.modes and cur not in seen:
            seen.add(cur)
            mt, val, par, _ = self.modes[cur]
            path.append((mt & 0xFFFF, mt >> 16, val))
            if cur == par or par < 0:
                break
            cur = par
        return tuple(reversed(path))

    def leaf(self, rid: int) -> bytes:
        _, _, doff, dsz, _ = self.recs[rid]
        return self.orig[self.off1 + doff : self.off1 + doff + dsz]

    def _extract_cvars(self, u: tuple) -> tuple:
        for i in range(min(15, len(u) - 4)):
            if u[i] == 2:
                try:
                    rd = self.leaf(u[i + 1])
                    cnt = u[i + 2]
                    cd = self.leaf(u[i + 3])
                    if len(rd) == 2 and 1 <= cnt <= 8 and len(cd) == cnt * 4:
                        cv = struct.unpack(f"<{cnt}I", cd)
                        if all(v < 2000 for v in cv):
                            return cv
                except KeyError:
                    pass
        return ()

    def parse_triggers(self, trig_cnt: int, trig_id: int, cvars: tuple, depth: int = 0, path: tuple = ()) -> list:
        out = []
        d = self.leaf(trig_id)
        for i in range(trig_cnt):
            s, e, sub_cnt, sub_id, reg_cnt, reg_id = struct.unpack_from("<ffIIII", d, i * 24)
            cvar = cvars[depth] if depth < len(cvars) else -1
            npath = path + ((cvar, round(s, 4), round(e, 4)),)
            if sub_cnt > 0:
                out.extend(self.parse_triggers(sub_cnt, sub_id, cvars, depth + 1, npath))
            if reg_cnt > 0:
                out.append((npath, reg_id))
        return out

    def get_still_regions(self, mod_name: str, l1_set: set, l4_set: set) -> dict:
        out = {}
        for _, mid, doff, dsz in self.mods.get(mod_name, []):
            sig = self.mode_sig(mid)
            if not any(l == 2 and h == 1 for l, h, _ in sig):
                continue
            l1 = ([h for l, h, _ in sig if l == 1] or [-1])[0]
            l4 = ([h for l, h, _ in sig if l == 4] or [-1])[0]
            if l1 not in l1_set or l4 not in l4_set:
                continue
            u = struct.unpack_from(f"<{dsz // 4}I", self.orig, self.off1 + doff)
            cvars = self._extract_cvars(u)
            for p, reg_id in self.parse_triggers(u[-2], u[-1], cvars):
                _, _, r_doff, r_dsz, _ = self.recs[reg_id]
                out.setdefault(r_doff, []).append((l1, l4, p, r_dsz))
        return out

    def get_pure_video_regions(self, mod_name: str) -> dict:
        """Return {r_doff: users} ONLY for regions exclusively referenced by L2=2 Video."""
        by_doff = {}
        for _, mid, doff, dsz in self.mods.get(mod_name, []):
            if dsz < 16:
                continue
            sig = self.mode_sig(mid)
            l1 = ([h for l, h, _ in sig if l == 1] or [-1])[0]
            l2 = ([h for l, h, _ in sig if l == 2] or [-1])[0]
            l4 = ([h for l, h, _ in sig if l == 4] or [-1])[0]
            u = struct.unpack_from(f"<{dsz // 4}I", self.orig, self.off1 + doff)
            cvars = self._extract_cvars(u)
            if not cvars:
                continue
            for p, reg_id in self.parse_triggers(u[-2], u[-1], cvars):
                _, _, r_doff, r_dsz, _ = self.recs[reg_id]
                by_doff.setdefault(r_doff, []).append((l1, l2, l4, p, r_dsz))
        return {k: v for k, v in by_doff.items() if {x[1] for x in v} == {2}}

    def scale_floats_from_orig(self, doff: int, rel_off: int, count: int, factor: float,
                               lo: float = 0.0, hi: float = 1e9, round_int: bool = False) -> None:
        base = self.off1 + doff + rel_off
        for i in range(count):
            v = struct.unpack_from("<f", self.orig, base + i * 4)[0]
            nv = min(hi, max(lo, v * factor))
            if round_int:
                nv = float(round(nv))
            struct.pack_into("<f", self.buf, base + i * 4, nv)

    def set_floats(self, doff: int, rel_off: int, vals) -> None:
        base = self.off1 + doff + rel_off
        for i, v in enumerate(vals):
            struct.pack_into("<f", self.buf, base + i * 4, float(v))

    def apply_demosaic36_sharp(self, doff: int) -> None:
        """Replace Qualcomm's default demosaic36 stub [0.1, 128, 0, 0, 128, 0, 1, 0] with
        gradient-guided directional demosaicing + dynamic RB clamping (sharper daylight detail
        and lower high-ISO flat-sky noise with zero maze/worming)."""
        orig = struct.unpack_from("<8f", self.orig, self.off1 + doff)
        check(
            abs(orig[0] - 0.1) < 1e-5 and orig[1:] == (128.0, 0.0, 0.0, 128.0, 0.0, 1.0, 0.0),
            f"Unexpected demosaic36 stub at {hex(doff)}: {orig}",
        )
        self.set_floats(doff, 0, (0.25, 36.0, 0.0, 0.0, 48.0, 0.0, 1.0, 1.0))

    def enable_cac23(self, hdr_doff: int, leaf_doff: int) -> None:
        """Enable Spectra 780 hardware CAC23 axial chromatic aberration correction using
        Xperia 1 VII Main / 1 V Telephoto calibration [1.0, 10.0, 960.0, 40.0, 20.0]."""
        check(struct.unpack_from("<I", self.orig, self.off1 + hdr_doff)[0] == 0, f"Unexpected CAC23 hdr at {hex(hdr_doff)}")
        check(struct.unpack_from("<5f", self.orig, self.off1 + leaf_doff) == (0.0,) * 5, f"Unexpected CAC23 leaf at {hex(leaf_doff)}")
        struct.pack_into("<I", self.buf, self.off1 + hdr_doff, 1)
        self.set_floats(leaf_doff, 0, (1.0, 10.0, 960.0, 40.0, 20.0))

    def scale_luma_ramp(self, doff: int, rel_off: int, count: int,
                        shadow_sc: float, mid_sc: float, ramp_end: int = 5) -> None:
        base = self.off1 + doff + rel_off
        for i in range(count):
            t = min(1.0, i / float(ramp_end))
            sc = shadow_sc * (1.0 - t) + mid_sc * t
            v = struct.unpack_from("<f", self.orig, base + i * 4)[0]
            nv = min(255.0, max(0.0, round(v * sc, 2)))
            struct.pack_into("<f", self.buf, base + i * 4, nv)

    def scale_hnr_edge_only(self, doff: int, flat_thresh: float, edge_sc: float,
                            mid_thresh: float | None = None, mid_sc: float | None = None) -> None:
        """Scale hnr11_ipe_v2 filtering_nr_gain_arr[0..32] ONLY on texture/edge bins above flat_thresh,
        preserving flat-sky and smooth-shadow plateau bins (i < 2 or v <= flat_thresh) at 1.0x stock."""
        base = self.off1 + doff + 0x1F0
        for i in range(33):
            v = struct.unpack_from("<f", self.orig, base + i * 4)[0]
            if i < 2 or v <= flat_thresh:
                nv = v
            elif mid_thresh is not None and mid_sc is not None and v <= mid_thresh:
                nv = float(round(min(128.0, v * mid_sc)))
            else:
                nv = float(round(min(128.0, v * edge_sc)))
            struct.pack_into("<f", self.buf, base + i * 4, nv)

    def apply_tf22_region(self, doff: int, y_sc, c_sc, ramp_end: float = 3.0) -> None:
        """Scale tf22_ipe_v2 L4=11 pass0 (1.0x) and pass1 (0.5x) Y/U/V ramps; pass2/3 untouched."""
        for p_idx, p_damp in ((0, 1.0), (1, 0.5)):
            pbase = self.off1 + doff + p_idx * 1368
            for rel, sc in ((8, y_sc), (116, c_sc), (224, c_sc)):
                for i in range(17):
                    if isinstance(sc, tuple):
                        lo, hi = sc
                        t = min(1.0, i / ramp_end)
                        cur_sc = lo * (1.0 - t) + hi * t
                    else:
                        cur_sc = sc
                    eff_i = 1.0 + (cur_sc - 1.0) * p_damp
                    v = struct.unpack_from("<f", self.orig, pbase + rel + i * 4)[0]
                    nv = float(round(min(1023.0, max(1.0, v * eff_i))))
                    struct.pack_into("<f", self.buf, pbase + rel + i * 4, nv)

    def apply_asf35_rules(self, rules: dict) -> None:
        """Apply {doff: (gp, gn, l2g, l2c, cul, cll)} with symmetric Layer-2 LUTs."""
        for doff, (gp, gn, l2g, l2c, cul, cll) in rules.items():
            self.set_floats(doff, 0x350, [gp] * 64)
            self.set_floats(doff, 0x450, [gn] * 64)
            self.set_floats(doff, 0x658, [cul, cll])
            if l2g is not None:
                self.set_floats(doff, 0xAA0, [l2g] * 64)
                self.set_floats(doff, 0xBA0, [l2g] * 64)
            if l2c is not None:
                self.set_floats(doff, 0xDA0, [l2c, -l2c])

    def apply_pure_video_tuning(self, bpc_hi_sc: float = 0.80, bpc_flat_sc: float | None = None):
        """Apply Video (L2=2) tuning (verified 0 overlap with Still L2=1, and 0 Preview overlap on
        anr14/asf35/ife_bpc; Sony deduplicates bpcabf41_bps_v2 L2=2 with high-ISO bpcabf41_ife_v2)."""
        touched, pure_no_preview = set(), set()
        vstats = {"vid_bpc": 0, "vid_ife_bpc": 0, "vid_anr": 0, "vid_asf": 0}

        for doff in sorted(self.get_pure_video_regions("bpcabf41_bps_v2")):
            std0 = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x1C)[0]
            std32 = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x1C + 32 * 4)[0]
            if std0 >= 500.0:
                continue
            sc = bpc_flat_sc if (bpc_flat_sc is not None and std0 >= 40.0) else (bpc_hi_sc if std32 >= 25.0 else None)
            if sc is None:
                continue
            self.scale_floats_from_orig(doff, 0x1C, 65, sc, lo=0.0, hi=511.0, round_int=True)
            touched.add(doff)
            vstats["vid_bpc"] += 1

        for doff in sorted(self.get_pure_video_regions("bpcabf41_ife_v2")):
            std0 = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x1C)[0]
            std32 = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x1C + 32 * 4)[0]
            if std0 >= 500.0 or std32 < 25.0:
                continue
            self.scale_floats_from_orig(doff, 0x1C, 65, bpc_hi_sc, lo=0.0, hi=511.0, round_int=True)
            touched.add(doff)
            pure_no_preview.add(doff)
            vstats["vid_ife_bpc"] += 1

        for doff in sorted(self.get_pure_video_regions("anr14_ipe_v2")):
            p0 = struct.unpack_from("<17f", self.orig, self.off1 + doff + 0x3C0)
            p1 = struct.unpack_from("<17f", self.orig, self.off1 + doff + 0x858 + 0x3C0)
            changed = False
            if p0[8] >= 23.0:
                self.scale_luma_ramp(doff, 0x3C0, 17, 0.92, 0.62, ramp_end=5)
                changed = True
            if max(p1) >= 25.0:
                self.scale_luma_ramp(doff, 0x858 + 0x3C0, 17, 0.92, 0.65, ramp_end=5)
                changed = True
            if changed:
                touched.add(doff)
                pure_no_preview.add(doff)
                vstats["vid_anr"] += 1

        for doff in sorted(self.get_pure_video_regions("asf35_ipe_v2")):
            gp = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x350)[0]
            gn = struct.unpack_from("<f", self.orig, self.off1 + doff + 0x450)[0]
            cul, cll = struct.unpack_from("<2f", self.orig, self.off1 + doff + 0x658)
            l2p = struct.unpack_from("<f", self.orig, self.off1 + doff + 0xAA0)[0]
            changed = False
            if gp >= 3.0 or gn >= 3.0:
                self.set_floats(doff, 0x350, [2.35] * 64)
                self.set_floats(doff, 0x450, [2.35] * 64)
                changed = True
            if l2p >= 1.5:
                self.set_floats(doff, 0xAA0, [0.75] * 64)
                self.set_floats(doff, 0xBA0, [0.75] * 64)
                changed = True
            elif l2p >= 0.9:
                self.set_floats(doff, 0xAA0, [0.55] * 64)
                self.set_floats(doff, 0xBA0, [0.55] * 64)
                changed = True
            if cul > 24.0 or cll < -48.0:
                self.set_floats(doff, 0x658, [24.0, -48.0])
                changed = True
            if changed:
                touched.add(doff)
                pure_no_preview.add(doff)
                vstats["vid_asf"] += 1

        return touched, pure_no_preview, vstats

    def apply_still_ltm20_hdr(self, sh_night: float, sh_day: float) -> tuple[set, int]:
        """Enable Still-only Spectra 780 LTM201 natural HDR (zero Preview / normal-Video overlap).

        Expands Still-only (L2 in {-1, 1}) cvar 1004 trigger ranges ([0,0]->[0,2], [1,1]->[3,3],
        [2,2]->[4,4]) while keeping all record IDs and the shared Preview/Video cvar 1004=1..2
        region untouched, then writes a black-anchored SNR-matched shadow lift (ltm_scale[0] > 0
        for ltm201setting's dark_boost/bright_suppress scanner) + convex highlight roll-off with
        LCE off (lce_strength=0) and balanced multi-scale pyramid weights (72, 128, 128) — keeping
        fine DC4/DC16 local micro-contrast while cutting coarse DC64 macro halo 3.7x vs stock
        (face_ltm=128 untouched) — into the 4 Still-only cvar 1004=0 regions.
        """
        still_tids, nonstill_tids = set(), set()
        night_regs, day_regs, shared_regs = set(), set(), set()
        for _, mid, doff, dsz in self.mods.get("ltm20_ipe_v2", []):
            if dsz < 16:
                continue
            sig = self.mode_sig(mid)
            l2 = ([h for l, h, _ in sig if l == 2] or [-1])[0]
            u = struct.unpack_from(f"<{dsz // 4}I", self.orig, self.off1 + doff)
            if self._extract_cvars(u) != (3, 1008, 1004, 0):
                continue

            def walk(cnt: int, tid: int, depth: int, c1004: float | None = None) -> None:
                d = self.leaf(tid)
                if depth == 2:
                    (still_tids if l2 in (-1, 1) else nonstill_tids).add(tid)
                for i in range(cnt):
                    s, e, sc, sid, rc, rid = struct.unpack_from("<ffIIII", d, i * 24)
                    nc = s if depth == 2 else c1004
                    if sc > 0:
                        walk(sc, sid, depth + 1, nc)
                    if rc > 0:
                        r_doff = self.recs[rid][2]
                        if nc == 0.0:
                            (night_regs if s <= 15001.0 else day_regs).add(r_doff)
                        else:
                            shared_regs.add(r_doff)

            walk(u[-2], u[-1], 0)

        check(still_tids and still_tids.isdisjoint(nonstill_tids), "LTM201 Still/non-Still cvar 1004 trigger overlap")
        check(len(night_regs) == 2 and len(day_regs) == 2 and len(shared_regs) == 1,
              f"Unexpected LTM201 regions: night={len(night_regs)} day={len(day_regs)} shared={len(shared_regs)}")
        check((night_regs | day_regs).isdisjoint(shared_regs), "LTM201 Still/shared region overlap")

        for tid in sorted(still_tids):
            _, _, tdoff, tdsz, _ = self.recs[tid]
            check(tdsz == 72, f"Unexpected LTM201 cvar 1004 table size {tdsz}")
            orig_se = [struct.unpack_from("<ff", self.orig, self.off1 + tdoff + i * 24) for i in range(3)]
            check(orig_se == [(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)], f"Unexpected LTM201 cvar 1004 bounds at {hex(tdoff)}")
            for i, pair in enumerate(((0.0, 2.0), (3.0, 3.0), (4.0, 4.0))):
                self.set_floats(tdoff, i * 24, pair)

        c_night = _make_ltm_curve(20, sh_night, 0.01, 4.8, 2.2, 26, 2040.0, 1.50)
        c_day = _make_ltm_curve(20, sh_day, 0.01, 4.4, 2.2, 32, 1950.0, 1.85)
        for regs, curve in ((night_regs, c_night), (day_regs, c_day)):
            for doff in sorted(regs):
                check(struct.unpack_from("<f", self.orig, self.off1 + doff + 107 * 4)[0] == 128.0,
                      f"Unexpected LTM201 face_ltm at {hex(doff)}")
                self.set_floats(doff, 0, curve)
                self.set_floats(doff, 65 * 4, (0.0,) * 34)
                # f[100..106]: ltm_strength, dark_boost, bright_suppress, lce_strength, blend_weight[0..2]
                self.set_floats(doff, 100 * 4, (1.0, 1.0, 1.0, 0.0, 72.0, 128.0, 128.0))

        return night_regs | day_regs, len(still_tids)

    def verify_no_preview_overlap(self, touched: set) -> None:
        for mod in ("bpcabf41_bps_v2", "bpcabf41_ife_v2", "anr14_ipe_v2", "hnr11_ipe_v2",
                    "tf22_ipe_v2", "asf35_ipe_v2", "mf12_sw_v2", "ltm20_ipe_v2"):
            for _, mid, doff, dsz in self.mods.get(mod, []):
                if dsz < 16:
                    continue
                sig = self.mode_sig(mid)
                l2 = ([h for l, h, _ in sig if l == 2] or [-1])[0]
                if l2 in (1, 2) or (mod == "ltm20_ipe_v2" and l2 == -1):
                    continue
                u = struct.unpack_from(f"<{dsz // 4}I", self.orig, self.off1 + doff)
                cvars = self._extract_cvars(u)
                if not cvars:
                    continue
                for _, rid in self.parse_triggers(u[-2], u[-1], cvars):
                    r_doff = self.recs[rid][2]
                    check(r_doff not in touched, f"Overlap with L2={l2} in {mod} at {hex(r_doff)}")

    def finalize_and_verify(self, still_touched: set, vid_touched: set, vid_no_prev: set, still_asf: set) -> bytes:
        crc = zlib.crc32(self.buf[:-4]) & 0xFFFFFFFF
        struct.pack_into("<I", self.buf, len(self.buf) - 4, crc)
        out = bytes(self.buf)
        check((zlib.crc32(out[:-4]) & 0xFFFFFFFF) == struct.unpack_from("<I", out, len(out) - 4)[0], "CRC mismatch")
        check(still_touched.isdisjoint(vid_touched), "Still/Video overlap detected!")
        self.verify_no_preview_overlap(still_touched | vid_no_prev)
        for doff in still_asf | (vid_touched & set(self.get_pure_video_regions("asf35_ipe_v2"))):
            p2 = struct.unpack_from("<64f", out, self.off1 + doff + 0xAA0)
            n2 = struct.unpack_from("<64f", out, self.off1 + doff + 0xBA0)
            check(p2 == n2, f"Asymmetric asf35 L2 at {hex(doff)}")
        return out


def build_strict_delta(stock: bytes, patched: bytes) -> list[tuple[int, bytes]]:
    """Emit ONLY contiguous modified float/CRC runs (bridging shared bytes within adjacent 4-byte floats)."""
    check(len(stock) == len(patched), "Stock/patched size mismatch")
    changed = [i for i in range(len(stock)) if stock[i] != patched[i]]
    spans = []
    for idx in changed:
        if spans and idx - spans[-1][1] <= 4:
            spans[-1][1] = idx
        else:
            spans.append([idx, idx])
    return [(a, patched[a : b + 1]) for a, b in spans]


def run_cli(bin_name: str, expected_stock_sha: str, expected_patched_sha: str, patch_fn) -> int:
    ap = argparse.ArgumentParser(description=f"Patch Xperia 1 V {bin_name} and emit strict flash-time delta")
    ap.add_argument("--src", type=Path, required=True, help=f"Stock /vendor/lib64/camera/com.sony.tuned.{bin_name}")
    ap.add_argument("--delta-out", type=Path, help="Output path for flash-time delta table (offset octal)")
    ap.add_argument("--bin-out", type=Path, help="Optional output path for full patched .bin")
    args = ap.parse_args()

    stock = args.src.read_bytes()
    stock_sha = hashlib.sha256(stock).hexdigest()
    if stock_sha != expected_stock_sha:
        raise SystemExit(f"ERROR: unexpected stock SHA-256 {stock_sha} (expected {expected_stock_sha})")

    patched, stats = patch_fn(stock)
    patched_sha = hashlib.sha256(patched).hexdigest()
    crc = struct.unpack_from("<I", patched, len(patched) - 4)[0]
    check(patched_sha == expected_patched_sha, f"SHA mismatch {patched_sha} != {expected_patched_sha}")

    spans = build_strict_delta(stock, patched)
    test_buf = bytearray(stock)
    for off, chunk in spans:
        test_buf[off : off + len(chunk)] = chunk
    check(bytes(test_buf) == patched, "Delta round-trip verification failed!")

    if args.delta_out:
        args.delta_out.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{off} " + "".join(f"\\{b:03o}" for b in chunk) for off, chunk in spans]
        args.delta_out.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
        print(f"[DELTA] {args.delta_out}: {len(spans)} spans, {sum(len(c) for _, c in spans)} bytes, {args.delta_out.stat().st_size} B text")
    if args.bin_out:
        args.bin_out.parent.mkdir(parents=True, exist_ok=True)
        args.bin_out.write_bytes(patched)
    print(f"[OK] crc=0x{crc:08x} sha256={patched_sha} stats={stats}")
    return 0


def apply_cfg(stock_bytes: bytes, cfg: dict) -> tuple[bytes, dict]:
    c = ChromatixV3(stock_bytes)
    stats = {}

    # 1. bpcabf41_bps_v2 (merged across MFNR & Single; zero double-scaling)
    bpc_scales = {}
    for key, l1s, l4s in [("bpcabf_mfnr", {1, 2, 3, 4}, {11}), ("bpcabf_sgl", {0, 200}, {0})]:
        if key not in cfg:
            continue
        for doff, users in c.get_still_regions("bpcabf41_bps_v2", l1s, l4s).items():
            if struct.unpack_from("<f", c.orig, c.off1 + doff + 0x1C)[0] >= 500.0:
                continue  # preserve Sony t1012=1 thermal/dark-frame safeguard
            t1000_starts = [t[1] for u in users for t in u[2] if t[0] == 1000]
            if t1000_starts and all(s >= 1999500.0 for s in t1000_starts):
                continue  # preserve pure >=2s tripod long-exposure branches
            check(all(u[2][-1][0] == 1 for u in users), f"Non-ISO leaf in bpcabf41 at {hex(doff)}")
            sc = cfg[key].get(min(u[2][-1][1] for u in users))
            if sc is not None and sc != 1.0:
                bpc_scales[doff] = max(bpc_scales[doff], sc) if doff in bpc_scales else sc
    for doff, sc in sorted(bpc_scales.items()):
        c.scale_floats_from_orig(doff, 0x1C, 65, sc, lo=0.0, hi=511.0, round_int=True)
    stats["bpcabf41"] = len(bpc_scales)

    # 2. anr14_ipe_v2 (luma y_threshold_per_y only; chroma untouched)
    seen_anr = set()
    for key, l1s, l4s in [("anr14_mfnr", {1, 2, 3, 4}, {12}), ("anr14_sgl", {0, 200}, {0})]:
        if key not in cfg:
            continue
        cnt = 0
        for doff, users in c.get_still_regions("anr14_ipe_v2", l1s, l4s).items():
            check(doff not in seen_anr and all(u[2][-1][0] == 1 for u in users), f"Invalid anr14 at {hex(doff)}")
            pair = cfg[key].get(min(u[2][-1][1] for u in users))
            if pair is not None:
                for rel, sc in ((0x3C0, pair[0]), (0x858 + 0x3C0, pair[1])):
                    if isinstance(sc, tuple):
                        c.scale_luma_ramp(doff, rel, 17, sc[0], sc[1], ramp_end=3)
                    elif sc != 1.0:
                        c.scale_floats_from_orig(doff, rel, 17, sc, lo=1.0, hi=255.0)
                seen_anr.add(doff)
                cnt += 1
        stats[key] = cnt

    # 3. hnr11_ipe_v2 (edge-only multiplicative scaling; flat-sky/shadow plateau stays 100% stock)
    seen_hnr = set()
    for key, l1s, l4s in [("hnr11_mfnr", {1, 2, 3, 4}, {12, 13}), ("hnr11_sgl", {0, 200}, {0})]:
        if key not in cfg:
            continue
        cnt = 0
        for doff, users in c.get_still_regions("hnr11_ipe_v2", l1s, l4s).items():
            check(doff not in seen_hnr and all(u[2][-1][0] == 1 for u in users), f"Invalid hnr11 at {hex(doff)}")
            iso = min(u[2][-1][1] for u in users)
            esc = cfg[key].get(iso)
            if esc is not None:
                vals = struct.unpack_from("<33f", c.orig, c.off1 + doff + 0x1F0)
                flat_thresh = vals[2]
                if iso >= 1600.0:
                    flat_thresh = max(flat_thresh, 16.0)
                c.scale_hnr_edge_only(doff, flat_thresh, esc)
                seen_hnr.add(doff)
                cnt += 1
        stats[key] = cnt

    # 4. asf35_ipe_v2 (symmetric L2 + halo-free 28/-48 clamp across all 6 still regions)
    if "asf35" in cfg:
        a = cfg["asf35"]
        cnt = 0
        for k, doff in (("sgl_hi_f0", 0x07DF99), ("sgl_hi_f1", 0x0813A1)):
            if k in a:
                c.apply_asf35_rules({doff: a[k]})
                cnt += 1
        if "mfnr_hi_l2c" in a:
            v = a["mfnr_hi_l2c"]
            for doff in (0x07CE91, 0x080299):
                c.set_floats(doff, 0xDA0, [v, -v])
                cnt += 1
        if "natural_l1" in a:
            sp, sn, cul, cll = a["natural_l1"]
            for doff in (0x07BD89, 0x07CE91, 0x07F191, 0x080299):
                c.scale_floats_from_orig(doff, 0x350, 64, sp, lo=0.5, hi=7.0)
                c.scale_floats_from_orig(doff, 0x450, 64, sn, lo=0.5, hi=7.0)
                c.set_floats(doff, 0x658, [cul, cll])
                cnt += 1
        if "native_l2" in a:
            l2v = a["native_l2"]
            for doff in (0x07BD89, 0x07CE91):
                c.set_floats(doff, 0xAA0, [l2v] * 64)
                c.set_floats(doff, 0xBA0, [l2v] * 64)
                cnt += 1
        if "sr2_tune" in a:
            gp, gn, l2v, cul, cll = a["sr2_tune"]
            c.apply_asf35_rules({d: (gp, gn, l2v, None, cul, cll) for d in (0x07F191, 0x080299)})
            cnt += 2
        stats["asf35"] = cnt

    # 5. tf22_ipe_v2 (Spectra 780 HW MFNR temporal filter L4=11)
    seen_tf22 = set()
    if "tf22_mfnr" in cfg:
        for doff, users in c.get_still_regions("tf22_ipe_v2", {1, 2, 3, 4}, {11}).items():
            check(all(u[2][-1][0] == 1 for u in users), f"Non-ISO leaf in tf22 at {hex(doff)}")
            rule = cfg["tf22_mfnr"].get(min(u[2][-1][1] for u in users))
            if rule is not None:
                c.apply_tf22_region(doff, rule[0], rule[1], ramp_end=3.0)
                seen_tf22.add(doff)
        stats["tf22_mfnr"] = len(seen_tf22)

    # 5b. mf12_sw_v2 (raise Tele L1=1/3/4 12->24 and L1=2 6->24 to match 8f/12f/18f dataflow.dat)
    check(struct.unpack_from("<f", c.orig, c.off1 + 0xC66DD + 4)[0] == 12.0, "Unexpected Tele mf12 L1=1/3/4")
    check(struct.unpack_from("<f", c.orig, c.off1 + 0x13B181 + 4)[0] == 6.0, "Unexpected Tele mf12 L1=2")
    c.set_floats(0xC66DD, 4, [24.0])
    c.set_floats(0x13B181, 4, [24.0])
    stats["mf12_sw"] = 2

    # 5c. ltm20_ipe_v2 (Still-only natural HDR; crisp sh_day=340 avoids telephoto veiling haze)
    ltm_regs, ltm_tids = c.apply_still_ltm20_hdr(sh_night=420.0, sh_day=340.0)
    stats["ltm20_hdr"] = (len(ltm_regs), ltm_tids)

    # 5d. demosaic36_bps_v2/ife_v2 (directional demosaic + dynamic RB clamp; CAC23 already stock ON on Tele)
    c.apply_demosaic36_sharp(0x000B5A)
    stats["demosaic36"] = 1

    # 6. Video (L2=2)
    vid_touched, vid_no_prev, vid_stats = c.apply_pure_video_tuning(bpc_hi_sc=0.80)
    stats.update(vid_stats)

    still_asf = {0x07BD89, 0x07CE91, 0x07DF99, 0x07F191, 0x080299, 0x0813A1}
    still_touched = set(bpc_scales) | seen_anr | seen_hnr | seen_tf22 | still_asf | {0xC66DD, 0x13B181} | ltm_regs
    out = c.finalize_and_verify(still_touched, vid_touched, vid_no_prev, still_asf)
    return out, stats


if __name__ == "__main__":
    raise SystemExit(
        run_cli("camino_imx650.bin", EXPECTED_STOCK_SHA256, EXPECTED_PATCHED_SHA256, lambda b: apply_cfg(b, ISP_FINAL_CFG))
    )
