"""OAuth registration settings, binding and public metadata without network I/O."""
import hashlib
import ipaddress
import json
import math
from urllib.parse import unquote, urlsplit

from ..core.errors import GatewayError

MAX_BYTES = 65536
CLIENT_METADATA_PATH = "/oauth/client-metadata.json"
DEFAULT_CALLBACK_PATH = "/api/v1/oauth/callback"
CALLBACK_PATHS = (DEFAULT_CALLBACK_PATH, "/callback")
TOKEN_FIELDS = {"access_token", "refresh_token", "expires_at", "expires_in", "granted_scope", "id_token", "token_type"}


def local_host(host):
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


def oauth_url(value, *, public=False):
    if not isinstance(value, str):
        raise TypeError("OAuth URL must be a string")
    if any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        raise ValueError("OAuth URL cannot contain whitespace, control characters or backslashes")
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.fragment or parsed.scheme not in {"https", "http"}):
        raise ValueError("OAuth URL must be an absolute HTTP(S) URL without credentials or fragment")
    _ = parsed.port
    loopback = parsed.hostname.lower() == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        pass
    if parsed.scheme != "https" and not loopback:
        raise ValueError("OAuth requires HTTPS, except for local loopback addresses")
    if public and (parsed.scheme != "https" or local_host(parsed.hostname) or "." not in parsed.hostname):
        raise ValueError("CIMD requires a stable, publicly reachable HTTPS PUBLIC_URL")
    return parsed


def callback_path(auth):
    path = auth.get("callback_path", DEFAULT_CALLBACK_PATH)
    if not isinstance(path, str) or path not in CALLBACK_PATHS:
        raise ValueError("OAuth callback_path must be /api/v1/oauth/callback or /callback")
    return path


def callback_uri(public_url, auth=None):
    """Build a same-origin callback using the explicitly configured handler path."""
    try:
        path = callback_path(auth or {})
    except ValueError as exc:
        raise GatewayError("oauth_configuration_required", str(exc)) from None
    return public_url.rstrip("/") + path


def client_metadata(public_url):
    try:
        parsed = oauth_url(public_url, public=True)
        if parsed.query:
            raise ValueError("PUBLIC_URL cannot contain a query")
    except (ValueError, TypeError) as exc:
        raise GatewayError("oauth_configuration_required", str(exc)) from None
    identity = public_url.rstrip("/") + CLIENT_METADATA_PATH
    return {"client_id": identity, "client_name": "MCP Manager Gateway",
            "redirect_uris": [callback_uri(public_url, {"callback_path": path}) for path in CALLBACK_PATHS],
            "application_type": "web", "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}


REGISTRATION_MODES = {"pre_registration", "prefer_cimd_fallback_dcr", "cimd_only", "dcr_only"}


def registration_policy(auth):
    """Interpret legacy records without silently enabling DCR for old automatic clients."""
    mode = auth.get("auth_mode")
    if mode == "manual":
        return "pre_registration"
    if mode == "auto":
        return "prefer_cimd_fallback_dcr" if auth.get("allow_dcr") is True else "cimd_only"
    if mode == "dcr":
        return "dcr_only"
    if mode is None:
        # Historical endpoint/token-only OAuth was pre-registered.
        return "pre_registration"
    return mode


def normalize_registration(auth):
    """Canonicalize explicit settings on save; keep historical token-only records valid."""
    value = {key: item for key, item in auth.items()
             if not key.startswith("cimd_verified") and key != "cimd_verification_error"}
    if value.get("auth_mode") is not None:
        value["auth_mode"] = registration_policy(value)
        value.pop("allow_dcr", None)
        if allows_dcr(value):
            value.setdefault("client_name", "Codex")
    return value


def allows_dcr(auth):
    return registration_policy(auth) in {"prefer_cimd_fallback_dcr", "dcr_only"}


def configuration_fingerprint(auth):
    value = {key: item for key, item in auth.items() if key not in TOKEN_FIELDS}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def registration_fingerprint(auth, resource, redirect_uri):
    # CredentialStore removes config_isolation from the sealed auth_config.
    base = comparable_settings(auth)
    return configuration_fingerprint({"auth": base, "resource": resource, "redirect_uri": redirect_uri})


def registration_matches(registration, auth, resource, redirect_uri):
    """Accept equivalent old DCR bindings while still checking resource and callback."""
    expected = registration_fingerprint(auth, resource, redirect_uri)
    if registration.get("config_fingerprint") == expected:
        return True
    if registration_policy(auth) == "dcr_only" and registration.get("mode") == "dcr":
        # Old forced DCR records used the auto+allow_dcr representation in fingerprints.
        legacy = auth | {"auth_mode": "auto", "allow_dcr": True}
        return registration.get("config_fingerprint") == registration_fingerprint(legacy, resource, redirect_uri)
    return False


class MetadataError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def metadata_url(url):
    if not isinstance(url, str) or len(url) > 4096:
        raise MetadataError("invalid_url", "元数据 URL 格式不正确或过长")
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https":
            raise MetadataError("not_https", "客户端元数据 URL 必须使用 HTTPS")
        if not parsed.path:
            raise MetadataError("no_path", "元数据 URL 必须包含路径，例如 /mmg.json")
        oauth_url(url)
        if "#" in url or any(part in {".", ".."} for part in unquote(parsed.path).split("/")):
            raise ValueError()
        host = parsed.hostname.lower()
        if host == "localhost" or host.endswith(".localhost"):
            raise MetadataError("unsafe_address", "元数据必须托管在公网 HTTPS 地址")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise MetadataError("unsafe_address", "元数据地址不能指向回环、内网或链路本地网络")
        return parsed
    except MetadataError:
        raise
    except (ValueError, TypeError, AttributeError):
        raise MetadataError("invalid_url", "元数据 URL 不能包含凭据、fragment、点路径或非法字符") from None


def validate_cimd_metadata(value, url, redirect_uri):
    metadata_url(url)
    if not isinstance(value, dict):
        raise MetadataError("invalid_metadata", "元数据必须是 JSON 对象")
    # Never accept shared secrets, tokens or private key material in a public document.
    forbidden = {"client_secret", "client_secret_expires_at", "access_token", "refresh_token",
                 "id_token", "registration_access_token", "private_key",
                 "d", "p", "q", "dp", "dq", "qi", "oth", "k"}
    def inspect(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if key.lower() in forbidden:
                    raise MetadataError("sensitive_metadata", "公开元数据不能包含 Secret、Token 或私钥")
                inspect(child)
        elif isinstance(item, list):
            for child in item:
                inspect(child)
        elif isinstance(item, float) and not math.isfinite(item):
            raise MetadataError("invalid_metadata", "元数据数值必须为有限 JSON 数字")
    inspect(value)
    if value.get("client_id") != url:
        raise MetadataError("client_id_mismatch", "文档内 client_id 必须与托管 URL 逐字符一致")
    if not isinstance(value.get("client_name"), str) or not value["client_name"].strip():
        raise MetadataError("invalid_metadata", "元数据必须包含非空 client_name")
    redirects = value.get("redirect_uris")
    if not isinstance(redirects, list) or not redirects or len(redirects) > 100:
        raise MetadataError("invalid_redirect_uris", "redirect_uris 必须是非空回调地址数组")
    try:
        for uri in redirects:
            oauth_url(uri)
    except (TypeError, ValueError):
        raise MetadataError("invalid_redirect_uris", "回调必须为合法 HTTPS URL；HTTP 仅允许回环地址") from None
    if redirect_uri not in redirects:
        raise MetadataError("redirect_uri_mismatch",
            "文档未包含 MMG 实际使用的完整回调地址；主机、端口、协议和路径必须一致")
    if value.get("token_endpoint_auth_method", "none") != "none":
        raise MetadataError("unsupported_auth_method", "当前 MMG 的 CIMD 仅支持 none + PKCE")
    for key, required in (("grant_types", "authorization_code"), ("response_types", "code")):
        if key in value and (not isinstance(value[key], list) or required not in value[key]
                             or not all(isinstance(x, str) for x in value[key])):
            raise MetadataError("invalid_metadata", key + " 与授权码流程不兼容")
    for key in ("client_uri", "logo_uri"):
        if key in value:
            try:
                oauth_url(value[key])
            except (TypeError, ValueError):
                raise MetadataError("invalid_metadata", key + " 必须为合法 HTTP(S) URL") from None
    return value


def validate_oauth(auth, transport):
    callback_path(auth)
    mode = auth.get("auth_mode")
    if mode is None:
        # Preserve historical token-only / manually configured OAuth records.
        for key in ("authorization_url", "token_url"):
            value = auth.get(key, "")
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("OAuth " + key + " must be an HTTP(S) URL without credentials")
        return
    mode = registration_policy(auth)
    if isinstance(mode, str) and mode in {"prefer_cimd_fallback_dcr", "cimd_only"}:
        source = auth.get("cimd_metadata_source", "mmg")
        if not isinstance(source, str) or source not in {"mmg", "external"}:
            raise ValueError("CIMD metadata source must be mmg or external")
        if source == "external":
            url = auth.get("cimd_external_url", "")
            metadata_url(url)
            draft = auth.get("cimd_metadata")
            if draft is not None:
                if len(json.dumps(draft, ensure_ascii=False, allow_nan=False).encode()) > MAX_BYTES:
                    raise ValueError("CIMD metadata exceeds 64 KiB")
                redirects = draft.get("redirect_uris", []) if isinstance(draft, dict) else []
                validate_cimd_metadata(draft, url, redirects[0] if isinstance(redirects, list) and redirects else "")
    if not isinstance(mode, str) or mode not in REGISTRATION_MODES:
        raise ValueError("OAuth auth_mode must be pre_registration, prefer_cimd_fallback_dcr, cimd_only or dcr_only")
    if mode != "pre_registration" and transport not in {"streamable-http", "http", "sse"}:
        raise ValueError("CIMD/DCR is supported only for remote HTTP/SSE MCP servers")
    if "request_offline_access" in auth and type(auth["request_offline_access"]) is not bool:
        raise ValueError("OAuth request_offline_access must be a boolean")
    if "allow_dcr" in auth and type(auth["allow_dcr"]) is not bool:
        raise ValueError("OAuth allow_dcr must be a boolean")
    if mode == "pre_registration":
        if not isinstance(auth.get("client_id"), str) or not auth["client_id"].strip():
            raise ValueError("OAuth Client ID is required for pre-registration")
        if auth.get("client_name") or auth.get("allow_dcr"):
            raise ValueError("OAuth manual mode cannot contain DCR fields")
    else:
        if auth.get("client_id") or auth.get("client_secret"):
            raise ValueError("OAuth automatic mode cannot contain manual Client ID/Secret")
        name = auth.get("client_name", "Codex")
        if allows_dcr(auth) and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 128):
            raise ValueError("OAuth DCR client_name is required (1..128 characters)")
        # CIMD-only ignores a retained display name; no client_name is sent in authorization.
    if "client_secret" in auth and not isinstance(auth["client_secret"], str):
        raise ValueError("OAuth Client Secret must be a string")
    method = auth.get("token_endpoint_auth_method")
    if method is not None and (not isinstance(method, str) or method not in {"none", "client_secret_basic", "client_secret_post"}):
        raise ValueError("Unsupported OAuth token_endpoint_auth_method")
    if method == "none" and auth.get("client_secret"):
        raise ValueError("OAuth none authentication cannot send a Client Secret")
    if mode == "pre_registration" and method in {"client_secret_basic", "client_secret_post"} and not auth.get("client_secret"):
        raise ValueError("OAuth client_secret authentication requires a Client Secret")
    for key in ("authorization_url", "token_url", "registration_url", "issuer_url"):
        if auth.get(key):
            parsed = oauth_url(auth[key])
            if key == "issuer_url" and parsed.query:
                raise ValueError("OAuth issuer URL cannot contain a query")
    scopes = auth.get("scopes", [])
    if not isinstance(scopes, (list, str)) or isinstance(scopes, list) and not all(isinstance(x, str) for x in scopes):
        raise ValueError("OAuth scopes must be strings")


def comparable_settings(auth):
    """Treat explicit defaults as equivalent to legacy pre-registration settings."""
    value = {key: item for key, item in auth.items() if key not in TOKEN_FIELDS and key != "config_isolation"}
    if value.get("callback_path") == DEFAULT_CALLBACK_PATH:
        value.pop("callback_path")
    policy = registration_policy(value)
    active_cimd = (policy in {"prefer_cimd_fallback_dcr", "cimd_only"}
                   and value.get("cimd_metadata_source", "mmg") == "external")
    for key in list(value):
        if (key.startswith("cimd_verified") or key == "cimd_verification_error"
                or key.startswith("cimd_") and not active_cimd):
            value.pop(key)
    # Retain legacy fingerprint representations for equivalent manual/auto configurations.
    value["auth_mode"] = {"pre_registration": "manual", "prefer_cimd_fallback_dcr": "auto",
                          "cimd_only": "auto"}.get(policy, policy)
    value.pop("allow_dcr", None)
    if policy == "prefer_cimd_fallback_dcr":
        value["allow_dcr"] = True
    if policy in {"prefer_cimd_fallback_dcr", "dcr_only"}:
        value.setdefault("client_name", "Codex")
    if policy == "cimd_only":
        value.pop("client_name", None)
    for key in ("client_secret", "client_name", "issuer_url", "registration_url", "authorization_url", "token_url", "scopes", "allow_dcr"):
        if not value.get(key):
            value.pop(key, None)
    if isinstance(value.get("scopes"), str):
        value["scopes"] = value["scopes"].split()
    if value.get("auth_mode") == "manual":
        value.setdefault("token_endpoint_auth_method", "client_secret_post" if value.get("client_secret") else "none")
    return value
