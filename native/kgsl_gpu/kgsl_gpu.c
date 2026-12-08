#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define KGSL_IOC_TYPE 0x09
#define KGSL_PROP_DEVICE_INFO 0x1

struct kgsl_device_getproperty {
    unsigned int type;
    void *value;
    size_t sizebytes;
};

struct kgsl_devinfo {
    unsigned int device_id;
    unsigned int chip_id;
    unsigned int mmu_enabled;
    unsigned long gmem_gpubaseaddr;
    unsigned int gpu_id;
    size_t gmem_sizebytes;
};

struct kgsl_perfcounter_get_20 {
    unsigned int groupid;
    unsigned int countable;
    unsigned int offset;
    unsigned int offset_hi;
    unsigned int __pad;
};

struct kgsl_perfcounter_get_24 {
    unsigned int groupid;
    unsigned int countable;
    unsigned int offset;
    unsigned int offset_hi;
    unsigned int __pad[2];
};

struct kgsl_perfcounter_put {
    unsigned int groupid;
    unsigned int countable;
    unsigned int __pad[2];
};

struct kgsl_perfcounter_query {
    unsigned int groupid;
    unsigned int *countables;
    unsigned int count;
    unsigned int max_counters;
    unsigned int __pad[2];
};

struct kgsl_perfcounter_read_group {
    unsigned int groupid;
    unsigned int countable;
    unsigned long long value;
};

struct kgsl_perfcounter_read {
    struct kgsl_perfcounter_read_group *reads;
    unsigned int count;
    unsigned int __pad[2];
};

#define IOCTL_KGSL_DEVICE_GETPROPERTY \
    _IOWR(KGSL_IOC_TYPE, 0x02, struct kgsl_device_getproperty)
#define IOCTL_KGSL_PERFCOUNTER_GET_20 \
    _IOWR(KGSL_IOC_TYPE, 0x38, struct kgsl_perfcounter_get_20)
#define IOCTL_KGSL_PERFCOUNTER_GET_24 \
    _IOWR(KGSL_IOC_TYPE, 0x38, struct kgsl_perfcounter_get_24)
#define IOCTL_KGSL_PERFCOUNTER_PUT \
    _IOW(KGSL_IOC_TYPE, 0x39, struct kgsl_perfcounter_put)
#define IOCTL_KGSL_PERFCOUNTER_QUERY \
    _IOWR(KGSL_IOC_TYPE, 0x3A, struct kgsl_perfcounter_query)
#define IOCTL_KGSL_PERFCOUNTER_READ \
    _IOWR(KGSL_IOC_TYPE, 0x3B, struct kgsl_perfcounter_read)

struct cand_pair {
    unsigned int groupid;
    unsigned int countable;
    const char *label;
};

static double clamp_d(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1e6;
}

static int try_get(int fd, unsigned int groupid, unsigned int countable,
                   unsigned int *out_off, unsigned int *out_off_hi,
                   int *use_24) {
    if (!*use_24) {
        struct kgsl_perfcounter_get_20 g20;
        memset(&g20, 0, sizeof(g20));
        g20.groupid = groupid;
        g20.countable = countable;
        int rc = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_GET_20, &g20);
        if (rc == 0) {
            *out_off = g20.offset;
            *out_off_hi = g20.offset_hi;
            return 0;
        }
        if (errno != ENOTTY) {
            return -1;
        }
        *use_24 = 1;
    }

    struct kgsl_perfcounter_get_24 g24;
    memset(&g24, 0, sizeof(g24));
    g24.groupid = groupid;
    g24.countable = countable;
    int rc = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_GET_24, &g24);
    if (rc == 0) {
        *out_off = g24.offset;
        *out_off_hi = g24.offset_hi;
        return 0;
    }
    return -1;
}

static void put_counter(int fd, unsigned int groupid, unsigned int countable) {
    struct kgsl_perfcounter_put p;
    memset(&p, 0, sizeof(p));
    p.groupid = groupid;
    p.countable = countable;
    (void)ioctl(fd, IOCTL_KGSL_PERFCOUNTER_PUT, &p);
}

static const char *KGSL_PERFCOUNTER_SYSFS = "/sys/class/kgsl/kgsl-3d0/perfcounter";

static int enable_kgsl_perfcounter_if_needed(void) {
    FILE *rfp = fopen(KGSL_PERFCOUNTER_SYSFS, "r");
    if (!rfp) {
        return 0;
    }
    char buf[16];
    int needs_enable = 0;
    if (fgets(buf, sizeof(buf), rfp) != NULL && buf[0] == '0') {
        needs_enable = 1;
    }
    fclose(rfp);

    if (!needs_enable) {
        return 0;
    }
    FILE *wfp = fopen(KGSL_PERFCOUNTER_SYSFS, "w");
    if (!wfp) {
        return 0;
    }
    int ok = (fputs("1\n", wfp) >= 0);
    fclose(wfp);
    return ok ? 1 : 0;
}

static void restore_kgsl_perfcounter(int was_enabled) {
    if (!was_enabled) {
        return;
    }
    FILE *wfp = fopen(KGSL_PERFCOUNTER_SYSFS, "w");
    if (wfp) {
        (void)fputs("0\n", wfp);
        fclose(wfp);
    }
}

static double read_sysfs_max_mhz(void) {
    static const char *paths[] = {
        "/sys/class/kgsl/kgsl-3d0/max_gpuclk",
        "/sys/class/kgsl/kgsl-3d0/devfreq/max_freq",
    };
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
        FILE *fp = fopen(paths[i], "r");
        if (!fp) continue;
        char buf[64];
        double val = -1.0;
        if (fgets(buf, sizeof(buf), fp) != NULL) {
            char *endp = NULL;
            double raw = strtod(buf, &endp);
            if (endp != buf && raw > 0.0) {
                if (raw > 1000000.0) {
                    val = raw / 1000000.0;
                } else if (raw > 10000.0) {
                    val = raw / 1000.0;
                } else {
                    val = raw;
                }
            }
        }
        fclose(fp);
        if (val > 0.0) return val;
    }
    return -1.0;
}

static void decode_adreno_name(unsigned int chip_id, char *out, size_t out_sz) {
    unsigned int major = (chip_id >> 24) & 0xffU;
    unsigned int minor = (chip_id >> 16) & 0xffU;
    unsigned int patch = (chip_id >> 8) & 0xffU;
    if (major >= 3U) {
        snprintf(out, out_sz, "Adreno%u%u%u", major, minor, patch);
    } else {
        snprintf(out, out_sz, "Adreno");
    }
}

static void query_group(int fd, unsigned int groupid, const char *name) {
    unsigned int buf[32];
    memset(buf, 0, sizeof(buf));
    struct kgsl_perfcounter_query q;
    memset(&q, 0, sizeof(q));
    q.groupid = groupid;
    q.countables = buf;
    q.count = 32;
    int rc = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_QUERY, &q);
    int err = errno;
    printf("QUERY group=%u(%s) rc=%d errno=%d(%s) count=%u max_counters=%u active=[",
           groupid, name, rc, rc == 0 ? 0 : err, rc == 0 ? "ok" : strerror(err),
           q.count, q.max_counters);
    if (rc == 0) {
        unsigned int n = q.count < 32 ? q.count : 32;
        for (unsigned int i = 0; i < n; i++) {
            printf("%s%u", i ? "," : "", buf[i]);
        }
    }
    printf("]\n");
}

static void run_batch(int fd, const char *batch_name,
                      const struct cand_pair *cands, size_t n_cands,
                      int sample_ms, int *use_24) {
    struct kgsl_perfcounter_read_group r0[16];
    struct kgsl_perfcounter_read_group r1[16];
    const char *labels[16];
    unsigned int active_cnt = 0;

    printf("--- BATCH %s (sample=%dms) ---\n", batch_name, sample_ms);
    for (size_t i = 0; i < n_cands && active_cnt < 16; i++) {
        unsigned int off = 0, off_hi = 0;
        int rc = try_get(fd, cands[i].groupid, cands[i].countable,
                         &off, &off_hi, use_24);
        int err = errno;
        printf("GET (%u,%u) %-18s rc=%d errno=%d(%s) struct=%s off=0x%x/0x%x\n",
               cands[i].groupid, cands[i].countable, cands[i].label,
               rc, rc == 0 ? 0 : err, rc == 0 ? "ok" : strerror(err),
               *use_24 ? "24B" : "20B", off, off_hi);
        if (rc == 0) {
            r0[active_cnt].groupid = cands[i].groupid;
            r0[active_cnt].countable = cands[i].countable;
            r0[active_cnt].value = 0;
            r1[active_cnt] = r0[active_cnt];
            labels[active_cnt] = cands[i].label;
            active_cnt++;
        }
    }

    if (active_cnt > 0) {
        struct kgsl_perfcounter_read rd0 = { r0, active_cnt, {0, 0} };
        struct kgsl_perfcounter_read rd1 = { r1, active_cnt, {0, 0} };

        double t0 = now_ms();
        int rc0 = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &rd0);
        int err0 = errno;
        usleep((useconds_t)sample_ms * 1000);
        int rc1 = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &rd1);
        int err1 = errno;
        double t1 = now_ms();
        double elapsed_ms = t1 - t0;

        printf("READ t0 rc=%d errno=%d | t1 rc=%d errno=%d | elapsed_ms=%.2f\n",
               rc0, rc0 == 0 ? 0 : err0, rc1, rc1 == 0 ? 0 : err1, elapsed_ms);
        if (rc0 == 0 && rc1 == 0 && elapsed_ms > 0.0) {
            for (unsigned int i = 0; i < active_cnt; i++) {
                unsigned long long v0 = r0[i].value;
                unsigned long long v1 = r1[i].value;
                unsigned long long delta = v1 >= v0 ? (v1 - v0) : 0ULL;
                double rate_mhz = (double)delta / (elapsed_ms * 1000.0);
                printf("  (%u,%u) %-18s v0=%llu v1=%llu delta=%llu rate_mhz=%.4f\n",
                       r0[i].groupid, r0[i].countable, labels[i],
                       v0, v1, delta, rate_mhz);
            }
        }
    }

    for (unsigned int i = 0; i < active_cnt; i++) {
        put_counter(fd, r0[i].groupid, r0[i].countable);
    }
}

static int run_probe(int fd, int sample_ms) {
    struct kgsl_devinfo info;
    memset(&info, 0, sizeof(info));
    struct kgsl_device_getproperty prop;
    memset(&prop, 0, sizeof(prop));
    prop.type = KGSL_PROP_DEVICE_INFO;
    prop.value = &info;
    prop.sizebytes = sizeof(info);
    int drc = ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &prop);
    int derr = errno;
    printf("DEVINFO rc=%d errno=%d(%s) dev=%u chip_id=0x%x gpu_id=%u mmu=%u gmem=%zu\n",
           drc, drc == 0 ? 0 : derr, drc == 0 ? "ok" : strerror(derr),
           info.device_id, info.chip_id, info.gpu_id,
           info.mmu_enabled, info.gmem_sizebytes);

    query_group(fd, 0, "CP");
    query_group(fd, 1, "RBBM");
    query_group(fd, 12, "PWR");
    query_group(fd, 27, "ALWAYSON");

    int use_24 = 0;

    const struct cand_pair batch_primary[] = {
        {0, 0, "CP_ALWAYS_COUNT"},
        {1, 0, "RBBM_ALWAYS_COUNT"},
        {1, 6, "RBBM_STATUS_MASKED"},
        {12, 0, "PWR_0"},
        {12, 1, "PWR_1"},
        {27, 0, "ALWAYSON_0"},
    };
    run_batch(fd, "PRIMARY", batch_primary,
              sizeof(batch_primary) / sizeof(batch_primary[0]),
              sample_ms, &use_24);

    const struct cand_pair batch_rbbm_a[] = {
        {1, 0, "RBBM_ALWAYS_COUNT"},
        {1, 1, "RBBM_1"},
        {1, 2, "RBBM_2"},
        {1, 3, "RBBM_3"},
    };
    run_batch(fd, "RBBM_1_3", batch_rbbm_a,
              sizeof(batch_rbbm_a) / sizeof(batch_rbbm_a[0]),
              sample_ms, &use_24);

    const struct cand_pair batch_rbbm_b[] = {
        {1, 0, "RBBM_ALWAYS_COUNT"},
        {1, 4, "RBBM_4"},
        {1, 5, "RBBM_5"},
    };
    run_batch(fd, "RBBM_4_5", batch_rbbm_b,
              sizeof(batch_rbbm_b) / sizeof(batch_rbbm_b[0]),
              sample_ms, &use_24);

    return 0;
}

static int run_once(int fd, int sample_ms) {
    struct kgsl_devinfo info;
    memset(&info, 0, sizeof(info));
    struct kgsl_device_getproperty prop;
    memset(&prop, 0, sizeof(prop));
    prop.type = KGSL_PROP_DEVICE_INFO;
    prop.value = &info;
    prop.sizebytes = sizeof(info);
    (void)ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &prop);

    char gpu_name[32];
    decode_adreno_name(info.chip_id, gpu_name, sizeof(gpu_name));
    double max_mhz = read_sysfs_max_mhz();

    int use_24 = 0;
    unsigned int off = 0, off_hi = 0;
    int has_cp0 = (try_get(fd, 0, 0, &off, &off_hi, &use_24) == 0);
    int has_r10 = (try_get(fd, 1, 0, &off, &off_hi, &use_24) == 0);
    int has_r16 = (try_get(fd, 1, 6, &off, &off_hi, &use_24) == 0);
    int has_pwr1 = (try_get(fd, 12, 1, &off, &off_hi, &use_24) == 0);
    int has_ao = (try_get(fd, 27, 0, &off, &off_hi, &use_24) == 0);

    struct kgsl_perfcounter_read_group r0[5];
    struct kgsl_perfcounter_read_group r1[5];
    unsigned int cnt = 0;
    int idx_cp0 = -1, idx_r10 = -1, idx_r16 = -1, idx_pwr1 = -1, idx_ao = -1;

    if (has_cp0) {
        idx_cp0 = (int)cnt;
        r0[cnt].groupid = 0; r0[cnt].countable = 0; r0[cnt].value = 0;
        r1[cnt] = r0[cnt];
        cnt++;
    }
    if (has_r10) {
        idx_r10 = (int)cnt;
        r0[cnt].groupid = 1; r0[cnt].countable = 0; r0[cnt].value = 0;
        r1[cnt] = r0[cnt];
        cnt++;
    }
    if (has_r16) {
        idx_r16 = (int)cnt;
        r0[cnt].groupid = 1; r0[cnt].countable = 6; r0[cnt].value = 0;
        r1[cnt] = r0[cnt];
        cnt++;
    }
    if (has_pwr1) {
        idx_pwr1 = (int)cnt;
        r0[cnt].groupid = 12; r0[cnt].countable = 1; r0[cnt].value = 0;
        r1[cnt] = r0[cnt];
        cnt++;
    }
    if (has_ao) {
        idx_ao = (int)cnt;
        r0[cnt].groupid = 27; r0[cnt].countable = 0; r0[cnt].value = 0;
        r1[cnt] = r0[cnt];
        cnt++;
    }

    if (cnt == 0) {
        printf("KGSL_ERR reason=no_counters\n");
        return 1;
    }

    struct kgsl_perfcounter_read rd0 = { r0, cnt, {0, 0} };
    struct kgsl_perfcounter_read rd1 = { r1, cnt, {0, 0} };

    double t0 = now_ms();
    int rc0 = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &rd0);
    usleep((useconds_t)sample_ms * 1000);
    int rc1 = ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &rd1);
    double t1 = now_ms();
    double elapsed_ms = t1 - t0;

    for (unsigned int i = 0; i < cnt; i++) {
        put_counter(fd, r0[i].groupid, r0[i].countable);
    }

    if (rc0 != 0 || rc1 != 0 || elapsed_ms <= 0.0) {
        printf("KGSL_ERR reason=read_failed\n");
        return 1;
    }

    unsigned long long d_cp0 = (idx_cp0 >= 0 && r1[idx_cp0].value >= r0[idx_cp0].value)
        ? (r1[idx_cp0].value - r0[idx_cp0].value) : 0ULL;
    unsigned long long d_r10 = (idx_r10 >= 0 && r1[idx_r10].value >= r0[idx_r10].value)
        ? (r1[idx_r10].value - r0[idx_r10].value) : 0ULL;
    unsigned long long d_r16 = (idx_r16 >= 0 && r1[idx_r16].value >= r0[idx_r16].value)
        ? (r1[idx_r16].value - r0[idx_r16].value) : 0ULL;
    unsigned long long d_pwr1 = (idx_pwr1 >= 0 && r1[idx_pwr1].value >= r0[idx_pwr1].value)
        ? (r1[idx_pwr1].value - r0[idx_pwr1].value) : 0ULL;
    unsigned long long d_ao = (idx_ao >= 0 && r1[idx_ao].value >= r0[idx_ao].value)
        ? (r1[idx_ao].value - r0[idx_ao].value) : 0ULL;

    int has_core = (idx_cp0 >= 0 || idx_r10 >= 0);
    unsigned long long d_core = (idx_cp0 >= 0) ? d_cp0 : d_r10;
    double ao_mhz = (idx_ao >= 0) ? ((double)d_ao / (elapsed_ms * 1000.0)) : -1.0;
    unsigned int arch_major = (info.chip_id >> 24) & 0xffU;

    int is_gmu_xoclk = (arch_major >= 6U) && (idx_pwr1 >= 0) && (idx_ao >= 0) &&
                       (d_ao > 0ULL) && (ao_mhz >= 15.0 && ao_mhz <= 25.0) &&
                       ((double)d_pwr1 <= (double)d_ao * 1.05);

    const char *mode = "rbbm_pipe";
    double active_mhz = -1.0;
    double usage = -1.0;

    if (is_gmu_xoclk) {
        mode = "gmu_xoclk";
        double busy_frac = clamp_d((double)d_pwr1 / (double)d_ao, 0.0, 1.0);
        usage = clamp_d(busy_frac * 100.0, 0.0, 100.0);
        if (has_core && d_pwr1 > 1000ULL) {
            active_mhz = ((double)d_core / (double)d_pwr1) * ao_mhz;
        }
    } else {
        if (has_core) {
            active_mhz = (double)d_core / (elapsed_ms * 1000.0);
        }
        if (idx_r16 >= 0 && idx_r10 >= 0) {
            double pipe_busy_pct = (d_r10 > 0ULL)
                ? clamp_d(100.0 * (double)d_r16 / (double)d_r10, 0.0, 100.0)
                : 0.0;
            if (active_mhz >= 0.0 && active_mhz < 150.0) {
                double ref_mhz = (max_mhz > 0.0 && max_mhz < 180.0) ? max_mhz : 180.0;
                usage = clamp_d(pipe_busy_pct * (active_mhz / ref_mhz), 0.0, 100.0);
            } else {
                usage = pipe_busy_pct;
            }
        } else if (active_mhz >= 0.0 && max_mhz > 0.0) {
            usage = clamp_d(100.0 * active_mhz / max_mhz, 0.0, 100.0);
        }
    }

    if (usage < 0.0) {
        printf("KGSL_ERR reason=no_usage\n");
        return 1;
    }

    double freq_pct = -1.0;
    if (max_mhz > 0.0 && active_mhz > 0.0) {
        if (active_mhz > max_mhz) {
            max_mhz = active_mhz;
        }
        freq_pct = clamp_d(100.0 * active_mhz / max_mhz, 0.0, 100.0);
    }

    printf("KGSL_OK chip_id=0x%x gpu=%s mode=%s elapsed_ms=%.2f usage=%.1f active_mhz=%.1f max_mhz=%.1f freq_pct=%.1f\n",
           info.chip_id, gpu_name, mode, elapsed_ms, usage, active_mhz, max_mhz, freq_pct);
    return 0;
}

int main(int argc, char **argv) {
    int is_once = 0;
    int sample_ms = 500;

    if (argc >= 2 && strcmp(argv[1], "--once") == 0) {
        is_once = 1;
        sample_ms = 250;
        if (argc >= 3) {
            int v = atoi(argv[2]);
            if (v >= 50 && v <= 5000) sample_ms = v;
        }
    } else if (argc >= 2 && strcmp(argv[1], "--probe") == 0) {
        is_once = 0;
        sample_ms = 500;
        if (argc >= 3) {
            int v = atoi(argv[2]);
            if (v >= 50 && v <= 5000) sample_ms = v;
        }
    } else if (argc >= 2) {
        fprintf(stderr, "Usage: %s [--probe [ms] | --once [ms]]\n", argv[0]);
        return 2;
    }

    int fd = open("/dev/kgsl-3d0", O_RDWR);
    int open_err = errno;
    if (fd < 0) {
        fd = open("/dev/kgsl-3d0", O_RDONLY);
        open_err = errno;
    }
    if (fd < 0) {
        if (is_once) {
            printf("KGSL_ERR reason=open_failed_%d\n", open_err);
        } else {
            printf("OPEN failed errno=%d(%s)\n", open_err, strerror(open_err));
        }
        return 1;
    }

    int toggled = enable_kgsl_perfcounter_if_needed();
    int rc = is_once ? run_once(fd, sample_ms) : run_probe(fd, sample_ms);
    restore_kgsl_perfcounter(toggled);
    close(fd);
    return rc;
}
