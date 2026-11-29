"""Temporary diagnostic: validate OCI credentials without printing secret values."""

import hashlib
import os
import re

import oci
from cryptography.hazmat.primitives import serialization

RETRY = oci.retry.NoneRetryStrategy()
REDACT = [
    (re.compile(r"ocid1\.[A-Za-z0-9._-]+"), "ocid1.***"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "x.x.x.x"),
    (re.compile(r"https?://\S+"), "[url]"),
]


def safe(text):
    for pattern, replacement in REDACT:
        text = pattern.sub(replacement, str(text))
    return text


def main():
    user = os.environ.get("OCI_USER_OCID", "").strip()
    tenancy = os.environ.get("OCI_TENANCY_OCID", "").strip()
    fingerprint = os.environ.get("OCI_FINGERPRINT", "").strip().lower()
    key = os.environ.get("OCI_PRIVATE_KEY", "").strip()
    passphrase = os.environ.get("OCI_KEY_PASSPHRASE", "").strip()
    region = os.environ.get("OCI_REGION", "").strip() or "ap-mumbai-1 (default)"

    print(f"Region used: {region}")
    print("user OCID format:", "OK" if re.fullmatch(r"ocid1\.user\.oc1\.\.[a-z0-9]+", user) else "BAD")
    print("tenancy OCID format:", "OK" if re.fullmatch(r"ocid1\.tenancy\.oc1\.\.[a-z0-9]+", tenancy) else "BAD")
    print("fingerprint format:", "OK" if re.fullmatch(r"(?:[0-9a-f]{2}:){15}[0-9a-f]{2}", fingerprint) else "BAD")
    print("private key is PEM:", "YES" if "PRIVATE KEY-----" in key else "NO")

    if "PRIVATE KEY-----" in key:
        try:
            loaded = serialization.load_pem_private_key(
                key.encode(), password=passphrase.encode() or None
            )
            der = loaded.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            digest = hashlib.md5(der).hexdigest()
            computed = ":".join(digest[i:i + 2] for i in range(0, 32, 2))
            print("key fingerprint vs secret:", "MATCH" if computed == fingerprint else "MISMATCH")
        except Exception as exc:
            print("private key parse:", type(exc).__name__, safe(exc))

    config = {
        "user": user,
        "tenancy": tenancy,
        "fingerprint": fingerprint,
        "key_content": key,
        "region": os.environ.get("OCI_REGION", "").strip() or "ap-mumbai-1",
    }
    if passphrase:
        config["pass_phrase"] = passphrase

    try:
        identity = oci.identity.IdentityClient(config, retry_strategy=RETRY)
        ads = identity.list_availability_domains(compartment_id=tenancy).data
        print("AUTH: OK, availability domains:", len(ads))
    except oci.exceptions.ServiceError as exc:
        print("AUTH: FAILED", "status:", exc.status, "code:", exc.code, "message:", safe(exc.message))
    except Exception as exc:
        print("AUTH: ERROR", type(exc).__name__, safe(exc))


if __name__ == "__main__":
    main()
