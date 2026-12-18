"""User-scoped cloud image settings. No credentials in project files."""
import ctypes
import json
import os
import re
import tempfile
from ctypes import wintypes as win
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
CONFIG = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "IM-Cloud" / "profiles.dat"


class ImageError(Exception):
    """User-readable error. Never include server bodies, signed URLs or keys."""


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    model: str
    sizes: tuple[str, ...]


RATIOS = ("auto", "1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16")
PROVIDERS = {
    "openai": Provider("OpenAI / 兼容 Images API", "https://api.openai.com/v1",
                       "gpt-image-1.5", ("auto", "1024x1024", "1536x1024", "1024x1536", "2K")),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta",
                       "gemini-3.1-flash-image", RATIOS),
    "openrouter": Provider("OpenRouter · Chat", "https://openrouter.ai/api/v1",
                           "google/gemini-3.1-flash-image", RATIOS),
}


def check_size(provider, size):
    if provider == "openai":
        if not re.fullmatch(r"auto|[1-4]K|[1-9]\d{2,3}x[1-9]\d{2,3}", size):
            raise ImageError("尺寸示例：auto、1024x1024、1536x1024。请按模型支持的尺寸填写。")
    elif size not in RATIOS:
        raise ImageError("请选择比例：" + "、".join(RATIOS))
    return size


def base_url(value):
    value = value.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise ImageError("接口地址格式有误。") from None
    local = host in ("localhost", "127.0.0.1", "::1")
    if (not host or parsed.scheme != "https" and not (local and parsed.scheme == "http")
            or parsed.username is not None or "?" in value or "#" in value
            or re.search(r"[\s\\\x00-\x1f]", value)):
        raise ImageError("请填 HTTPS 基础地址，不含账号、密钥或查询参数。")
    if value.endswith(("/images/generations", "/chat/completions", ":generateContent", "/models")):
        raise ImageError("请只填基础地址，例如 https://api.openai.com/v1，程序会自动拼接接口。")
    return value


def valid_model_id(value):
    return (isinstance(value, str) and ".." not in value
            and re.fullmatch(r"[A-Za-z0-9_.:/@+-]{1,180}", value) is not None)


@dataclass(frozen=True)
class Profile:
    provider: str
    url: str
    model: str
    key: str = field(repr=False)
    size: str = "auto"
    timeout: int = 180

    def validate(self):
        if self.provider not in PROVIDERS:
            raise ImageError("请选择服务商。")
        base_url(self.url)
        if not valid_model_id(self.model):
            raise ImageError("请填写有效的模型 ID。")
        if not re.fullmatch(r"[!-~]{1,4096}", self.key):
            raise ImageError("请填写有效的 API Key，不含空格或换行。")
        if not 10 <= self.timeout <= 900:
            raise ImageError("请求超时应在 10 到 900 秒之间。")
        check_size(self.provider, self.size)
        return self


class _Blob(ctypes.Structure):
    _fields_ = [("size", win.DWORD), ("data", ctypes.c_void_p)]


def _protect(data: bytes, *, decrypt=False) -> bytes:
    """DPAPI, current Windows user, no interactive credential prompt."""
    if os.name != "nt":
        raise ImageError("保存和读取配置需要 Windows 当前用户的 DPAPI。")
    buf = ctypes.create_string_buffer(data)
    src = _Blob(len(data), ctypes.addressof(buf))
    dst = _Blob()
    dll = ctypes.windll.crypt32
    fn = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ImageError("Windows 无法解密或保存配置，请使用原 Windows 账户。")
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def profiles():
    if not CONFIG.exists():
        return "openai", {}
    try:
        doc = json.loads(_protect(CONFIG.read_bytes(), decrypt=True))
        values = {k: Profile(**v).validate() for k, v in doc["profiles"].items()}
        active = doc["active"]
        if active not in PROVIDERS or any(k != v.provider for k, v in values.items()):
            raise ValueError
        return active, values
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ImageError("读取本地配置失败，请检查 " + str(CONFIG)) from None


def _write(active, values):
    data = {"active": active, "profiles": {k: asdict(v) for k, v in values.items()}}
    sealed = _protect(json.dumps(data).encode())
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(sealed)
    try:
        os.replace(temp, CONFIG)
    finally:
        temp.unlink(missing_ok=True)


def resolve_profile(profile: Profile, values):
    """Reuse a stored key only for the exact same provider and endpoint."""
    profile = replace(profile, url=base_url(profile.url))
    old = values.get(profile.provider)
    if not profile.key and old:
        if old.url != profile.url:
            raise ImageError("接口地址已变化，请重新输入对应的 API Key。")
        profile = replace(profile, key=old.key)
    return profile.validate()


def save(profile: Profile):
    _, values = profiles()
    values[profile.provider] = resolve_profile(profile, values)
    _write(profile.provider, values)


def forget(provider):
    active, values = profiles()
    values.pop(provider, None)
    _write(active, values)


def current():
    active, values = profiles()
    if active not in values:
        raise ImageError("请先双击启动工具，填写 API Key 并保存启用。")
    return values[active]


def status():
    active, values = profiles()
    p = values.get(active)
    return {"configured": bool(p), "provider": active, "model": p.model if p else None,
            "default_size": p.size if p else "auto", "size_examples": list(PROVIDERS[active].sizes),
            "output_dir": str(OUTPUT)}
