#!/system/bin/sh
# x1v-inf-ram24g installer: refuse non-Xperia-1-V or < 16 GiB devices, and keep the bundled
# full-file vendor overlays only on the exact stock firmware they derive from (67.2.A.3.178).

_ok=
for _d in "$(getprop ro.product.vendor.device)" "$(getprop ro.product.odm.device)" "$(getprop ro.product.device)"; do
	case "$_d" in XQ-DQ*|pdx234|SO-51D|SOG10|A301SO) _ok=1 ;; esac
done
[ -n "$_ok" ] || abort "! Unsupported device ($(getprop ro.product.device)); x1v-inf-ram24g is only for 24GB Xperia 1 V."
_kb=$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo)
[ "${_kb:-0}" -ge 16777216 ] || abort "! MemTotal=${_kb:-?} kB (< 16 GiB); x1v-inf-ram24g is only for 24GB Xperia 1 V."

SV="$MODPATH/system/vendor"
# Read real stock /vendor through a temporary non-recursive bind mount (hides an older
# mounted copy of this module during upgrades); without it, an identical mounted copy of
# our own overlay is accepted.
V=/vendor
MNT="${TMPDIR:-/dev}/x1v_vendor_$$"
if mkdir -p "$MNT" && mount -o bind /vendor "$MNT" && [ -r "$MNT/build.prop" ]; then
	V="$MNT"
else
	umount "$MNT"; rmdir "$MNT"; MNT=
fi 2>/dev/null

guard() { # REL STOCK_SHA LABEL
	if [ "$(sha256sum "$V/$1" 2>/dev/null | cut -d' ' -f1)" = "$2" ] ||
	   { [ -z "$MNT" ] && cmp -s "$V/$1" "$SV/$1"; }; then
		ui_print "- Verified /vendor/$1; enabled $3."
		return 0
	fi
	rm -f "$SV/$1"
	rmdir -p "${SV}/${1%/*}" 2>/dev/null
	ui_print "! Stock /vendor/$1 differs from 67.2.A.3.178; skipping $3 (stock kept)."
}
guard bin/init.kernel.post_boot.sh 3b8b4adc35b887de25619c6a48e6ebdb7005582d0234c598e29df9e183f67b32 \
	"6 GB zstd zram + THP/VM post-boot override"
guard etc/perf/perfconfigstore.xml af3ea150d81b57617c7db9173db4984c8081981517f7c37367f0d03f0afe5e93 \
	"QTI perf compaction/prekill config"

if [ -n "$MNT" ]; then
	umount "$MNT" 2>/dev/null || umount -l "$MNT" 2>/dev/null
	rmdir "$MNT" 2>/dev/null
fi

# Label the overlays with their exact stock owners, modes and SELinux contexts.
if [ -d "$SV" ]; then
	set_perm_recursive "$SV" 0 0 0755 0644 u:object_r:vendor_file:s0
	[ -d "$SV/etc" ] && set_perm_recursive "$SV/etc" 0 0 0755 0644 u:object_r:vendor_configs_file:s0
	[ -f "$SV/bin/init.kernel.post_boot.sh" ] &&
		set_perm "$SV/bin/init.kernel.post_boot.sh" 0 2000 0755 u:object_r:vendor_qti_init_shell_exec:s0
fi
true
