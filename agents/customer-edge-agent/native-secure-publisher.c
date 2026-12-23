/* Isolated libavformat publisher prototype. Credentials and URLs arrive on stdin. */
#define _GNU_SOURCE
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/dict.h>
#include <libavutil/error.h>
#include <libavutil/log.h>
#include <libavutil/mathematics.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>

static char *read_line(void) {
    size_t cap = 4096, len = 0;
    char *buf = malloc(cap);
    if (!buf) return NULL;
    int c;
    while ((c = getchar()) != EOF && c != '\n') {
        if (len + 1 >= cap) { free(buf); return NULL; }
        buf[len++] = (char)c;
    }
    if (c == EOF && len == 0) { free(buf); return NULL; }
    buf[len] = '\0';
    return buf;
}

static int url_has_embedded_secret(const char *url) {
    const char *scheme = strstr(url, "://");
    if (!scheme) return 1;
    const char *authority = scheme + 3;
    const char *end = strpbrk(authority, "/?#");
    if (!end) end = url + strlen(url);
    if (memchr(authority, '@', (size_t)(end - authority))) return 1;
    for (const char *p = end; *p; p++) {
        if (*p == '?') {
            for (const char *q = p + 1; *q && *q != '#'; q++) {
                if (!strncasecmp(q, "password=", 9) || !strncasecmp(q, "passphrase=", 11)
                    || !strncasecmp(q, "token=", 6) || !strncasecmp(q, "user=", 5)) return 1;
            }
            break;
        }
    }
    return 0;
}

static int safe_credential_text(const char *value) {
    if (!value || !*value) return 0;
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        if (!(isalnum(*p) || *p == '-' || *p == '_' || *p == '.' || *p == '~')) return 0;
    }
    return 1;
}

static char *url_with_memory_credentials(const char *url, const char *user, const char *password) {
    if (url_has_embedded_secret(url) || !user || !password) return NULL;
    if (!*user && !*password) return strdup(url);
    if (!safe_credential_text(user) || !safe_credential_text(password)) return NULL;
    const char *scheme = strstr(url, "://");
    const char *authority = scheme + 3;
    const char *authority_end = strpbrk(authority, "/?#");
    if (!authority_end) authority_end = url + strlen(url);
    size_t prefix = (size_t)(authority - url);
    size_t total = strlen(url) + strlen(user) + strlen(password) + 4;
    char *result = malloc(total);
    if (!result) return NULL;
    snprintf(result, total, "%.*s%s:%s@%s", (int)prefix, url, user, password, authority);
    (void)authority_end;
    return result;
}

static void discard_secret(char *value) {
    if (!value) return;
    volatile char *p = value;
    while (*p) *p++ = 0;
    free(value);
}

int main(void) {
    struct rlimit no_core = {0, 0};
    setrlimit(RLIMIT_CORE, &no_core);
    prctl(PR_SET_DUMPABLE, 0);
    av_log_set_level(AV_LOG_QUIET);
    char *input_url = read_line();
    char *output_url = read_line();
    char *input_user = read_line();
    char *input_password = read_line();
    char *output_user = read_line();
    char *output_password = read_line();
    char *ca_file = read_line();
    char *tls_host = read_line();
    if (!input_url || !output_url || !input_user || !input_password || !output_user || !output_password
        || !ca_file || !tls_host) {
        puts("rejected:incomplete_input");
        return 2;
    }
    if (url_has_embedded_secret(input_url) || url_has_embedded_secret(output_url)) {
        puts("rejected:credential_bearing_url");
        discard_secret(input_user); discard_secret(input_password);
        discard_secret(output_user); discard_secret(output_password);
        free(input_url); free(output_url);
        return 3;
    }

    AVFormatContext *input = NULL, *output = NULL;
    AVDictionary *in_opts = NULL, *out_opts = NULL;
    char *secure_input_url = url_with_memory_credentials(input_url, input_user, input_password);
    if (!secure_input_url) goto failed;
    av_dict_set(&in_opts, "rtsp_transport", "tcp", 0);
    av_dict_set(&in_opts, "tls_verify", "1", 0);
    av_dict_set(&in_opts, "ca_file", ca_file, 0);
    av_dict_set(&in_opts, "verifyhost", tls_host, 0);
    int ret = avformat_open_input(&input, secure_input_url, NULL, &in_opts);
    discard_secret(secure_input_url);
    secure_input_url = NULL;
    av_dict_free(&in_opts);
    discard_secret(input_user); discard_secret(input_password);
    input_user = NULL; input_password = NULL;
    if (ret < 0 || avformat_find_stream_info(input, NULL) < 0) goto failed;
    int found_h264_video = 0;
    for (unsigned i = 0; i < input->nb_streams; i++) {
        AVCodecParameters *parameters = input->streams[i]->codecpar;
        if (parameters->codec_type == AVMEDIA_TYPE_VIDEO) {
            if (parameters->codec_id != AV_CODEC_ID_H264) goto failed;
            found_h264_video = 1;
        }
    }
    if (!found_h264_video) goto failed;
    char *secure_output_url = url_with_memory_credentials(output_url, output_user, output_password);
    if (!secure_output_url) goto failed;
    ret = avformat_alloc_output_context2(&output, NULL, "rtsp", secure_output_url);
    discard_secret(secure_output_url);
    secure_output_url = NULL;
    if (ret < 0 || !output) goto failed;
    for (unsigned i = 0; i < input->nb_streams; i++) {
        AVStream *out_stream = avformat_new_stream(output, NULL);
        if (!out_stream || avcodec_parameters_copy(out_stream->codecpar, input->streams[i]->codecpar) < 0) goto failed;
        out_stream->time_base = input->streams[i]->time_base;
    }
    av_dict_set(&out_opts, "rtsp_transport", "tcp", 0);
    av_dict_set(&out_opts, "tls_verify", "1", 0);
    av_dict_set(&out_opts, "ca_file", ca_file, 0);
    av_dict_set(&out_opts, "verifyhost", tls_host, 0);
    discard_secret(output_user); discard_secret(output_password);
    output_user = NULL; output_password = NULL;
    ret = avformat_write_header(output, &out_opts);
    av_dict_free(&out_opts);
    if (ret < 0) goto failed;
    puts("started:authorized_media_session");
    fflush(stdout);
    for (;;) {
        AVPacket packet = {0};
        ret = av_read_frame(input, &packet);
        if (ret < 0) break;
        AVStream *in_stream = input->streams[packet.stream_index];
        AVStream *out_stream = output->streams[packet.stream_index];
        packet.pts = av_rescale_q_rnd(packet.pts, in_stream->time_base, out_stream->time_base,
                                     AV_ROUND_NEAR_INF | AV_ROUND_PASS_MINMAX);
        packet.dts = av_rescale_q_rnd(packet.dts, in_stream->time_base, out_stream->time_base,
                                     AV_ROUND_NEAR_INF | AV_ROUND_PASS_MINMAX);
        packet.duration = av_rescale_q(packet.duration, in_stream->time_base, out_stream->time_base);
        packet.pos = -1;
        packet.stream_index = (int)(out_stream->index);
        ret = av_interleaved_write_frame(output, &packet);
        av_packet_unref(&packet);
        if (ret < 0) break;
    }
    av_write_trailer(output);
    puts("stopped:stream_finished_or_transport_interrupted");
    avformat_close_input(&input);
    if (output) avformat_free_context(output);
    free(input_url); free(output_url);
    free(ca_file); free(tls_host);
    return 0;

failed:
    discard_secret(secure_input_url);
    av_dict_free(&out_opts);
    discard_secret(output_user); discard_secret(output_password);
    discard_secret(input_user); discard_secret(input_password);
    puts("failed:media_operation_rejected");
    if (input) avformat_close_input(&input);
    if (output) avformat_free_context(output);
    free(input_url); free(output_url);
    free(ca_file); free(tls_host);
    return 1;
}
