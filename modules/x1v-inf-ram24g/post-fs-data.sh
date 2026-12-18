#!/system/bin/sh
# Early THP & VM setup before zygote/system_server allocate memory, so early allocations
# can use 2 MB pages directly (zram is set up later by post_boot.sh / service.sh, avoiding EBUSY).
[ "$(awk '/^MemTotal:/ { print $2 }' /proc/meminfo)" -ge 16777216 ] 2>/dev/null || exit 0

w() { [ -f "$1" ] && echo "$2" > "$1"; }
T=/sys/kernel/mm/transparent_hugepage
if [ -f $T/enabled ]; then
	w $T/enabled always
	w $T/defrag madvise
	w $T/shmem_enabled within_size
	w $T/khugepaged/scan_sleep_millisecs 60000
	w $T/khugepaged/pages_to_scan 4096
	w $T/khugepaged/alloc_sleep_millisecs 30000
	w $T/khugepaged/max_ptes_none 496
	w $T/khugepaged/max_ptes_shared 511
	w $T/khugepaged/max_ptes_swap 96
	w $T/khugepaged/file_thp 1
fi
# After THP enable, so the kernel's THP recalculation does not overwrite min_free_kbytes.
w /proc/sys/vm/min_free_kbytes 65536
w /proc/sys/vm/compaction_proactiveness 0
w /proc/sys/vm/swappiness 60
w /proc/sys/vm/vfs_cache_pressure 50

exit 0
