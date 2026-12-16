#!/system/bin/sh
# Runs at post-fs-data on the removal boot; wait for system_server, then drop use_compaction override.
(
	_n=0
	until [ "$(getprop sys.boot_completed)" = 1 ] || [ $((_n += 1)) -gt 60 ]; do sleep 5; done
	sleep 5
	device_config clear_override activity_manager use_compaction
	device_config delete activity_manager use_compaction
) </dev/null >/dev/null 2>&1 &
exit 0
