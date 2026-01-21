#!/usr/bin/env python3
"""
Probe common RTSP paths on a camera/NVR to discover the correct URL.

This script performs an RTSP DESCRIBE and supports Digest authentication.
It does NOT decode video; it just checks whether the server returns 200 + SDP.

Usage examples:
  export RTSP_PASSWORD='...'
  python3 probe_rtsp_paths.py --host 10.1.0.11 --username timelapse

  python3 probe_rtsp_paths.py --host 10.1.0.11 --username timelapse --port 554 \
    --extra-path /live --extra-path /stream1
"""

from __future__ import annotations

import argparse
import hashlib
import os
import random
import re
import socket
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


DEFAULT_PATHS = [
    "/live",
    "/live1",
    "/live0",
    "/stream",
    "/stream1",
    "/stream2",
    "/h264",
    "/h265",
    "/video",
    "/video1",
    "/Media/video1",
    "/MediaInput/h264",
    "/Streaming/Channels/101",  # common Hikvision main stream
    "/Streaming/Channels/102",  # common Hikvision sub stream
    "/cam/realmonitor?channel=1&subtype=0",  # common Dahua main stream
    "/cam/realmonitor?channel=1&subtype=1",  # common Dahua sub stream
]


@dataclass(frozen=True)
class RtspResponse:
    status_code: int
    status_line: str
    headers: Dict[str, str]
    body: bytes


def _md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _parse_headers(header_bytes: bytes) -> Tuple[str, Dict[str, str]]:
    text = header_bytes.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    status_line = lines[0].strip()
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    return status_line, headers


def _recv_until(sock: socket.socket, marker: bytes, max_bytes: int = 2_000_000) -> bytes:
    buf = bytearray()
    while marker not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > max_bytes:
            break
    return bytes(buf)


def _read_response(sock: socket.socket) -> RtspResponse:
    raw = _recv_until(sock, b"\r\n\r\n")
    if b"\r\n\r\n" not in raw:
        raise RuntimeError("incomplete RTSP response headers")
    header_part, rest = raw.split(b"\r\n\r\n", 1)
    status_line, headers = _parse_headers(header_part)

    m = re.match(r"RTSP/\d+\.\d+\s+(\d+)", status_line)
    if not m:
        raise RuntimeError(f"unexpected RTSP status line: {status_line!r}")
    code = int(m.group(1))

    content_length = 0
    if "content-length" in headers:
        try:
            content_length = int(headers["content-length"])
        except Exception:
            content_length = 0

    body = rest
    while len(body) < content_length:
        chunk = sock.recv(4096)
        if not chunk:
            break
        body += chunk

    if content_length and len(body) > content_length:
        body = body[:content_length]

    return RtspResponse(status_code=code, status_line=status_line, headers=headers, body=body)


def _parse_www_authenticate(value: str) -> Dict[str, str]:
    # Example:
    # Digest realm="IP Camera", nonce="abcd", qop="auth", opaque="xyz"
    value = value.strip()
    if value.lower().startswith("digest "):
        value = value[7:]
    parts = re.split(r',\s*', value)
    out: Dict[str, str] = {}
    for p in parts:
        if "=" not in p:
            continue
        k, v = p.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            v = v[1:-1]
        out[k] = v
    return out


def _build_digest_auth(
    *,
    username: str,
    password: str,
    realm: str,
    nonce: str,
    method: str,
    uri: str,
    qop: Optional[str],
    opaque: Optional[str],
    algorithm: Optional[str],
) -> str:
    alg = (algorithm or "MD5").upper()
    if alg not in {"MD5"}:
        # keep it simple; most cameras use MD5
        raise RuntimeError(f"unsupported digest algorithm: {alg}")

    ha1 = _md5_hex(f"{username}:{realm}:{password}")
    ha2 = _md5_hex(f"{method}:{uri}")

    cnonce = _md5_hex(str(random.random()))[:16]
    nc = "00000001"

    if qop:
        # choose auth if multiple options are present
        qop_choice = "auth"
        if "," in qop:
            qops = [x.strip() for x in qop.split(",") if x.strip()]
            if "auth" in qops:
                qop_choice = "auth"
            else:
                qop_choice = qops[0]
        else:
            qop_choice = qop.strip()
        response = _md5_hex(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop_choice}:{ha2}")
    else:
        qop_choice = None
        response = _md5_hex(f"{ha1}:{nonce}:{ha2}")

    fields = [
        f'username="{username}"',
        f'realm="{realm}"',
        f'nonce="{nonce}"',
        f'uri="{uri}"',
        f'response="{response}"',
    ]
    if opaque:
        fields.append(f'opaque="{opaque}"')
    if qop_choice:
        fields.append(f"qop={qop_choice}")
        fields.append(f"nc={nc}")
        fields.append(f'cnonce="{cnonce}"')
    if algorithm:
        fields.append(f"algorithm={algorithm}")

    return "Digest " + ", ".join(fields)


def _send_describe(
    *,
    host: str,
    port: int,
    path: str,
    username: str,
    password: str,
    timeout_seconds: float,
) -> RtspResponse:
    if not path.startswith("/"):
        path = "/" + path
    url = f"rtsp://{host}:{port}{path}"

    cseq = 1
    with socket.create_connection((host, port), timeout=timeout_seconds) as sock:
        sock.settimeout(timeout_seconds)

        def send(req: str) -> None:
            sock.sendall(req.encode("utf-8"))

        # 1) DESCRIBE without auth (many servers respond with 401 + WWW-Authenticate)
        req1 = (
            f"DESCRIBE {url} RTSP/1.0\r\n"
            f"CSeq: {cseq}\r\n"
            "Accept: application/sdp\r\n"
            "\r\n"
        )
        send(req1)
        resp1 = _read_response(sock)

        if resp1.status_code != 401:
            return resp1

        www = resp1.headers.get("www-authenticate", "")
        if "digest" not in www.lower():
            return resp1

    # New connection for authenticated request (some servers don't like reusing)
    cseq = 1
    with socket.create_connection((host, port), timeout=timeout_seconds) as sock2:
        sock2.settimeout(timeout_seconds)
        req_url = f"rtsp://{host}:{port}{path}"

        # Get challenge
        req_ch = (
            f"DESCRIBE {req_url} RTSP/1.0\r\n"
            f"CSeq: {cseq}\r\n"
            "Accept: application/sdp\r\n"
            "\r\n"
        )
        sock2.sendall(req_ch.encode("utf-8"))
        ch = _read_response(sock2)
        if ch.status_code != 401:
            return ch

        www = ch.headers.get("www-authenticate", "")
        params = _parse_www_authenticate(www)
        realm = params.get("realm", "")
        nonce = params.get("nonce", "")
        if not realm or not nonce:
            return ch

        auth = _build_digest_auth(
            username=username,
            password=password,
            realm=realm,
            nonce=nonce,
            method="DESCRIBE",
            uri=req_url,
            qop=params.get("qop"),
            opaque=params.get("opaque"),
            algorithm=params.get("algorithm"),
        )

        cseq += 1
        req2 = (
            f"DESCRIBE {req_url} RTSP/1.0\r\n"
            f"CSeq: {cseq}\r\n"
            "Accept: application/sdp\r\n"
            f"Authorization: {auth}\r\n"
            "\r\n"
        )
        sock2.sendall(req2.encode("utf-8"))
        return _read_response(sock2)


def main() -> int:
    ap = argparse.ArgumentParser(description="Probe common RTSP paths to find a working stream URL.")
    ap.add_argument("--host", required=True, help="Camera/NVR IP or hostname (e.g. 10.1.0.11)")
    ap.add_argument("--port", type=int, default=554, help="RTSP port (default: 554)")
    ap.add_argument("--username", required=True, help="RTSP username")
    ap.add_argument(
        "--password",
        default="",
        help="RTSP password (optional; prefer RTSP_PASSWORD env var)",
    )
    ap.add_argument(
        "--timeout-seconds",
        type=float,
        default=5.0,
        help="Socket timeout per attempt",
    )
    ap.add_argument(
        "--extra-path",
        action="append",
        default=[],
        help="Add additional candidate path to try (repeatable)",
    )
    args = ap.parse_args()

    password = args.password or os.environ.get("RTSP_PASSWORD", "")
    if not password:
        print("Provide --password or set RTSP_PASSWORD environment variable.", file=sys.stderr)
        return 2

    candidates = list(dict.fromkeys(DEFAULT_PATHS + list(args.extra_path)))

    print(f"Probing {args.host}:{args.port} with {len(candidates)} candidate paths...")
    for path in candidates:
        try:
            resp = _send_describe(
                host=args.host,
                port=args.port,
                path=path,
                username=args.username,
                password=password,
                timeout_seconds=args.timeout_seconds,
            )
            code = resp.status_code
            ok_sdp = (code == 200) and (b"v=0" in resp.body or b"m=video" in resp.body)
            if ok_sdp:
                print(f"FOUND: rtsp://{args.host}:{args.port}{path}")
                return 0

            # Useful diagnostics without dumping secrets
            hint = ""
            if code == 401:
                hint = " (auth failed?)"
            elif code == 404:
                hint = " (not found)"
            print(f"NO  : {path} -> {code}{hint}")
        except Exception as e:
            print(f"ERR : {path} -> {e}", file=sys.stderr)

    print("No working RTSP path found in the candidate list.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

