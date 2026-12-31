// A single bounded VM, with no libc bindings, module loader or host callbacks.
// Only a string crosses the VM boundary in either direction.
#include <quickjs.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    JSRuntime *rt;
    JSContext *ctx;
    JSValue step;
    int64_t deadline, slice;
} Vm;

static int64_t now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static int interrupted(JSRuntime *rt, void *opaque) {
    Vm *vm = opaque;
    int64_t now = now_ms();
    return now >= vm->deadline || now >= vm->slice;
}

void hb_js_close(Vm *vm) {
    if (vm->ctx) {
        JS_FreeValue(vm->ctx, vm->step);
        JS_FreeContext(vm->ctx);
    }
    if (vm->rt) JS_FreeRuntime(vm->rt);
    free(vm);
}

Vm *hb_js_open(const char *bootstrap) {
    Vm *vm = calloc(1, sizeof(*vm));
    if (!vm) return NULL;
    vm->rt = JS_NewRuntime();
    if (!vm->rt) goto fail;
    JS_SetMemoryLimit(vm->rt, 64 << 20);
    JS_SetMaxStackSize(vm->rt, 512 << 10);
    JS_SetCanBlock(vm->rt, false);
    vm->slice = now_ms() + 1000;
    vm->deadline = now_ms() + 120000;
    JS_SetInterruptHandler(vm->rt, interrupted, vm);
    vm->ctx = JS_NewContext(vm->rt);
    if (!vm->ctx) goto fail;
    vm->step = JS_Eval(vm->ctx, bootstrap, strlen(bootstrap), "host", JS_EVAL_TYPE_GLOBAL);
    if (!JS_IsFunction(vm->ctx, vm->step)) goto fail;
    return vm;
fail:
    hb_js_close(vm);
    return NULL;
}

int hb_js_step(Vm *vm, const char *input, size_t len, char *out, size_t cap) {
    vm->slice = now_ms() + 1000;
    if (now_ms() >= vm->deadline) return -1;
    JSContext *ctx = vm->ctx;
    JSValue arg = JS_NewStringLen(ctx, input, len);
    if (JS_IsException(arg)) return -1;
    JSValue ret = JS_Call(ctx, vm->step, JS_UNDEFINED, 1, &arg);
    JS_FreeValue(ctx, arg);
    if (JS_IsUndefined(ret)) {
        // Run promise continuations before asking for the next action.
        JSContext *job;
        while (JS_IsJobPending(vm->rt)) {
            if (interrupted(vm->rt, vm) || JS_ExecutePendingJob(vm->rt, &job) < 0) return -1;
        }
        ret = JS_Call(ctx, vm->step, JS_UNDEFINED, 0, NULL);
    }
    int n = -1;
    if (JS_IsString(ret)) {
        size_t size;
        const char *s = JS_ToCStringLen(ctx, &size, ret);
        if (s && size <= cap) {
            memcpy(out, s, size);
            n = (int)size;
        }
        if (s) JS_FreeCString(ctx, s);
    }
    JS_FreeValue(ctx, ret);
    return n;
}
