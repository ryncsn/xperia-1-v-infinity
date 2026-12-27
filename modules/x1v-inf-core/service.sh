#!/system/bin/sh
MODDIR=${0%/*}

w() { [ -f "$1" ] && echo "$2" > "$1"; }
# wait_prop PROP VALUE MAX_5S_STEPS
wait_prop() { _n=0; until [ "$(getprop "$1")" = "$2" ]; do [ $((_n += 1)) -gt "$3" ] && return 1; sleep 5; done; }

w /proc/sys/kernel/printk 4

# Non-memory perf, scheduler, I/O, network and security knobs (THP/zram/VM belong to
# x1v-inf-ram24g). Applied 5 s and again 30 s after boot_completed, once late boot actors
# (init.kernel.post_boot.sh, atrace.rc, perfd) are done; no persistent daemon.
apply_knobs() {
	# UFS LUN0: kyber, and the performance devfreq governor, which keeps Gear 4 + SLC
	# WriteBooster ready (ufshcd-qcom couples wb_on to clock scaling and rejects direct
	# wb_on writes) while clkgate (50 ms) and auto-Hibern8 (5 ms) still gate idle power.
	w /sys/block/sda/queue/scheduler kyber
	for _g in /sys/bus/platform/devices/*.ufshc/devfreq/*.ufshc/governor; do w "$_g" performance; done
	w /proc/sys/vm/dirty_background_ratio 5
	for _d in /sys/fs/f2fs/*; do
		w "$_d/discard_granularity" 512
		w "$_d/iostat_enable" 0
	done

	# Gold core_ctl floor 2 (Silver cpu0-2 run AArch32; core_ctl wakes cpu5/6 on 32-bit need).
	w /sys/devices/system/cpu/cpu3/core_ctl/min_cpus 2
	# WALT: Silver drops fast (5 ms / hispeed 90), Gold/Prime stay snappy (20 ms / 85).
	for _p in /sys/devices/system/cpu/cpufreq/policy*/walt; do
		case "$_p" in
			*/policy0/walt) w "$_p/down_rate_limit_us" 5000; w "$_p/hispeed_load" 90 ;;
			*) w "$_p/down_rate_limit_us" 20000; w "$_p/hispeed_load" 85 ;;
		esac
	done
	# Write down -> up -> down so it succeeds from any state (boot boost sets upmigrate 60 60).
	w /proc/sys/walt/sched_downmigrate "70 85"
	w /proc/sys/walt/sched_upmigrate "85 95"
	w /proc/sys/walt/sched_downmigrate "70 85"
	w /dev/cpuctl/background/cpu.uclamp.max 40
	w /dev/cpuctl/system-background/cpu.uclamp.max 50

	# Security (NEVER set unprivileged_bpf_disabled: netd lacks CAP_BPF -> system_server dies).
	w /proc/sys/net/core/bpf_jit_harden 2
	w /proc/sys/kernel/perf_event_paranoid 2
	w /proc/sys/kernel/dmesg_restrict 1
	w /proc/sys/fs/protected_hardlinks 1
	w /proc/sys/fs/protected_symlinks 1
	for _i in /proc/sys/net/ipv4/conf/*/send_redirects; do w "$_i" 0; done
	# atrace.rc enables schedstats at late-init (schedstat/PSI stay via SCHED_INFO/PSI);
	# boot-time rcu_expedited=1 keeps blasting IPIs to all CPUs.
	w /proc/sys/kernel/sched_schedstats 0
	w /sys/kernel/rcu_expedited 0

	# TCP: keep cwnd across idle, 128 KB notsent_lowat, TFO client+server, PMTU probing, GRO batch 16.
	# (Wi-Fi 8M/4M BBR windows are set persistently via X1VInfWifiTcpOverlay, preserving 5G NR 16M/8M.)
	w /proc/sys/net/ipv4/tcp_slow_start_after_idle 0
	w /proc/sys/net/ipv4/tcp_notsent_lowat 131072
	w /proc/sys/net/ipv4/tcp_fastopen 3
	w /proc/sys/net/ipv4/tcp_mtu_probing 1
	w /proc/sys/net/core/gro_normal_batch 16
}

(
	wait_prop sys.boot_completed 1 60
	sleep 5
	apply_knobs
	sleep 25
	apply_knobs
) </dev/null >/dev/null 2>&1 &

# Once per module version: after user 0 CE storage unlocks, drop Sony camera apps' cached
# capability XMLs so they re-read the patched supported.dat (settings/presets are kept).
STAMP="$MODDIR/.cam_cache_cleared_v$(grep '^versionCode=' "$MODDIR/module.prop" | cut -d= -f2)"
if [ ! -f "$STAMP" ]; then
	(
		wait_prop sys.boot_completed 1 360 && wait_prop sys.user.0.ce_available true 360 || exit 0
		sleep 1
		for _pkg in com.sonymobile.photopro jp.co.sony.mc.videopro com.sonymobile.cinemapro; do
			[ -d "/data/user/0/$_pkg" ] || continue
			am force-stop "$_pkg"
			rm -f /data/user/*/"$_pkg"/shared_prefs/"$_pkg".supported_values.*.xml
		done
		rm -f "$MODDIR"/.cam_cache_cleared_v*
		touch "$STAMP"
	) </dev/null >/dev/null 2>&1 &
fi

exit 0
