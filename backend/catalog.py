"""Read-only browsing of the public OPAC: faculties, programs, search, and detail.

Every page here is served without a login. Only the reader link on a detail page
requires an authenticated session, and that stays in repository.resolve_viewer.
"""
import copy
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from .repository import REPO, Session, UserError

OPAC = REPO + "/opac"

# The OPAC ignores values outside its own <select> options and answers with an
# empty result page, so both lists mirror the markup exactly.
MATERIALS = [
    ("Semua Jenis Bahan", "Semua jenis bahan"),
    ("SKPS", "Skripsi"),
    ("TGKH", "Tugas Akhir (Diploma)"),
    ("THSS", "Thesis"),
    ("DSRT", "Disertasi"),
    ("PDKT", "PPDS - Karya Tugas Akhir"),
    ("PKLN", "Praktek Kerja Lapangan"),
    ("PKMM", "PKM"),
]
FIELDS = [
    ("Semua Ruas", "Semua ruas"),
    ("Judul", "Judul"),
    ("Pengarang", "Pengarang"),
    ("Subyek", "Subyek"),
]
MATERIAL_VALUES = {value for value, _ in MATERIALS}
FIELD_VALUES = {value for value, _ in FIELDS}

# view-faculty-result-indexing returns a program's complete list in one page
# (verified up to 1624 rows / ~770 KB) and ignores page/limit/offset entirely.
MAX_LIMIT = 100

IDENT = re.compile(r"^[0-9a-f]{40}$")
IDENT_IN_HREF = re.compile(r"detail-opac\?id=([0-9a-f]{40})")
LABEL_COUNT = re.compile(r"^(.*?)\s*\((\d[\d.,]*)\)\s*$")
SHOWING = re.compile(r"Menampilkan\s*([\d.,]+)\s*-\s*([\d.,]+)\s*dari\s*([\d.,]+)")
YEAR = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
SEARCH_BLOCK = re.compile(r"^search\d+$")


def clean(value):
    # OPAC tables are padded with non-breaking spaces and hard line breaks.
    return re.sub(r"\s+", " ", (value or "").replace("\xa0", " ")).strip()


def to_int(value):
    digits = re.sub(r"\D", "", value or "")
    return int(digits) if digits else 0


def split_count(label):
    match = LABEL_COUNT.match(label)
    return (match.group(1).strip(), to_int(match.group(2))) if match else (label, 0)


def identifier(href):
    match = IDENT_IN_HREF.search(href or "")
    return match.group(1) if match else ""


def require_identifier(value):
    if not IDENT.fullmatch(value or ""):
        raise UserError("Kode katalog tidak valid.")
    return value


def cells_of(row):
    # Nested tables are common here; descendant <td> would merge unrelated fields.
    return row.find_all("td", recursive=False)


def cell_text(cell):
    # The detail page nests bare <tr> inside a <td> without a wrapping <table>,
    # so a plain get_text() would append the following fields to this value.
    clone = copy.copy(cell)
    for nested in clone.find_all(["table", "tr"]):
        nested.decompose()
    return clean(clone.get_text(" "))


def label_pairs(rows):
    pairs = {}
    for row in rows:
        cells = cells_of(row)
        if len(cells) >= 2:
            key = clean(cells[0].get_text(" ")).lower()
            if key and key not in pairs:
                pairs[key] = cell_text(cells[1])
    return pairs


def faculties(session):
    """Faculties with their study programs, read from the public indexing page."""
    soup, _ = session.html(OPAC + "/browsev2/view-faculty-indexing")
    result = []
    for heading in soup.select("h2"):
        label = clean(heading.get_text())
        if not label:
            continue
        # Each faculty owns the next table; a heading without one is a section title.
        following = heading.find_next(["h2", "table"])
        if following is None or following.name != "table":
            continue
        programs = []
        for row in following.select("tr"):
            link = row.select_one("a[href*='prodiId=']")
            if link is None:
                continue
            program_id = parse_qs(urlsplit(link.get("href", "")).query).get("prodiId", [""])[0]
            cells = [clean(cell.get_text(" ")) for cell in cells_of(row)]
            name = cells[0] if cells else ""
            # Unassigned rows carry an empty prodiId and a "--" label.
            if not program_id.isdigit() or name in ("", "--"):
                continue
            programs.append({"id": program_id, "name": name,
                             "total": to_int(cells[1]) if len(cells) > 1 else 0})
        if programs:
            name, total = split_count(label)
            result.append({"name": name, "total": total, "programs": programs})
    if not result:
        raise UserError("Daftar fakultas tidak dapat dibaca. Struktur halaman OPAC mungkin berubah.")
    return result


def program_works(session, program_id):
    """The works the OPAC lists for one study program, newest first."""
    if not str(program_id).isdigit():
        raise UserError("Kode program studi tidak valid.")
    soup, _ = session.html(
        f"{OPAC}/browsev2/view-faculty-result-indexing?prodiId={program_id}")
    items, seen = [], set()
    for row in soup.select("tr"):
        link = row.select_one("a[href*='detail-opac']")
        if link is None:
            continue
        ident = identifier(link.get("href", ""))
        if not ident or ident in seen:
            continue
        cells = [clean(cell.get_text(" ")) for cell in cells_of(row)]
        if len(cells) < 3:
            continue
        seen.add(ident)
        items.append({"id": ident, "title": cells[0], "author": cells[1],
                      "year": cells[2], "material": ""})
    return {"items": items, "total": len(items)}


def normalize_query(keyword, field, material, page, limit):
    return (clean(keyword)[:200],
            field if field in FIELD_VALUES else "Semua Ruas",
            material if material in MATERIAL_VALUES else "Semua Jenis Bahan",
            max(1, min(int(page or 1), 10_000)),
            max(1, min(int(limit or 20), MAX_LIMIT)))


def search_page(session, keyword, field, material, page, limit):
    """One search request. Callers must page through a Searcher, not this directly."""
    query = urlencode({"action": "pencarianSederhana", "katakunci": keyword,
                       "ruas": field, "bahan": material, "page": page, "limit": limit})
    soup, _ = session.html(f"{OPAC}/pencarian-sederhana?{query}")

    items = []
    for block in soup.find_all("div", id=SEARCH_BLOCK):
        link = block.select_one("a.topnav-content[href*='detail-opac']")
        if link is None:
            continue
        ident = identifier(link.get("href", ""))
        if not ident:
            continue
        pairs = label_pairs(block.select("table tr"))
        published = pairs.get("penerbitan", "")
        year = YEAR.search(published)
        items.append({"id": ident, "title": clean(link.get_text()),
                      "author": pairs.get("pengarang", ""),
                      "year": year.group(1) if year else "",
                      "material": pairs.get("jenis bahan", "")})

    shown = SHOWING.search(soup.get_text(" ", strip=True))
    total = to_int(shown.group(3)) if shown else len(items)
    return {"items": items, "page": page, "limit": limit, "total": total,
            "pages": max(1, -(-total // limit)) if total else 1,
            "first": to_int(shown.group(1)) if shown else 0,
            "last": to_int(shown.group(2)) if shown else len(items)}


class Searcher:
    """Pages through search results correctly despite the OPAC's server-side state.

    The catalogue caches one result set per cookie jar. A session that has not
    requested page 1 of the current query answers deeper pages with page 1's rows
    under a correct-looking header, and a session whose query changed keeps
    reporting the previous result count. So: one session per query, primed at
    page 1, rebuilt whenever the query changes.
    """

    def __init__(self, proxy=None):
        self._proxy = proxy
        self._key = None
        self._session = None

    def close(self):
        if self._session is not None:
            self._session.close()
        self._session, self._key = None, None

    def search(self, keyword="", field="Semua Ruas", material="Semua Jenis Bahan",
               page=1, limit=20):
        keyword, field, material, page, limit = normalize_query(
            keyword, field, material, page, limit)
        key = (keyword, field, material, limit)
        try:
            if key != self._key or self._session is None:
                self.close()
                self._session = Session(proxy=self._proxy)
                self._key = key
                primed = search_page(self._session, keyword, field, material, 1, limit)
                if page == 1:
                    return primed
            return search_page(self._session, keyword, field, material, page, limit)
        except Exception:
            # A half-used session would keep answering with stale totals.
            self.close()
            raise


def detail(session, ident):
    """Bibliographic detail for one catalogue record."""
    require_identifier(ident)
    soup, final = session.html(f"{OPAC}/detail-opac?id={ident}")
    table = soup.select_one("table.table-striped")
    pairs = label_pairs(table.select("tr")) if table else {}
    if not pairs.get("judul"):
        raise UserError("Rekod katalog tidak ditemukan atau strukturnya berubah.")
    published = pairs.get("penerbitan", "")
    year = YEAR.search(published)
    # Anonymous visitors get a tampilLogin() stub instead of the reader link.
    has_reader = bool(soup.find(string=re.compile(r"Baca\s*Online", re.I)))
    return {"id": ident, "url": final, "title": pairs.get("judul", ""),
            "author": pairs.get("pengarang", ""),
            "advisor": pairs.get("dosen pembimbing", ""),
            "program": pairs.get("program studi", ""),
            "faculty": pairs.get("fakultas", ""),
            "subject": pairs.get("subjek", ""),
            "language": pairs.get("bahasa", ""),
            "published": published, "year": year.group(1) if year else "",
            "has_reader": has_reader}
