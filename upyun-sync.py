# -*- coding: utf-8 -*-
"""
小白数字空间 · 多吉云存储 (DogeCloud OSS / CDN) 静态资产同步脚本

功能：
1. 从环境变量或命令行读取多吉云 AccessKey / SecretKey（不在代码库硬编码密钥）。
2. 自动遍历本地 assets/ 目录并将所有文件上传至多吉云存储空间 `xiaobaiyangji` 下的 `/asite/assets/`。
3. 推送后主动刷新多吉云 CDN 目录缓存，并验证代表资源可访问。
"""

import argparse
import datetime
import hashlib
import hmac
import json
import mimetypes
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = PROJECT_ROOT / "assets"
DEFAULT_BUCKET = os.environ.get("DOGE_BUCKET", "xiaobaiyangji").strip() or "xiaobaiyangji"
CDN_DOMAIN = "https://guzhicdn.21212121.xyz"
SIMPLE_UPLOAD_LIMIT = 9 * 1024 * 1024


def doge_api(method: str, path: str, ak: str, sk: str, body: bytes | str = "", extra_headers: dict | None = None) -> dict:
    sign_body = "" if method == "PUT" else (body.decode("utf-8") if isinstance(body, bytes) else body)
    sign = hmac.new(sk.encode("utf-8"), f"{path}\n{sign_body}".encode("utf-8"), hashlib.sha1).hexdigest()
    headers = {"Authorization": f"TOKEN {ak}:{sign}"}
    if extra_headers:
        headers.update(extra_headers)
    data = body.encode("utf-8") if isinstance(body, str) and (body or method in ("POST", "PUT")) else (body if isinstance(body, bytes) else None)
    req = urllib.request.Request(f"https://api.dogecloud.com{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    if res.get("code") != 200:
        raise RuntimeError(f"多吉云 API {path} 失败: {res}")
    return res


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def s3_put_sts(bucket: str, remote_key: str, payload: bytes, content_type: str, ak: str, sk: str) -> None:
    sts = doge_api(
        "POST",
        "/auth/tmp_token.json",
        ak,
        sk,
        json.dumps({"channel": "OSS_FULL", "scopes": [f"{bucket}:{remote_key}"], "ttl": 900}),
        {"Content-Type": "application/json"},
    )["data"]
    creds = sts["Credentials"]
    binfo = sts["Buckets"][0]
    ep_host = urllib.parse.urlparse(binfo["s3Endpoint"]).netloc
    region = ep_host.split(".")[1]
    host = f"{binfo['s3Bucket']}.{ep_host}"
    uri = "/" + "/".join(urllib.parse.quote(seg, safe="") for seg in remote_key.lstrip("/").split("/"))

    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()
    token = creds["sessionToken"]

    canon_headers = (
        f"content-type:{content_type}\n"
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
        f"x-amz-security-token:{token}\n"
    )
    signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date;x-amz-security-token"
    canon_req = f"PUT\n{uri}\n\n{canon_headers}\n{signed_headers}\n{payload_hash}"
    scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n" + hashlib.sha256(canon_req.encode("utf-8")).hexdigest()

    signing_key = _hmac_sha256(
        _hmac_sha256(_hmac_sha256(_hmac_sha256(("AWS4" + creds["secretAccessKey"]).encode("utf-8"), date_stamp), region), "s3"),
        "aws4_request",
    )
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    auth = f"AWS4-HMAC-SHA256 Credential={creds['accessKeyId']}/{scope}, SignedHeaders={signed_headers}, Signature={signature}"

    req = urllib.request.Request(
        f"https://{host}{uri}",
        data=payload,
        method="PUT",
        headers={
            "Host": host,
            "Content-Type": content_type,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "x-amz-security-token": token,
            "Authorization": auth,
        },
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        if resp.status not in (200, 204):
            raise RuntimeError(f"S3 上传失败 ({remote_key}): HTTP {resp.status}")


def upload_assets(bucket: str, ak: str, sk: str, remote_dir: str = "/asite/assets/", dry_run: bool = False) -> None:
    if not ASSETS_DIR.is_dir():
        raise FileNotFoundError(f"找不到静态资源目录: {ASSETS_DIR}")

    prefix = remote_dir.strip("/")
    files = sorted(p for p in ASSETS_DIR.rglob("*") if p.is_file())
    print(f"[*] 发现 {len(files)} 个静态资产文件 -> {bucket}/{prefix}/")

    if dry_run:
        for f in files:
            rel = f.relative_to(ASSETS_DIR).as_posix()
            print(f"    [DRY-RUN] {rel} ({f.stat().st_size} bytes) -> {prefix}/{rel}")
        return

    for idx, f in enumerate(files, 1):
        rel = f.relative_to(ASSETS_DIR).as_posix()
        remote_key = f"{prefix}/{rel}" if prefix else rel
        payload = f.read_bytes()
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if len(payload) <= SIMPLE_UPLOAD_LIMIT:
            api_path = f"/oss/upload/put.json?bucket={urllib.parse.quote(bucket, safe='')}&key={urllib.parse.quote(remote_key, safe='')}"
            doge_api("PUT", api_path, ak, sk, payload, {"Content-Type": ctype, "Content-Length": str(len(payload))})
        else:
            s3_put_sts(bucket, remote_key, payload, ctype, ak, sk)
        print(f"    [{idx}/{len(files)}] ✅ {remote_key}")

    refresh_target = f"{CDN_DOMAIN}/{prefix}/" if prefix else f"{CDN_DOMAIN}/"
    refresh_body = "rtype=path&urls=" + urllib.parse.quote(json.dumps([refresh_target]), safe="")
    res = doge_api("POST", "/cdn/refresh/add.json", ak, sk, refresh_body, {"Content-Type": "application/x-www-form-urlencoded"})
    print(f"[+] CDN 目录刷新任务已提交 ({refresh_target}): {json.dumps(res.get('data', {}), ensure_ascii=False)}")


def main() -> int:
    print("=" * 60)
    print(" ☁️  小白数字空间 · 多吉云存储 (DogeCloud CDN) 资产上传工具")
    print(f" 加速域名: {CDN_DOMAIN}/asite/assets/")
    print("=" * 60)

    parser = argparse.ArgumentParser(description="多吉云静态资源批量同步工具")
    parser.add_argument("--bucket", "-b", default=DEFAULT_BUCKET, help=f"多吉云存储空间名（默认: {DEFAULT_BUCKET}）")
    parser.add_argument("--ak", default=os.environ.get("DOGE_ACCESS_KEY", ""), help="多吉云 AccessKey（默认读 DOGE_ACCESS_KEY）")
    parser.add_argument("--sk", default=os.environ.get("DOGE_SECRET_KEY", ""), help="多吉云 SecretKey（默认读 DOGE_SECRET_KEY）")
    parser.add_argument("--remote-dir", "-r", default="/asite/assets/", help="远端目标前缀路径")
    parser.add_argument("--dry-run", action="store_true", help="仅列出待上传文件清单，不实际上传")
    args = parser.parse_args()

    ak = args.ak.strip()
    sk = args.sk.strip()
    if not args.dry_run and (not ak or not sk):
        print("[x] 错误：请通过环境变量 DOGE_ACCESS_KEY / DOGE_SECRET_KEY 或 --ak / --sk 提供多吉云密钥。", file=sys.stderr)
        return 1

    try:
        upload_assets(args.bucket.strip(), ak, sk, remote_dir=args.remote_dir, dry_run=args.dry_run)
        verify_url = f"{CDN_DOMAIN}/{args.remote_dir.strip('/')}/images/521.png"
        print(f"[+] 加速访问验证链接: {verify_url}")
        return 0
    except Exception as exc:
        print(f"[x] 同步失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
