"""Local-only API: connect the campus VPN, browse the catalogue, save one PDF.

Everything runs on the user's own machine and binds to the loopback interface.
Signing in also raises a userspace WireGuard tunnel through the member's own
eduVPN account, so the official VPN client never has to be installed. Credentials
live in process memory only and are never written to disk or logs.
"""
import asyncio
import hmac
import html
import os
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from starlette.background import BackgroundTask

from . import catalog
from .paths import resource
from .repository import (Session, UserError, build_pdf, connection_error,
                         detail_url, login, resolve_viewer)
from . import eduvpn, tokens
from .vpn import Tunnel, ensure_wireproxy

TTL = max(120, int(os.getenv("JOB_TTL_SECONDS", "1800")))
OUTPUT_DIR = os.getenv("OUTPUT_DIR", "")
MAX_PAGES = int(os.getenv("MAX_PAGES", "500"))
MAX_TOTAL_BYTES = int(os.getenv("MAX_TOTAL_MB", "250")) * 1_000_000
VPN_ENABLED = os.getenv("ARSIP_VPN", "on").lower() not in ("off", "0", "false")

jobs = {}
lock = threading.Lock()
worker_lock = threading.Lock()
catalog_lock = threading.Lock()

account = None
account_lock = threading.Lock()
browser = None
searcher = None
pending = None
pending_lock = threading.Lock()


@dataclass
class Pending:
    """An approval the member has been sent to eduVPN to give."""
    flow: object
    username: str
    password: SecretStr
    state: str = "waiting"          # waiting | connecting | active | error
    message: str = ""
    consumed: bool = False

    def fail(self, message):
        self.state, self.message = "error", message


@dataclass
class Account:
    username: str
    password: SecretStr
    api: object = None
    tunnel: object = None
    proxy: str | None = None
    warning: str = ""

    def secret(self):
        return self.password.get_secret_value()


@dataclass
class Job:
    token: str
    directory: tempfile.TemporaryDirectory
    title: str = ""
    created: float = field(default_factory=time.time)
    state: str = "queued"
    message: str = "Menyiapkan proses"
    current: int = 0
    total: int = 0
    result: dict | None = None
    warning: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    finished: bool = False
    downloading: int = 0

    @property
    def pdf(self):
        return Path(self.directory.name) / "dokumen-unair.pdf"

    def update(self, state, message, current=0, total=0):
        with lock:
            self.state, self.message, self.current, self.total = state, message, current, total


def reap():
    with lock:
        for key, job in list(jobs.items()):
            if time.time() - job.created > TTL:
                job.cancel.set()
                if job.finished and not job.downloading:
                    job.directory.cleanup()
                    jobs.pop(key, None)


def tear_down():
    """Close catalogue sessions, stop the tunnel, delete the VPN configuration."""
    global account, browser, searcher
    with account_lock:
        current, account = account, None
    if searcher is not None:
        searcher.close()
        searcher = None
    if browser is not None:
        browser.close()
        browser = None
    warning = ""
    if current is not None:
        if current.tunnel is not None and not current.tunnel.close():
            warning = "Tunnel VPN tidak tertutup bersih. Tutup dan jalankan ulang aplikasi."
        if current.api is not None:
            # Releases the peer this session was given on the eduVPN server.
            current.api.disconnect()
            current.api.close()
    return warning


@asynccontextmanager
async def lifespan(app):
    async def cleanup_loop():
        while True:
            reap()
            await asyncio.sleep(15)

    task = asyncio.create_task(cleanup_loop())
    yield
    task.cancel()
    for job in list(jobs.values()):
        job.cancel.set()
    # Leaving the tunnel up would strand a configuration on the eduVPN account.
    tear_down()


app = FastAPI(title="Arsip Repository", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(CORSMiddleware,
                   allow_origin_regex=r"http://(127\.0\.0\.1|localhost)(:\d+)?",
                   allow_methods=["GET", "POST", "DELETE"],
                   allow_headers=["Content-Type", "Authorization"],
                   expose_headers=["Content-Disposition"])

WEB_DIR = resource("dist")
app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets", check_dir=False), name="assets")


@app.get("/", include_in_schema=False)
def homepage():
    index = WEB_DIR / "index.html"
    if not index.is_file():
        return JSONResponse({"detail": "Frontend belum dibangun. Jalankan npm run build."}, status_code=503)
    return FileResponse(index, media_type="text/html")


@app.middleware("http")
async def guard(request: Request, call_next):
    # A page on another site can still POST to localhost, so reject foreign
    # origins outright rather than relying on CORS response headers alone.
    origin = request.headers.get("origin", "")
    if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
        return JSONResponse({"detail": "Origin tidak diizinkan."}, status_code=403)
    if request.method == "POST":
        try:
            if int(request.headers.get("content-length", "0")) > 16_384:
                return JSONResponse({"detail": "Permintaan terlalu besar."}, status_code=413)
            size, chunks = 0, []
            async for chunk in request.stream():
                size += len(chunk)
                if size > 16_384:
                    return JSONResponse({"detail": "Permintaan terlalu besar."}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        except ValueError:
            return JSONResponse({"detail": "Header tidak valid."}, status_code=400)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic errors echo submitted values, which here include a password.
    return JSONResponse({"detail": "Input tidak valid. Periksa kolom yang diperlukan."}, status_code=422)


@app.exception_handler(UserError)
async def user_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


def current_account():
    with account_lock:
        if account is None:
            raise HTTPException(401, "Masuk dengan akun kampus terlebih dahulu.")
        return account


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(max_length=256)
    profile_id: str = Field(default="", max_length=128)


class Selection(BaseModel):
    catalog_id: str = Field(min_length=40, max_length=40, pattern=r"^[0-9a-f]{40}$")


@app.get("/health")
def health():
    with account_lock:
        signed_in = account is not None
        who = account.username if account else ""
        via_vpn = bool(account and account.proxy)
        warning = account.warning if account else ""
    return {"status": "ok", "logged_in": signed_in, "username": who,
            "vpn_enabled": VPN_ENABLED, "vpn_active": via_vpn, "warning": warning,
            "wireproxy_available": bool(ensure_wireproxy()),
            "retention_seconds": TTL, "max_pages": MAX_PAGES}


APPROVAL_PAGE = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<title>eduVPN</title><style>
body{{font-family:'DM Sans',system-ui,sans-serif;background:#f6f7fa;color:#263347;
display:grid;place-items:center;height:100vh;margin:0}}
.card{{background:#fff;border:1px solid #e3e7ed;border-radius:14px;padding:34px 40px;
text-align:center;max-width:420px;box-shadow:0 4px 14px #1b2a400a}}
h1{{font-size:17px;margin:0 0 10px;color:{colour}}}
p{{font-size:12.5px;line-height:1.7;color:#788190;margin:0}}
</style></head><body><div class="card"><h1>{heading}</h1><p>{message}</p></div></body></html>"""


def approval_page(message, ok):
    body = APPROVAL_PAGE.format(
        colour="#27634f" if ok else "#a4663f",
        heading="VPN kampus tersambung" if ok else "Penyambungan VPN gagal",
        message=html.escape(message))
    return HTMLResponse(body, status_code=200 if ok else 400)


def reachable_directly():
    try:
        probe = Session()
        try:
            probe.get(catalog.OPAC + "/browsev2", limit=2_000_000)
        finally:
            probe.close()
        return True
    except Exception:
        return False


@app.get("/connectivity")
def connectivity():
    """Whether the catalogue answers without a tunnel, and whether one can be built."""
    if reachable_directly():
        return {"reachable": True, "needs_vpn": False, "message": ""}
    if VPN_ENABLED and ensure_wireproxy():
        return {"reachable": False, "needs_vpn": True,
                "message": "Repository hanya bisa diakses lewat VPN kampus. "
                           "Aplikasi menyalakannya otomatis saat Anda masuk."}
    return {"reachable": False, "needs_vpn": True,
            "message": "Repository tidak terjangkau dan VPN otomatis tidak tersedia. "
                       "Aktifkan VPN UNAIR terlebih dahulu."}


def describe(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, httpx.HTTPError):
        return connection_error(exc)
    return "Penyambungan VPN gagal."


def connect_with(current, access_token):
    """Raise the tunnel and sign in. Runs off the callback's request thread."""
    api = tunnel = None
    try:
        api = eduvpn.Api(access_token)
        profiles = api.profiles()
        # The private half of this pair never leaves the machine.
        private, public = eduvpn.keypair()
        tunnel = Tunnel()
        proxy = tunnel.start(api.connect(profiles[0]["id"], public), private_key=private)
        try:
            establish(current.username, current.password.get_secret_value(), api, tunnel, proxy)
        except httpx.HTTPError:
            # The tunnel is up — anything unreachable now is the campus service,
            # so do not report this as a VPN failure.
            raise UserError("VPN kampus sudah tersambung, tetapi server repository "
                            "(ir.unair.ac.id) tidak merespons. Ini di sisi kampus; "
                            "coba lagi nanti.") from None
        current.state, current.message = "active", ""
    except Exception as exc:
        if tunnel is not None:
            tunnel.close()
        if api is not None:
            api.disconnect()
            api.close()
        current.fail(describe(exc))


def establish(username, password, api, tunnel, proxy, warning=""):
    """Sign into the repository and make the catalogue sessions live."""
    global account, browser, searcher
    session = Session(proxy=proxy)
    try:
        login(session, username, password)
    finally:
        session.close()
    with account_lock:
        account = Account(username=username, password=SecretStr(password), api=api,
                          tunnel=tunnel, proxy=proxy, warning=warning)
    browser = Session(proxy=proxy)
    searcher = catalog.Searcher(proxy=proxy)


@app.post("/login")
def sign_in(data: Credentials, request: Request):
    global pending
    with account_lock:
        if account is not None:
            raise HTTPException(409, "Sudah masuk. Keluar dulu untuk berganti akun.")

    username, password = data.username, data.password.get_secret_value()
    if VPN_ENABLED and not reachable_directly():
        if not ensure_wireproxy():
            raise UserError("Komponen VPN tidak tersedia pada instalasi ini.")
        # eduVPN requires the member to approve this app; the desktop window
        # shows that page and the portal returns here once they accept.
        # A stored token means the member already approved this app; reuse it
        # rather than sending them back to the portal every launch.
        stored = tokens.load()
        if stored is not None:
            try:
                if not tokens.fresh(stored) and stored.get("refresh_token"):
                    stored = eduvpn.refresh(stored["refresh_token"])
                    tokens.save(stored)
                with pending_lock:
                    pending = Pending(flow=None, username=username, password=data.password,
                                      state="connecting", consumed=True)
                threading.Thread(target=connect_with,
                                 args=(pending, stored["access_token"]), daemon=True).start()
                return {"logged_in": False, "connecting": True}
            except Exception:
                tokens.clear()

        # eduVPN registers this client with the loopback path "/callback" exactly;
        # any other path is refused with invalid_client.
        flow = eduvpn.Flow(str(request.base_url).rstrip("/") + "/callback")
        with pending_lock:
            pending = Pending(flow=flow, username=username, password=data.password)
        return {"logged_in": False, "needs_approval": True, "authorize_url": flow.url}

    establish(username, password, None, None, None)
    return {"logged_in": True, "username": username, "vpn_active": False, "warning": ""}


@app.get("/callback", include_in_schema=False)
def vpn_callback(code: str = "", state: str = "", error: str = ""):
    """Where the eduVPN approval window lands. Builds the tunnel, then signs in."""
    global pending
    with pending_lock:
        current = pending
    if current is None:
        return approval_page("Tidak ada permintaan VPN yang menunggu.", ok=False)
    if error:
        current.fail(f"Portal menolak persetujuan: {error}")
        return approval_page(current.message, ok=False)
    if not current.flow.matches(state):
        current.fail("Balasan portal tidak cocok dengan permintaan ini.")
        return approval_page(current.message, ok=False)

    with pending_lock:
        # An authorization code is single-use: a reloaded or repeated callback
        # must report the outcome rather than try to redeem it again.
        replayed, current.consumed = current.consumed, True
    if replayed:
        if current.state == "active":
            return approval_page("VPN kampus tersambung. Jendela ini akan menutup sendiri.", ok=True)
        if current.state == "error":
            return approval_page(current.message, ok=False)
        return approval_page("Penyambungan VPN sedang berjalan. Tunggu sebentar.", ok=True)

    # Redeem straight away and answer straight away. Authorization codes are
    # single-use and short-lived, so anything slow here loses the code: the
    # window would retry the navigation and the second attempt would be refused.
    try:
        token = current.flow.redeem(code)
    except Exception as exc:
        current.fail(describe(exc))
        return approval_page(current.message, ok=False)
    tokens.save(token)
    current.state = "connecting"
    threading.Thread(target=connect_with, args=(current, token["access_token"]),
                     daemon=True).start()
    return approval_page("Persetujuan diterima. Menyambungkan tunnel kampus, "
                         "jendela ini akan menutup sendiri.", ok=True)


@app.get("/vpn/status")
def vpn_status():
    with pending_lock:
        if pending is None:
            return {"state": "idle", "message": ""}
        return {"state": pending.state, "message": pending.message}


@app.post("/logout")
def sign_out():
    global pending
    with pending_lock:
        pending = None
    tokens.clear()
    return {"logged_in": False, "warning": tear_down()}


@app.get("/catalog/options")
def options():
    return {"materials": [{"value": v, "label": l} for v, l in catalog.MATERIALS],
            "fields": [{"value": v, "label": l} for v, l in catalog.FIELDS],
            "max_limit": catalog.MAX_LIMIT}


@app.get("/catalog/faculties", dependencies=[Depends(current_account)])
def faculty_index():
    with catalog_lock:
        return {"faculties": catalog.faculties(browser)}


@app.get("/catalog/programs/{program_id}", dependencies=[Depends(current_account)])
def program_index(program_id: str):
    with catalog_lock:
        return catalog.program_works(browser, program_id)


@app.get("/catalog/search", dependencies=[Depends(current_account)])
def catalog_search(keyword: str = Query(default="", max_length=200),
                   field: str = Query(default="Semua Ruas", max_length=40),
                   material: str = Query(default="Semua Jenis Bahan", max_length=40),
                   page: int = Query(default=1, ge=1, le=10_000),
                   limit: int = Query(default=20, ge=1, le=catalog.MAX_LIMIT)):
    with catalog_lock:
        return searcher.search(keyword=keyword, field=field, material=material,
                               page=page, limit=limit)


@app.get("/catalog/detail/{catalog_id}", dependencies=[Depends(current_account)])
def catalog_detail(catalog_id: str):
    with catalog_lock:
        return catalog.detail(browser, catalog_id)


def safe_filename(title):
    cleaned = "".join(c for c in (title or "") if c.isalnum() or c in " ._-").strip()
    return (cleaned or "dokumen-unair")[:120] + ".pdf"


def downloads_dir() -> Path:
    """Where finished PDFs are written. A folder of our own, beside Downloads."""
    custom = os.getenv("ARSIP_OUTPUT_DIR", "").strip()
    if custom:
        return Path(custom)
    home = Path.home()
    for name in ("Downloads", "Unduhan"):
        if (home / name).is_dir():
            return home / name / "Arsip"
    return home / "Arsip"


def unique_path(folder: Path, name: str) -> Path:
    target = folder / name
    if not target.exists():
        return target
    for number in range(2, 500):
        candidate = folder / f"{target.stem} ({number}){target.suffix}"
        if not candidate.exists():
            return candidate
    return folder / f"{target.stem} ({secrets.token_hex(4)}){target.suffix}"


def run(job, catalog_id, username, password, proxy):
    session = None
    try:
        job.update("auth", "Membuka dokumen dengan akun kampus")
        session = Session(proxy=proxy)
        viewer, title = resolve_viewer(session, detail_url(catalog_id), username, password)
        job.title = title
        job.result = build_pdf(session, viewer, title, job.pdf, job.update,
                               job.cancel.is_set, MAX_PAGES, MAX_TOTAL_BYTES)
        if job.cancel.is_set():
            raise UserError("Proses dibatalkan.")
        job.update("cleanup", "Merapikan hasil")
    except UserError as exc:
        job.update("cancelled" if job.cancel.is_set() else "error", str(exc))
    except httpx.HTTPError as exc:
        job.update("error", connection_error(exc))
    except Exception:
        job.update("error", "Proses gagal. Periksa koneksi VPN dan format dokumen; "
                            "tidak ada PDF parsial yang diterbitkan.")
    finally:
        if session:
            session.close()
        with lock:
            if job.state == "cleanup":
                job.state, job.message = "done", "PDF lengkap siap diunduh"
                if OUTPUT_DIR and Path(OUTPUT_DIR).is_dir() and job.pdf.is_file():
                    try:
                        shutil.copy2(job.pdf, unique_path(Path(OUTPUT_DIR),
                                                         safe_filename(job.title)))
                    except Exception:
                        pass
            else:
                job.pdf.unlink(missing_ok=True)
            job.finished = True
        worker_lock.release()


@app.post("/jobs", status_code=202)
def create_job(data: Selection, who: Account = Depends(current_account)):
    reap()
    with lock:
        if len(jobs) >= 8:
            raise HTTPException(429, "Penyimpanan sementara penuh. Hapus hasil lama atau coba lagi nanti.")
    if not worker_lock.acquire(blocking=False):
        raise HTTPException(409, "Satu dokumen sedang diproses. Tunggu sampai selesai.")
    job = None
    job_id = secrets.token_urlsafe(18)
    try:
        job = Job(token=secrets.token_urlsafe(32),
                  directory=tempfile.TemporaryDirectory(prefix="arsip-job-"))
        with lock:
            jobs[job_id] = job
        threading.Thread(target=run,
                         args=(job, data.catalog_id, who.username, who.secret(), who.proxy),
                         daemon=True).start()
    except Exception:
        with lock:
            jobs.pop(job_id, None)
        if job:
            job.directory.cleanup()
        worker_lock.release()
        raise HTTPException(503, "Tidak dapat menyiapkan proses. Coba lagi.") from None
    return {"id": job_id, "token": job.token, "expires_at": job.created + TTL}


def authorize(job_id, authorization):
    with lock:
        job = jobs.get(job_id)
        if not job or not hmac.compare_digest(authorization, "Bearer " + job.token):
            raise HTTPException(404, "Proses tidak ditemukan atau token tidak sesuai.")
        if time.time() - job.created > TTL:
            job.cancel.set()
            raise HTTPException(410, "Hasil sudah kedaluwarsa. Buat proses baru.")
        return job


@app.get("/jobs/{job_id}")
def status(job_id: str, authorization: str = Header(default="")):
    job = authorize(job_id, authorization)
    with lock:
        return {"state": job.state, "message": job.message, "current": job.current,
                "total": job.total, "result": job.result if job.state == "done" else None,
                "warning": job.warning, "expires_at": job.created + TTL}


@app.post("/jobs/{job_id}/save")
def save_to_disk(job_id: str, authorization: str = Header(default="")):
    """Write the PDF to the user's own disk.

    A desktop window has no browser download manager, so a blob download from
    the page silently does nothing. Writing the file here is what actually
    produces a file the user can find.
    """
    job = authorize(job_id, authorization)
    with lock:
        if job.state != "done" or not job.pdf.is_file():
            raise HTTPException(409, "PDF belum siap.")
        source, title = job.pdf, job.title
    folder = downloads_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = unique_path(folder, safe_filename(title))
        shutil.copy2(source, target)
    except OSError as exc:
        raise UserError(f"Tidak dapat menyimpan ke {folder}: "
                        f"{exc.strerror or exc}") from None
    return {"path": str(target), "folder": str(folder), "name": target.name,
            "bytes": target.stat().st_size}


@app.get("/jobs/{job_id}/pdf")
def download(job_id: str, authorization: str = Header(default="")):
    job = authorize(job_id, authorization)
    with lock:
        if job.state != "done" or not job.pdf.is_file():
            raise HTTPException(409, "PDF belum siap.")
        job.downloading += 1

    def finished():
        with lock:
            job.downloading -= 1

    return FileResponse(job.pdf, media_type="application/pdf",
                        filename=safe_filename(job.title),
                        background=BackgroundTask(finished))


@app.delete("/jobs/{job_id}", status_code=202)
def cancel(job_id: str, authorization: str = Header(default="")):
    job = authorize(job_id, authorization)
    job.cancel.set()
    with lock:
        if job.finished and not job.downloading:
            job.directory.cleanup()
            jobs.pop(job_id, None)
    return {"message": "Proses dibatalkan atau hasil telah dihapus."}
