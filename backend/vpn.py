"""Automatic campus VPN using the official eduVPN manual-configuration flow.

Wireproxy runs WireGuard entirely in userspace and exposes a local SOCKS5 port,
so no TUN adapter, driver, or administrator rights are needed — the app routes
its own requests through it and touches nothing else on the machine.
"""
import base64
import configparser
import ipaddress
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .paths import resource
from .repository import Session, UserError, hidden_fields

logger = logging.getLogger(__name__)

VPN = "https://eduvpn.unair.ac.id/vpn-user-portal/"
# A child console would flash on screen every time a tunnel starts on Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def extract_wireguard_config(text: str) -> str:
    # 1. Inside a data: URI (eduVPN 3 hands out an Apple mobileconfig payload)
    for b64 in re.findall(r"data:[^;,]+;base64,([A-Za-z0-9+/=\s]+)", text):
        found = _from_base64(b64)
        if found:
            return found

    # 2. Plain WireGuard config in the page, bounded so HTML cannot bleed in
    if "[Interface]" in text and "[Peer]" in text:
        match = re.search(
            r"(\[Interface\][\s\S]*?\[Peer\][\s\S]*?)(?:</(?:pre|code|string|textarea)>|<div|<p|<table|\Z)",
            text, re.IGNORECASE)
        if match:
            candidate = re.split(r"</|<[a-zA-Z]", match.group(1).strip())[0].strip()
            if "[Interface]" in candidate and "[Peer]" in candidate:
                return candidate

    # 3. Any sufficiently long base64 blob
    for b64 in re.findall(r"([A-Za-z0-9+/=\s]{80,})", text):
        found = _from_base64(b64)
        if found:
            return found

    raise UserError("Portal tidak memberikan konfigurasi WireGuard. "
                    "Profil mungkin tidak mendukung protokol ini.")


def _from_base64(blob):
    try:
        decoded = base64.b64decode(re.sub(r"\s+", "", blob)).decode("utf-8", errors="replace")
    except Exception:
        return None
    keyed = re.search(r"<key>WgQuickConfig</key>\s*<string>([\s\S]*?)</string>", decoded)
    if keyed:
        candidate = keyed.group(1).strip()
        if "[Interface]" in candidate and "[Peer]" in candidate:
            return candidate
    if "[Interface]" in decoded and "[Peer]" in decoded:
        match = re.search(r"(\[Interface\][\s\S]*?\[Peer\][\s\S]*?)(?:</string>|\Z)", decoded)
        if match:
            candidate = match.group(1).strip()
            if "[Interface]" in candidate and "[Peer]" in candidate:
                return candidate
    return None


class Portal:
    """One throwaway configuration on the member's own eduVPN account."""

    def __init__(self):
        self.session = Session("eduvpn.unair.ac.id")
        self.name = "arsip-" + uuid.uuid4().hex[:20]
        self.created = False

    def post(self, url, fields):
        return self.session.request("POST", url, data=fields, headers={
            "Referer": VPN, "Origin": "https://eduvpn.unair.ac.id",
            "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin", "Sec-Fetch-User": "?1"})

    def login(self, username, password):
        soup, page = self.session.html(VPN)
        field = soup.select_one('input[name="userName"]')
        form = field.find_parent("form") if field else None
        if form is None:
            raise UserError("Metode login VPN berubah atau membutuhkan SSO/MFA; "
                            "login otomatis belum dapat dilanjutkan.")
        fields = hidden_fields(form)
        fields.update(userName=username, userPass=password)
        self.post(urljoin(page, form.get("action", "")), fields)
        soup, page = self.session.html(VPN + "home")
        if soup.select_one('input[name="userPass"]'):
            raise UserError("Login VPN gagal. Periksa username dan password kampus.")
        chooser = soup.select_one('select[name="profileId"]')
        if not chooser:
            raise UserError("Portal tidak menyediakan konfigurasi manual untuk akun ini, "
                            "atau kuota konfigurasi penuh. Hapus konfigurasi lama di portal eduVPN.")
        profiles = [{"id": o.get("value", ""), "name": o.get_text(" ", strip=True)}
                    for o in chooser.select("option[value]")
                    if not o.get("value", "").endswith("+tcp")]
        if not profiles:
            raise UserError("Portal hanya menyediakan profil TCP yang memerlukan ProxyGuard; "
                            "aplikasi ini mendukung WireGuard UDP.")
        return profiles

    def create(self, profile_id):
        if profile_id.endswith("+tcp"):
            raise UserError("Profil WireGuard TCP memerlukan ProxyGuard. Gunakan profil UDP.")
        soup, page = self.session.html(VPN + "home")
        chooser = soup.select_one('select[name="profileId"]')
        if chooser is None or profile_id not in [x.get("value") for x in chooser.select("option")]:
            raise UserError("Profil VPN tidak tersedia untuk akun ini.")
        form = chooser.find_parent("form")
        fields = hidden_fields(form)
        fields.setdefault("action", "add_config")
        fields.update(profileId=profile_id, displayName=self.name, useProto="wireguard")
        # Mark before posting: an interrupted response may still have created it.
        self.created = True
        action = form.get("action")
        body, _, _ = self.post(urljoin(page, action) if action else page, fields)
        return extract_wireguard_config(body.decode("utf-8", errors="replace"))

    def _row(self, soup):
        for row in soup.select("tr"):
            if any(x.get("title") == self.name or x.get_text(strip=True) == self.name
                   for x in row.select("span, td")):
                return row
        return None

    @staticmethod
    def _delete_form(row):
        for form in row.select("form"):
            fields = hidden_fields(form)
            action = urlsplit(form.get("action", "")).path.rstrip("/")
            if fields.get("connectionId") and (fields.get("action") == "delete_config"
                                               or action.rsplit("/", 1)[-1] == "deleteConfig"):
                return form
        raise UserError("Formulir penghapusan konfigurasi VPN tidak ditemukan.")

    def close(self):
        """Remove only this session's configuration and report if unconfirmed."""
        warning = None
        try:
            if self.created:
                soup, page = self.session.html(VPN + "home")
                if soup.select_one('input[name="userPass"]'):
                    raise UserError("Sesi portal kedaluwarsa sebelum pembersihan.")
                row = self._row(soup)
                if row is not None:
                    form = self._delete_form(row)
                    self.post(urljoin(page, form.get("action") or ""), hidden_fields(form))
                    # The portal answers 200 even when the delete failed.
                    confirmed, _ = self.session.html(VPN + "home")
                    if confirmed.select_one('input[name="userPass"]') or self._row(confirmed) is not None:
                        raise UserError("Portal belum mengonfirmasi penghapusan konfigurasi.")
                self.created = False
        except Exception as exc:
            logger.warning("VPN cleanup could not be confirmed (%s)", type(exc).__name__)
            warning = ("Pembersihan konfigurasi VPN belum terkonfirmasi. "
                       f"Periksa konfigurasi {self.name} di portal eduVPN.")
        try:
            self.post(VPN + "_logout", {})
        except Exception:
            pass
        finally:
            self.session.close()
        return warning


def wireproxy_config(raw, bind_port=1080, private_key=None):
    """Rebuild the server's config from validated fields only: no hooks, no routes.

    The v3 API returns a peer for a key we generated, so the config it sends has
    no PrivateKey line; `private_key` supplies ours without it ever being posted.
    """
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(raw)
        interface, peer = parser["Interface"], parser["Peer"]
        key = (private_key or interface.get("PrivateKey", "")).strip()
        pubkey = peer["PublicKey"].strip()
        if not all(len(base64.b64decode(k, validate=True)) == 32 for k in (key, pubkey)):
            raise ValueError("invalid wireguard key")
        psk = peer.get("PresharedKey", "").strip() or peer.get("PreSharedKey", "").strip()
        if psk and len(base64.b64decode(psk, validate=True)) != 32:
            raise ValueError("invalid preshared key")
        psk_line = f"PreSharedKey = {psk}\n" if psk else ""
        addresses = [str(ipaddress.ip_interface(x.strip())) for x in interface["Address"].split(",")]
        if not addresses:
            raise ValueError("address")
        endpoint = peer["Endpoint"].strip()
        host, port = endpoint.rsplit(":", 1)
        if not 1 <= int(port) <= 65535:
            raise ValueError("endpoint port")
        if host.startswith("[") and host.endswith("]"):
            ipaddress.IPv6Address(host[1:-1])
        elif not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise ValueError("endpoint host")
        # Wireproxy accepts IPs only; the portal also lists DNS search domains.
        dns_ips = []
        for value in interface.get("DNS", "1.1.1.1").split(","):
            value = value.strip()
            try:
                ipaddress.ip_address(value)
                dns_ips.append(value)
            except ValueError:
                pass
        dns = ", ".join(dns_ips) if dns_ips else "1.1.1.1"
        allowed = [str(ipaddress.ip_network(x.strip(), strict=False))
                   for x in peer.get("AllowedIPs", "0.0.0.0/0,::/0").split(",")]
        mtu = int(interface.get("MTU", "1420"))
        if not 1280 <= mtu <= 9000 or not 1 <= bind_port <= 65535:
            raise ValueError("MTU or proxy port")
        return (f"[Interface]\nPrivateKey = {key}\nAddress = {','.join(addresses)}\n"
                f"DNS = {dns}\nMTU = {mtu}\n\n"
                f"[Peer]\nPublicKey = {pubkey}\n{psk_line}Endpoint = {endpoint}\n"
                f"AllowedIPs = {','.join(allowed)}\nPersistentKeepalive = 25\n\n"
                f"[Socks5]\nBindAddress = 127.0.0.1:{bind_port}\n")
    except (KeyError, ValueError, configparser.Error):
        raise UserError("Konfigurasi WireGuard dari portal tidak valid; "
                        "periksa alamat, key, endpoint, dan profil VPN.") from None


def ensure_wireproxy():
    """The bundled binary first, then an explicit override, then PATH."""
    explicit = os.getenv("WIREPROXY_BIN")
    if explicit:
        path = Path(explicit)
        return str(path.resolve()) if path.is_file() else None
    name = "wireproxy.exe" if os.name == "nt" else "wireproxy"
    bundled = resource("vendor", name)
    if bundled.is_file():
        return str(bundled)
    return shutil.which("wireproxy")


def safe_wireproxy_output(output):
    """Strip keys and passwords before any Wireproxy output reaches a log or the UI."""
    output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    output = re.sub(r"(?im)(\b(?:private[_ ]?key|preshared[_ ]?key|public[_ ]?key|password|userpass)\s*[:=]).*$",
                    r"\1 [REDACTED]", output)
    output = re.sub(r"(?im)((?:invalid (?:base64 string|key)|key should be \d+ bytes)\s*:).*$",
                    r"\1 [REDACTED]", output)
    output = re.sub(r"[A-Za-z0-9+/]{43}=", "[REDACTED]", output)
    output = re.sub(r"(?i)\b[0-9a-f]{64}\b", "[REDACTED]", output)
    output = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", output)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    # Keep the fatal tail, not thousands of handshake debug lines.
    return " | ".join(lines[-4:])[:1600] or "Proses tidak menulis detail ke stderr."


def wireproxy_failure(output, stage, code=None):
    lower = output.lower()
    reason = "Periksa profil VPN dan versi binary Wireproxy."
    if "address already in use" in lower or "only one usage" in lower:
        reason = "Port proxy sedang dipakai; coba ulang."
    elif "no such host" in lower or "name resolution" in lower or "lookup " in lower:
        reason = "DNS komputer ini gagal menemukan endpoint VPN kampus."
    elif "parseaddr" in lower or "parseprefix" in lower or "invalid ip" in lower:
        reason = "Alamat IP atau DNS pada konfigurasi VPN tidak didukung."
    elif "invalid key" in lower or "key should" in lower or "base64" in lower:
        reason = "Key WireGuard dari portal tidak valid."
    elif "permission denied" in lower or "operation not permitted" in lower or "access is denied" in lower:
        reason = "Windows menolak menjalankan Wireproxy atau membuka socket UDP. Periksa antivirus/firewall."
    elif "cannot allocate memory" in lower or "out of memory" in lower:
        reason = "Memori tidak mencukupi untuk menjalankan tunnel."
    label = f"Wireproxy gagal saat {stage} (exit {code}). {reason}"
    diagnostic = safe_wireproxy_output(output)
    logger.error("%s Detail: %s", label, diagnostic)
    return UserError(f"{label} Detail: {diagnostic}")


class Tunnel:
    """A userspace WireGuard tunnel exposed as a local SOCKS5 proxy."""

    def __init__(self):
        self.directory = None
        self.path = None
        self.proc = None
        self.proxy_url = None
        self.binary = ensure_wireproxy()
        self.output = deque(maxlen=32)
        self.reader = None

    def _drain(self):
        # Read continuously so a full pipe cannot stall Wireproxy mid-download.
        try:
            while chunk := self.proc.stdout.read(1024):
                self.output.append(chunk)
        except (OSError, ValueError):
            pass

    def _startup_error(self, stage):
        if self.reader:
            self.reader.join(timeout=1)
        return wireproxy_failure("".join(self.output), stage, self.proc.returncode)

    def start(self, config, private_key=None):
        if not self.binary:
            raise UserError("Binary Wireproxy tidak tersedia. Jalankan scripts\\install.ps1 "
                            "atau atur WIREPROXY_BIN.")
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        self.directory = tempfile.TemporaryDirectory(prefix="arsip-wp-")
        self.path = Path(self.directory.name) / "wireproxy.conf"
        self.path.write_text(wireproxy_config(config, bind_port=port, private_key=private_key),
                             encoding="utf-8")
        self.path.chmod(0o600)
        try:
            check = subprocess.run([self.binary, "-n", "-c", str(self.path)],
                                   capture_output=True, text=True, timeout=20,
                                   creationflags=NO_WINDOW)
            if check.returncode:
                raise wireproxy_failure(check.stderr + check.stdout, "validasi konfigurasi",
                                        check.returncode)
            self.proc = subprocess.Popen([self.binary, "-c", str(self.path)],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, encoding="utf-8", errors="replace",
                                         creationflags=NO_WINDOW)
            self.reader = threading.Thread(target=self._drain, daemon=True)
            self.reader.start()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise self._startup_error("startup")
                if self._socks_ready(port):
                    break
                time.sleep(0.1)
            else:
                raise UserError("Wireproxy timeout saat menyiapkan SOCKS5.")
        except subprocess.TimeoutExpired:
            raise UserError("Validasi Wireproxy timeout. Periksa DNS dan endpoint VPN.") from None
        except OSError as exc:
            raise wireproxy_failure(str(exc), "eksekusi binary", exc.errno) from None
        self.proxy_url = f"socks5://127.0.0.1:{port}"
        return self.proxy_url

    def _socks_ready(self, port):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3) as connection:
                connection.sendall(b"\x05\x01\x00")
                reply = b""
                while len(reply) < 2:
                    chunk = connection.recv(2 - len(reply))
                    if not chunk:
                        break
                    reply += chunk
                return reply == b"\x05\x00" and self.proc.poll() is None
        except OSError:
            return False

    def close(self):
        success = True
        try:
            if self.proc:
                if self.proc.poll() is None:
                    self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
                if self.reader:
                    self.reader.join(timeout=2)
                if self.proc.stdout:
                    self.proc.stdout.close()
                self.proc = None
        except Exception:
            success = False
        finally:
            if self.directory:
                try:
                    self.directory.cleanup()
                    self.directory = None
                except OSError:
                    success = False
            self.output.clear()
            self.proxy_url = None
        return success
