#!/system/bin/sh
MODDIR=${0%/*}

# Magisk 31.x applies module sepolicy rules from its preinit copy, which can skip a
# freshly updated sepolicy.rule until the next reboot; apply it live too (idempotent).
for _mp in /data/adb/magisk/magiskpolicy /debug_ramdisk/magiskpolicy magiskpolicy; do
	command -v "$_mp" >/dev/null 2>&1 && "$_mp" --live --apply "$MODDIR/sepolicy.rule" && break
done

# Harden the BPF JIT before late-boot BPF programs are loaded.
[ -f /proc/sys/net/core/bpf_jit_harden ] && echo 2 > /proc/sys/net/core/bpf_jit_harden

exit 0
