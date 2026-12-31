// Typed bridge for libcurl's variadic options and C write callback. A transfer
// owns all retained pointers. Blood drives the event loop and parses the bytes.
#include <curl/curl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    CURL *easy;
    CURLM *multi;
    struct curl_slist *headers;
    int added, paused, done;
    size_t used;
    unsigned char buffer[65536];
} Transfer;

static size_t receive(char *data, size_t size, size_t count, void *opaque) {
    Transfer *t = opaque;
    size_t n = size * count;
    if (n > sizeof(t->buffer) - t->used) {
        t->paused = 1;
        return CURL_WRITEFUNC_PAUSE;
    }
    memcpy(t->buffer + t->used, data, n);
    t->used += n;
    return n;
}

void hb_http_close(Transfer *t) {
    if (!t) return;
    if (t->added) curl_multi_remove_handle(t->multi, t->easy);
    if (t->multi) curl_multi_cleanup(t->multi);
    if (t->easy) curl_easy_cleanup(t->easy);
    curl_slist_free_all(t->headers);
    free(t);
}

#define SET(opt, val) if (curl_easy_setopt(t->easy, CURLOPT_##opt, val) != CURLE_OK) goto fail
Transfer *hb_http_open(const char *url, const char *body, size_t len, int timeout) {
    Transfer *t = calloc(1, sizeof(*t));
    if (!t) return NULL;
    t->easy = curl_easy_init();
    t->multi = curl_multi_init();
    if (!t->easy || !t->multi) goto fail;
    SET(URL, url);
    SET(PROTOCOLS_STR, "http,https");
    SET(DISALLOW_USERNAME_IN_URL, 1L);
    SET(NOSIGNAL, 1L);
    SET(CONNECTTIMEOUT, 15L);
    SET(TIMEOUT, (long)timeout);
    SET(NOPROXY, "127.0.0.1,localhost,::1");
    SET(WRITEFUNCTION, receive);
    SET(WRITEDATA, t);
    const char *ca = getenv("SSL_CERT_FILE");
    if (ca && ca[0] == '/') { SET(CAINFO, ca); }
    if (len) {
        SET(POSTFIELDSIZE, (long)len);
        SET(COPYPOSTFIELDS, body);
    }
    return t;
fail:
    hb_http_close(t);
    return NULL;
}

int hb_http_header(Transfer *t, const char *header) {
    struct curl_slist *list = curl_slist_append(t->headers, header);
    if (!list) return 0;
    t->headers = list;
    return 1;
}

static int copy_header(Transfer *t, const char *name, char *dest, size_t cap) {
    struct curl_header *h = NULL;
    CURLHcode code = curl_easy_header(t->easy, name, 0, CURLH_HEADER, -1, &h);
    if (code == CURLHE_MISSING || code == CURLHE_NOHEADERS) return 0;
    if (code != CURLHE_OK || h->amount != 1 || !*h->value) return -1;
    size_t len = strlen(h->value);
    if (len > cap) return -1;
    memcpy(dest, h->value, len);
    return (int)len;
}

int hb_http_session(Transfer *t, char *dest, size_t cap) {
    return copy_header(t, "Mcp-Session-Id", dest, cap);
}

int hb_http_request_id(Transfer *t, char *dest, size_t cap) {
    return copy_header(t, "x-request-id", dest, cap);
}

// A positive count is data, 0 is a poll timeout, -1 is EOF, <= -2 is failure.
int hb_http_next(Transfer *t, unsigned char *buf, size_t capacity, int *status) {
    if (t->done) return t->done;
    if (!t->added) {
        SET(HTTPHEADER, t->headers);
        if (curl_multi_add_handle(t->multi, t->easy) != CURLM_OK) goto fail;
        t->added = 1;
    } else if (t->paused) {
        t->paused = 0;
        if (curl_easy_pause(t->easy, CURLPAUSE_CONT) != CURLE_OK) goto fail;
    } else if (curl_multi_poll(t->multi, NULL, 0, 20, NULL) != CURLM_OK) goto fail;
    int running;
    if (curl_multi_perform(t->multi, &running) != CURLM_OK) goto fail;
    long code;
    if (curl_easy_getinfo(t->easy, CURLINFO_RESPONSE_CODE, &code) != CURLE_OK) goto fail;
    *status = (int)code;
    if (!running) {
        int left;
        CURLMsg *msg = curl_multi_info_read(t->multi, &left);
        if (!msg || msg->msg != CURLMSG_DONE) goto fail;
        t->done = -1 - (int)msg->data.result;
    }
    if (!t->used) return t->done;
    if (capacity < t->used) goto fail;
    int n = (int)t->used;
    memcpy(buf, t->buffer, t->used);
    t->used = 0;
    return n;
fail:
    return -2;
}
