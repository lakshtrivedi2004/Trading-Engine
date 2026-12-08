"""Upload files to Google Cloud Storage, in a child process (btst/expiryrec.py runs it after the close, so
google-cloud-storage never sits in the expiry service's memory).

    python -m btst.gcsupload --bucket B --prefix expiry/NIFTY/2026-12-08 [--key sa.json] FILE...

Prints one JSON line: {file name: "gs://B/prefix/name"}. A file already there with the same size is not
sent again. The key: --key (a service-account JSON), else GOOGLE_APPLICATION_CREDENTIALS / the VM's default.
"""
import argparse
import json
import os
import sys


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--prefix", required=True)
    ap.add_argument("--key")
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    from google.cloud import storage
    if a.key:
        client = storage.Client.from_service_account_json(a.key)
    else:
        client = storage.Client()
    bucket = client.bucket(a.bucket)
    out = {}
    for path in a.files:
        name = os.path.basename(path)
        blob = bucket.blob(f"{a.prefix.strip('/')}/{name}")
        size = os.path.getsize(path)
        if blob.exists():
            blob.reload()
            if blob.size == size:
                out[name] = f"gs://{a.bucket}/{blob.name}"
                continue
        ctype = "application/gzip" if name.endswith(".gz") else "application/json"
        blob.upload_from_filename(path, content_type=ctype, timeout=600)
        out[name] = f"gs://{a.bucket}/{blob.name}"
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
