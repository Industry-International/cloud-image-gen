"""Image API adapters and verified local output. A generation is never retried."""
import base64
import binascii
import ipaddress
import json
import logging
import socket
import uuid
from datetime import datetime
from io import BytesIO
from urllib.parse import quote, urlsplit

import httpx
from PIL import Image

import settings
from settings import ImageError, Profile, check_size

# Do not log temporary signed download URLs to the agent's stderr.
logging.getLogger("httpx").setLevel(logging.WARNING)
MAX_IMAGE = 32 * 1024 * 1024


def request_for(p: Profile, prompt: str, size: str):
    if p.provider == "gemini":
        model = quote(p.model.removeprefix("models/"), safe="")
        url = f"{p.url}/models/{model}:generateContent"
        config = {"responseModalities": ["TEXT", "IMAGE"]}
        if size != "auto":
            config["imageConfig"] = {"aspectRatio": size}
        payload = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": config}
        return url, {"x-goog-api-key": p.key}, payload
    headers = {"Authorization": "Bearer " + p.key}
    if p.provider == "openrouter":
        payload = {"model": p.model, "messages": [{"role": "user", "content": prompt}],
                   "modalities": ["image", "text"]}
        if size != "auto":
            payload["image_config"] = {"aspect_ratio": size}
        return p.url + "/chat/completions", headers, payload
    payload = {"model": p.model, "prompt": prompt}
    if size != "auto":
        payload["size"] = size
    return p.url + "/images/generations", headers, payload


def _read(response, limit):
    buf = bytearray()
    for chunk in response.iter_bytes(65536):
        buf.extend(chunk)
        if len(buf) > limit:
            raise ImageError("云端响应过大，请选择较小的尺寸。")
    return bytes(buf)


def _download(url, timeout):
    # Use a separate client: never forward provider credentials or cookies to a CDN.
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or parsed.username is not None
                or parsed.port not in (None, 443) or "\\" in url):
            raise ValueError
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError
    except (ValueError, OSError, UnicodeError):
        raise ImageError("返回的图片链接不是可访问的公网 HTTPS 地址。") from None
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=False) as response:
            if response.status_code != 200:
                raise ImageError(f"云端已返回链接，但下载图片失败（HTTP {response.status_code}）。")
            return _read(response, MAX_IMAGE)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ImageError("云端已返回链接，但下载图片时网络异常。") from None


def _extract(doc, p):
    content = url = None
    try:
        if p.provider == "openai":
            item = doc["data"][0]
            content, url = item.get("b64_json"), item.get("url")
        elif p.provider == "gemini":
            for candidate in doc["candidates"]:
                for part in candidate.get("content", {}).get("parts", []):
                    blob = part.get("inlineData") or part.get("inline_data")
                    if blob and not part.get("thought"):
                        content = blob["data"]
                        break
                if content:
                    break
        else:
            url = doc["choices"][0]["message"]["images"][0]["image_url"]["url"]
    except (KeyError, TypeError, IndexError, AttributeError):
        raise ImageError("响应里没有图片，请检查模型、接口类型和服务商生成记录。") from None
    if not content and isinstance(url, str):
        if not url.startswith("data:"):
            return _download(url, p.timeout)
        content = url
    if not isinstance(content, str) or not content:
        raise ImageError("模型未返回图片，请检查提示词与模型是否支持生图。")
    if content.startswith("data:image/"):
        content = content.partition(";base64,")[2]
    try:
        return base64.b64decode("".join(content.split()), validate=True)
    except (binascii.Error, ValueError):
        raise ImageError("服务商返回的 Base64 图片数据有误。") from None


def _save(raw):
    if len(raw) > MAX_IMAGE:
        raise ImageError("图片超过 32 MiB。")
    try:
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
            w, h = image.size
            if w * h > 32_000_000:
                raise ImageError("图片像素过多，请降低生成尺寸。")
            image.load()
            ext = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[image.format]
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise ImageError("返回文件损坏或格式不支持，请使用 PNG、JPEG 或 WebP。") from None
    name = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:12]}.{ext}"
    dest = settings.OUTPUT / name
    try:
        dest.parent.mkdir(exist_ok=True, parents=True)
        with dest.open("xb") as f:
            f.write(raw)
    except OSError:
        raise ImageError("图片已生成，但本机保存失败。请检查输出目录权限和磁盘空间。") from None
    return {"path": str(dest), "width": w, "height": h, "format": ext}


def generate(prompt: str, size: str | None = None):
    p = settings.current()
    prompt = prompt.strip()
    if not 1 <= len(prompt) <= 32000:
        raise ImageError("请输入 1 到 32000 个字符的提示词。")
    size = check_size(p.provider, size if size is not None else p.size)
    url, headers, payload = request_for(p, prompt, size)
    try:
        with httpx.stream("POST", url, headers=headers, json=payload,
                          timeout=p.timeout, follow_redirects=False) as response:
            code = response.status_code
            if code != 200:
                hint = {400: "检查模型、尺寸和提示词", 401: "检查 API Key",
                        402: "检查账户余额", 403: "检查模型权限与服务区域",
                        404: "检查基础地址和模型 ID", 429: "检查额度或频率限制"}
                raise ImageError(f"生图请求失败（HTTP {code}）：{hint.get(code, '请查看服务商记录')}。")
            data = _read(response, 2 * MAX_IMAGE)
        doc = json.loads(data)
    except httpx.TimeoutException:
        raise ImageError("请求超时。任务可能已计费，请核对云端记录后再决定是否重试。") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ImageError("连接云端失败，请检查网络、代理和基础地址。") from None
    except ValueError:
        raise ImageError("服务商未返回 JSON，请检查基础地址。") from None
    result = _save(_extract(doc, p))
    return {"ok": True, "provider": p.provider, "model": p.model, **result}
