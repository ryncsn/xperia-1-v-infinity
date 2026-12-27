#!/system/bin/sh
# Xperia 1 V Infinity installer. Every camera/ISP file is built at flash time from the device's
# own stock /vendor copy, gated by its exact 67.2.A.3.178 stock SHA-256 and verified by
# the exact patched SHA-256 (anything else is skipped, keeping stock):
#   camera/supported.dat              IMX888 48mm 2x HybridZoom + 2x normal still ISO 3200
#   */exposure_ctrl.dat               1 VII Auto-HDR targets + 4-5 EV/+1 EV brackets (+ 2x ISO 3200 on Main)
#   */exposure_ctrl_diagram.dat       1 VI OIS/AE diagrams (1/25 s & 1/24 s floor + ramp, Main/Tele/UW)
#   lib64/camera/*.bin                Spectra 780 Chromatix Still + Video deltas (isp/*.delta)
#   */dataflow.dat                    1f base ISO, 6f|8f/12f/18f MFNR, 10f/20f Night, stock Day HDR
#   */image_conv_marble.dat           highlight-safe asymmetric OpenCL YYMarble CP + KK0/KK1 shadow/face masks
# plus stock-SHA-guarded 1 VI/1 VII Zunda SR models & audio mixer/PAL XMLs, in-place
# WCNSS_qcom_cfg.ini (FW debug logs off) & audio_policy_configuration.xml (24/32-bit
# deep_buffer + 384 kHz wired sink profiles), and stock-only 4K RRO overlays.

case "$(getprop ro.product.vendor.device) $(getprop ro.product.odm.device) $(getprop ro.product.device) $(getprop ro.vendor.ltalabel.model)" in
	*XQ-DQ*|*pdx234*|*SO-51D*|*SOG10*|*A301SO*) ;;
	*) abort "! Unsupported device ($(getprop ro.product.device)); x1v-inf-core is only for Sony Xperia 1 V." ;;
esac

SV="$MODPATH/system/vendor"

# Read real stock /vendor through a temporary non-recursive bind mount, which drops the
# child bind mounts of an older installed version of this module during upgrades.
V=/vendor
MNT="${TMPDIR:-/dev}/x1v_vendor_$$"
if ! grep -q ' /vendor overlay' /proc/mounts && mkdir -p "$MNT" && mount -o bind /vendor "$MNT" && [ -r "$MNT/build.prop" ]; then
	V="$MNT"
else
	umount "$MNT"; rmdir "$MNT"; MNT=
fi 2>/dev/null

sha() { sha256sum "$1" 2>/dev/null | cut -d' ' -f1; }
drop() { rm -f "$1"; rmdir -p "${1%/*}" 2>/dev/null; return 0; }
OLD="/data/adb/modules/x1v-inf-core/system/vendor"
stock_is() { [ "$(sha "$V/$1")" = "$2" ] || { [ -z "$MNT" ] && { cmp -s "$V/$1" "$SV/$1" || { [ -f "$OLD/$1" ] && cmp -s "$V/$1" "$OLD/$1"; }; }; }; }

# --- 1 VI / 1 VII Zunda AI Super-Res (00..23): keep only on matching stock 67.2.A.3.178 models.
if stock_is camera/file_zunda_00.dat 0e084da53d8b4e36941fdf441ed54e2b36ae68f8d6021cca8b4b2509a7bb2d89 &&
   stock_is camera/file_zunda_02.dat aec749c790fcc93b773c0870f22d5daf8f98d0e0742bd943926e46092c1d44ca &&
   stock_is camera/file_zunda_04.dat 63a8fe1fdbf6ffd87c2397a8ba6b91feddc5e2c451b5b9736b441ba4ced92c34 &&
   stock_is camera/file_zunda_06.dat 7d1e41e03d2a3b628d20cd6d6afe7934123b393c22c9a88cf7e4a20f288c0d24; then
	for _i in 01 03 05 07 08 09 10 11 12 13 14 15 16 17 18 19 20 21 22 23; do
		cp "$SV/camera/file_zunda_00.dat" "$SV/camera/file_zunda_$_i.dat" ||
			abort "! Failed copying file_zunda_$_i.dat (check free space on /data)."
	done
	ui_print "- Verified stock Zunda; installed Xperia 1 VI/1 VII Zunda SR (00..23)."
else
	for _i in 00 02 04 06; do drop "$SV/camera/file_zunda_$_i.dat"; done
	ui_print "! Stock Zunda models differ from 67.2.A.3.178; skipping 1 VI/1 VII Zunda."
fi

# le16 / le32 N... -> little-endian u16 / u32 words as printf octal escapes.
le16() {
	for _v; do
		printf '\\%03o\\%03o' $((_v & 255)) $((_v >> 8 & 255))
	done
}
le32() {
	for _v; do
		printf '\\%03o\\%03o\\%03o\\%03o' $((_v & 255)) $((_v >> 8 & 255)) $((_v >> 16 & 255)) $((_v >> 24 & 255))
	done
}

# patch_vendor REL STOCK_SHA PATCHED_SHA LABEL < "offset octal-bytes" lines
# An already-patched source (re-flash where the stock bind mount was unavailable) is copied as is.
patch_vendor() {
	_dst="$SV/$1"
	_h=$(sha "$V/$1")
	if [ "$_h" != "$2" ] && [ "$_h" != "$3" ]; then
		ui_print "! Skipping $4: unexpected /vendor/$1 (${_h:-unreadable})."
		return 1
	fi
	mkdir -p "${_dst%/*}" && cp "$V/$1" "$_dst" || { drop "$_dst"; return 1; }
	if [ "$_h" = "$2" ]; then
		while read -r _o _b; do
			[ -z "$_o" ] || printf "$_b" | dd of="$_dst" bs=1 seek="$_o" conv=notrunc 2>/dev/null || break
		done
	fi
	if [ "$(sha "$_dst")" != "$3" ]; then
		ui_print "! $4: patch verification failed; keeping stock."
		drop "$_dst"
		return 1
	fi
	ui_print "- Patched $4."
}

# diag OCTAL INDEX... -> exposure_ctrl_diagram.dat lines (24-byte header, 80-byte diagrams)
diag() { _x=$1; shift; for _i; do printf '%s %s\n' $((24 + _i * 80)) "$_x"; done; }

# --- supported.dat: Cam 0 [2.0x..3.5x] & Cam 2 [2.0x..6.0x] HybridZoom (60 fps), Cam 2
#     maxZoom 6.0x, and 5 HybridZoom ISO ranges appended to each (count 6 -> 11).
ISO=$(le32 1 0x10000 25 3200  1 0x1010000 25 3200  2 0x10001 25 1000  2 0x10100 64 2000  2 0x10000 25 2000)
patch_vendor camera/supported.dat \
	5e20fd0a9e39f6b4c70650ad1021727d63e820a10684d7939051d18b1e4ca642 \
	5333ac762e244dfdd88862b0c57892c1a5166a7feb2d135351c2b0dcecd029ea \
	"supported.dat (IMX888 48mm 2x lossless zoom, ISO 3200 normal still cap)" <<EOF
279820 $(le32 11)
279920 $ISO
290953 \001\001\000$(le32 0x41855555 0x40000000 0x40600000)
589800 $(le32 0x40c00000)
589808 $(le32 0x40c00000)
861724 $(le32 11)
861824 $ISO
872857 \001\001\000$(le32 0x41855555 0x40000000 0x40c00000)
EOF

# --- exposure_ctrl.dat: Xperia 1 VII Auto-HDR targets (rec[0..1] shadow P15.6->P7.8 bin 38->44,
#     highlight P98->P99), 4-5 EV capture brackets (T00/T02/T05), doubled +1.0 EV optical shadow
#     frame (T06/T08, staying 0 at low BV), and 5.0 EV bracket LUT (+ 2x HZ ISO 3200 cap on Main).
EC_HDR=$(printf '%s %s\n' \
	3808 "$(le16 44 60 5120 0xfb00  36 52 10240 0xfd70)" \
	4018 "$(le16 1280 1280 1024 1024 1024)" \
	4058 "$(le16 1280 1280 1024 1024 1024)" \
	4118 "$(le16 1024 1024 1024 1024 1024)" \
	4138 "$(le16 0xff00 0xff00 0xff00 0xff00 0)" \
	4178 "$(le16 0xff00 0xff00 0xff00 0xff00 0)" \
	4270 "$(le16 256 512 768 1024 1280  256 768 1024 1152 1280)")
{ printf '3432 \\000\\011\n3498 \\000\\011\n%s\n' "$EC_HDR"; } |
	patch_vendor camera/SEM52BC0/exposure_ctrl.dat \
		c7366c5205f92aca2b75fd73a9fe248690228370ed8d322883a4947364468c78 \
		b458d76229827d6f18ec074004eec1e8188e4bc3e669fa35dfb4ea444368b49c \
		"SEM52BC0/exposure_ctrl.dat (1 VII Auto-HDR brackets + 2x HZ ISO 3200 cap)"
printf '%s\n' "$EC_HDR" |
	patch_vendor camera/LGI12BC0/exposure_ctrl.dat \
		4d96c997cb2c84265b0d32b4309d70d482076157541e89a050a919dd209328ef \
		faa2281b49d7cbb985967e44ae69e536003fe46205d659f4cf3b2983e6a6d697 \
		"LGI12BC0/exposure_ctrl.dat (1 VII Tele Auto-HDR brackets)"
printf '%s\n' "$EC_HDR" |
	patch_vendor camera/SEM12BC9/exposure_ctrl.dat \
		ce2da2f207d06c8e3b14f490968e463199b0bea6b07aeb1a163ec18a198fe2db \
		c18c00152cc844afaff2c7b79c8c3e13c4303b076841fbfc724b27b45c69b6a8 \
		"SEM12BC9/exposure_ctrl.dat (1 VII Ultrawide Auto-HDR brackets)"

# --- exposure_ctrl_diagram.dat: port 1 VI's matching OIS/AE diagrams across Main (15), Tele (15),
#     and Ultrawide (18); keep 1 V's legacy diagrams and Tele's 1/8 s long-shutter diagrams 61..115.
D50=$(le32 0x070014a5 0x076a14a5 0x0700150f 0x0896150f 0x080015a5 0x0d0015a5 0x0c0016a5 0x100016a5 0x10001de0)
D60=$(le32 0x07001496 0x07521496 0x070014e8 0x090014e8 0x080015e8 0x0d0015e8 0x0c0016e8 0x100016e8 0x10001de0)
D08=$(le32 0x070014a5 0x076a14a5 0x0700150f 0x0796150f 0x070015a5 0x080015a5 0x070016a5 0x100016a5 0x10001c80)
D09=$(le32 0x07001496 0x07521496 0x070014e8 0x080014e8 0x070015e8 0x080015e8 0x070016e8 0x100016e8 0x10001c80)
D13=$(le32 0x07551496 0x07a71496 0x075514e8 0x090014e8 0x080015e8 0x0d0015e8 0x0c0016e8 0x100016e8 0x10001de0)
{ diag "$D50" 4 32 36 38 40 42; diag "$D60" 5 33 37 39 41 43; diag "$D08" 8; diag "$D09" 9; diag "$D13" 13; } |
	patch_vendor camera/SEM52BC0/exposure_ctrl_diagram.dat \
		d081f15d1590bd6e39e9fefadcaa548522008237185d1505f8e75ed23c75a2d3 \
		a4c7ec24b72b26d19f71d17a3a19f62988721c90d0076a4082491403041d7b83 \
		"SEM52BC0/exposure_ctrl_diagram.dat (1 VI OIS 1/25 s-1/24 s floor + graceful ramp)"
D50=$(le32 0x08aa14a5 0x091414a5 0x08aa150f 0x0a96150f 0x0a0015a5 0x0e5515a5 0x0d5516a5 0x100016a5 0x10001faa)
D60=$(le32 0x08aa1496 0x08fc1496 0x08aa14e8 0x0b0014e8 0x0a0015e8 0x0e5515e8 0x0d5516e8 0x100016e8 0x10001faa)
D08=$(le32 0x085514a5 0x08bf14a5 0x0855150f 0x08eb150f 0x085515a5 0x095515a5 0x085516a5 0x100016a5 0x10001faa)
D09=$(le32 0x08551496 0x08a71496 0x085514e8 0x095514e8 0x085515e8 0x095515e8 0x085516e8 0x100016e8 0x10001faa)
{ diag "$D50" 4 32 36 38 40 42; diag "$D60" 5 13 33 37 39 41 43; diag "$D08" 8; diag "$D09" 9; } |
	patch_vendor camera/LGI12BC0/exposure_ctrl_diagram.dat \
		a23f654ff4f9c4d4759fd4fdd96f172f019614a40b0824a6b348f576c6e6fee1 \
		4671f920e204bb6cc366cdb3bc1e70b4f220fef2633505f9aad89de6e6243ce3 \
		"LGI12BC0/exposure_ctrl_diagram.dat (1 VI Tele OIS 1/25 s-1/24 s floor + graceful ramp)"
D50=$(le32 0x08aa14a5 0x091414a5 0x08aa150f 0x0c96150f 0x0c0015a5 0x0e5515a5 0x0d5516a5 0x100016a5 0x10001faa)
D60=$(le32 0x08aa1496 0x08fc1496 0x08aa14e8 0x0d0014e8 0x0c0015e8 0x0e5515e8 0x0d5516e8 0x100016e8 0x10001faa)
D08=$(le32 0x085514a5 0x08bf14a5 0x0855150f 0x08eb150f 0x085515a5 0x095515a5 0x085516a5 0x100016a5 0x10001faa)
D09=$(le32 0x08551496 0x08a71496 0x085514e8 0x095514e8 0x085515e8 0x0e5515e8 0x0d5516e8 0x100016e8 0x10001faa)
{ diag "$D50" 4 6 12 32 36 38 40 42; diag "$D60" 5 7 13 33 37 39 41 43; diag "$D08" 8; diag "$D09" 9; } |
	patch_vendor camera/SEM12BC9/exposure_ctrl_diagram.dat \
		b8d84a1a5ec5bd944758a87c46c29380a77f22700bd5c91a3ae09f4c27632897 \
		027d2e9314adb1c305b132adf0010e69836fce865b3429f0b8c5a765581d6582 \
		"SEM12BC9/exposure_ctrl_diagram.dat (1 VI Ultrawide 1/25 s-1/24 s floor + graceful ramp)"

# --- Spectra 780 Chromatix ISP (tools/patch_{chromatix,imx888,imx563}.py deltas)
patch_vendor lib64/camera/com.sony.tuned.camino_imx650.bin \
	6b2fda7caf8ffed4c5819f344470dc4821f460ac57eafa6aa3d8cf1c7b0d2480 \
	18e78f5ffb8d999901397df5377d702609052b528972426458fd73cbbea53f65 \
	"camino_imx650.bin (Telephoto IMX650 ISP + Demosaic36 + Still LTM201 HDR)" < "$MODPATH/isp/camino_imx650.delta"
patch_vendor lib64/camera/com.sony.tuned.maunakea_imx888.bin \
	05863768e5b9846227c30e30168a41c05364d2af301a72545dbd915964b7788c \
	ffa8743ebcad0ef4f3600f6e730bd7e469523a55fb881ff74377e3c6f75e4bb2 \
	"maunakea_imx888.bin (Main/2x IMX888 ISP + CAC23 + Demosaic36 + Still LTM201 HDR)" < "$MODPATH/isp/maunakea_imx888.delta"
patch_vendor lib64/camera/com.sony.tuned.maunakea_imx563.bin \
	de2f107179d6f819f6e363ec08f39b1933a52af6ac09ed5d24cd4bd61dfecbd9 \
	06d7d2b0a53e052af9a7e7c5579651bb41655ac2064b59da2e3fd0c6dc15f4c9 \
	"maunakea_imx563.bin (Ultrawide IMX563 ISP + CAC23 + Demosaic36 + Still LTM201 HDR)" < "$MODPATH/isp/maunakea_imx563.delta"
rm -rf "$MODPATH/isp"

# --- dataflow.dat: E0/E1/E6 Still/Motion/Zoom MFNR keep 1f (mode 0) at ISO 40..99, then
#     6f (Tele 8f) / 12f / 18f at ISO 100/400/1200 (1200 catches IMX650's ISO 1600 = 1596);
#     E4/E5 Night (mode 2) 10f/20f at ISO 40/750 = 8|18 MFNR + 1 under + 1 over (18-slot
#     allocMfnrBuffs ceiling); E2/E3 Daytime HDR untouched.
NIGHT=$(le32 40 750 50000 50000 50000 50000 50000 50000  2 2 2 2 2 2 2 2  10 20 20 20 20 20 20 20)
dataflow() { # SENSOR F2 STOCK_SHA PATCHED_SHA
	_m=$(le32 40 100 400 1200 3200 3200 3200 3200  0 3 3 3 3 3 3 3  1 "$2" 12 18 18 18 18 18)
	printf '%s %s\n' 24 "$_m" 216 "$_m" 792 "$NIGHT" 984 "$NIGHT" 1176 "$_m" |
		patch_vendor "camera/$1/dataflow.dat" "$3" "$4" "$1/dataflow.dat (1f/${2}f/12f/18f MFNR, 10f/20f Night Mode)"
}
dataflow LGI12BC0 8 80994471f41642258b5b45f0dccf0d03b7122e3b5e83a8619e7852ffcd1c6ac9 \
	21eb152690b9ad2045d5af7b5a21c706beb0f0c2137cd8304a13ef4ab2fcc578
dataflow SEM52BC0 6 8331fae054fce001d38a7160c02a63fb37b0173738e3f883b3edb5f0e57e43df \
	06ae172913941920bc200d6803cf706290a239ee5e1acc80a651eb08646246b8
dataflow SEM12BC9 6 44ecc35538119ed0e5086745688b09dace93460f9fd12b804faa82338ad8689c \
	d3650e3fee2d28a5824d6409b1705c6701432178202b4c3664dd2ebcc862411b

# --- image_conv_marble.dat: highlight-safe asymmetric ISO-adaptive CP (@476: cp_pgain=60,
#     cp_mgain=100, cp_ptone=2..1, cp_mtone per ISO, cp_thru=0 — preserves crisp dark-side
#     detail without pushing bright highlights into clipping) + KK0 (@796) & KK1 (@1628) masks.
KK=$(for _w in 102 80 80 64 48 32 16; do le32 "$_w" 32 128 125 75 100 600 92 0 75 200 522 0; done)
marble() { # SENSOR "pt:mt ..." STOCK_SHA PATCHED_SHA
	_cp=$(for _p in $2; do le32 60 100 "${_p%:*}" "${_p#*:}" 0; done)
	printf '%s %s\n' 476 "$_cp" 796 "$KK" 1628 "$KK" |
		patch_vendor "camera/$1/image_conv_marble.dat" "$3" "$4" "$1/image_conv_marble.dat (highlight-safe CP + KK0/KK1 masks)"
}
marble SEM52BC0 "2:8 2:8 2:7 2:6 1:5 1:3 1:2" e6469a09e1dbce13375c9cc0a90c4671d0cf69231bb730be599704f20dc53202 \
	f9ad12a74cffaa8f4eb6f558a55cefdec1fdcdf147ce030f92a7e3353b1675a8
marble LGI12BC0 "2:8 2:8 2:7 2:6 1:5 1:4 1:4" 67c893a54c777cb35961c8327b9835e48336eab877f9600f2e81b2e037ad90c7 \
	597bb6c8cd58d01250122def4fa1bb9cde924d06ffbbaa2f911ec2d6a015001a
marble SEM12BC9 "2:8 2:8 2:7 2:6 1:5 1:3 1:2" f039901bf09cbba3e193e53d48d2f9f7c9179af2a5b46af99f7d06fcf9f4eafd \
	315ac155a59ffcfba7bc60a8e96ef9a8575af9611d45b069a89daba3a36cf2f8

# --- WCNSS_qcom_cfg.ini: disable WLAN firmware debug logging, keeping every regional SKU's
#     regulatory / 6 GHz settings (patched in place, never replaced).
W=etc/wifi/kiwi_v2/WCNSS_qcom_cfg.ini
K='wlanLoggingEnable|gMulticastHostFwMsgs|gEnablefwlog|gFwDebugLogLevel'
mkdir -p "$SV/${W%/*}"
sed -E "s/^[ 	]*($K)[ 	]*=.*/\\1=0/" \
	"$V/$W" > "$SV/$W" 2>/dev/null
if [ ! -s "$SV/$W" ] || [ "$(wc -l < "$V/$W")" != "$(wc -l < "$SV/$W")" ]; then
	drop "$SV/$W"
	ui_print "! Skipping Wi-Fi log patch: $W unreadable or verify failed."
elif cmp -s "$V/$W" "$SV/$W"; then
	if [ -z "$MNT" ] && [ -f "$OLD/$W" ] && cmp -s "$SV/$W" "$OLD/$W" && grep -qE "^[ 	]*($K)=0\$" "$SV/$W"; then
		ui_print "- Preserved patched $W (WLAN firmware debug logging off)."
	else
		drop "$SV/$W"
		ui_print "- Wi-Fi firmware logging already disabled in stock."
	fi
else
	ui_print "- Patched $W (WLAN firmware debug logging off; regional settings kept)."
fi

# --- Static audio mixer/PAL XMLs (same 67.2.A.3.178 stock files on stock Sony & LineageOS).
MP=etc/audio/sku_kalama/mixer_paths_kalama_qrd.xml
RM=etc/audio/sku_kalama/resourcemanager_kalama_qrd.xml
# mixer_paths + resourcemanager are a pair (hifi_filter=true relies on our
# headphones-hifi-filter path without RX_FIR Filter=ON): keep or drop together.
if stock_is $MP 48122ec3d2d5c0ebe7ca4b6961d6778203155fc39bdf4257853f636cefe6e885 &&
   stock_is $RM f8401cf3a971eec3b23e97a076820276bc22c8bc74cf9e9863e798a3d69564f2; then
	ui_print "- Verified stock audio mixer/PAL configs; enabled wired Hi-Fi headphone tuning."
else
	drop "$SV/$MP"; drop "$SV/$RM"
	ui_print "! Stock mixer_paths/resourcemanager differ from 67.2.A.3.178; skipping wired Hi-Fi tuning."
fi

# --- audio_policy_configuration.xml: uncomment 24/32-bit PCM in deep_buffer and expose
#     24/32-bit up to 384 kHz on wired sink devicePorts in place (keeping PCM_FLOAT <=192 kHz
#     for Dolby DAP and preserving each ROM's own path and BT/VoIP/spatializer routes).
AP=
for _p in etc/audio/sku_kalama_qssi/audio_policy_configuration.xml \
          etc/audio/audio_policy_configuration.xml \
          etc/audio_policy_configuration.xml; do
	[ -r "$V/$_p" ] && grep -q 'name="deep_buffer"' "$V/$_p" && { AP=$_p; break; }
done
if [ -n "$AP" ]; then
	mkdir -p "$SV/${AP%/*}"
	awk '
		/<mixPort[^>]*name="deep_buffer"/ { db=1 } /<\/mixPort>/ { db=0 }
		db && /^[ 	]*<!--[ 	]*$/ { c=1; o=$0; b=""; next }
		c && /^[ 	]*-->[ 	]*$/ {
			if (b ~ /PCM_8_24_BIT/ && b ~ /PCM_32_BIT/) { printf "%s", b; u++ }
			else printf "%s\n%s%s\n", o, b, $0
			c=0; next
		}
		c { b = b $0 "\n"; next }
		/<!--/ { ic=1 } db && !ic && /PCM_8_24_BIT/ { de=1 }
		!ic && /<devicePort[^>]*type="AUDIO_DEVICE_OUT_(WIRED_HEADSET|WIRED_HEADPHONE|LINE)"/ && !/\/>/ && !/<\/devicePort>/ { wp=1; h1=h2=h3=0 }
		wp && !ic && /AUDIO_FORMAT_PCM_8_24_BIT/ { h1=1 }
		wp && !ic && /AUDIO_FORMAT_PCM_24_BIT_PACKED/ { h2=1 }
		wp && !ic && /AUDIO_FORMAT_PCM_32_BIT/ { h3=1 }
		!ic && wp && /<\/devicePort>/ {
			match($0, /^[ 	]*/); ind = substr($0, 1, RLENGTH) "    "
			if (!h1) { printf "%s<profile name=\"\" format=\"AUDIO_FORMAT_PCM_8_24_BIT\" samplingRates=\"48000 96000 192000 384000\" channelMasks=\"AUDIO_CHANNEL_OUT_STEREO\"/>\n", ind; w++ }
			if (!h2) { printf "%s<profile name=\"\" format=\"AUDIO_FORMAT_PCM_24_BIT_PACKED\" samplingRates=\"48000 96000 192000 384000\" channelMasks=\"AUDIO_CHANNEL_OUT_STEREO\"/>\n", ind; w++ }
			if (!h3) { printf "%s<profile name=\"\" format=\"AUDIO_FORMAT_PCM_32_BIT\" samplingRates=\"48000 96000 192000 384000\" channelMasks=\"AUDIO_CHANNEL_OUT_STEREO\"/>\n", ind; w++ }
			if (h1 && h2 && h3) we++
			wp=0
		}
		/-->/ { ic=0 }
		{ print }
		END {
			if (c) printf "%s\n%s", o, b
			exit (c || wp ? 3 : (u>0 || w>0) ? 0 : (de || we) ? 2 : 3)
		}
	' "$V/$AP" > "$SV/$AP" 2>/dev/null
	case $? in
		0) [ -s "$SV/$AP" ] && grep -q '</audioPolicyConfiguration>' "$SV/$AP" && grep -q 'AUDIO_FORMAT_PCM_32_BIT' "$SV/$AP" &&
			ui_print "- Patched $AP (24/32-bit deep_buffer + 384 kHz wired sink profiles)." ||
			{ drop "$SV/$AP"; ui_print "! Skipping audio policy tweak: verify failed for $AP."; } ;;
		2) [ -z "$MNT" ] && [ -s "$SV/$AP" ] && [ -f "$OLD/$AP" ] && cmp -s "$SV/$AP" "$OLD/$AP" &&
			ui_print "- Preserved patched $AP (24/32-bit deep_buffer + 384 kHz wired profiles)." ||
			{ drop "$SV/$AP"; ui_print "- 24/32-bit deep_buffer & wired profiles already enabled in $AP."; } ;;
		*) drop "$SV/$AP"; ui_print "! Skipping audio policy tweak: unexpected layout in $AP." ;;
	esac
fi

if [ -n "$MNT" ]; then
	umount "$MNT" 2>/dev/null || umount -l "$MNT" 2>/dev/null
	rmdir "$MNT" 2>/dev/null
fi

# --- Native 4K RRO overlays: only needed on stock Sony ROMs where FrameworkRes-Yodo-Overlay
#     clamps config_maxUiWidth=1096. LineageOS/AOSP already exposes native 4K without it.
#     The Settings RRO embeds 6 com.android.settings private attr IDs (0x7f04xxxx), so guard
#     it by Settings.apk's exact map; WirelessCharge/SystemUI fix 4K hardcoded pixel offsets.
OV="$MODPATH/system/product/overlay"
RMAP=210001012f000101e8010101ed0101012e00047fad01047f8002047fee03047fae05047f5e06047f
_od=od; [ -x /system/bin/od ] && _od=/system/bin/od
if [ -f /product/overlay/FrameworkRes-Yodo-Overlay.apk ]; then
	case "$(unzip -p /system_ext/priv-app/Settings/Settings.apk res/xml/somc_add_display_settings.xml 2>/dev/null |
		"$_od" -v -An -tx1 | tr -d ' \t\r\n')" in
		*"$RMAP"*) ui_print "- Enabled native 4K (1644x3840) UI + Settings -> Display -> Screen resolution." ;;
		*) drop "$OV/X1VInf4kSettingsOverlay.apk"; ui_print "! Settings.apk layout differs; skipping Screen resolution menu (framework 4K unlock stays)." ;;
	esac
	[ -f /system_ext/priv-app/WirelessChargeManager-release/WirelessChargeManager-release.apk ] ||
		drop "$OV/X1VInf4kWirelessChargeOverlay.apk"
	[ -f /product/overlay/SystemUIRes-PDX234-Overlay.apk ] ||
		drop "$OV/X1VInf4kSystemUIOverlay.apk"
else
	for _o in Framework Settings WirelessCharge SystemUI; do drop "$OV/X1VInf4k${_o}Overlay.apk"; done
	ui_print "- No Sony 1096 px UI clamp detected; keeping ROM's native display resolution."
fi

# --- Wi-Fi BBR TCP buffer RRO (8 MB/4 MB): keep only when Google Mainline Wi-Fi resources exist.
if ls /apex/com.android.wifi/priv-app/ServiceWifiResourcesGoogle*/*.apk >/dev/null 2>&1 ||
   [ -f /product/overlay/ServiceWifiRes-Yodo-Overlay.apk ]; then
	ui_print "- Enabled Wi-Fi TCP buffer RRO (8 MB rx / 4 MB tx; 5G NR 16 MB/8 MB untouched)."
else
	drop "$OV/X1VInfWifiTcpOverlay.apk"
fi

# Magisk applies set_default_perm before customize.sh, so label all bundled and generated
# overlays with their exact stock contexts.
if [ -d "$SV" ]; then
	set_perm_recursive "$SV" 0 0 0755 0644 u:object_r:vendor_file:s0
	[ -d "$SV/etc" ] && set_perm_recursive "$SV/etc" 0 0 0755 0644 u:object_r:vendor_configs_file:s0
fi
[ -d "$OV" ] && set_perm_recursive "$OV" 0 0 0755 0644 u:object_r:system_file:s0

ui_print "- Camera app capability caches refresh automatically on first unlock after reboot."
ui_print "- Note: enable Zygisk for stock Photography Pro 48mm (2x) zoom (if installed)."
if [ -f "$OV/X1VInf4kFrameworkOverlay.apk" ]; then
	ui_print "- Note: 4K stays off by default; toggle in Settings -> Display -> Screen resolution."
fi
