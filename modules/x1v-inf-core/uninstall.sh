#!/system/bin/sh
# Magisk runs uninstall.sh at post-fs-data of the removal boot (before deleting the module
# directory and before user 0 CE storage unlocks), so snapshot whether our 4K framework
# overlay was installed, then finish in a detached subshell:
#  - at boot_completed (only if we installed the 4K overlay on stock Sony): clear any 4K
#    user-preferred display mode (stock config_maxUiWidth=1096 is back), plus the
#    630-dpi-scaled density a custom Display Size leaves behind in 4K;
#  - after unlock: drop Sony camera apps' cached capability XMLs so stock ones regenerate.
HAD_4K=
{ [ -f "${0%/*}/system/product/overlay/X1VInf4kFrameworkOverlay.apk" ] || [ -f "${0%/*}/product/overlay/X1VInf4kFrameworkOverlay.apk" ]; } && HAD_4K=1
wait_prop() { _n=0; until [ "$(getprop "$1")" = "$2" ]; do [ $((_n += 1)) -gt "$3" ] && return 1; sleep 5; done; }
(
	wait_prop sys.boot_completed 1 360 || exit 0
	if [ -n "$HAD_4K" ]; then
		_res=$(settings get system user_selected_resolution)
		_den=$(settings get secure display_density_forced)
		cmd display clear-user-preferred-display-mode 0
		settings delete system user_selected_resolution
		case "$_res:$_den" in 1644x3840:[0-9]*) wm density reset ;; esac
	fi
	wait_prop sys.user.0.ce_available true 360 || exit 0
	sleep 1
	for _pkg in com.sonymobile.photopro jp.co.sony.mc.videopro com.sonymobile.cinemapro; do
		[ -d "/data/user/0/$_pkg" ] || continue
		am force-stop "$_pkg"
		rm -f /data/user/*/"$_pkg"/shared_prefs/"$_pkg".supported_values.*.xml
	done
) </dev/null >/dev/null 2>&1 &
exit 0
