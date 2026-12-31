/* omaamp-audio: what PipeWire does for Omaamp on Omarchy, on a Mac.
 *
 *   omaamp-audio devices              outputs, microphones and who uses one, as a line of JSON
 *   omaamp-audio watch                the same line again whenever something changes
 *   omaamp-audio eq                   hears the Spotify app, equalizes it and plays it on the output you name
 *   omaamp-audio listen UID           a microphone's samples on stdout
 *   omaamp-audio bluetooth [connect|disconnect ADDRESS]
 *   omaamp-audio filter RATE PRE G1..G10     the equalizer on stdin's samples, to stdout (testing)
 *
 * Samples on stdout are 48 kHz stereo floats, before the equalizer. `eq` reads commands from stdin:
 * "gains PRE G1..G10" (dB) and "device UID" ("" is the system's output), and tells on stderr what it does:
 * "state waiting|idle|listening|playing|silent|gone|failed" and "format RATE".
 *
 * Nothing is recorded, kept or sent. macOS answers a refused permission with silence instead of an error, so the
 * Spotify app is muted only after its samples have been heard here. If this program ends, the mute ends with it.
 */
#import <AppKit/AppKit.h>
#import <CoreAudio/AudioHardwareTapping.h>
#import <CoreAudio/CATapDescription.h>
#import <CoreAudio/CoreAudio.h>
#import <IOBluetooth/IOBluetooth.h>
#include <fcntl.h>
#include <math.h>
#include <signal.h>
#include <stdatomic.h>

#define BANDS 10
#define RATE_OUT 48000.0
#define STEP 32          /* frames between two looks at the gains */
#define RING (1 << 16)   /* floats */

/* ------------------------------------------------------------------ the filter (as omaamp/dsp.py draws it) */
static const double FREQS[BANDS] = {70, 180, 320, 600, 1000, 3000, 6000, 12000, 14000, 16000};
static const double Q = 1.1;

typedef struct {
    double rate, cw[BANDS], alpha[BANDS];
    double now[BANDS + 1];                 /* dB as heard now; the last one is the preamp */
    _Atomic float want[BANDS + 1];         /* dB asked for */
    double c[BANDS][5], z[BANDS][2][2], pre;
    double glide;
    int settled;
} Filter;

static void band(Filter *f, int i) {
    double a = pow(10, f->now[i] / 40), al = f->alpha[i], a0 = 1 + al / a;
    f->c[i][0] = (1 + al * a) / a0;
    f->c[i][1] = f->c[i][3] = -2 * f->cw[i] / a0;
    f->c[i][2] = (1 - al * a) / a0;
    f->c[i][4] = (1 - al / a) / a0;
}

static void filter_rate(Filter *f, double rate, int jump) {
    f->rate = rate;
    f->glide = 1 - exp(-STEP / (0.015 * rate));
    for (int i = 0; i < BANDS; i++) {
        double w = 2 * M_PI * fmin(FREQS[i], rate * 0.45) / rate;
        f->cw[i] = cos(w);
        f->alpha[i] = sin(w) / (2 * Q);
        f->z[i][0][0] = f->z[i][0][1] = f->z[i][1][0] = f->z[i][1][1] = 0;
    }
    for (int i = 0; i <= BANDS; i++) {
        if (jump) f->now[i] = atomic_load(&f->want[i]);
        if (i < BANDS) band(f, i);
    }
    f->pre = pow(10, f->now[BANDS] / 20);
    f->settled = 0;
}

static void filter_run(Filter *f, float *l, float *r, int n) {
    for (int at = 0; at < n; at += STEP) {
        int m = n - at < STEP ? n - at : STEP;
        for (int i = 0; i <= BANDS; i++) {  /* gains glide, so a moved fader makes no noise */
            double d = atomic_load_explicit(&f->want[i], memory_order_relaxed) - f->now[i];
            if (d == 0) continue;
            f->now[i] = fabs(d) < 0.005 ? f->now[i] + d : f->now[i] + d * f->glide;
            if (i < BANDS) band(f, i);
            else f->pre = pow(10, f->now[BANDS] / 20);
        }
        for (int ch = 0; ch < 2; ch++) {
            float *x = (ch ? r : l) + at;
            for (int k = 0; k < m; k++) x[k] *= f->pre;
            for (int i = 0; i < BANDS; i++) {
                if (f->now[i] == 0) { f->z[i][ch][0] = f->z[i][ch][1] = 0; continue; }
                const double *c = f->c[i];
                double z1 = f->z[i][ch][0], z2 = f->z[i][ch][1];
                for (int k = 0; k < m; k++) {
                    double in = x[k], out = c[0] * in + z1;
                    z1 = c[1] * in - c[3] * out + z2;
                    z2 = c[2] * in - c[4] * out;
                    x[k] = (float)out;
                }
                f->z[i][ch][0] = fabs(z1) < 1e-15 ? 0 : z1;
                f->z[i][ch][1] = fabs(z2) < 1e-15 ? 0 : z2;
            }
        }
    }
}

/* -------------------------------------------------------------- samples to stdout, at 48 kHz, never waiting */
static float ring[RING];
static _Atomic unsigned head, tail;
static dispatch_semaphore_t more;

typedef struct { double at; float l, r; int first; } Resampler;

static void put(float l, float r) {
    unsigned h = atomic_load_explicit(&head, memory_order_relaxed);
    if (h - atomic_load_explicit(&tail, memory_order_acquire) > RING - 2) return;  /* nobody reads: drop */
    ring[h % RING] = l;
    ring[(h + 1) % RING] = r;
    atomic_store_explicit(&head, h + 2, memory_order_release);
}

static void resample(Resampler *s, const float *l, const float *r, int stride, int n, double rate) {
    if (rate == RATE_OUT) {
        for (int k = 0; k < n; k++) put(l[k * stride], r[k * stride]);
        return;
    }
    double step = rate / RATE_OUT;
    for (int k = 0; k < n; k++) {
        float nl = l[k * stride], nr = r[k * stride];
        while (s->at < 1) {
            put(s->l + (nl - s->l) * s->at, s->r + (nr - s->r) * s->at);
            s->at += step;
        }
        s->at -= 1;
        s->l = nl;
        s->r = nr;
    }
}

static void start_writer(void) {
    more = dispatch_semaphore_create(0);
    signal(SIGPIPE, SIG_IGN);
    [NSThread detachNewThreadWithBlock:^{
        static float out[4096];
        for (;;) {
            unsigned t = atomic_load(&tail), n = atomic_load_explicit(&head, memory_order_acquire) - t;
            if (!n) {
                dispatch_semaphore_wait(more, dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC));
                continue;
            }
            if (n > 4096) n = 4096;
            for (unsigned i = 0; i < n; i++) out[i] = ring[(t + i) % RING];
            atomic_store_explicit(&tail, t + n, memory_order_release);
            const char *p = (const char *)out;
            for (size_t left = n * sizeof(float); left;) {
                ssize_t w = write(1, p, left);
                if (w < 0 && errno == EINTR) continue;
                if (w <= 0) exit(0);  /* Omaamp is gone; so is the mute */
                p += w;
                left -= (size_t)w;
            }
        }
    }];
}

/* ------------------------------------------------------------------------------------ asking Core Audio */
static AudioObjectPropertyAddress addr(AudioObjectPropertySelector s, AudioObjectPropertyScope scope) {
    return (AudioObjectPropertyAddress){s, scope, kAudioObjectPropertyElementMain};
}
#define GLOBAL kAudioObjectPropertyScopeGlobal

static NSArray<NSNumber *> *objects(AudioObjectID o, AudioObjectPropertySelector s) {
    AudioObjectPropertyAddress a = addr(s, GLOBAL);
    UInt32 n = 0;
    if (AudioObjectGetPropertyDataSize(o, &a, 0, NULL, &n) || !n) return @[];
    NSMutableData *d = [NSMutableData dataWithLength:n];
    if (AudioObjectGetPropertyData(o, &a, 0, NULL, &n, d.mutableBytes)) return @[];
    NSMutableArray *found = [NSMutableArray array];
    for (UInt32 i = 0; i < n / sizeof(AudioObjectID); i++) [found addObject:@(((AudioObjectID *)d.mutableBytes)[i])];
    return found;
}

static UInt32 number(AudioObjectID o, AudioObjectPropertySelector s) {
    AudioObjectPropertyAddress a = addr(s, GLOBAL);
    UInt32 v = 0, n = sizeof v;
    return AudioObjectGetPropertyData(o, &a, 0, NULL, &n, &v) ? 0 : v;
}

static double rate_of(AudioObjectID o) {
    AudioObjectPropertyAddress a = addr(kAudioDevicePropertyNominalSampleRate, GLOBAL);
    Float64 v = 0;
    UInt32 n = sizeof v;
    return AudioObjectGetPropertyData(o, &a, 0, NULL, &n, &v) || v < 1000 ? RATE_OUT : v;
}

static NSString *text(AudioObjectID o, AudioObjectPropertySelector s) {
    AudioObjectPropertyAddress a = addr(s, GLOBAL);
    CFStringRef v = NULL;
    UInt32 n = sizeof v;
    return AudioObjectGetPropertyData(o, &a, 0, NULL, &n, &v) || !v ? @"" : CFBridgingRelease(v);
}

static int channels(AudioObjectID dev, AudioObjectPropertyScope scope) {
    AudioObjectPropertyAddress a = addr(kAudioDevicePropertyStreamConfiguration, scope);
    UInt32 n = 0;
    if (AudioObjectGetPropertyDataSize(dev, &a, 0, NULL, &n) || !n) return 0;
    NSMutableData *d = [NSMutableData dataWithLength:n];
    AudioBufferList *l = d.mutableBytes;
    if (AudioObjectGetPropertyData(dev, &a, 0, NULL, &n, l)) return 0;
    int sum = 0;
    for (UInt32 i = 0; i < l->mNumberBuffers; i++) sum += (int)l->mBuffers[i].mNumberChannels;
    return sum;
}

static NSString *kind(AudioObjectID dev) {
    switch (number(dev, kAudioDevicePropertyTransportType)) {
        case kAudioDeviceTransportTypeBluetooth:
        case kAudioDeviceTransportTypeBluetoothLE: return @"bluetooth";
        case kAudioDeviceTransportTypeAirPlay: return @"airplay";
        case kAudioDeviceTransportTypeUSB: return @"usb";
        case kAudioDeviceTransportTypeHDMI:
        case kAudioDeviceTransportTypeDisplayPort: return @"hdmi";
        case kAudioDeviceTransportTypeBuiltIn: return @"builtin";
        case kAudioDeviceTransportTypeVirtual: return @"virtual";
        case kAudioDeviceTransportTypeAggregate:
        case kAudioDeviceTransportTypeAutoAggregate: return @"aggregate";
        case kAudioDeviceTransportTypeContinuityCaptureWired:
        case kAudioDeviceTransportTypeContinuityCaptureWireless: return @"phone";
        default: return @"other";
    }
}

static AudioObjectID system_device(AudioObjectPropertySelector s) { return number(kAudioObjectSystemObject, s); }
static AudioObjectID device(NSString *uid) {
    if (!uid.length) return system_device(kAudioHardwarePropertyDefaultOutputDevice);
    for (NSNumber *d in objects(kAudioObjectSystemObject, kAudioHardwarePropertyDevices))
        if ([text(d.unsignedIntValue, kAudioDevicePropertyDeviceUID) isEqualToString:uid]) return d.unsignedIntValue;
    return 0;
}

static NSString *app_name(pid_t pid, NSString *bundle) {
    NSRunningApplication *a = [NSRunningApplication runningApplicationWithProcessIdentifier:pid];
    if (a.localizedName.length) return a.localizedName;
    return bundle.length ? bundle : @"an app";
}

static NSString *state_json(void) {
    NSMutableArray *outs = [NSMutableArray array], *ins = [NSMutableArray array], *caps = [NSMutableArray array];
    for (NSNumber *n in objects(kAudioObjectSystemObject, kAudioHardwarePropertyDevices)) {
        AudioObjectID d = n.unsignedIntValue;
        NSDictionary *one = @{@"uid": text(d, kAudioDevicePropertyDeviceUID), @"name": text(d, kAudioObjectPropertyName),
                              @"kind": kind(d)};
        if (channels(d, kAudioObjectPropertyScopeOutput)) [outs addObject:one];
        if (channels(d, kAudioObjectPropertyScopeInput)) [ins addObject:one];
    }
    for (NSNumber *n in objects(kAudioObjectSystemObject, kAudioHardwarePropertyProcessObjectList)) {
        AudioObjectID p = n.unsignedIntValue;
        if (!number(p, kAudioProcessPropertyIsRunningInput)) continue;
        NSString *bundle = text(p, kAudioProcessPropertyBundleID);
        pid_t pid = (pid_t)number(p, kAudioProcessPropertyPID);
        [caps addObject:@{@"bundle": bundle, @"name": app_name(pid, bundle), @"pid": @(pid)}];
    }
    NSDictionary *all = @{
        @"outputs": outs, @"inputs": ins, @"captures": caps,
        @"output": text(system_device(kAudioHardwarePropertyDefaultOutputDevice), kAudioDevicePropertyDeviceUID),
        @"input": text(system_device(kAudioHardwarePropertyDefaultInputDevice), kAudioDevicePropertyDeviceUID)};
    NSData *j = [NSJSONSerialization dataWithJSONObject:all options:NSJSONWritingSortedKeys error:NULL];
    return [[NSString alloc] initWithData:j encoding:NSUTF8StringEncoding];
}

static void on_change(AudioObjectID o, AudioObjectPropertySelector s, dispatch_block_t then) {
    AudioObjectPropertyAddress a = addr(s, GLOBAL);
    AudioObjectAddPropertyListenerBlock(o, &a, dispatch_get_main_queue(), ^(UInt32 n, const AudioObjectPropertyAddress *p) {
        (void)n; (void)p;
        then();
    });
}

/* Ends this program when Omaamp does: its end of stdin closes. `line` gets each line that comes in. */
static void follow_stdin(void (^line)(NSString *)) {
    [NSThread detachNewThreadWithBlock:^{
        char *buf = NULL;
        size_t cap = 0;
        while (getline(&buf, &cap, stdin) > 0) {
            NSString *s = [@(buf) stringByTrimmingCharactersInSet:NSCharacterSet.newlineCharacterSet];
            if (s && line) dispatch_async(dispatch_get_main_queue(), ^{ line(s); });
        }
        dispatch_async(dispatch_get_main_queue(), ^{ exit(0); });
    }];
}

static int watch(void) {
    __block NSString *last = @"";
    __block BOOL due = NO;
    NSMutableSet *known = [NSMutableSet set];
    __block dispatch_block_t look;
    dispatch_block_t soon = ^{  /* changes come in bursts */
        if (due) return;
        due = YES;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 150 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{ due = NO; look(); });
    };
    look = ^{
        NSSet *now = [NSSet setWithArray:objects(kAudioObjectSystemObject, kAudioHardwarePropertyProcessObjectList)];
        for (NSNumber *p in now)
            if (![known containsObject:p]) on_change(p.unsignedIntValue, kAudioProcessPropertyIsRunningInput, soon);
        [known setSet:now];
        NSString *s = state_json();
        if ([s isEqualToString:last]) return;
        last = s;
        puts(s.UTF8String);
        fflush(stdout);
    };
    on_change(kAudioObjectSystemObject, kAudioHardwarePropertyDevices, soon);
    on_change(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice, soon);
    on_change(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice, soon);
    on_change(kAudioObjectSystemObject, kAudioHardwarePropertyProcessObjectList, soon);
    follow_stdin(nil);
    look();
    [NSTimer scheduledTimerWithTimeInterval:5 repeats:YES block:^(NSTimer *t) { (void)t; look(); }];
    [NSRunLoop.mainRunLoop run];
    return 0;
}

/* ------------------------------------------------------------------------------------------ the equalizer */
enum { FADE = 960 };
static struct {
    Filter f;
    Resampler rs;
    double rate;
    int tap_channels;
    _Atomic int play;     /* our output carries the sound: the Spotify app itself is muted */
    _Atomic int heard;    /* samples other than zero have come in */
    int fade;
    float l[8192], r[8192];
} rt;

static AudioObjectID tap, agg;
static AudioDeviceIOProcID proc;
static CATapDescription *desc;
static NSString *want_uid = @"", *on_uid = @"";
static NSArray *tapped;
static BOOL muted, gone;
static CFAbsoluteTime since;
static const char *told = "";

static void tell(const char *s) {
    if (strcmp(told, s)) fprintf(stderr, "state %s\n", s);
    told = s;
}

static OSStatus io(AudioObjectID d, const AudioTimeStamp *t, const AudioBufferList *in, const AudioTimeStamp *it,
                   AudioBufferList *out, const AudioTimeStamp *ot, void *me) {
    (void)d; (void)t; (void)it; (void)ot; (void)me;
    for (UInt32 i = 0; i < out->mNumberBuffers; i++) memset(out->mBuffers[i].mData, 0, out->mBuffers[i].mDataByteSize);
    if (!in->mNumberBuffers) return noErr;
    const AudioBuffer *b = &in->mBuffers[in->mNumberBuffers - 1];  /* the tap comes after the device's own inputs */
    int ch = (int)b->mNumberChannels, n = ch ? (int)(b->mDataByteSize / sizeof(float)) / ch : 0;
    const float *x = b->mData;
    if (!x || !n) return noErr;
    if (n > 8192) n = 8192;
    float top = 0;
    for (int k = 0; k < n; k++) {
        rt.l[k] = x[k * ch];
        rt.r[k] = x[k * ch + (ch > 1)];
        float m = fabsf(rt.l[k]) + fabsf(rt.r[k]);
        if (m > top) top = m;
    }
    if (top > 0) atomic_store_explicit(&rt.heard, 1, memory_order_relaxed);
    resample(&rt.rs, rt.l, rt.r, 1, n, rt.rate);
    dispatch_semaphore_signal(more);
    if (!atomic_load_explicit(&rt.play, memory_order_relaxed)) { rt.fade = 0; return noErr; }
    filter_run(&rt.f, rt.l, rt.r, n);
    for (int k = 0; k < n && rt.fade < FADE; k++, rt.fade++) {
        rt.l[k] *= (float)rt.fade / FADE;
        rt.r[k] *= (float)rt.fade / FADE;
    }
    int ear = 0;  /* left and right go to the first two channels, wherever they are */
    for (UInt32 i = 0; i < out->mNumberBuffers && ear < 2; i++) {
        AudioBuffer *o = &out->mBuffers[i];
        int oc = (int)o->mNumberChannels, on = oc ? (int)(o->mDataByteSize / sizeof(float)) / oc : 0;
        if (on > n) on = n;
        float *y = o->mData;
        if (oc == 1 && out->mNumberBuffers == 1) {
            for (int k = 0; k < on; k++) y[k] = 0.5f * (rt.l[k] + rt.r[k]);
            break;
        }
        for (int c = 0; c < oc && ear < 2; c++, ear++)
            for (int k = 0; k < on; k++) y[k * oc + c] = ear ? rt.r[k] : rt.l[k];
    }
    return noErr;
}

static NSArray *spotify(BOOL *sounding) {
    NSMutableArray *found = [NSMutableArray array];
    *sounding = NO;
    for (NSNumber *n in objects(kAudioObjectSystemObject, kAudioHardwarePropertyProcessObjectList)) {
        if (![text(n.unsignedIntValue, kAudioProcessPropertyBundleID) hasPrefix:@"com.spotify.client"]) continue;
        [found addObject:n];
        if (number(n.unsignedIntValue, kAudioProcessPropertyIsRunningOutput)) *sounding = YES;
    }
    return found;
}

static void drop_device(void) {
    atomic_store(&rt.play, 0);
    if (agg) {
        if (proc) {
            AudioDeviceStop(agg, proc);
            AudioDeviceDestroyIOProcID(agg, proc);
        }
        AudioHardwareDestroyAggregateDevice(agg);
    }
    agg = 0;
    proc = NULL;
    on_uid = @"";
}

static void drop_all(void) {
    drop_device();
    if (tap) AudioHardwareDestroyProcessTap(tap);
    tap = 0;
    muted = NO;
    tapped = nil;
}

static BOOL set_mute(BOOL on) {
    desc.muteBehavior = on ? CATapMuted : CATapUnmuted;
    AudioObjectPropertyAddress a = addr(kAudioTapPropertyDescription, GLOBAL);
    CFTypeRef d = (__bridge CFTypeRef)desc;
    if (AudioObjectSetPropertyData(tap, &a, 0, NULL, sizeof d, &d)) return NO;
    muted = on;
    return YES;
}

static BOOL open_device(NSString *uid) {
    drop_device();
    NSDictionary *how = @{
        @kAudioAggregateDeviceNameKey: @"Omaamp EQ", @kAudioAggregateDeviceUIDKey: NSUUID.UUID.UUIDString,
        @kAudioAggregateDeviceIsPrivateKey: @YES, @kAudioAggregateDeviceIsStackedKey: @NO,
        @kAudioAggregateDeviceMainSubDeviceKey: uid, @kAudioAggregateDeviceTapAutoStartKey: @YES,
        @kAudioAggregateDeviceSubDeviceListKey: @[@{@kAudioSubDeviceUIDKey: uid}],
        @kAudioAggregateDeviceTapListKey: @[@{@kAudioSubTapUIDKey: desc.UUID.UUIDString, @kAudioSubTapDriftCompensationKey: @YES}]};
    if (AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)how, &agg) || !agg) { agg = 0; return NO; }
    rt.rate = rate_of(agg);
    rt.rs = (Resampler){0};
    rt.fade = 0;
    filter_rate(&rt.f, rt.rate, 1);
    if (AudioDeviceCreateIOProcID(agg, io, NULL, &proc) || AudioDeviceStart(agg, proc)) { drop_device(); return NO; }
    on_uid = uid;
    AudioStreamBasicDescription fmt = {0};
    UInt32 n = sizeof fmt;
    AudioObjectPropertyAddress a = addr(kAudioTapPropertyFormat, GLOBAL);
    if (!AudioObjectGetPropertyData(tap, &a, 0, NULL, &n, &fmt) && fmt.mSampleRate > 0)
        fprintf(stderr, "format %.0f\n", fmt.mSampleRate);
    return YES;
}

static BOOL flat(void) {
    for (int i = 0; i <= BANDS; i++)
        if (atomic_load(&rt.f.want[i]) != 0) return NO;
    return YES;
}

static void settle(void) {
    BOOL sounding;
    NSArray *now = spotify(&sounding);
    if (!now.count) {
        if (tap) drop_all();
        gone = NO;
        tell("waiting");
        return;
    }
    if (!tap || ![now isEqual:tapped]) {
        drop_all();
        desc = [[CATapDescription alloc] initStereoMixdownOfProcesses:now];
        desc.name = @"Omaamp";
        desc.privateTap = YES;
        desc.muteBehavior = CATapUnmuted;
        atomic_store(&rt.heard, 0);
        since = 0;
        if (AudioHardwareCreateProcessTap(desc, &tap) || !tap) { tap = 0; tell("failed"); return; }
        tapped = now;
    }
    NSString *def = text(system_device(kAudioHardwarePropertyDefaultOutputDevice), kAudioDevicePropertyDeviceUID);
    NSString *uid = want_uid.length ? want_uid : def;
    if (!device(uid)) {  /* unplugged or out of range: stay silent for a moment so Omaamp can pause */
        if (on_uid.length) drop_device();
        if (!gone) { gone = YES; since = CFAbsoluteTimeGetCurrent(); tell("gone"); }
        if (CFAbsoluteTimeGetCurrent() - since < 3) return;
        if (muted) set_mute(NO);
        return;
    }
    gone = NO;
    if ((![uid isEqualToString:on_uid] || rate_of(agg) != rt.rate) && !open_device(uid)) {
        drop_all();
        tell("failed");
        return;
    }
    BOOL route = !flat() || ![uid isEqualToString:def];
    if (!atomic_load(&rt.heard)) {
        if (!sounding) { since = 0; tell("idle"); return; }
        if (!since) since = CFAbsoluteTimeGetCurrent();
        if (CFAbsoluteTimeGetCurrent() - since > 4) tell("silent");  /* it plays, and nothing arrives: not allowed */
        return;
    }
    if (route && !muted && !set_mute(YES)) { tell("failed"); return; }
    if (!route && muted) { atomic_store(&rt.play, 0); set_mute(NO); }
    atomic_store(&rt.play, route);
    tell(route ? "playing" : "listening");
}

static int equalize(void) {
    start_writer();
    setvbuf(stderr, NULL, _IOLBF, 0);
    for (NSNumber *s in @[@(kAudioHardwarePropertyDevices), @(kAudioHardwarePropertyDefaultOutputDevice),
                          @(kAudioHardwarePropertyProcessObjectList)])
        on_change(kAudioObjectSystemObject, s.unsignedIntValue, ^{ settle(); });
    follow_stdin(^(NSString *line) {
        if ([line hasPrefix:@"device "]) want_uid = [line substringFromIndex:7];
        else if ([line hasPrefix:@"gains "]) {
            NSArray *v = [[line substringFromIndex:6] componentsSeparatedByString:@" "];
            if (v.count != BANDS + 1) return;
            atomic_store(&rt.f.want[BANDS], fmaxf(-60, fminf(24, [v[0] floatValue])));
            for (int i = 0; i < BANDS; i++) atomic_store(&rt.f.want[i], fmaxf(-24, fminf(24, [v[(NSUInteger)i + 1] floatValue])));
        } else return;
        settle();
    });
    signal(SIGTERM, SIG_IGN);
    dispatch_source_t term = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    dispatch_source_set_event_handler(term, ^{ drop_all(); exit(0); });
    dispatch_resume(term);
    settle();
    [NSTimer scheduledTimerWithTimeInterval:0.25 repeats:YES block:^(NSTimer *t) { (void)t; settle(); }];
    [NSRunLoop.mainRunLoop run];
    return 0;
}

/* ------------------------------------------------------------------------------------------ a microphone */
static OSStatus hear(AudioObjectID d, const AudioTimeStamp *t, const AudioBufferList *in, const AudioTimeStamp *it,
                     AudioBufferList *out, const AudioTimeStamp *ot, void *me) {
    (void)d; (void)t; (void)it; (void)ot; (void)me; (void)out;
    if (!in->mNumberBuffers || !in->mBuffers[0].mData) return noErr;
    const AudioBuffer *b = &in->mBuffers[0];
    int ch = (int)b->mNumberChannels;
    if (ch) resample(&rt.rs, b->mData, b->mData, ch, (int)(b->mDataByteSize / sizeof(float)) / ch, rt.rate);
    dispatch_semaphore_signal(more);
    return noErr;
}

static int listen_to(NSString *uid) {
    AudioObjectID d = uid.length ? device(uid) : 0;
    if (!d || !channels(d, kAudioObjectPropertyScopeInput)) { fprintf(stderr, "state gone\n"); return 1; }
    start_writer();
    rt.rate = rate_of(d);
    follow_stdin(nil);
    if (AudioDeviceCreateIOProcID(d, hear, NULL, &proc) || AudioDeviceStart(d, proc)) { fprintf(stderr, "state failed\n"); return 1; }
    [NSRunLoop.mainRunLoop run];
    return 0;
}

/* --------------------------------------------------------------------------------------------- bluetooth */
static int bluetooth(NSString *what, NSString *address) {
    if (what) {
        IOBluetoothDevice *d = [IOBluetoothDevice deviceWithAddressString:[address stringByReplacingOccurrencesOfString:@":" withString:@"-"]];
        IOReturn got = !d ? kIOReturnNoDevice : [what isEqualToString:@"connect"] ? [d openConnection] : [d closeConnection];
        if (got) { fprintf(stderr, "Bluetooth answered 0x%x\n", got); return 1; }
        return 0;
    }
    NSMutableArray *all = [NSMutableArray array];
    for (IOBluetoothDevice *d in [IOBluetoothDevice pairedDevices]) {
        [all addObject:@{@"address": [[d.addressString uppercaseString] stringByReplacingOccurrencesOfString:@"-" withString:@":"],
                         @"name": d.nameOrAddress ?: @"", @"connected": @(d.isConnected),
                         @"audio": @(d.deviceClassMajor == kBluetoothDeviceClassMajorAudio)}];
    }
    NSData *j = [NSJSONSerialization dataWithJSONObject:all options:NSJSONWritingSortedKeys error:NULL];
    printf("%.*s\n", (int)j.length, (const char *)j.bytes);
    return 0;
}

static int filter_stdin(int argc, char **argv) {
    if (argc != 3 + 1 + BANDS) return 2;
    static Filter f;
    for (int i = 0; i <= BANDS; i++) atomic_store(&f.want[i ? i - 1 : BANDS], strtof(argv[3 + i], NULL));
    filter_rate(&f, atof(argv[2]), 1);
    float x[512], l[256], r[256];
    size_t n;
    while ((n = fread(x, 2 * sizeof(float), 256, stdin)) > 0) {
        for (size_t k = 0; k < n; k++) { l[k] = x[2 * k]; r[k] = x[2 * k + 1]; }
        filter_run(&f, l, r, (int)n);
        for (size_t k = 0; k < n; k++) { x[2 * k] = l[k]; x[2 * k + 1] = r[k]; }
        fwrite(x, 2 * sizeof(float), n, stdout);
    }
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *cmd = argc > 1 ? @(argv[1]) : @"";
        if ([cmd isEqualToString:@"filter"]) return filter_stdin(argc, argv);
        if (@available(macOS 14.2, *)) {} else { fprintf(stderr, "needs macOS 14.2\n"); return 3; }
        if ([cmd isEqualToString:@"devices"]) { puts(state_json().UTF8String); return 0; }
        if ([cmd isEqualToString:@"watch"]) return watch();
        if ([cmd isEqualToString:@"eq"]) return equalize();
        if ([cmd isEqualToString:@"listen"] && argc == 3) return listen_to(@(argv[2]));
        if ([cmd isEqualToString:@"bluetooth"]) return bluetooth(argc == 4 ? @(argv[2]) : nil, argc == 4 ? @(argv[3]) : nil);
        fprintf(stderr, "omaamp-audio devices | watch | eq | listen UID | bluetooth [connect|disconnect ADDRESS]\n");
        return 2;
    }
}
