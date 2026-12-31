// Security.framework imports an RSA public key as a PKCS#1 DER sequence.
#include <Security/Security.h>
#include <string.h>

static size_t integer(unsigned char *out, const unsigned char *bytes, size_t n) {
    size_t i = 0, length = n + (bytes[0] >> 7);
    out[i++] = 0x02;
    if (length >= 256) {
        out[i++] = 0x82;
        out[i++] = (unsigned char)(length >> 8);
    }
    out[i++] = (unsigned char)length;
    if (length != n) out[i++] = 0;
    memcpy(out + i, bytes, n);
    return i + n;
}

int hb_verify_rs256(const unsigned char *modulus, size_t nlen,
                    const unsigned char *exponent, size_t elen,
                    const unsigned char *message, size_t len,
                    const unsigned char *signature, size_t slen) {
    if (nlen < 256 || nlen > 1024 || elen == 0 || elen > 8 || slen != nlen ||
        !modulus[0] || !exponent[0] || (nlen == 256 && modulus[0] < 128)) return 0;
    // Only these two INTEGER sizes occur: a 256..1024 byte modulus and
    // a 1..8 byte exponent. Each may need one leading positive sign byte.
    unsigned char der[4 + 4 + 1025 + 2 + 9] = {0x30, 0x82};
    size_t size = integer(der + 4, modulus, nlen);
    size += integer(der + 4 + size, exponent, elen);
    der[2] = (unsigned char)(size >> 8);
    der[3] = (unsigned char)size;
    const void *keys[] = {kSecAttrKeyType, kSecAttrKeyClass};
    const void *values[] = {kSecAttrKeyTypeRSA, kSecAttrKeyClassPublic};
    CFDictionaryRef attrs = CFDictionaryCreate(NULL, keys, values, 2,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFDataRef data = CFDataCreate(NULL, der, size + 4);
    SecKeyRef key = attrs && data ? SecKeyCreateWithData(data, attrs, NULL) : NULL;
    CFDataRef msg = CFDataCreate(NULL, message, len);
    CFDataRef sig = CFDataCreate(NULL, signature, slen);
    int ok = key && msg && sig && SecKeyVerifySignature(key,
        kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA256, msg, sig, NULL);
    if (sig) CFRelease(sig);
    if (msg) CFRelease(msg);
    if (key) CFRelease(key);
    if (data) CFRelease(data);
    if (attrs) CFRelease(attrs);
    return ok;
}
