#=============================================================================
# Copyright (c) 2019-2022 Qualcomm Technologies, Inc.
# All Rights Reserved.
# Confidential and Proprietary - Qualcomm Technologies, Inc.
#
# Copyright (c) 2009-2012, 2014-2019, The Linux Foundation. All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#     * Redistributions of source code must retain the above copyright
#       notice, this list of conditions and the following disclaimer.
#     * Redistributions in binary form must reproduce the above copyright
#       notice, this list of conditions and the following disclaimer in the
#       documentation and/or other materials provided with the distribution.
#     * Neither the name of The Linux Foundation nor
#       the names of its contributors may be used to endorse or promote
#       products derived from this software without specific prior written
#       permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NON-INFRINGEMENT ARE DISCLAIMED.  IN NO EVENT SHALL THE COPYRIGHT OWNER OR
# CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
# EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
# PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS;
# OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
# WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR
# OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF
# ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
#=============================================================================
#
# X1V-INF 24G memory & THP override of /vendor/bin/init.kernel.post_boot.sh.
# Owns ONLY zram, THP, and VM memory parameters; non-memory scheduler/IO/net
# knobs live in x1v-inf-core/service.sh.

function configure_zram_parameters() {
	# [MOD] zram: zstd compression, hard-coded 6GB size (vendor: 50% of RAM capped at 4GB)
	if [ -f /sys/block/zram0/disksize ]; then
		if [ -f /sys/block/zram0/use_dedup ]; then
			echo 1 > /sys/block/zram0/use_dedup
		fi
		if [ -f /sys/block/zram0/comp_algorithm ] && \
		   grep -qw zstd /sys/block/zram0/comp_algorithm 2>/dev/null; then
			echo zstd > /sys/block/zram0/comp_algorithm
		fi
		echo 6144M > /sys/block/zram0/disksize

		# ZRAM may use more memory than it saves if SLAB_STORE_USER
		# debug option is enabled.
		if [ -e /sys/kernel/slab/zs_handle ]; then
			echo 0 > /sys/kernel/slab/zs_handle/store_user
		fi
		if [ -e /sys/kernel/slab/zspage ]; then
			echo 0 > /sys/kernel/slab/zspage/store_user
		fi

		mkswap /dev/block/zram0
		swapon /dev/block/zram0 -p 32758
	fi
}

function configure_read_ahead_kb_values() {
	MemTotalStr=`cat /proc/meminfo | grep MemTotal`
	MemTotal=${MemTotalStr:16:8}

	dmpts=$(ls /sys/block/*/queue/read_ahead_kb | grep -e dm -e mmc)
	# dmpts holds below read_ahead_kb nodes if exists:
	# /sys/block/dm-0/queue/read_ahead_kb to /sys/block/dm-10/queue/read_ahead_kb

	# Set 128 for <= 4GB &
	# set 512 for >= 5GB targets.
	if [ $MemTotal -le 4194304 ]; then
		ra_kb=128
	else
		ra_kb=512
	fi
	if [ -f /sys/block/mmcblk0/bdi/read_ahead_kb ]; then
		echo $ra_kb > /sys/block/mmcblk0/bdi/read_ahead_kb
	fi
	if [ -f /sys/block/mmcblk0rpmb/bdi/read_ahead_kb ]; then
		echo $ra_kb > /sys/block/mmcblk0rpmb/bdi/read_ahead_kb
	fi
	for dm in $dmpts; do
		if [ `cat $(dirname $dm)/../removable` -eq 0 ]; then
			echo $ra_kb > $dm
		fi
	done
}

function configure_memory_parameters() {
	configure_zram_parameters
	configure_read_ahead_kb_values
	# [MOD] Prefer uncompressed 24GB LPDDR5X for anon pages over zram churn (vendor: 100)
	[ -f /proc/sys/vm/swappiness ] && echo 60 > /proc/sys/vm/swappiness

	# [MOD] THP always with defrag=never: instant 2MB allocations when order-9
	# is free, instant 4KB fallback with zero fault-path compaction stalls
	# (madvise stalled ART/scudo/WebView MADV_HUGEPAGE faults under fragmentation)
	# and zero defer kswapd storms, while khugepaged + gentle proactive compaction
	# maintain hugepage headroom in the background.
	# shmem THP within_size (vendor default never; avoids 2MB tail bloat while
	# keeping huge pages for exact 2MB-multiple regions like gralloc buffers);
	# khugepaged: scan 60s (kernel max), 4096 pages/scan, alloc sleep 30s,
	# collapse thresholds 496/511/96 (none/shared/swap).
	if [ -f /sys/kernel/mm/transparent_hugepage/enabled ]; then
		echo always > /sys/kernel/mm/transparent_hugepage/enabled
		echo never > /sys/kernel/mm/transparent_hugepage/defrag
		if [ -f /sys/kernel/mm/transparent_hugepage/shmem_enabled ]; then
			echo within_size > /sys/kernel/mm/transparent_hugepage/shmem_enabled
		fi
		if [ -d /sys/kernel/mm/transparent_hugepage/khugepaged ]; then
			echo 60000 > /sys/kernel/mm/transparent_hugepage/khugepaged/scan_sleep_millisecs
			echo 4096 > /sys/kernel/mm/transparent_hugepage/khugepaged/pages_to_scan
			echo 30000 > /sys/kernel/mm/transparent_hugepage/khugepaged/alloc_sleep_millisecs
			echo 496 > /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_none
			echo 511 > /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_shared
			echo 96 > /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_swap
		fi
		# [MOD] read-only file THP: needs CONFIG_READ_ONLY_THP_FOR_FS in the
		# kernel (GKI leaves it off, custom kernel enables it). Only
		# executable, non-writable file mappings are collapsed.
		if [ -f /sys/kernel/mm/transparent_hugepage/khugepaged/file_thp ]; then
			echo 1 > /sys/kernel/mm/transparent_hugepage/khugepaged/file_thp
		fi
	fi

	MemTotalStr=`cat /proc/meminfo | grep MemTotal`
	MemTotal=${MemTotalStr:16:8}
	let RamSizeGB="( $MemTotal / 1048576 ) + 1"

	# [MOD] min_free_kbytes: vendor table (11584 kB) leaves too little
	# headroom on 24GB RAM; use 64MB. Runs after THP enable so kernel
	# recalculation does not overwrite it.
	if [ -f /proc/sys/vm/min_free_kbytes ]; then
		if [ $RamSizeGB -ge 8 ]; then
			echo 65536 > /proc/sys/vm/min_free_kbytes
		elif [ $RamSizeGB -ge 4 ]; then
			echo 8192 > /proc/sys/vm/min_free_kbytes
		elif [ $RamSizeGB -ge 2 ]; then
			echo 5792 > /proc/sys/vm/min_free_kbytes
		else
			echo 4096 > /proc/sys/vm/min_free_kbytes
		fi
	fi
	# NOTE: watermark_scale_factor is deliberately NOT written here; Android's
	# /system/bin/extra_free_kbytes.sh overwrites it from ro.kernel.watermark_scale_factor
	# (set to 50 in system.prop) + sys.sysctl.extra_free_kbytes seconds after boot.
}

configure_memory_parameters

if [ -f /sys/devices/soc0/soc_id ]; then
	platformid=`cat /sys/devices/soc0/soc_id`
fi

case "$platformid" in
	"519"|"536"|"600"|"601")
		[ -f /vendor/bin/init.kernel.post_boot-kalama.sh ] && \
			/vendor/bin/sh /vendor/bin/init.kernel.post_boot-kalama.sh
		;;
	*)
		echo "***WARNING***: Invalid SoC ID\n\t No postboot settings applied!!\n"
		;;
esac

# [MOD] Keep more dentry/inode cache in 24GB RAM (vendor default: 100)
[ -f /proc/sys/vm/vfs_cache_pressure ] && echo 50 > /proc/sys/vm/vfs_cache_pressure

# [MOD] Gentle background compaction (Linux 5.15: wmark_low=85, wmark_high=95;
# values <=10 clamp wmark_high=100 and never trigger compaction).
[ -f /proc/sys/vm/compaction_proactiveness ] && echo 15 > /proc/sys/vm/compaction_proactiveness

exit 0
