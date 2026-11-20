"""eduVPN OAuth 2.0 (PKCE) + API v3 client.

The approval step is deliberate on eduVPN's side — its own consent page says it
exists "to prevent malicious applications from silently establishing a VPN
connection on your behalf" — so this module never tries to click it. It prepares
an authorization, hands the URL to the app to show in a window, and resumes once
the member has approved. The WireGuard keypair is generated here and only the
public half is ever sent, so the tunnel's private key stays on this machine.
"""
import base64
import hashlib
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .repository import UserError, tls_context

ORIGIN = "https://eduvpn.unair.ac.id"
BASE = ORIGIN + "/vpn-user-portal"
AUTHORIZE = BASE + "/oauth/authorize"
# Native eduVPN clients are public OAuth clients: a known id, no secret.
CLIENT_ID = "org.eduvpn.app.windows"
TIMEOUT = 30


def keypair():
    """A fresh WireGuard keypair, base64-encoded as WireGuard expects."""
    private = X25519PrivateKey.generate()
    raw = private.private_bytes(serialization.Encoding.Raw,
                                serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    public = private.public_key().public_bytes(serialization.Encoding.Raw,
                                               serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii"), base64.b64encode(public).decode("ascii")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _detail(response):
    """The portal explains failures in the body; surface it, bounded."""
    try:
        payload = response.json()
        text = payload.get("error_description") or payload.get("error") or ""
    except ValueError:
        text = re.sub(r"<[^>]+>", " ", response.text)
    return re.sub(r"\s+", " ", str(text)).strip()[:200]


class Flow:
    """One pending authorization: build the URL, then redeem the code."""

    def __init__(self, redirect_uri):
        self.redirect_uri = redirect_uri
        self.verifier = _b64url(secrets.token_bytes(48))
        self.state = _b64url(secrets.token_bytes(24))

    @property
    def url(self):
        challenge = _b64url(hashlib.sha256(self.verifier.encode("ascii")).digest())
        query = {"client_id": CLIENT_ID, "code_challenge": challenge,
                 "code_challenge_method": "S256", "redirect_uri": self.redirect_uri,
                 "response_type": "code", "scope": "config", "state": self.state}
        return AUTHORIZE + "?" + httpx.QueryParams(query).__str__()

    def matches(self, state):
        return secrets.compare_digest(state or "", self.state)

    def redeem(self, code):
        """Trade the authorization code for a token. Codes expire fast — call first."""
        return _token_request({
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": self.redirect_uri, "client_id": CLIENT_ID,
            "code_verifier": self.verifier})


def _token_request(payload):
    with httpx.Client(verify=tls_context("eduvpn.unair.ac.id"), timeout=TIMEOUT) as client:
        response = client.post(BASE + "/oauth/token", data=payload)
    if response.status_code != 200:
        raise UserError(f"Penukaran token VPN gagal (HTTP {response.status_code}): "
                        f"{_detail(response)}")
    try:
        body = response.json()
        token = body["access_token"]
    except (ValueError, KeyError):
        raise UserError("Portal tidak mengembalikan token VPN yang valid.") from None
    return {"access_token": token, "refresh_token": body.get("refresh_token", ""),
            "expires_at": time.time() + int(body.get("expires_in") or 3600)}


def refresh(refresh_token):
    """Renew a stored token without sending the member back to the portal."""
    if not refresh_token:
        raise UserError("Tidak ada refresh token VPN tersimpan.")
    return _token_request({"grant_type": "refresh_token", "refresh_token": refresh_token,
                           "client_id": CLIENT_ID})


def code_from(url):
    """Pull (code, state) out of the redirect the portal sends back."""
    query = parse_qs(urlsplit(url).query)
    return query.get("code", [""])[0], query.get("state", [""])[0]


class Api:
    """The authenticated half of the eduVPN v3 API."""

    def __init__(self, token):
        self.client = httpx.Client(verify=tls_context("eduvpn.unair.ac.id"), timeout=TIMEOUT,
                                   headers={"Authorization": "Bearer " + token})

    def close(self):
        self.client.close()

    def _call(self, method, path, **kwargs):
        response = self.client.request(method, f"{BASE}/api/v3/{path}", **kwargs)
        if response.status_code == 401:
            raise UserError("Sesi VPN kedaluwarsa. Hubungkan ulang VPN kampus.")
        if response.status_code >= 400:
            raise UserError(f"eduVPN menolak permintaan {path} "
                            f"(HTTP {response.status_code}): {_detail(response)}")
        return response

    def profiles(self):
        try:
            listed = self._call("GET", "info").json()["info"]["profile_list"]
        except (ValueError, KeyError):
            raise UserError("Daftar profil VPN tidak dapat dibaca.") from None
        # TCP-only profiles need ProxyGuard, which this app does not embed.
        usable = [{"id": p.get("profile_id", ""),
                   "name": p.get("display_name") or p.get("profile_id", "")}
                  for p in listed
                  if "wireguard" in (p.get("vpn_proto_list") or ["wireguard"])]
        if not usable:
            raise UserError("Akun ini tidak memiliki profil WireGuard di eduVPN.")
        return usable

    def connect(self, profile_id, public_key):
        """Ask the server for a peer bound to our public key; returns config text."""
        # The API takes yes/no here; anything else is refused outright.
        body = self._call("POST", "connect", data={
            "profile_id": profile_id, "public_key": public_key, "prefer_tcp": "no"}).text
        if "[Interface]" not in body or "[Peer]" not in body:
            raise UserError("eduVPN tidak mengembalikan konfigurasi WireGuard.")
        return body

    def disconnect(self):
        try:
            self._call("POST", "disconnect")
        except Exception:
            pass
