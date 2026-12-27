#!/system/bin/sh
# x1v-inf-ram24g installer: refuse non-Xperia-1-V or < 16 GiB devices. Keeps stock-SHA-guarded
# overlays on 67.2.A.3.178, and patches LineageOS /vendor/etc/fstab.zram in place to 6 GiB
# (service.sh pre-sets zstd before boot_completed swapon_all and re-applies THP/VM knobs).

case "$(getprop ro.product.vendor.device) $(getprop ro.product.odm.device) $(getprop ro.product.device) $(getprop ro.vendor.ltalabel.model)" in
	*XQ-DQ*|*pdx234*|*SO-51D*|*SOG10*|*A301SO*) ;;
	*) abort "! Unsupported device ($(getprop ro.product.device)); x1v-inf-ram24g is only for 24GB Xperia 1 V." ;;
esac
_kb=$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo)
[ "${_kb:-0}" -ge 16777216 ] || abort "! MemTotal=${_kb:-?} kB (< 16 GiB); x1v-inf-ram24g is only for 24GB Xperia 1 V."

SV="$MODPATH/system/vendor"
# Read real stock /vendor through a temporary non-recursive bind mount (hides an older
# mounted copy of this module during upgrades); without it, an identical mounted copy of
# our own overlay is accepted.
V=/vendor
MNT="${TMPDIR:-/dev}/x1v_vendor_$$"
if ! grep -q ' /vendor overlay' /proc/mounts && mkdir -p "$MNT" && mount -o bind /vendor "$MNT" && [ -r "$MNT/build.prop" ]; then
	V="$MNT"
else
	umount "$MNT"; rmdir "$MNT"; MNT=
fi 2>/dev/null

drop() { rm -f "$1"; rmdir -p "${1%/*}" 2>/dev/null; return 0; }
OLD="/data/adb/modules/x1v-inf-ram24g/system/vendor"
guard() { # REL STOCK_SHA LABEL
	if [ "$(sha256sum "$V/$1" 2>/dev/null | cut -d' ' -f1)" = "$2" ] ||
	   { [ -z "$MNT" ] && { cmp -s "$V/$1" "$SV/$1" || { [ -f "$OLD/$1" ] && cmp -s "$V/$1" "$OLD/$1"; }; }; }; then
		ui_print "- Verified /vendor/$1; enabled $3."
		return 0
	fi
	drop "$SV/$1"
	ui_print "! Stock /vendor/$1 differs from 67.2.A.3.178; skipping $3 (stock kept)."
}
guard bin/init.kernel.post_boot.sh 3b8b4adc35b887de25619c6a48e6ebdb7005582d0234c598e29df9e183f67b32 \
	"stock Sony init.kernel.post_boot.sh override"
guard etc/perf/perfconfigstore.xml af3ea150d81b57617c7db9173db4984c8081981517f7c37367f0d03f0afe5e93 \
	"QTI perf compaction/prekill config"

# LineageOS / AOSP-QTI fstab.zram: cap zram to 6 GiB (6442450944 B; libfstab ParseInt takes
# raw bytes). Absent on stock Sony.
if [ -r "$V/etc/fstab.zram" ] && grep -q 'zramsize=' "$V/etc/fstab.zram"; then
	mkdir -p "$SV/etc"
	sed 's/zramsize=[^, 	]*/zramsize=6442450944/' "$V/etc/fstab.zram" > "$SV/etc/fstab.zram" 2>/dev/null
	if [ ! -s "$SV/etc/fstab.zram" ] || [ "$(wc -l < "$V/etc/fstab.zram")" != "$(wc -l < "$SV/etc/fstab.zram")" ] ||
	   ! grep -q 'zramsize=6442450944' "$SV/etc/fstab.zram"; then
		drop "$SV/etc/fstab.zram"
		ui_print "! Failed patching /vendor/etc/fstab.zram; keeping ROM zram size."
	elif cmp -s "$V/etc/fstab.zram" "$SV/etc/fstab.zram"; then
		if [ -z "$MNT" ] && [ -f "$OLD/etc/fstab.zram" ] && cmp -s "$SV/etc/fstab.zram" "$OLD/etc/fstab.zram"; then
			ui_print "- Preserved patched /vendor/etc/fstab.zram (6 GiB zram; zstd pre-set before swapon_all)."
		else
			drop "$SV/etc/fstab.zram"
		fi
	else
		ui_print "- Patched /vendor/etc/fstab.zram (6 GiB zram; zstd pre-set before swapon_all)."
	fi
fi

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
