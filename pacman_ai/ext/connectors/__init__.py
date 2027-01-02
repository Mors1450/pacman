"""Connectors: Pakman's links to the user's online services (GitHub, Microsoft 365 / Outlook.com, Google, email over SMTP).

Every connector is optional. Credentials live ONLY in the encrypted Vault; config holds non-secret settings (a public OAuth client ID,
a tenant name, a host name). Each connector declares least-privilege scopes: read scopes are on by default, write scopes must be
granted explicitly, and every write still goes through the Guardian (risk 3 = always asks, with a preview of exactly what will happen).
"""
from .base import ConnectorError, ConnectorManager, Scope  # noqa: F401
