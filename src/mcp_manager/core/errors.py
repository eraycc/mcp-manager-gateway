"""Gateway failures shared by the protocol and application layers."""


class GatewayError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code = code
        self.details = details or {}
        super().__init__(message)


def oauth_http_401(error):
    """Find an explicit HTTP 401 through SDK task-group/cause wrappers."""
    pending, visited = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in visited:
            continue
        visited.add(id(item))
        if (getattr(item, "oauth_http_401", False)
                or getattr(getattr(item, "response", None), "status_code", None) == 401):
            return True
        pending.extend(getattr(item, "exceptions", ()))
        pending.extend(value for value in (getattr(item, "__cause__", None), getattr(item, "__context__", None)) if value)
    return False
