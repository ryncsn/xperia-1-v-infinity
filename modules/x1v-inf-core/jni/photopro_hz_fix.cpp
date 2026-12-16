// X1VINF Cam2x - Zygisk shim for stock Sony Photography Pro (1.7.2.A.0.9) 48 mm (2x) zoom.
//
// With HybridZoom advertised on logical BACK, CameraSensorInfo.getMaxZoomRatio(BACK) assumes
// a device without telephoto (Xperia 5 V) and dereferences
// INFO_MAP["LGI12BC0"][0].getHybridZoomRange()!! -> NullPointerException on Xperia 1 V.
//
// Inside com.sonymobile.photopro only (every other process dlcloses us), hook the regular
// (non-@FastNative) JNI method BinderProxy.transactNative and, on the first IPC after the
// Application is bound, set hybridZoomRange = Range(85, 375) on INFO_MAP["LGI12BC0"]
// entries where it is null. Physical TELE keeps isHybridZoomSupported == false, so that range
// is only read by getMaxZoomRatio(BACK): 375 / 24 = 15.625x, the stock 1 V maximum. The
// signed stock APK stays untouched.

#include <android/log.h>
#include <atomic>
#include <cstring>
#include <jni.h>
#include <unistd.h>

#include "zygisk.hpp"

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "X1VINF_Cam2x", __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, "X1VINF_Cam2x", __VA_ARGS__)

namespace {

using TransactFn = jboolean (*)(JNIEnv *, jobject, jint, jobject, jobject, jint);

std::atomic<TransactFn> g_orig{nullptr};
std::atomic<bool> g_done{false};  // patched, or permanently given up
std::atomic<pid_t> g_owner{0};    // thread currently running patch()
int g_misses = 0;                 // only touched by g_owner
jclass g_activity_thread = nullptr;
jmethodID g_current_app = nullptr;
jmethodID g_get_class_loader = nullptr;
jmethodID g_load_class = nullptr;

// Clears any pending Java exception; returns true on exception or null pointer.
bool bad(JNIEnv *env, const void *p) {
    if (env->ExceptionCheck()) {
        env->ExceptionClear();
        return true;
    }
    return p == nullptr;
}

enum Result { kRetry, kDone };

#define CHECK(var, expr)            \
    auto var = (expr);              \
    if (bad(env, var)) {            \
        LOGW("%s failed", #expr);   \
        return kDone;               \
    }

jclass load(JNIEnv *env, jobject loader, const char *name) {
    jstring s = env->NewStringUTF(name);
    return bad(env, s) ? nullptr
                       : static_cast<jclass>(env->CallObjectMethod(loader, g_load_class, s));
}

Result patch(JNIEnv *env) {
    jobject app = env->CallStaticObjectMethod(g_activity_thread, g_current_app);
    if (bad(env, app)) return kRetry;  // Application not bound yet
    jobject loader = env->CallObjectMethod(app, g_get_class_loader);
    if (bad(env, loader)) return kRetry;
    jclass csi = load(env, loader, "com.sonymobile.photopro.util.capability.CameraSensorInfo");
    if (bad(env, csi)) {
        if (++g_misses > 20) {
            LOGW("CameraSensorInfo not found after retries; disabling hook");
            return kDone;
        }
        return kRetry;
    }

    CHECK(f_map, env->GetStaticFieldID(csi, "INFO_MAP", "Ljava/util/Map;"));
    CHECK(map, env->GetStaticObjectField(csi, f_map));  // runs <clinit> if needed
    CHECK(c_map, env->FindClass("java/util/Map"));
    CHECK(map_get, env->GetMethodID(c_map, "get", "(Ljava/lang/Object;)Ljava/lang/Object;"));
    CHECK(key, env->NewStringUTF("LGI12BC0"));
    CHECK(list, env->CallObjectMethod(map, map_get, key));
    CHECK(c_info, load(env, loader, "com.sonymobile.photopro.util.capability.CameraSensorInfo$Info"));
    CHECK(f_range, env->GetFieldID(c_info, "hybridZoomRange", "Landroid/util/Range;"));
    CHECK(c_int, env->FindClass("java/lang/Integer"));
    CHECK(value_of, env->GetStaticMethodID(c_int, "valueOf", "(I)Ljava/lang/Integer;"));
    CHECK(c_range, env->FindClass("android/util/Range"));
    CHECK(range_init,
          env->GetMethodID(c_range, "<init>", "(Ljava/lang/Comparable;Ljava/lang/Comparable;)V"));
    CHECK(lo, env->CallStaticObjectMethod(c_int, value_of, static_cast<jint>(85)));
    CHECK(hi, env->CallStaticObjectMethod(c_int, value_of, static_cast<jint>(375)));
    CHECK(range, env->NewObject(c_range, range_init, lo, hi));
    CHECK(c_list, env->FindClass("java/util/List"));
    CHECK(list_size, env->GetMethodID(c_list, "size", "()I"));
    CHECK(list_get, env->GetMethodID(c_list, "get", "(I)Ljava/lang/Object;"));

    jint n = env->CallIntMethod(list, list_size);
    int updated = 0;
    for (jint i = 0; i < n && !env->ExceptionCheck(); ++i) {
        jobject item = env->CallObjectMethod(list, list_get, i);
        if (bad(env, item)) continue;
        jobject cur = env->GetObjectField(item, f_range);
        if (!cur && !env->ExceptionCheck()) {
            env->SetObjectField(item, f_range, range);
            if (!env->ExceptionCheck()) ++updated;
        }
        if (cur) env->DeleteLocalRef(cur);
        env->DeleteLocalRef(item);
    }
    env->ExceptionClear();
    LOGI("Patched INFO_MAP['LGI12BC0'] (%d/%d entries) -> hybridZoomRange=[85, 375]",
         updated, static_cast<int>(n));
    return kDone;
}

void try_patch(JNIEnv *env) {
    // Wait up to ~50 ms for an in-flight patch on another thread so camera init does not
    // race ahead of it, without risking an indefinite wait; re-entry on the patching thread
    // (e.g. IPC inside loadClass/<clinit>) returns immediately.
    const pid_t self = gettid();
    for (int i = 0;; ++i) {
        pid_t owner = 0;
        if (g_owner.compare_exchange_strong(owner, self, std::memory_order_acq_rel)) break;
        if (owner == self || i == 50) return;
        usleep(1000);
        if (g_done.load(std::memory_order_acquire)) return;
    }
    if (!g_done.load(std::memory_order_acquire)) {
        if (env->PushLocalFrame(32) == JNI_OK) {
            if (patch(env) == kDone) g_done.store(true, std::memory_order_release);
            env->PopLocalFrame(nullptr);
        } else {
            env->ExceptionClear();
        }
    }
    g_owner.store(0, std::memory_order_release);
}

jboolean hook_transact(JNIEnv *env, jobject thiz, jint code,
                       jobject data, jobject reply, jint flags) {
    TransactFn orig = g_orig.load(std::memory_order_acquire);
    jboolean res = orig ? orig(env, thiz, code, data, reply, flags) : JNI_FALSE;
    if (__builtin_expect(!g_done.load(std::memory_order_acquire), 0) && !env->ExceptionCheck()) {
        try_patch(env);
    }
    return res;
}

class PhotoProHzFix : public zygisk::ModuleBase {
public:
    void onLoad(zygisk::Api *api, JNIEnv *env) override {
        api_ = api;
        env_ = env;
    }

    void preAppSpecialize(zygisk::AppSpecializeArgs *args) override {
        const char *name =
            (args && args->nice_name) ? env_->GetStringUTFChars(args->nice_name, nullptr) : nullptr;
        target_ = name && std::strcmp(name, "com.sonymobile.photopro") == 0;
        if (name) env_->ReleaseStringUTFChars(args->nice_name, name);
        if (!target_) api_->setOption(zygisk::DLCLOSE_MODULE_LIBRARY);
    }

    void postAppSpecialize(const zygisk::AppSpecializeArgs *) override {
        if (!target_) return;
        if (install()) {
            LOGI("Installed BinderProxy.transactNative hook in com.sonymobile.photopro");
        } else {
            LOGW("Failed to install hook; unloading");
            api_->setOption(zygisk::DLCLOSE_MODULE_LIBRARY);
        }
    }

    void preServerSpecialize(zygisk::ServerSpecializeArgs *) override {
        api_->setOption(zygisk::DLCLOSE_MODULE_LIBRARY);
    }

private:
    bool install() {
        JNIEnv *env = env_;
        if (env->PushLocalFrame(8) != JNI_OK) {
            env->ExceptionClear();
            return false;
        }
        auto find = [env](const char *name) {
            jclass c = env->FindClass(name);
            return bad(env, c) ? nullptr : c;
        };
        jclass at = find("android/app/ActivityThread");
        jclass ctx = find("android/content/Context");
        jclass cl = find("java/lang/ClassLoader");
        bool ok =
            at && ctx && cl &&
            !bad(env, g_current_app = env->GetStaticMethodID(at, "currentApplication", "()Landroid/app/Application;")) &&
            !bad(env, g_get_class_loader = env->GetMethodID(ctx, "getClassLoader", "()Ljava/lang/ClassLoader;")) &&
            !bad(env, g_load_class = env->GetMethodID(cl, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;")) &&
            !bad(env, g_activity_thread = static_cast<jclass>(env->NewGlobalRef(at)));
        env->PopLocalFrame(nullptr);
        if (!ok) return false;

        // Everything patch() needs is initialized before the hook can fire on any thread.
        JNINativeMethod m{"transactNative", "(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z",
                          reinterpret_cast<void *>(hook_transact)};
        api_->hookJniNativeMethods(env, "android/os/BinderProxy", &m, 1);
        auto orig = reinterpret_cast<TransactFn>(m.fnPtr);
        if (!orig || orig == hook_transact) {
            env->DeleteGlobalRef(g_activity_thread);
            g_activity_thread = nullptr;
            return false;
        }
        g_orig.store(orig, std::memory_order_release);
        return true;
    }

    zygisk::Api *api_ = nullptr;
    JNIEnv *env_ = nullptr;
    bool target_ = false;
};

}  // namespace

REGISTER_ZYGISK_MODULE(PhotoProHzFix)
