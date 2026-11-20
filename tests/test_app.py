import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import pymupdf
from fastapi.testclient import TestClient
from PIL import Image

from backend import app as worker
from backend.repository import Session, UserError

CATALOG_ID = 'a' * 40
VIEWER = 'https://ir.unair.ac.id/uploaded_files/temporary/DigitalCollection/fixture/index.html'


def picture():
    out = io.BytesIO()
    Image.new('RGB', (100, 150), 'white').save(out, format='JPEG')
    return out.getvalue()


def document_responder(pages=2, broken=False):
    """A signed-in repository: the detail page already exposes the reader link."""
    def responder(request):
        path = request.url.path
        if path.endswith('/detail-opac'):
            return httpx.Response(200, text=f'<title>Dokumen Uji</title><a href="{VIEWER}">Baca Online</a>')
        if path.endswith('index.html'):
            return httpx.Response(200, text=f'bookConfig.totalPageCount={pages};')
        if broken and path.endswith('/2.jpg'):
            return httpx.Response(200, text='<html>Login required</html>')
        return httpx.Response(200, content=picture())
    return responder


class AppTests(unittest.TestCase):
    def setUp(self):
        self.settings = patch.multiple(worker, OUTPUT_DIR='')
        self.settings.start()
        self.client = TestClient(worker.app)
        self.client.__enter__()

    def tearDown(self):
        for job in list(worker.jobs.values()):
            job.directory.cleanup()
        worker.jobs.clear()
        with worker.account_lock:
            worker.account = None
        if worker.worker_lock.locked():
            worker.worker_lock.release()
        self.client.__exit__(None, None, None)
        self.settings.stop()

    def sign_in(self):
        with patch.object(worker, 'login', return_value=True), \
             patch.object(worker, 'Session', lambda **kw: Session(transport=httpx.MockTransport(
                 lambda r: httpx.Response(200, text='')))):
            response = self.client.post('/login', json={'username': 'fixture', 'password': 'rahasia'})
        self.assertEqual(response.status_code, 200, response.text)

    def submit(self):
        response = self.client.post('/jobs', json={'catalog_id': CATALOG_ID})
        self.assertEqual(response.status_code, 202, response.text)
        ticket = response.json()
        return ticket['id'], {'Authorization': 'Bearer ' + ticket['token']}

    def completed(self, identity, headers):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = self.client.get('/jobs/' + identity, headers=headers)
            self.assertEqual(response.status_code, 200)
            result = response.json()
            if result['state'] in ('done', 'error', 'cancelled') and worker.jobs[identity].finished:
                return result
            time.sleep(0.01)
        self.fail('Worker did not finish')

    # ── access control ────────────────────────────────────────────────

    def test_catalogue_and_jobs_require_signing_in_first(self):
        for method, path in [('get', '/catalog/faculties'), ('get', '/catalog/programs/373'),
                             ('get', '/catalog/search'), ('get', f'/catalog/detail/{CATALOG_ID}')]:
            with self.subTest(path=path):
                self.assertEqual(getattr(self.client, method)(path).status_code, 401)
        self.assertEqual(self.client.post('/jobs', json={'catalog_id': CATALOG_ID}).status_code, 401)

    def test_signing_out_closes_access_again(self):
        self.sign_in()
        self.assertTrue(self.client.get('/health').json()['logged_in'])
        self.assertEqual(self.client.post('/logout').status_code, 200)
        self.assertEqual(self.client.get('/catalog/faculties').status_code, 401)

    def test_a_page_on_another_site_cannot_drive_the_local_app(self):
        response = self.client.post('/login', json={'username': 'a', 'password': 'b'},
                                    headers={'Origin': 'https://evil.example'})
        self.assertEqual(response.status_code, 403)

    def test_failed_login_is_not_remembered(self):
        with patch.object(worker, 'login', side_effect=UserError('Login repository gagal.')), \
             patch.object(worker, 'Session', lambda **kw: Session(transport=httpx.MockTransport(
                 lambda r: httpx.Response(200, text='')))):
            response = self.client.post('/login', json={'username': 'x', 'password': 'y'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.client.get('/health').json()['logged_in'])

    def test_job_rejects_anything_that_is_not_a_catalogue_hash(self):
        self.sign_in()
        for bad in ('', 'abc', '../etc/passwd', 'A' * 40):
            with self.subTest(value=bad):
                response = self.client.post('/jobs', json={'catalog_id': bad})
                self.assertEqual(response.status_code, 422)

    # ── download ──────────────────────────────────────────────────────

    def test_pdf_is_built_then_requires_its_token_and_is_removed_on_delete(self):
        self.sign_in()
        with patch.object(worker, 'Session',
                          lambda **kw: Session(transport=httpx.MockTransport(document_responder()))):
            identity, headers = self.submit()
            result = self.completed(identity, headers)
        self.assertEqual(result['state'], 'done', result)
        self.assertEqual(result['result']['pages'], 2)

        self.assertEqual(self.client.get(f'/jobs/{identity}/pdf').status_code, 404)
        response = self.client.get(f'/jobs/{identity}/pdf', headers=headers)
        self.assertEqual(response.status_code, 200)
        with pymupdf.open(stream=response.content, filetype='pdf') as document:
            self.assertEqual(len(document), 2)
            self.assertTrue(all(page.get_images() for page in document))

        path = worker.jobs[identity].pdf
        self.assertEqual(self.client.delete(f'/jobs/{identity}', headers=headers).status_code, 202)
        self.assertFalse(path.exists())
        self.assertFalse(worker.worker_lock.locked())

    def test_saving_writes_a_real_file_named_after_the_document(self):
        # A desktop window has no download manager, so the app must put the file
        # on disk itself rather than relying on a blob link in the page.
        self.sign_in()
        saver = patch.object(worker, "Session",
                             lambda **kw: Session(transport=httpx.MockTransport(document_responder())))
        with tempfile.TemporaryDirectory() as folder, saver, \
                patch.object(worker, "downloads_dir", return_value=Path(folder)):
            identity, headers = self.submit()
            self.assertEqual(self.completed(identity, headers)["state"], "done")

            self.assertEqual(self.client.post(f"/jobs/{identity}/save").status_code, 404)
            saved = self.client.post(f"/jobs/{identity}/save", headers=headers)
            self.assertEqual(saved.status_code, 200, saved.text)
            first = Path(saved.json()["path"])
            self.assertTrue(first.is_file())
            self.assertEqual(first.name, "Dokumen Uji.pdf")
            self.assertEqual(first.read_bytes()[:5], b"%PDF-")

            # Saving twice must not overwrite the first file.
            again = Path(self.client.post(f"/jobs/{identity}/save", headers=headers).json()["path"])
            self.assertNotEqual(first, again)
            self.assertEqual(again.name, "Dokumen Uji (2).pdf")
            self.assertTrue(first.is_file())

    def test_saving_before_the_pdf_is_ready_is_refused(self):
        self.sign_in()
        with patch.object(worker, "Session", lambda **kw: Session(
                transport=httpx.MockTransport(document_responder(broken=True)))):
            identity, headers = self.submit()
            self.completed(identity, headers)
        self.assertEqual(self.client.post(f"/jobs/{identity}/save", headers=headers).status_code, 409)

    def test_filenames_drop_characters_windows_rejects(self):
        self.assertEqual(worker.safe_filename('A/B\C:D*E?F"G<H>I|J'), "ABCDEFGHIJ.pdf")
        self.assertEqual(worker.safe_filename("   "), "dokumen-unair.pdf")
        self.assertEqual(worker.safe_filename(""), "dokumen-unair.pdf")
        self.assertTrue(worker.safe_filename("x" * 400).endswith(".pdf"))
        self.assertLessEqual(len(worker.safe_filename("x" * 400)), 124)

    def test_a_missing_page_publishes_no_partial_pdf(self):
        self.sign_in()
        with patch.object(worker, 'Session', lambda **kw: Session(
                transport=httpx.MockTransport(document_responder(broken=True)))):
            identity, headers = self.submit()
            result = self.completed(identity, headers)
        self.assertEqual(result['state'], 'error')
        self.assertFalse(worker.jobs[identity].pdf.exists())
        self.assertFalse(worker.worker_lock.locked())

    def test_only_one_document_is_processed_at_a_time(self):
        self.sign_in()
        worker.worker_lock.acquire()
        try:
            response = self.client.post('/jobs', json={'catalog_id': CATALOG_ID})
            self.assertEqual(response.status_code, 409)
        finally:
            worker.worker_lock.release()

    def test_worker_is_released_when_temporary_storage_fails(self):
        self.sign_in()
        with patch.object(worker.tempfile, 'TemporaryDirectory', side_effect=OSError('fixture')):
            response = self.client.post('/jobs', json={'catalog_id': CATALOG_ID})
        self.assertEqual(response.status_code, 503)
        self.assertFalse(worker.worker_lock.locked())

    def test_connection_failure_is_reported_without_leaking_the_password(self):
        self.sign_in()
        def refuse(request):
            raise httpx.ConnectError('password=rahasia')
        with patch.object(worker, 'Session',
                          lambda **kw: Session(transport=httpx.MockTransport(refuse))):
            identity, headers = self.submit()
            result = self.completed(identity, headers)
        self.assertEqual(result['state'], 'error')
        self.assertNotIn('rahasia', result['message'])
        self.assertFalse(worker.worker_lock.locked())


if __name__ == '__main__':
    unittest.main()
