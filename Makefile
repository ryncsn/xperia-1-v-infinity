# Xperia 1 V Infinity build & verification Makefile
PYTHON ?= python3
SSH_HOST ?= localhost
SSH_PORT ?= 8022
DIST_DIR ?= dist
ALLOW_DIRTY ?=

MODULES := x1v-inf-core x1v-inf-ram24g

.PHONY: help verify package package-core package-ram24g build-zygisk build-overlays clean

help:
	@echo "Targets:"
	@echo "  make verify          Validate both modules (shell, XML, ISP delta, models, RRO APKs, Zygisk ELF)"
	@echo "  make package         Build release zips for both modules into $(DIST_DIR)/"
	@echo "  make package-core    Build $(DIST_DIR)/x1v-inf-core-v*.zip"
	@echo "  make package-ram24g  Build $(DIST_DIR)/x1v-inf-ram24g-v*.zip"
	@echo "  make build-zygisk    Recompile modules/x1v-inf-core/zygisk/arm64-v8a.so via device clang++/ld.lld"
	@echo "  make build-overlays  Rebuild static RRO APKs (FRAMEWORK_RES, SETTINGS_APK, WCM_APK, SYSTEMUI_APK, WIFI_RES)"
	@echo "  make clean           Remove $(DIST_DIR)/*.zip"
	@echo "Note: pass ALLOW_DIRTY=--allow-dirty for pre-commit test builds."

verify:
	@for m in $(MODULES); do \
		$(PYTHON) tools/build_module.py --verify modules/$$m || exit 1; \
	done

package-core:
	$(PYTHON) tools/build_module.py --package $(ALLOW_DIRTY) -o $(DIST_DIR) modules/x1v-inf-core

package-ram24g:
	$(PYTHON) tools/build_module.py --package $(ALLOW_DIRTY) -o $(DIST_DIR) modules/x1v-inf-ram24g

package: package-core package-ram24g

build-zygisk:
	scp -P $(SSH_PORT) modules/x1v-inf-core/jni/zygisk.hpp modules/x1v-inf-core/jni/photopro_hz_fix.cpp \
		$(SSH_HOST):/data/data/com.termux/files/usr/tmp/
	printf '%s\n' \
		'set -e' \
		'T=/data/data/com.termux/files/usr/tmp' \
		'U=/data/data/com.termux/files/usr' \
		'RES=$$(clang++ -print-resource-dir)' \
		'clang++ -std=c++17 -O2 -Wall -Wextra -Werror -fPIC -c -fno-exceptions -fno-rtti -fno-threadsafe-statics -fvisibility=hidden -ffunction-sections -fdata-sections -I"$$T" "$$T/photopro_hz_fix.cpp" -o "$$T/photopro_hz_fix.o"' \
		'ld.lld -EL --fix-cortex-a53-843419 -z now -z relro -z max-page-size=16384 --use-android-relr-tags --pack-dyn-relocs=relr --hash-style=gnu --eh-frame-hdr --gc-sections -Bsymbolic --no-undefined --as-needed -s -m aarch64linux -shared -o "$$T/arm64-v8a.so" "$$U/lib/crtbegin_so.o" "$$T/photopro_hz_fix.o" -L/system/lib64 -llog "$$RES/lib/linux/libclang_rt.builtins-aarch64-android.a" -ldl -lm -lc "$$U/lib/crtend_so.o"' \
		| ssh -p $(SSH_PORT) $(SSH_HOST) sh -s
	scp -P $(SSH_PORT) $(SSH_HOST):/data/data/com.termux/files/usr/tmp/arm64-v8a.so \
		modules/x1v-inf-core/zygisk/arm64-v8a.so
	chmod 0644 modules/x1v-inf-core/zygisk/arm64-v8a.so
	ssh -p $(SSH_PORT) $(SSH_HOST) \
		"rm -f /data/data/com.termux/files/usr/tmp/zygisk.hpp /data/data/com.termux/files/usr/tmp/photopro_hz_fix.cpp /data/data/com.termux/files/usr/tmp/photopro_hz_fix.o /data/data/com.termux/files/usr/tmp/arm64-v8a.so"
	$(PYTHON) tools/build_module.py --verify modules/x1v-inf-core

build-overlays:
	$(PYTHON) tools/build_4k_overlays.py \
		$(if $(FRAMEWORK_RES),--framework-res "$(FRAMEWORK_RES)") \
		$(if $(SETTINGS_APK),--settings-apk "$(SETTINGS_APK)") \
		$(if $(WCM_APK),--wcm-apk "$(WCM_APK)") \
		$(if $(SYSTEMUI_APK),--systemui-apk "$(SYSTEMUI_APK)") \
		$(if $(WIFI_RES),--wifi-res "$(WIFI_RES)")
	$(PYTHON) tools/build_module.py --verify modules/x1v-inf-core

clean:
	rm -rf $(DIST_DIR)/*.zip
