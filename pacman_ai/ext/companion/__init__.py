"""Secure remote companion: your phone <-> this PC (pairing, device keys, signed requests, remote policy, approvals).

Modules: policy (what a remote request may do), auth (pairing, devices, sessions, HMAC, lockout), approvals (phone approvals
bound to one exact action), tls (the companion's own certificate), server (the LAN HTTPS page). The Telegram bot in
ext/phone.py uses the same devices, policy and approvals."""
