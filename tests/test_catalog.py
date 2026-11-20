import re
import unittest
from unittest.mock import patch

import httpx

from backend import catalog
from backend.repository import Session, UserError

# Markup below mirrors the real OPAC, including its quirks: non-breaking spaces
# in program names, unassigned rows with an empty prodiId, and — on the detail
# page — bare <tr> nested inside a <td> with no wrapping <table>.
FACULTY_HTML = """
<h2>Fakultas Contoh (1.234)</h2>
<table>
  <tr><td>--</td><td>7</td>
      <td><a href="/opac/browsev2/view-faculty-result-indexing?prodiId=">Lihat Detail</a></td></tr>
  <tr><td>Teknik&nbsp;Informatika&nbsp;-D4</td><td>373</td>
      <td><a href="/opac/browsev2/view-faculty-result-indexing?prodiId=373">Lihat Detail</a></td></tr>
</table>
<h2>Fakultas Kedua (5)</h2>
<table>
  <tr><td>Prodi&nbsp;Kedua-S1</td><td>5</td>
      <td><a href="/opac/browsev2/view-faculty-result-indexing?prodiId=99">Lihat Detail</a></td></tr>
</table>
"""

PROGRAM_HTML = """
<table><tr><th>Judul</th></tr>
  <tr><td><a href="/opac/detail-opac?id=%s">JUDUL PERTAMA</a></td>
      <td>PENULIS SATU ; PEMBIMBING</td><td>2026</td><td>Lihat Detail</td></tr>
  <tr><td><a href="/opac/detail-opac?id=%s">JUDUL KEDUA</a></td>
      <td>PENULIS DUA</td><td>2025</td><td>Lihat Detail</td></tr>
</table>
""" % ('a' * 40, 'b' * 40)

DETAIL_HTML = """
<table class="table table-striped">
  <tr><td>Judul</td><td>Judul Dokumen Uji</td></tr>
  <tr><td>Pengarang</td><td>NAMA PENULIS 123456</td></tr>
  <tr><td>Dosen Pembimbing</td><td>NAMA PEMBIMBING 789</td></tr>
  <tr><td>Program Studi</td><td>Teknik Informatika</td></tr>
  <tr><td>Fakultas</td><td>Fakultas Vokasi</td></tr>
  <tr><td>Penerbitan</td><td>Surabaya : Universitas Airlangga, 2026
      <tr><td>Subjek</td><td>SUBJEK UJI</td></tr>
      <tr><td>Bahasa</td><td>Indonesia</td></tr>
  </td></tr>
</table>
<table id="detail"><tr><td>zip</td>
  <td><a href="javascript:void(0)" onclick="tampilLogin()">Baca Online</a></td></tr></table>
"""

SEARCH_HTML = """
<p>Menampilkan 21 - 30 dari 8.849 hasil (0.12 detik)</p>
<table class="table2 table-striped"><tr><td>
  <div id="search174221">
    <table class="table2">
      <tr><th colspan="2">
        <a class="topnav-content" href="https://ir.unair.ac.id/opac/detail-opac?id=%s">
          <b>Sistem</b> Informasi Uji</a></th></tr>
      <tr><td>Jenis Bahan</td><td>Skripsi</td></tr>
      <tr><td>Pengarang</td><td>Penulis Uji</td></tr>
      <tr><td>Penerbitan</td><td>Surabaya : Universitas Airlangga, 2014</td></tr>
    </table>
  </div>
</td></tr></table>
""" % ('c' * 40)


def mock_session(responder):
    return Session(transport=httpx.MockTransport(responder))


class ParsingTests(unittest.TestCase):
    def test_faculty_index_groups_programs_and_drops_unassigned_rows(self):
        session = mock_session(lambda r: httpx.Response(200, text=FACULTY_HTML))
        faculties = catalog.faculties(session)
        session.close()
        self.assertEqual([f['name'] for f in faculties], ['Fakultas Contoh', 'Fakultas Kedua'])
        self.assertEqual(faculties[0]['total'], 1234)
        # The "--" row carries an empty prodiId and must not become a program.
        self.assertEqual(len(faculties[0]['programs']), 1)
        program = faculties[0]['programs'][0]
        self.assertEqual(program, {'id': '373', 'name': 'Teknik Informatika -D4', 'total': 373})

    def test_faculty_index_reports_a_changed_page_instead_of_returning_nothing(self):
        session = mock_session(lambda r: httpx.Response(200, text='<h2>Kosong</h2>'))
        with self.assertRaises(UserError):
            catalog.faculties(session)
        session.close()

    def test_program_listing_reads_every_row(self):
        session = mock_session(lambda r: httpx.Response(200, text=PROGRAM_HTML))
        result = catalog.program_works(session, '373')
        session.close()
        self.assertEqual([i['id'] for i in result['items']], ['a' * 40, 'b' * 40])
        self.assertEqual(result['items'][0]['title'], 'JUDUL PERTAMA')
        self.assertEqual(result['items'][0]['year'], '2026')
        self.assertEqual(result['total'], 2)

    def test_program_id_must_be_numeric(self):
        session = mock_session(lambda r: httpx.Response(200, text=PROGRAM_HTML))
        with self.assertRaises(UserError):
            catalog.program_works(session, '../admin')
        session.close()

    def test_detail_does_not_absorb_fields_nested_inside_the_publisher_cell(self):
        session = mock_session(lambda r: httpx.Response(200, text=DETAIL_HTML))
        detail = catalog.detail(session, 'd' * 40)
        session.close()
        self.assertEqual(detail['published'], 'Surabaya : Universitas Airlangga, 2026')
        self.assertEqual(detail['subject'], 'SUBJEK UJI')
        self.assertEqual(detail['language'], 'Indonesia')
        self.assertEqual(detail['program'], 'Teknik Informatika')
        self.assertEqual(detail['year'], '2026')
        self.assertTrue(detail['has_reader'])

    def test_detail_rejects_identifiers_that_are_not_catalogue_hashes(self):
        session = mock_session(lambda r: httpx.Response(200, text=DETAIL_HTML))
        for bad in ('', 'abc', '../../etc/passwd', 'A' * 40, 'a' * 41):
            with self.subTest(value=bad), self.assertRaises(UserError):
                catalog.detail(session, bad)
        session.close()

    def test_search_reads_items_and_the_real_total(self):
        session = mock_session(lambda r: httpx.Response(200, text=SEARCH_HTML))
        result = catalog.search_page(session, 'sistem', 'Semua Ruas', 'SKPS', 3, 10)
        session.close()
        self.assertEqual(result['total'], 8849)
        self.assertEqual((result['first'], result['last']), (21, 30))
        self.assertEqual(result['pages'], 885)
        self.assertEqual(result['items'][0]['id'], 'c' * 40)
        self.assertEqual(result['items'][0]['title'], 'Sistem Informasi Uji')
        self.assertEqual(result['items'][0]['year'], '2014')
        self.assertEqual(result['items'][0]['material'], 'Skripsi')

    def test_query_values_outside_the_opac_options_fall_back(self):
        keyword, field, material, page, limit = catalog.normalize_query(
            ' padded ', 'Injected', 'Injected', 0, 9999)
        self.assertEqual((keyword, field, material), ('padded', 'Semua Ruas', 'Semua Jenis Bahan'))
        self.assertEqual(page, 1)
        self.assertEqual(limit, catalog.MAX_LIMIT)


class SearcherTests(unittest.TestCase):
    """The OPAC keys its result set to the cookie jar; see Searcher's docstring."""

    def run_queries(self, calls):
        requested, sessions = [], []

        def responder(request):
            requested.append(str(request.url))
            return httpx.Response(200, text=SEARCH_HTML)

        def factory(*args, **kwargs):
            session = mock_session(responder)
            sessions.append(session)
            return session

        with patch.object(catalog, 'Session', factory):
            searcher = catalog.Searcher()
            try:
                for call in calls:
                    searcher.search(**call)
            finally:
                searcher.close()
        return [re.search(r'page=(\d+)', url).group(1) for url in requested], sessions

    def test_deep_page_is_primed_at_page_one_then_reuses_the_same_session(self):
        pages, sessions = self.run_queries([
            {'keyword': 'a', 'page': 3, 'limit': 10},
            {'keyword': 'a', 'page': 4, 'limit': 10},
        ])
        # A new query primes at page 1; the follow-up page reuses that session.
        self.assertEqual(pages, ['1', '3', '4'])
        self.assertEqual(len(sessions), 1)

    def test_page_one_of_a_new_query_costs_a_single_request(self):
        pages, sessions = self.run_queries([{'keyword': 'a', 'page': 1, 'limit': 10}])
        self.assertEqual(pages, ['1'])
        self.assertEqual(len(sessions), 1)

    def test_changing_the_query_rebuilds_the_session(self):
        pages, sessions = self.run_queries([
            {'keyword': 'a', 'page': 1, 'limit': 10},
            {'keyword': 'b', 'page': 2, 'limit': 10},
        ])
        self.assertEqual(pages, ['1', '1', '2'])
        self.assertEqual(len(sessions), 2)

    def test_a_failed_request_does_not_leave_a_stale_primed_session(self):
        def responder(request):
            raise httpx.ConnectError('fixture')

        with patch.object(catalog, 'Session', lambda *a, **k: mock_session(responder)):
            searcher = catalog.Searcher()
            with self.assertRaises(httpx.ConnectError):
                searcher.search(keyword='a', page=1, limit=10)
            self.assertIsNone(searcher._session)
            searcher.close()


if __name__ == '__main__':
    unittest.main()
