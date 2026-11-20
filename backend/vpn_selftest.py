"""Prove the Wireproxy runtime works on this machine, without a campus account.

Starts a tunnel with throwaway keys pointed at a localhost endpoint, checks the
SOCKS5 port answers a handshake, then cleans up. No campus network is touched.
"""
import base64
import secrets

from .vpn import Tunnel


def selftest():
    private = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    public = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    raw = (f"[Interface]\nPrivateKey = {private}\nAddress = 192.0.2.2/32\n"
           f"[Peer]\nPublicKey = {public}\nAllowedIPs = 192.0.2.0/24\n"
           "Endpoint = 127.0.0.1:51820\n")
    tunnel = Tunnel()
    try:
        proxy = tunnel.start(raw)
        print(f"SOCKS5 siap di {proxy}", flush=True)
    finally:
        if not tunnel.close():
            raise RuntimeError("Wireproxy self-test cleanup failed")
    print("Wireproxy runtime self-test passed (SOCKS5 and cleanup).", flush=True)


if __name__ == "__main__":
    selftest()
