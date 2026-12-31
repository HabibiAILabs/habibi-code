// OpenSSL 3+ bridge. Blood chooses the issuer key and checks the OIDC claims.
#include <openssl/core_names.h>
#include <openssl/evp.h>
#include <openssl/param_build.h>
#include <openssl/rsa.h>

int hb_verify_rs256(const unsigned char *modulus, size_t nlen,
                    const unsigned char *exponent, size_t elen,
                    const unsigned char *message, size_t len,
                    const unsigned char *signature, size_t slen) {
    if (nlen < 256 || nlen > 1024 || elen == 0 || elen > 8 || slen != nlen)
        return 0;
    BIGNUM *n = BN_bin2bn(modulus, (int)nlen, NULL);
    BIGNUM *e = BN_bin2bn(exponent, (int)elen, NULL);
    OSSL_PARAM_BLD *b = OSSL_PARAM_BLD_new();
    OSSL_PARAM *params = NULL;
    EVP_PKEY_CTX *ctx = EVP_PKEY_CTX_new_from_name(NULL, "RSA", NULL);
    EVP_PKEY *key = NULL;
    EVP_MD_CTX *md = EVP_MD_CTX_new();
    EVP_PKEY_CTX *verify = NULL;
    int ok = n && e && b && ctx && md && BN_num_bits(n) >= 2048 &&
        OSSL_PARAM_BLD_push_BN(b, OSSL_PKEY_PARAM_RSA_N, n) &&
        OSSL_PARAM_BLD_push_BN(b, OSSL_PKEY_PARAM_RSA_E, e) &&
        (params = OSSL_PARAM_BLD_to_param(b)) &&
        EVP_PKEY_fromdata_init(ctx) == 1 &&
        EVP_PKEY_fromdata(ctx, &key, EVP_PKEY_PUBLIC_KEY, params) == 1 &&
        EVP_DigestVerifyInit(md, &verify, EVP_sha256(), NULL, key) == 1 &&
        EVP_PKEY_CTX_set_rsa_padding(verify, RSA_PKCS1_PADDING) == 1 &&
        EVP_DigestVerify(md, signature, slen, message, len) == 1;
    EVP_MD_CTX_free(md);
    EVP_PKEY_free(key);
    EVP_PKEY_CTX_free(ctx);
    OSSL_PARAM_free(params);
    OSSL_PARAM_BLD_free(b);
    BN_free(e);
    BN_free(n);
    return ok;
}
