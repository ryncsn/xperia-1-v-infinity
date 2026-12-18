# AGENTS.md

Magisk / KernelSU / APatch modules for **Sony Xperia 1 V** (`XQ-DQ*` / `SO-51D` / `SOG10` / `A301SO` / `pdx234`, stock Android 15 `67.2.A.3.178` & LineageOS `pdx234` on `67.2.A.3.178` vendor blobs).

## Rules

- Keep `x1v-inf-core` and `x1v-inf-ram24g` strictly disjoint (zero shared `system/` files, `system.prop` keys, or runtime sysctls).
- Shell scripts: POSIX `#!/system/bin/sh` (except `init.kernel.post_boot.sh`), guard `/sys` & `/proc/sys` writes, no persistent daemons.
- Static vendor overlays must have stock SHA-256 guards in `customize.sh`; patch `WCNSS_qcom_cfg.ini`, `audio_policy_configuration.xml`, and LineageOS `fstab.zram` in place.
- Bump `version` + `versionCode` together in `module.prop`. Run `make verify && git diff --check` before committing.

## Do Not Break

- **Kernel/ART:** Never set `kernel.unprivileged_bpf_disabled=1` (crashes `system_server`), `dalvik.vm.heapsize > 768m` (32-bit VA exhaustion), `dalvik.vm.usap_pool_enabled=true` (AVC spam + Zygisk `SIGSEGV`), or `vm.watermark_scale_factor` (overwritten by `extra_free_kbytes.sh`).
- **Audio:** Keep `RX_FIR Filter=OFF` with `hifi_filter=true`; never set `native_audio_mode=multiple_mix_dsp`.
- **Camera:** Keep `dataflow.dat` at `1f` (`ISO 40..99`), Daytime HDR (`E2`/`E3`) stock, and `<= 18f` (`E0`/`E1`/`E6`) / `<= 20f` (`E4`/`E5`, 18-slot MFNR buffer limit). Keep Chromatix `bpcabf41` `stdlut=511` guard, edge-only `hnr11` (never a flat floor), and Still-only `ltm20_ipe_v2` (leave shared Preview/Video `cvar 1004=1..2` region and `face_ltm=128` untouched; keep `ltm_scale[0] > 0` for `ltm201setting`'s zone scanner, convex in `[-2040, +2040]` 10-bit DMI bounds, `lce_strength=0`, and balanced `blend_weight=(72,128,128)` to preserve fine local contrast while suppressing coarse DC64 spatial halos); leave Video `tf22`, `image_conv_zunda.dat`, `image_conv_raisin.dat`, `hdr_comp.dat`, and front camera (`SUN12BS0`) untouched.
- **1 VI donors:** Never bundle `file_recognize_map_comp.dat` (breaks `openCamera()`), `dual_bokeh_comp.dat`, or whole `exposure_ctrl_diagram.dat` (only port the 15 matching OIS diagrams).
