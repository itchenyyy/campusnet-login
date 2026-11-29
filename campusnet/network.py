from __future__ import annotations

import ipaddress
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin, urlparse, urlunparse

import requests

CREATE_NO_WINDOW = 0x08000000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
)

PROBES: tuple[tuple[str, str | None, int], ...] = (
    ("http://www.msftconnecttest.com/connecttest.txt", "Microsoft Connect Test", 1),
    ("http://captive.apple.com/hotspot-detect.html", "Success", 1),
    ("http://connectivitycheck.gstatic.com/generate_204", None, 2),
    ("http://detectportal.firefox.com/success.txt", "success", 1),
)

PORTAL_KEYWORDS = (
    "登录",
    "登陆",
    "认证",
    "上网",
    "校园网",
    "portal",
    "srun",
    "eportal",
    "captive",
    "username",
    "password",
    "学号",
    "运营商",
)


@dataclass
class ProbeResult:
    online: bool
    portal_url: str | None = None
    detail: str = ""
    checked_at: str = ""
    candidates: list[str] = field(default_factory=list)
    score: int = 0

    def as_dict(self) -> dict:
        return {
            "online": self.online,
            "portal_url": self.portal_url,
            "detail": self.detail,
            "checked_at": self.checked_at,
            "candidates": self.candidates,
        }


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _domain_ok(url: str) -> bool:
    try:
        host = urlparse(url).hostname
        return bool(host)
    except Exception:
        return False


def normalize_url(url: str) -> str:
    url = (url or "").strip().strip('"').strip("'")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return url


def safe_url(url: str) -> str:
    """日志里去掉 query / fragment，避免泄露 token 或账号。"""
    try:
        parsed = urlparse(url)
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
    except Exception:
        return url[:200]


def looks_like_portal(text: str, url: str = "") -> bool:
    if not text:
        return False
    sample = text[:200_000].lower()
    if "<form" in sample and ("password" in sample or "密码" in sample):
        return True
    hits = sum(1 for word in PORTAL_KEYWORDS if word.lower() in sample)
    if hits >= 2:
        return True
    lowered_url = url.lower()
    return any(token in lowered_url for token in ("portal", "srun", "eportal", "a79", "login"))


def _decode_body(response: requests.Response) -> str:
    raw = response.content[:300_000]
    candidates: list[str] = []
    encoding = (response.encoding or "").lower()
    if encoding and encoding not in {"iso-8859-1", "latin-1"}:
        candidates.append(encoding)
    match = re.search(rb"charset\s*=\s*[\"']?\s*([a-zA-Z0-9_\-]+)", raw[:4000], re.I)
    if match:
        candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates.extend(("utf-8", "gb18030"))
    seen: set[str] = set()
    for item in candidates:
        item = item.strip().lower()
        if not item or item in seen:
            continue
        seen.add(item)
        try:
            return raw.decode(item, errors="strict")[:300_000]
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")[:300_000]


def _session(verify: bool = True) -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.verify = verify
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
    )
    return session


def _probe_one(url: str, expected: str | None, weight: int) -> dict:
    started = time.perf_counter()
    result = {
        "url": url,
        "ok": False,
        "score": 0,
        "status": None,
        "location": "",
        "candidate": "",
        "error": "",
        "ms": 0,
    }
    session = _session()
    try:
        response = session.get(url, allow_redirects=False, timeout=(3, 5))
        result["status"] = response.status_code
        result["ms"] = int((time.perf_counter() - started) * 1000)
        location = response.headers.get("Location", "")
        if location:
            result["location"] = urljoin(url, location)
        body = _decode_body(response)
        if response.status_code == 204:
            result["ok"] = True
            result["score"] = weight + 1
        elif response.status_code in (301, 302, 303, 307, 308) and location:
            result["candidate"] = result["location"]
        elif response.status_code == 200:
            if expected is None:
                result["ok"] = True
                result["score"] = weight
            elif expected.lower() in body.lower() and len(body) < 5000:
                result["ok"] = True
                result["score"] = weight
            elif looks_like_portal(body, str(response.url)):
                result["candidate"] = str(response.url)
        else:
            # 非预期状态码也可能是网关拦截页。
            if looks_like_portal(body, str(response.url)):
                result["candidate"] = str(response.url)
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {str(exc)[:100]}"
        result["ms"] = int((time.perf_counter() - started) * 1000)
    finally:
        session.close()
    return result


def _probe_https() -> dict:
    """HTTPS 成功是最可靠的“真正联网”信号。"""
    for url in ("https://www.baidu.com/", "https://www.qq.com/"):
        started = time.perf_counter()
        session = _session()
        try:
            response = session.get(url, allow_redirects=True, timeout=(3, 6))
            if response.status_code == 200 and len(response.content) > 500:
                return {"ok": True, "url": url, "ms": int((time.perf_counter() - started) * 1000)}
        except Exception:
            pass
        finally:
            session.close()
    return {"ok": False, "url": "", "ms": 0}


def check_online(timeout: float | None = None) -> ProbeResult:
    """并行探测，返回是否已联网以及发现的认证页。"""
    del timeout  # 每个请求已有独立超时，保留参数便于测试替换
    results: list[dict] = []
    https_result = {"ok": False, "url": "", "ms": 0}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(_probe_one, url, expected, weight)
            for url, expected, weight in PROBES
        ]
        https_future = pool.submit(_probe_https)
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception:
                pass
        try:
            https_result = https_future.result()
        except Exception:
            pass

    score = sum(int(item.get("score", 0)) for item in results)
    candidates: list[str] = []
    for item in results:
        candidate = item.get("candidate") or ""
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    # 优先保留更像认证页的地址
    candidates.sort(
        key=lambda item: (
            any(token in item.lower() for token in ("portal", "srun", "eportal", "a79", "login")),
            len(item),
        ),
        reverse=True,
    )
    online = bool(https_result.get("ok"))
    if not online:
        # 没有 HTTPS 成功时，至少两个 HTTP 探针成功，且没有被网关劫持。
        online = score >= 2 and (not candidates or score >= 3)

    bits = []
    for item in results:
        if item.get("ok"):
            bits.append(f"{urlparse(item['url']).hostname}=OK")
        elif item.get("candidate"):
            bits.append(f"{urlparse(item['url']).hostname}=拦截")
        else:
            bits.append(f"{urlparse(item['url']).hostname}=失败")
    if https_result.get("ok"):
        bits.append("HTTPS=OK")
    detail = "，".join(bits)
    return ProbeResult(
        online=online,
        portal_url=candidates[0] if candidates else None,
        detail=detail,
        checked_at=_now_text(),
        candidates=candidates,
        score=score,
    )


def _decode_ipconfig(raw: bytes) -> str:
    for encoding in ("utf-8", "gbk", "mbcs"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def get_default_gateways() -> list[str]:
    try:
        completed = subprocess.run(
            ["ipconfig"],
            capture_output=True,
            timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        return []
    text = _decode_ipconfig(completed.stdout or b"")
    gateways: list[str] = []
    pattern = re.compile(
        r"(?:默认网关|Default Gateway)[^\n:]*:\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})",
        re.I,
    )
    for match in pattern.finditer(text):
        value = match.group(1)
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            continue
        if ip.is_loopback or str(ip) == "0.0.0.0":
            continue
        if value not in gateways:
            gateways.append(value)
    return gateways


def _probe_portal_page(url: str, timeout: float = 3.0) -> str | None:
    # 校园门户常用自签证书；这里只读取登录页，不提交凭据。
    session = _session(verify=False)
    try:
        response = session.get(url, allow_redirects=True, timeout=(1.5, timeout))
        body = _decode_body(response)
        if looks_like_portal(body, str(response.url)):
            return str(response.url)
    except Exception:
        return None
    finally:
        session.close()
    return None


def detect_portal(configured_url: str = "", allow_guess: bool = True) -> ProbeResult:
    """先做连通性探测；未联网时尝试网关和常见认证页。"""
    configured = normalize_url(configured_url)
    result = check_online()
    if result.online:
        if not result.portal_url and configured:
            result.portal_url = configured
        result.detail = "当前已联网"
        return result

    if configured:
        result.portal_url = configured
        result.detail = "使用已填写的认证页地址"
        return result

    if result.portal_url:
        result.detail = "从网络拦截页发现认证地址"
        return result

    if allow_guess:
        for gateway in get_default_gateways()[:3]:
            for path in ("/", "/a79.htm"):
                found = _probe_portal_page(f"http://{gateway}{path}", timeout=2.0)
                if found:
                    result.portal_url = found
                    result.detail = f"从网关 {gateway} 发现认证页"
                    return result

        guesses = (
            "http://10.0.0.55/",
            "http://10.0.0.55/a79.htm",
            "http://172.16.0.1/",
            "http://172.16.0.1/srun_portal_pc?ac_id=1&theme=pro",
            "http://192.168.1.1/",
        )
        for url in guesses:
            found = _probe_portal_page(url, timeout=1.5)
            if found:
                result.portal_url = found
                result.detail = "通过常见地址发现认证页"
                return result

    result.detail = result.detail or "未发现认证页"
    return result


def fetch_page_title(url: str) -> str:
    session = _session()
    try:
        response = session.get(url, allow_redirects=True, timeout=(2, 6))
        body = _decode_body(response)
        match = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
        if match:
            return re.sub(r"\s+", " ", match.group(1)).strip()[:80]
    except Exception:
        pass
    finally:
        session.close()
    return ""


__all__ = [
    "ProbeResult",
    "check_online",
    "detect_portal",
    "fetch_page_title",
    "get_default_gateways",
    "looks_like_portal",
    "normalize_url",
    "safe_url",
]
