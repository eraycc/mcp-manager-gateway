"""Canonical MCP wire endpoint paths shared across domains."""

# Static-token/anonymous access and OAuth access are separate paths so
# neither auth mode can shadow the other's challenge.
MCP_PATH = "/mcp"
OAUTH_MCP_PATH = "/oauth/mcp"
