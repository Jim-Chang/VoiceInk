// 照 VoiceInk 每次聽寫的流程量時間:載入模型 → 辨識一段 → 釋放模型,一段一輪。
// (docs/investigations/2026-12-10-transcribe-cpp-0.6-memory.md 的追加測試)
//
// App 的 OfflineTranscribeCppService 在錄音開始時載入模型,最後一個辨識結束就釋放(releaseModel),
// 所以每次聽寫都是「剛載入的模型跑第一次」。tc_bench 只載入一次、還先暖機,量不到這部分。
//
// 用法:tc_cycle -m 模型.gguf -i list.tsv -o out.jsonl [-n 30] [--max-sec 28] [-l zh] [--keep]
//   list.tsv:每行「id<TAB>wav 路徑」(16 kHz);只取不超過 --max-sec 秒的前 n 段(App 超過 30 秒才切段)。
//   開始前先載入、跑第一段、釋放一次,讓 Metal 編好 kernel(App 是常駐的行程,只有第一次要編)。
//   --keep:模型只載入一次(對照:如果 App 不釋放模型)。
//   每段一行 {"id","duration","load_ms","run_ms","text"}。
//   --hold 秒 [--reps N]:量模型實際佔多少記憶體。重複 N 次(預設 4):載入、用第一段一直辨識「秒」數
//   (像一次聽寫),釋放、閒置「秒」數。每段時間寫一行 {"phase":"loaded"|"freed","t0","t1","runs"}
//   (epoch 秒),配合外面每秒記的 vm_stat 相減。
//   --gap 秒:每段載入前先閒置這麼久(App 兩次聽寫之間通常隔一兩分鐘),每行多記 "t0"(載入開始的 epoch 秒)。
//
// 編譯同 tc_bench.c(xcframework):
//   cc -O2 -I $FW/CTranscribe.framework/Headers -I $TC/examples/common tc_cycle.c \
//      -F $FW -framework CTranscribe -Wl,-rpath,$FW -o tc_cycle

#include "transcribe.h"

#define DR_WAV_IMPLEMENTATION
#include "dr_wav.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

static float * load_wav(const char * path, int * n) {
    unsigned int ch = 0, rate = 0;
    drwav_uint64 frames = 0;
    float * pcm = drwav_open_file_and_read_pcm_frames_f32(path, &ch, &rate, &frames, NULL);
    if (!pcm || rate != 16000) return NULL;
    if (ch > 1) {
        for (drwav_uint64 i = 0; i < frames; ++i) {
            float acc = 0;
            for (unsigned int c = 0; c < ch; ++c) acc += pcm[i * ch + c];
            pcm[i] = acc / ch;
        }
    }
    *n = (int) frames;
    return pcm;
}

static void json_str(FILE * f, const char * s) {
    fputc('"', f);
    for (; *s; ++s) {
        if (*s == '"' || *s == '\\') { fputc('\\', f); fputc(*s, f); }
        else if (*s == '\n') fputs("\\n", f);
        else if ((unsigned char) *s < 0x20) fprintf(f, "\\u%04x", *s);
        else fputc(*s, f);
    }
    fputc('"', f);
}

static struct transcribe_model * load_model(const char * path, double * ms) {
    double t0 = now_ms();
    struct transcribe_model_load_params mp;
    transcribe_model_load_params_init(&mp);
    mp.backend = TRANSCRIBE_BACKEND_METAL;
    struct transcribe_model * model = NULL;
    transcribe_status st = transcribe_model_load_file(path, &mp, &model);
    if (st != TRANSCRIBE_OK) { fprintf(stderr, "load: %s\n", transcribe_status_string(st)); exit(1); }
    *ms = now_ms() - t0;
    return model;
}

// 一個 session 跑一整段(App 不超過 30 秒不切段),回傳文字(呼叫端 free)
static char * run_once(struct transcribe_model * model, const float * pcm, int n, const char * lang, double * ms) {
    double t0 = now_ms();
    struct transcribe_session_params sp;
    transcribe_session_params_init(&sp);
    struct transcribe_session * session = NULL;
    transcribe_status st = transcribe_session_init(model, &sp, &session);
    if (st != TRANSCRIBE_OK) { fprintf(stderr, "session: %s\n", transcribe_status_string(st)); exit(1); }
    struct transcribe_run_params rp;
    transcribe_run_params_init(&rp);
    rp.timestamps = TRANSCRIBE_TIMESTAMPS_NONE;
    rp.itn = TRANSCRIBE_ITN_MODE_DEFAULT;
    rp.language = lang;
    rp.keep_special_tags = false;
    st = transcribe_run(session, pcm, n, &rp);
    char * text = strdup(st == TRANSCRIBE_OK ? transcribe_full_text(session) : transcribe_status_string(st));
    transcribe_session_free(session);
    *ms = now_ms() - t0;
    return text;
}

int main(int argc, char ** argv) {
    const char * model_path = NULL, * list_path = NULL, * out_path = NULL, * lang = "zh";
    int max_items = 30, keep = 0, hold = 0, reps = 4, gap = 0;
    double max_sec = 28;
    for (int i = 1; i < argc; ++i) {
        const char * a = argv[i], * v = i + 1 < argc ? argv[i + 1] : NULL;
        if (!strcmp(a, "-m") && v) { model_path = v; ++i; }
        else if (!strcmp(a, "-i") && v) { list_path = v; ++i; }
        else if (!strcmp(a, "-o") && v) { out_path = v; ++i; }
        else if (!strcmp(a, "-l") && v) { lang = v; ++i; }
        else if (!strcmp(a, "-n") && v) { max_items = atoi(v); ++i; }
        else if (!strcmp(a, "--max-sec") && v) { max_sec = atof(v); ++i; }
        else if (!strcmp(a, "--keep")) keep = 1;
        else if (!strcmp(a, "--hold") && v) { hold = atoi(v); ++i; }
        else if (!strcmp(a, "--reps") && v) { reps = atoi(v); ++i; }
        else if (!strcmp(a, "--gap") && v) { gap = atoi(v); ++i; }
        else { fprintf(stderr, "unknown arg %s\n", a); return 2; }
    }
    if (!model_path || !list_path || !out_path) {
        fprintf(stderr, "usage: tc_cycle -m model.gguf -i list.tsv -o out.jsonl [-n 30] [--max-sec 28] [-l zh] [--keep]\n");
        return 2;
    }

    // 讀清單,只留不超過 max_sec 秒的前 max_items 段
    char ** ids = calloc(max_items, sizeof(char *));
    float ** pcms = calloc(max_items, sizeof(float *));
    int * lens = calloc(max_items, sizeof(int));
    int n_items = 0;
    FILE * lf = fopen(list_path, "r");
    if (!lf) { fprintf(stderr, "cannot read %s\n", list_path); return 1; }
    char line[4096];
    while (n_items < max_items && fgets(line, sizeof(line), lf)) {
        line[strcspn(line, "\r\n")] = 0;
        char * tab = strchr(line, '\t');
        if (!tab) continue;
        *tab = 0;
        int n = 0;
        float * pcm = load_wav(tab + 1, &n);
        if (!pcm) { fprintf(stderr, "bad wav %s\n", tab + 1); return 1; }
        if (n / 16000.0 > max_sec || n < 1600) { free(pcm); continue; }
        ids[n_items] = strdup(line);
        pcms[n_items] = pcm;
        lens[n_items] = n;
        n_items++;
    }
    fclose(lf);
    if (n_items == 0) { fprintf(stderr, "no usable clips\n"); return 1; }

    transcribe_init_backends_default();

    // 暖機:Metal 編 kernel(App 常駐,只有第一次聽寫要編)
    double warm_load = 0, warm_run = 0;
    struct transcribe_model * model = load_model(model_path, &warm_load);
    free(run_once(model, pcms[0], lens[0], lang, &warm_run));
    transcribe_model_free(model);
    model = NULL;
    fprintf(stderr, "warmup: load %.0f ms, run %.0f ms\n", warm_load, warm_run);

    FILE * out = fopen(out_path, "w");
    if (!out) { fprintf(stderr, "cannot write %s\n", out_path); return 1; }
    if (hold > 0) {
        int h = 0;  // 用最長的那段(不超過 --max-sec),像一次比較長的聽寫
        for (int i = 1; i < n_items; ++i) if (lens[i] > lens[h]) h = i;
        fprintf(stderr, "hold clip %s, %.1f s\n", ids[h], lens[h] / 16000.0);
        sleep(hold);  // 開始前先閒置一段,當第一個 freed 的對照
        for (int r = 0; r < reps; ++r) {
            double load_ms = 0, run_ms = 0;
            long t0 = (long) time(NULL);
            model = load_model(model_path, &load_ms);
            int runs = 0;
            while ((long) time(NULL) - t0 < hold) {
                free(run_once(model, pcms[h], lens[h], lang, &run_ms));
                runs++;
            }
            long t1 = (long) time(NULL);
            transcribe_model_free(model);
            model = NULL;
            fprintf(out, "{\"phase\":\"loaded\",\"t0\":%ld,\"t1\":%ld,\"runs\":%d,\"load_ms\":%.1f}\n", t0, t1, runs, load_ms);
            sleep(hold);
            fprintf(out, "{\"phase\":\"freed\",\"t0\":%ld,\"t1\":%ld,\"runs\":0}\n", t1, (long) time(NULL));
            fflush(out);
        }
        fclose(out);
        fprintf(stderr, "hold: %d reps of %d s\n", reps, hold);
        return 0;
    }
    double sum_load = 0, sum_run = 0;
    if (keep) model = load_model(model_path, &sum_load);
    for (int i = 0; i < n_items; ++i) {
        double load_ms = 0, run_ms = 0;
        if (gap > 0) sleep(gap);
        double t0 = (double) time(NULL);
        if (!keep) model = load_model(model_path, &load_ms);
        char * text = run_once(model, pcms[i], lens[i], lang, &run_ms);
        if (!keep) { transcribe_model_free(model); model = NULL; }
        sum_load += load_ms;
        sum_run += run_ms;
        fprintf(out, "{\"id\":");
        json_str(out, ids[i]);
        fprintf(out, ",\"t0\":%.0f,\"duration\":%.3f,\"load_ms\":%.1f,\"run_ms\":%.1f,\"text\":", t0, lens[i] / 16000.0, load_ms, run_ms);
        json_str(out, text);
        fprintf(out, "}\n");
        fflush(out);
        free(text);
    }
    if (keep) transcribe_model_free(model);
    fclose(out);
    fprintf(stderr, "%s: %d clips, load total %.0f ms, run total %.0f ms\n", keep ? "keep" : "cycle", n_items, sum_load, sum_run);
    return 0;
}
