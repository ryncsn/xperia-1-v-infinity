#!/system/bin/sh
[ "$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo)" -ge 16777216 ] 2>/dev/null || exit 0

w() { [ -f "$1" ] && echo "$2" > "$1"; }
# Pre-configure zram0 at late_start (after gki.modprobe, before LineageOS's boot_completed
# swapon_all /vendor/etc/fstab.zram); no-op if already sized.
if [ "$(cat /sys/block/zram0/disksize 2>/dev/null)" = 0 ]; then
	w /sys/block/zram0/use_dedup 1
	grep -qw zstd /sys/block/zram0/comp_algorithm 2>/dev/null && w /sys/block/zram0/comp_algorithm zstd
	w /sys/kernel/slab/zs_handle/store_user 0
	w /sys/kernel/slab/zspage/store_user 0
fi

# Re-assert 24 GB THP/VM knobs and keep ActivityManager compaction off, 10 s and 35 s after
# boot_completed (5 s after x1v-inf-core; zero overlap with it), then exit.
apply_24g_knobs() {
	if [ -f /sys/kernel/mm/transparent_hugepage/enabled ]; then
		w /sys/kernel/mm/transparent_hugepage/enabled always
		w /sys/kernel/mm/transparent_hugepage/defrag madvise
		w /sys/kernel/mm/transparent_hugepage/shmem_enabled within_size
	fi
	w /proc/sys/vm/min_free_kbytes 65536
	w /proc/sys/vm/compaction_proactiveness 0
	w /proc/sys/vm/swappiness 60
	w /proc/sys/vm/vfs_cache_pressure 50
	# `override` pins the flag against GMS Phenotype syncs; `put` notifies the live
	# CachedAppOptimizer immediately. (lmkd's critical_available_threshold comes from
	# ro.lmk.* in system.prop; the device_config key does not stick on Android 15.)
	device_config override activity_manager use_compaction false
	device_config put activity_manager use_compaction false
}

(
	_n=0
	until [ "$(getprop sys.boot_completed)" = 1 ] || [ $((_n += 1)) -gt 60 ]; do sleep 5; done
	sleep 10
	apply_24g_knobs
	sleep 25
	apply_24g_knobs
) </dev/null >/dev/null 2>&1 &

exit 0
