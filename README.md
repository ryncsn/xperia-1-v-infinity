# Xperia 1 V Infinity

Magisk / KernelSU / APatch optimization modules for all **Sony Xperia 1 V** variants (`XQ-DQ44/54/62/72`, `SO-51D`, `SOG10`, `A301SO` / `pdx234`) on stock Android 15 `67.2.A.3.178` & LineageOS `pdx234` (`67.2.A.3.178` vendor blobs).

## Modules

### Xperia 1 V Infinity (`x1v-inf-core`) *(all Xperia 1 V)*
- **Camera:** 48 mm (2×) lossless zoom (with `Photography Pro` fix), Xperia 1 VI/1 VII AI Super-Res & OIS shutter curves, 1 VII Auto-HDR engine, hardware `CAC23` + directional `Demosaic36`, and highlight-safe LTM/Marble HDR + MFNR / Night Mode / ISP / video across all 3 rear lenses.
- **Display:** Opt-in native 4K (`1644×3840`, 60/120 Hz) via **Settings → Display → Screen resolution** on stock Sony (stays at `1096×2560` until toggled; skipped automatically on LineageOS/AOSP which already exposes native 4K), plus 120 Hz SurfaceFlinger caching/latency/idle-refresh and Vulkan HWUI tuning.
- **Audio:** Wired 3.5 mm fixed-rail Class-AB Hi-Fi DAC (`-4.5 dB` analog PGA staging) and 24/32-bit (up to 384 kHz) output.
- **System:** UFS WriteBooster + `kyber` I/O, CPU/WALT & TCP tuning (8 MB/4 MB Wi-Fi BBR RRO + PMTU probing), Wi-Fi debug logs off, security sysctls, and SELinux AVC cleanup.

### Xperia 1 V Infinity 24G (`x1v-inf-ram24g`) *(24 GB RAM-modded Xperia 1 V only)*
- Transparent Huge Pages (`defrag=never` + gentle background compaction), 6 GB `zstd` zram, VM/ART/LMK tuning, and app compaction disabled for 24 GB memory.

## Camera A/B

**Main 48 mm (2×) Lossless Zoom** — Stock digital crop (left) vs Xperia 1 V Infinity native 48 mm (right):

![Main 48mm 2x A/B](docs/ab/main_2x.jpg)

**Main 24 mm (1×) Night HDR** — Stock (left) vs Xperia 1 V Infinity (right):

![Main 24mm 1x Night HDR A/B](docs/ab/main_1x_night.jpg)

**Ultrawide 16 mm & Telephoto 85 mm Night Mode** — Stock (left) vs Xperia 1 V Infinity (right):

![Ultrawide and Telephoto Night Mode A/B](docs/ab/uw_tele_night.jpg)

## Install

1. Requires Magisk / KernelSU / APatch on stock Android 15 `67.2.A.3.178` or LineageOS `pdx234` (**Zygisk** enabled for `Photography Pro` 2× zoom).
2. Flash `x1v-inf-core` (and `x1v-inf-ram24g` on 24 GB models) in your root manager, then reboot.
3. Re-flash after every ROM update.

> **Note:** On other firmware builds, stock-SHA-guarded overlays are automatically skipped. If you **disable** (rather than uninstall) `x1v-inf-core`, switch **Screen resolution** back to `1096×2560` first.

## Build

```sh
make verify
make package
```

## License

Original scripts and tooling are under the [MIT License](LICENSE). Modified stock configs and bundled Sony neural weights remain under their upstream notices.
