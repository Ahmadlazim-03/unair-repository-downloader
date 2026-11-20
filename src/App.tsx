import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDownToLine, ArrowLeft, BookOpen, Check, CheckCircle2, ChevronDown, ChevronRight,
  CircleHelp, FileText, FolderOpen, GraduationCap, Layers, LoaderCircle, LockKeyhole,
  LogOut, Search,
  ShieldCheck, Trash2, TriangleAlert, User, Wifi, WifiOff, X,
} from 'lucide-react';
import {
  api, Connectivity, Detail, Faculty, Health, Options, Program, Progress, SavedFile,
  Ticket, Work,
} from './api';
import { closeApproval, openApproval, revealFile } from './shell';

const TERMINAL = ['done', 'error', 'cancelled'];
// A program can hold well over a thousand works; keep the DOM small and let the filter do the rest.
const RENDER_LIMIT = 300;
const STAGES = [
  { id: 'auth', name: 'Akses dokumen' },
  { id: 'download', name: 'Ambil halaman' },
  { id: 'assemble', name: 'Susun PDF' },
];

const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

/* ── login ─────────────────────────────────────────────────────────────── */

function LoginScreen({ link, health, onRecheck, onSignedIn }: {
  link: Connectivity | null; health: Health; onRecheck: () => void;
  onSignedIn: (name: string, vpn: boolean, warning: string) => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState('');
  const [error, setError] = useState('');
  // With automatic VPN there is nothing for the user to fix, so an unreachable
  // catalogue is only a hard blocker when no tunnel can be built.
  const autoVpn = health.vpn_enabled && health.wireproxy_available;
  const blocked = link !== null && !link.reachable && !autoVpn;

  async function waitForApproval() {
    // The eduVPN window is the member's own consent step; poll until it lands.
    const deadline = Date.now() + 6 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise(r => setTimeout(r, 1200));
      let status;
      try { status = await api.vpnStatus(); } catch { continue; }
      if (status.state === 'active') { await closeApproval(); return true; }
      if (status.state === 'error') { await closeApproval(); throw new Error(status.message); }
      if (status.state === 'connecting') setStep('Menyambungkan tunnel kampus…');
    }
    await closeApproval();
    throw new Error('Persetujuan eduVPN tidak selesai. Coba masuk lagi.');
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true); setError('');
    setStep('Memeriksa akun…');
    try {
      const result = await api.login(username, password);
      if (result.connecting) {
        // A stored eduVPN token: no approval window needed this time.
        setStep('Menyambungkan tunnel kampus…');
        await waitForApproval();
        setPassword('');
        onSignedIn(username, true, '');
        return;
      }
      if (result.needs_approval && result.authorize_url) {
        const where = await openApproval(result.authorize_url, username, password);
        setStep(where === 'window' ? 'Menunggu persetujuan di jendela eduVPN…'
                                   : 'Menunggu persetujuan di tab eduVPN…');
        await waitForApproval();
        setPassword('');
        onSignedIn(username, true, '');
        return;
      }
      setPassword('');
      onSignedIn(result.username || username, !!result.vpn_active, result.warning || '');
    } catch (e) { setError(message(e, 'Login gagal.')); }
    finally { setBusy(false); setStep(''); }
  }

  return <div className="login-shell">
    <section className="intro">
      <div className="eyebrow"><span /> UNTUK RUANG BELAJAR ANDA</div>
      <h1>Jelajahi repository,<br />simpan yang Anda butuhkan<span>.</span></h1>
      <p>Telusuri katalog UNAIR per fakultas dan program studi, atau cari langsung ke seluruh
        koleksi. Pilih dokumen yang berhak Anda akses, lalu simpan menjadi satu PDF.</p>
      <ul className="intro-points">
        <li><Check size={15} /> Berjalan di komputer Anda sendiri</li>
        <li><Check size={15} /> Memakai koneksi VPN kampus Anda</li>
        <li><Check size={15} /> Kredensial tidak dikirim ke server mana pun</li>
      </ul>
    </section>
    <section className="form-card login-card">
      <div className="card-heading">
        <div className="icon-tile"><LockKeyhole size={22} /></div>
        <div><h2>Masuk akun kampus</h2><p>Gunakan NIM dan password repository.</p></div>
      </div>
      <div className={`link-state ${blocked ? 'bad' : link ? 'good' : ''}`}>
        {link === null ? <><LoaderCircle size={16} className="spin" /> Memeriksa koneksi ke kampus…</>
          : link.reachable ? <><Wifi size={16} /> Repository terjangkau</>
            : autoVpn ? <><ShieldCheck size={16} /> VPN kampus disambungkan saat Anda masuk — setujui sekali di jendela eduVPN</>
              : <><WifiOff size={16} /> <span>{link.message || 'Repository tidak terjangkau.'}</span>
                <button type="button" onClick={onRecheck}>Periksa lagi</button></>}
      </div>
      <form onSubmit={submit}>
        <fieldset disabled={busy || blocked}>
          <label htmlFor="nim">NIM / username</label>
          <div className="input-icon"><User size={17} />
            <input id="nim" autoComplete="username" placeholder="Masukkan NIM Anda" required
              maxLength={128} value={username} onChange={e => setUsername(e.target.value)} /></div>
          <label htmlFor="pass">Password</label>
          <div className="input-icon"><LockKeyhole size={17} />
            <input id="pass" type="password" autoComplete="current-password" required maxLength={256}
              placeholder="Password akun kampus" value={password} onChange={e => setPassword(e.target.value)} /></div>
          <div className="privacy-note"><ShieldCheck size={18} />
            <p>Aplikasi ini berjalan di komputer Anda. Kredensial dipakai untuk login resmi ke
              repository lewat VPN kampus, disimpan hanya di memori, dan hilang saat aplikasi ditutup.</p></div>
          <button className="primary" type="submit">
            {busy ? <><LoaderCircle className="spin" size={18} /> {step || 'Memeriksa…'}</>
              : <>Masuk <ChevronRight size={18} /></>}
          </button>
          {busy && <div className="progress-track indeterminate" style={{ marginTop: 12 }}>
            <span /></div>}
        </fieldset>
      </form>
      {error && <p className="inline-error" role="alert"><TriangleAlert size={16} /> {error}</p>}
    </section>
  </div>;
}

/* ── shared pieces ─────────────────────────────────────────────────────── */

function WorkList({ items, selected, onPick }: {
  items: Work[]; selected: string; onPick: (w: Work) => void;
}) {
  if (!items.length) return <p className="empty-line">Tidak ada dokumen yang cocok.</p>;
  return <ul className="work-list">
    {items.map(work => <li key={work.id}>
      <button className={work.id === selected ? 'active' : ''} onClick={() => onPick(work)}>
        <span className="work-title">{work.title}</span>
        <span className="work-meta">
          {work.author && <span>{work.author}</span>}
          {work.year && <span className="year">{work.year}</span>}
          {work.material && <span className="tag">{work.material}</span>}
        </span>
      </button>
    </li>)}
  </ul>;
}

function Pagination({ page, pages, onGo }: { page: number; pages: number; onGo: (p: number) => void }) {
  if (pages <= 1) return null;
  const around = [page - 2, page - 1, page, page + 1, page + 2].filter(p => p >= 1 && p <= pages);
  const numbers = Array.from(new Set([1, ...around, pages])).sort((a, b) => a - b);
  return <nav className="pager">
    <button disabled={page <= 1} onClick={() => onGo(page - 1)}>Sebelumnya</button>
    <span className="pager-numbers">
      {numbers.map((n, i) => <React.Fragment key={n}>
        {i > 0 && n - numbers[i - 1] > 1 && <em>…</em>}
        <button className={n === page ? 'current' : ''} onClick={() => onGo(n)}>{n}</button>
      </React.Fragment>)}
    </span>
    <button disabled={page >= pages} onClick={() => onGo(page + 1)}>Berikutnya</button>
  </nav>;
}

/* ── browse by faculty ─────────────────────────────────────────────────── */

function FacultyBrowser({ selected, onPick }: {
  selected: string; onPick: (w: Work) => void;
}) {
  const [faculties, setFaculties] = useState<Faculty[] | null>(null);
  const [open, setOpen] = useState('');
  const [program, setProgram] = useState<(Program & { faculty: string }) | null>(null);
  const [works, setWorks] = useState<Work[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [year, setYear] = useState('');

  useEffect(() => {
    let alive = true;
    api.faculties()
      .then(r => { if (alive) setFaculties(r.faculties); })
      .catch(e => { if (alive) setError(message(e, 'Daftar fakultas gagal dimuat.')); });
    return () => { alive = false; };
  }, []);

  async function openProgram(faculty: string, item: Program) {
    setProgram({ ...item, faculty }); setLoading(true); setError(''); setWorks([]);
    setFilter(''); setYear('');
    try {
      setWorks((await api.program(item.id)).items);
    } catch (e) { setError(message(e, 'Daftar dokumen gagal dimuat.')); }
    finally { setLoading(false); }
  }

  if (program) {
    const years = Array.from(new Set(works.map(w => w.year).filter(Boolean))).sort().reverse();
    const needle = filter.trim().toLowerCase();
    const shown = works.filter(w =>
      (!year || w.year === year) &&
      (!needle || w.title.toLowerCase().includes(needle) || w.author.toLowerCase().includes(needle)));
    return <>
      <div className="panel-head">
        <button className="text-button" onClick={() => setProgram(null)}><ArrowLeft size={15} /> Semua fakultas</button>
        <div><h3>{program.name}</h3><p>{program.faculty}</p></div>
      </div>
      {loading ? <p className="empty-line"><LoaderCircle size={16} className="spin" /> Memuat dokumen…</p> : <>
        <div className="filter-row">
          <div className="input-icon small"><Search size={15} />
            <input placeholder="Saring judul atau penulis" value={filter} onChange={e => setFilter(e.target.value)} /></div>
          <select value={year} onChange={e => setYear(e.target.value)}>
            <option value="">Semua tahun</option>
            {years.map(y => <option key={y} value={y}>{y}</option>)}
          </select>
          <span className="count">{shown.length.toLocaleString('id-ID')} dari {works.length.toLocaleString('id-ID')}</span>
        </div>
        {error && <p className="inline-error"><TriangleAlert size={16} /> {error}</p>}
        {shown.length > RENDER_LIMIT && <p className="notice"><CircleHelp size={16} />
          Menampilkan {RENDER_LIMIT} teratas agar tetap ringan. Persempit dengan saringan judul,
          penulis, atau tahun untuk melihat sisanya.</p>}
        <WorkList items={shown.slice(0, RENDER_LIMIT)} selected={selected} onPick={onPick} />
      </>}
    </>;
  }

  if (error && !faculties) return <p className="inline-error"><TriangleAlert size={16} /> {error}</p>;
  if (!faculties) return <p className="empty-line"><LoaderCircle size={16} className="spin" /> Memuat daftar fakultas…</p>;

  return <ul className="faculty-list">
    {faculties.map(faculty => <li key={faculty.name}>
      <button className="faculty-head" onClick={() => setOpen(open === faculty.name ? '' : faculty.name)}>
        <ChevronDown size={16} className={open === faculty.name ? 'turn' : ''} />
        <GraduationCap size={17} />
        <span>{faculty.name}</span>
        <em>{faculty.total.toLocaleString('id-ID')}</em>
      </button>
      {open === faculty.name && <ul className="program-list">
        {faculty.programs.map(p => <li key={p.id}>
          <button onClick={() => openProgram(faculty.name, p)}>
            <Layers size={15} /><span>{p.name}</span><em>{p.total.toLocaleString('id-ID')}</em>
          </button>
        </li>)}
      </ul>}
    </li>)}
  </ul>;
}

/* ── search the whole catalogue ────────────────────────────────────────── */

function CatalogSearch({ options, selected, onPick }: {
  options: Options | null; selected: string; onPick: (w: Work) => void;
}) {
  const [keyword, setKeyword] = useState('');
  const [field, setField] = useState('Semua Ruas');
  const [material, setMaterial] = useState('SKPS');
  const [limit, setLimit] = useState(20);
  const [result, setResult] = useState<import('./api').SearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(0);

  const run = useCallback(async (page: number) => {
    const ticket = ++active.current;
    setLoading(true); setError('');
    try {
      const next = await api.search({ keyword, field, material, page, limit });
      if (ticket === active.current) setResult(next);
    } catch (e) {
      if (ticket === active.current) { setError(message(e, 'Pencarian gagal.')); setResult(null); }
    } finally { if (ticket === active.current) setLoading(false); }
  }, [keyword, field, material, limit]);

  return <>
    <form className="search-form" onSubmit={e => { e.preventDefault(); void run(1); }}>
      <div className="input-icon"><Search size={17} />
        <input placeholder="Kata kunci judul, penulis, atau subjek" maxLength={200}
          value={keyword} onChange={e => setKeyword(e.target.value)} /></div>
      <div className="search-controls">
        <select value={field} onChange={e => setField(e.target.value)}>
          {options?.fields.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <select value={material} onChange={e => setMaterial(e.target.value)}>
          {options?.materials.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <select value={limit} onChange={e => setLimit(Number(e.target.value))}>
          {[10, 20, 50, 100].map(n => <option key={n} value={n}>{n} / halaman</option>)}
        </select>
        <button className="primary compact" type="submit" disabled={loading}>
          {loading ? <LoaderCircle size={16} className="spin" /> : <Search size={16} />} Cari
        </button>
      </div>
    </form>
    {error && <p className="inline-error"><TriangleAlert size={16} /> {error}</p>}
    {loading && <p className="empty-line"><LoaderCircle size={16} className="spin" /> Mencari…</p>}
    {!loading && result && <>
      <p className="result-count">
        {result.total ? <>Menampilkan <strong>{result.first}–{result.last}</strong> dari <strong>{result.total.toLocaleString('id-ID')}</strong> hasil</>
          : 'Tidak ada hasil untuk pencarian ini.'}
      </p>
      <WorkList items={result.items} selected={selected} onPick={onPick} />
      <Pagination page={result.page} pages={result.pages} onGo={p => void run(p)} />
    </>}
    {!loading && !result && !error && <p className="empty-line">Masukkan kata kunci untuk mencari seluruh katalog.</p>}
  </>;
}

/* ── detail + download ─────────────────────────────────────────────────── */

function DocumentPanel({ id, retention }: { id: string; retention: number }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<SavedFile | null>(null);
  const latest = useRef<Ticket | null>(null);
  useEffect(() => { latest.current = ticket; }, [ticket]);

  useEffect(() => {
    if (!id) { setDetail(null); return; }
    let alive = true;
    // Moving to another document abandons the running job, otherwise it would keep
    // the single worker slot and the next download would be refused.
    if (latest.current) { void api.deleteJob(latest.current).catch(() => undefined); }
    setLoading(true); setError(''); setDetail(null);
    setTicket(null); setProgress(null); setSaved(null);
    api.detail(id)
      .then(d => { if (alive) setDetail(d); })
      .catch(e => { if (alive) setError(message(e, 'Detail dokumen gagal dimuat.')); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [id]);

  useEffect(() => {
    if (!ticket) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await api.jobStatus(ticket!);
        if (stopped) return;
        setProgress(next); setError('');
        if (TERMINAL.includes(next.state)) return;
      } catch (e) {
        if (stopped) return;
        setError(message(e, 'Koneksi ke proses terputus.'));
        if (Date.now() > ticket!.expires_at * 1000) return;
      }
      timer = setTimeout(poll, 1600);
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [ticket]);

  const done = progress?.state === 'done';
  const failed = ['error', 'cancelled'].includes(progress?.state || '');
  const stage = done ? STAGES.length : STAGES.findIndex(s => s.id === progress?.state);
  // Until the reader reports its page count there is nothing to measure, so the
  // bar sweeps instead of sitting still at zero.
  const counted = !!progress?.total;
  const percent = done ? 100 : counted ? Math.round((progress!.current / progress!.total) * 95) : 0;

  async function start() {
    setError('');
    try { setProgress(null); setTicket(await api.createJob(id)); }
    catch (e) { setError(message(e, 'Tidak dapat memulai proses.')); }
  }
  async function save() {
    if (!ticket) return;
    setSaving(true); setError('');
    try {
      // The app writes the file itself: a desktop window has no download manager,
      // so a blob link would click through without producing anything.
      setSaved(await api.savePdf(ticket));
    } catch (e) { setError(message(e, 'Penyimpanan gagal.')); }
    finally { setSaving(false); }
  }
  async function discard() {
    if (ticket) { try { await api.deleteJob(ticket); } catch { /* already gone */ } }
    setTicket(null); setProgress(null); setSaved(null);
  }

  if (!id) return <div className="empty-state">
    <div className="paper-stack"><div className="paper back" /><div className="paper front">
      <FileText size={34} /><span /><span /><span /></div><span className="pdf-badge">PDF</span></div>
    <h3>Pilih satu dokumen.</h3>
    <p>Detail dan tombol unduh<br />akan muncul di sini.</p>
  </div>;

  return <div className="doc-panel" aria-live="polite">
    {loading && <p className="empty-line"><LoaderCircle size={16} className="spin" /> Memuat detail…</p>}
    {detail && <>
      <h3 className="doc-title">{detail.title}</h3>
      <dl className="doc-meta">
        {detail.author && <><dt>Penulis</dt><dd>{detail.author}</dd></>}
        {detail.advisor && <><dt>Pembimbing</dt><dd>{detail.advisor}</dd></>}
        {detail.program && <><dt>Program studi</dt><dd>{detail.program}</dd></>}
        {detail.faculty && <><dt>Fakultas</dt><dd>{detail.faculty}</dd></>}
        {detail.year && <><dt>Tahun</dt><dd>{detail.year}</dd></>}
        {detail.subject && <><dt>Subjek</dt><dd>{detail.subject}</dd></>}
      </dl>

      {!ticket && <>
        {detail.has_reader
          ? <button className="primary" onClick={start}><ArrowDownToLine size={18} /> Unduh sebagai PDF</button>
          : <p className="notice"><CircleHelp size={16} /> Dokumen ini tidak menyediakan bacaan online, jadi tidak ada halaman yang bisa disusun.</p>}
        <p className="consent-note">Gunakan untuk dokumen yang berhak Anda akses dan simpan.</p>
      </>}

      {ticket && <div className="job-block">
        {done ? <>
          <div className="success-icon"><CheckCircle2 size={30} /></div>
          <h4>Dokumen siap.</h4>
          <div className="file-info"><FileText size={22} /><div>
            <strong>{progress?.result?.pages} halaman</strong>
            <small>{((progress?.result?.bytes || 0) / 1048576).toFixed(1)} MB · PDF gambar</small>
          </div><span>PDF</span></div>
          {saved ? <div className="saved-box">
            <p className="saved-head"><Check size={15} /> Tersimpan sebagai <strong>{saved.name}</strong></p>
            <p className="saved-path" title={saved.path}><FolderOpen size={13} /> {saved.folder}</p>
            <div className="saved-actions">
              <button className="text-button" onClick={() => void revealFile(saved.path)}>
                <FolderOpen size={14} /> Buka folder</button>
              <button className="text-button" onClick={save} disabled={saving}>
                <ArrowDownToLine size={14} /> Simpan salinan lagi</button>
            </div>
          </div> : <button className="primary" onClick={save} disabled={saving}>
            {saving ? <LoaderCircle className="spin" size={18} /> : <ArrowDownToLine size={18} />} Simpan PDF
          </button>}
          <p className="expiry">Hasil otomatis dihapus dari folder sementara setelah {Math.round(retention / 60)} menit.
            File yang sudah Anda simpan tetap ada.</p>
        </> : <>
          <div className={`progress-icon ${failed ? 'failed' : ''}`}>
            {failed ? <X size={24} /> : <LoaderCircle size={26} className="spin" />}</div>
          <h4>{failed ? 'Proses berhenti' : 'Menyiapkan dokumen'}</h4>
          <p className="progress-message">{progress?.message || 'Menghubungi repository…'}</p>
          {!failed && <>
            <div className={`progress-track ${counted ? '' : 'indeterminate'}`}>
              <span style={counted ? { width: `${percent}%` } : undefined} /></div>
            <div className="progress-caption">
              <span>{counted ? `${progress!.current} / ${progress!.total} halaman` : 'Menyiapkan…'}</span>
              {counted && <strong>{percent}%</strong>}
            </div>
            <ol className="stages">{STAGES.map((s, i) =>
              <li key={s.id} className={i < stage ? 'complete' : i === stage ? 'current' : ''}>
                <span>{i < stage ? <Check size={12} /> : i + 1}</span>{s.name}
              </li>)}</ol>
          </>}
        </>}
        {progress?.warning && <p className="notice"><TriangleAlert size={16} /> {progress.warning}</p>}
        <button className="text-button" onClick={discard}>
          <Trash2 size={14} /> {done ? 'Hapus hasil' : failed ? 'Tutup' : 'Batalkan'}
        </button>
      </div>}
    </>}
    {error && <p className="inline-error" role="alert"><TriangleAlert size={16} /> {error}</p>}
  </div>;
}

/* ── shell ─────────────────────────────────────────────────────────────── */

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [link, setLink] = useState<Connectivity | null>(null);
  const [options, setOptions] = useState<Options | null>(null);
  const [mode, setMode] = useState<'faculty' | 'search'>('faculty');
  const [selected, setSelected] = useState('');
  const [fatal, setFatal] = useState('');

  const checkLink = useCallback(() => {
    setLink(null);
    api.connectivity().then(setLink).catch(() =>
      setLink({ reachable: false, needs_vpn: true, message: 'Tidak dapat memeriksa koneksi.' }));
  }, []);

  useEffect(() => {
    api.health().then(setHealth).catch(() => setFatal('Server lokal tidak merespons. Tutup dan jalankan ulang aplikasi.'));
    api.options().then(setOptions).catch(() => undefined);
    checkLink();
  }, [checkLink]);

  async function signOut() {
    setSelected('');
    let warning = '';
    try { warning = (await api.logout()).warning || ''; } catch { /* clearing anyway */ }
    setHealth(h => (h ? { ...h, logged_in: false, username: '', vpn_active: false,
                          warning } : h));
    checkLink();
  }

  if (fatal) return <div className="fatal"><TriangleAlert size={22} /> {fatal}</div>;
  if (!health) return <div className="fatal"><LoaderCircle size={20} className="spin" /> Memuat…</div>;

  if (!health.logged_in) return <div className="app-shell">
    <Header />
    {health.warning && <p className="inline-error banner"><TriangleAlert size={16} /> {health.warning}</p>}
    <LoginScreen link={link} health={health} onRecheck={checkLink}
      onSignedIn={(name, vpn, warning) => setHealth({
        ...health, logged_in: true, username: name, vpn_active: vpn, warning })} />
    <Footer />
  </div>;

  return <div className="app-shell">
    <Header>
      {health.vpn_active && <span className="vpn-chip" title="Tunnel WireGuard aktif di komputer ini">
        <ShieldCheck size={14} /> VPN aktif</span>}
      <span className="who"><User size={15} /> {health.username}</span>
      <button className="text-button" onClick={signOut}><LogOut size={14} /> Keluar</button>
    </Header>
    {health.warning && <p className="inline-error banner"><TriangleAlert size={16} /> {health.warning}</p>}
    <main className="workspace">
      <section className="browse-card">
        <div className="tabs">
          <button className={mode === 'faculty' ? 'on' : ''} onClick={() => setMode('faculty')}>
            <GraduationCap size={16} /> Jelajahi fakultas</button>
          <button className={mode === 'search' ? 'on' : ''} onClick={() => setMode('search')}>
            <Search size={16} /> Cari katalog</button>
        </div>
        <div className="browse-body">
          {mode === 'faculty'
            ? <FacultyBrowser selected={selected} onPick={w => setSelected(w.id)} />
            : <CatalogSearch options={options} selected={selected} onPick={w => setSelected(w.id)} />}
        </div>
      </section>
      <aside className="output-card">
        <div className="output-top"><h2>Dokumen terpilih</h2></div>
        <DocumentPanel id={selected} retention={health.retention_seconds} />
        <div className="output-footer"><LockKeyhole size={15} />
          <span>{health.vpn_active ? 'VPN otomatis · ' : ''}berjalan lokal · hasil dihapus otomatis
            setelah {Math.round(health.retention_seconds / 60)} menit</span></div>
      </aside>
    </main>
    <Footer />
  </div>;
}

const Header = ({ children }: { children?: React.ReactNode }) => <header>
  <span className="brand"><span className="brand-mark"><BookOpen size={20} /></span>arsip<span className="brand-dot">.</span></span>
  <span className="header-note">REPOSITORY UNAIR</span>
  <span className="header-right">{children}</span>
</header>;

const Footer = () => <footer>
  <span className="brand small">arsip.</span>
  <span>Proyek independen · bukan layanan resmi Universitas Airlangga</span>
</footer>;
