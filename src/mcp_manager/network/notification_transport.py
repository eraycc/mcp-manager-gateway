"""Send only to validated addresses. No redirects, cookie jar or URL access logs."""
import asyncio
import ipaddress
import json
import smtplib
import socket
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

import httpx

from ..core.notification_mail import mail_html
from .outbound import _request_routing, _tls_options, load_config
from .pinned_proxy import PinnedProxyTransport

PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


def check_address(value, private):
    ip = ipaddress.ip_address(value)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
            or str(ip) in {"fd00:ec2::254", "168.63.129.16"} or "%" in value
            or not (ip.is_global or private and any(ip in net for net in PRIVATE))):
        raise ValueError("目标地址不可用")


async def resolve(host, port, private=False):
    records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not records:
        raise socket.gaierror()
    for item in records:
        check_address(item[4][0], private)
    return records[0][4][0]


async def http_send(state, config, spec):
    url = httpx.URL(spec["url"])
    if url.scheme != "https" or not url.host or url.userinfo:
        raise ValueError("无效目标")
    address = await resolve(url.host, url.port or 443, config.get("allow_private", False))
    system = await load_config(state)
    verify = _tls_options(system).get("verify") or True
    mode = config.get("proxy_mode", "follow_system")
    proxy = None
    if mode == "follow_system":
        proxy = (await _request_routing(system, str(url))).get("proxy")
    elif mode == "custom":
        proxy = config["proxy_url"]
        target = urlsplit(proxy)
        pinned = await resolve(target.hostname, target.port or 443)
        if target.scheme == "https":
            # Preserve proxy hostname verification. System-managed proxies are trusted separately.
            if target.hostname != pinned:
                raise ValueError("专用 HTTPS 代理需使用可验证的固定 IP")
        else:
            proxy = str(httpx.URL(proxy).copy_with(host=pinned))
    if proxy and urlsplit(proxy).scheme in ("http", "https"):
        transport = PinnedProxyTransport(httpx, url.host, proxy_tls=urlsplit(proxy).scheme == "https",
                                         proxy=proxy, verify=verify, trust_env=False)
    else:
        transport = httpx.AsyncHTTPTransport(verify=verify, proxy=proxy, trust_env=False)
    request = httpx.Request(spec["method"], url, headers={**spec["headers"], "Accept-Encoding": "identity"},
                            content=spec["content"], extensions={"sni_hostname": url.host})
    request.url = url.copy_with(host=address)
    async with transport:
        response = await transport.handle_async_request(request)
        try:
            raw = bytearray()
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > 262144:
                    return response.status_code, None
                raw.extend(chunk)
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                data = None
            return response.status_code, data
        finally:
            await response.aclose()


def _mail(config, message, address):
    context = ssl.create_default_context()
    mail = EmailMessage()
    recipients = [v.strip() for v in config["recipients"].split(",") if v.strip()]
    mail["From"], mail["To"] = config["sender"], ", ".join(recipients)
    mail["Subject"] = message["title"].replace("\n", " ").replace("\r", " ")
    mail.set_content(message["content"])
    mail.add_alternative(mail_html(message["content"]), subtype="html")

    class PinnedSMTP(smtplib.SMTP):
        def _get_socket(self, host, port, timeout):
            sock = socket.create_connection((address, port), timeout=timeout)
            if config["security"] == "SSL":
                return context.wrap_socket(sock, server_hostname=host)
            return sock

    with PinnedSMTP(config["host"], int(config["port"]), timeout=10) as client:
        if config["security"] == "STARTTLS":
            client.starttls(context=context)
        if config.get("username"):
            client.login(config["username"], config["password"])
        refused = client.send_message(mail, to_addrs=recipients)
    return len(recipients), len(refused)


async def mail_send(config, message):
    address = await resolve(config["host"], int(config["port"]), config.get("allow_private", False))
    return await asyncio.to_thread(_mail, config, message, address)
