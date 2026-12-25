"""Read the gateway account's static system proxies when env mode needs a fallback."""

import ast
import subprocess
import sys
from functools import lru_cache
from time import monotonic
from urllib import request
from urllib.parse import urlsplit

from .outbound_rules import matches


def system_proxy(url):
    target = urlsplit(str(url))
    if sys.platform == "win32":
        proxies = request.getproxies_registry()
        if proxies.get(target.scheme) and request.proxy_bypass_registry(target.netloc):
            return None
    elif sys.platform == "darwin":
        proxies = request.getproxies_macosx_sysconf()
        if proxies.get(target.scheme) and request.proxy_bypass_macosx_sysconf(target.netloc):
            return None
    elif sys.platform.startswith("linux"):
        proxies, exclusions = _gnome_proxy(int(monotonic() // 5))
        if matches(url, exclusions, no_proxy=True):
            return None
    else:
        return None

    proxy = proxies.get(target.scheme, proxies.get("all"))
    if not proxy:
        return None
    try:
        parsed = urlsplit(proxy)
        if (parsed.scheme in {"http", "https", "socks5", "socks5h"} and parsed.hostname
                and parsed.port != 0 and parsed.username is None and parsed.password is None
                and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment):
            return proxy
    except ValueError:
        pass
    return None


@lru_cache(maxsize=1)
def _gnome_proxy(_interval):
    # Read only routing keys and bound total subprocess time on a cache miss.
    deadline = monotonic() + .5

    def setting(section, key):
        timeout = deadline - monotonic()
        if timeout <= 0:
            raise TimeoutError
        result = subprocess.run(
            ["gsettings", "get", "org.gnome.system.proxy" + section, key],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, text=True, timeout=timeout,
        )
        return ast.literal_eval(result.stdout.removeprefix("@as ").strip())

    try:
        if setting("", "mode") != "manual":
            return {}, []
        exclusions = setting("", "ignore-hosts")
        proxies = {}
        for section, scheme in (("http", "http"), ("https", "http"), ("socks", "socks5")):
            host = setting("." + section, "host")
            if not host:
                continue
            port = setting("." + section, "port")
            if port:
                host = f"[{host}]" if ":" in host and not host.startswith("[") else host
                proxies["all" if section == "socks" else section] = f"{scheme}://{host}:{port}"
        if "http" in proxies:
            proxies.setdefault("https", proxies["http"])
        return proxies, exclusions
    except (OSError, subprocess.SubprocessError, SyntaxError, ValueError):
        return {}, []
