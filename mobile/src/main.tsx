import {type FormEvent, type ReactNode, useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {api, type Connection, useConnection, useView} from './connection';
import {currentIstanbulMinute, DailyScores, initialDailyScoreFilters, IstanbulClock} from './daily-scores';
import {HistoricalRounds} from './round-id-history';
import {RoundExplorer} from './round-explorer';
import {type ReferenceRound} from './round-comparison';
import './style.css';

const names = ['Dashboard', 'Daily Scores', 'Round Explorer', 'Round Comparison', 'Browser', 'Live Monitor', 'Formula Laboratory', 'Formula Comparison',
  'Leaderboard', 'Temporal Analysis', 'Database', 'Settings'] as const;
type Page = typeof names[number];
type Value = number | string | boolean | null | undefined;
type Fields = Record<string, Value>;
type Round = {id: string; occurrence_id?: string; started_utc: string; multiplier: number};
type ReplayRow = {id: string; started_utc: string; actual: number; predicted: number; error: number;
  relative_error: number; within: boolean};
type Overview = {latest?: Round; total: number; summary: Fields; quality: Fields;
  groups: (Fields & {group: string; median: number})[]; collector: {state: string}; as_of_utc: string};
type Candidate = {id: string; method?: string; family: string; version: string; metrics: Fields;
  archived_metrics: Fields; expression?: string; type: string; status?: string; has_trace: boolean};
type Review = {archive?: Fields; shared_rounds: number; baseline?: Fields; items: Candidate[];
  rows: ReplayRow[]; next: number | null; selected_metrics?: Fields};
type Listing<T, Cursor = number> = {items: T[]; next: Cursor | null; total?: number};
type Research = Fields & {dataset?: Fields; scores?: Fields[]};
type TemporalDay = {date: string; stage: string; n: number; hits: number;
  hours: {hour: number; n: number; hits: number; occupied_minutes: number}[]};
type TemporalSummary = {threshold: number; zone: string; conclusion: string; days: TemporalDay[];
  patterns: {window: string; status: string; weekday?: number; threshold?: number; endpoint?: string; holdout_n: number}[]};
type VerifiedStudy = {method: string; version: string; sample_size: number; created: string;
  result_sha256: string; verification_sha256: string; temporal?: TemporalSummary};
type PublishedReport = {id: string; task: string; question: string; status: string; limitations: string;
  findings: {provider: string; execution: string; claim: string | null; verification: string; reference: string;
    tool_calls: number; usage: Record<string, number>}[];
  disagreements: {left: number; right: number; resolved: boolean}[]};
type Estimate = Fields & {formulas?: Record<string, Fields>; automatic?: Fields};
type Item = {key: string; name: string; family: string; version: string; description: string;
  domain: string; validation: string; availability: string; implementation: string};

const dateFormat = new Intl.DateTimeFormat('en-GB', {timeZone: 'Europe/Istanbul', dateStyle: 'medium', timeStyle: 'medium'});
const numberFormat = new Intl.NumberFormat('en-GB', {maximumFractionDigits: 3});
const when = (date?: string) => date ? dateFormat.format(new Date(date)) : '—';
const show = (value: Value) => typeof value === 'number' ? numberFormat.format(value) : String(value ?? '—');
const mult = (value: Value) => value == null ? '—' : show(value) + '×';
const windows = [['900', '15 minutes'], ['1800', '30 minutes'], ['3600', '1 hour'], ['21600', '6 hours'],
  ['86400', '24 hours'], ['604800', '7 days'], ['2592000', '30 days'], ['0', 'All time']];
const groups = ['Hour of day', 'Minute of hour', 'Day of week', 'Date', '15-minute bins', 'Previous days',
  'Previous weeks', 'Previous months'];
const statuses: Record<string, string> = {live: 'Capture connected', waiting: 'Awaiting or reconnecting',
  idle: 'Capture idle', error: 'Capture error', unreported: 'Windows collector status unavailable'};

function Panel({title, children, lead = false}: {title: string; children: ReactNode; lead?: boolean}) {
  return <section className={'panel' + (lead ? ' lead' : '')}><h2>{title}</h2>{children}</section>;
}

function Metrics({items}: {items: [string, Value][]}) {
  return <dl className="metrics">{items.map(([key, value]) =>
    <div key={key}><dt>{key}</dt><dd>{show(value)}</dd></div>)}</dl>;
}

function Info({items}: {items: Fields}) {
  return <dl className="info">{Object.entries(items).filter(([, value]) => value != null).map(([key, value]) =>
    <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{show(value)}</dd></div>)}</dl>;
}

function View<T>({view, children}: {view: {data?: T; error?: string; cached?: boolean; saved?: number};
  children: (data: T) => ReactNode}) {
  if (view.error) return <p className="notice" role="status">{view.error}</p>;
  if (!view.data) return <p className="notice" role="status">Reading saved Windows data…</p>;
  return <>{view.cached && view.saved && <p className="notice" role="status">Cached · saved {when(new Date(view.saved).toISOString())} Istanbul</p>}
    {children(view.data)}</>;
}

function Chart({points, title}: {points: {label: string; value: number; second?: number}[]; title: string}) {
  const [selection, select] = useState(0);
  const [log, setLog] = useState(false);
  if (!points.length) return <p className="muted">No points in this view.</p>;
  const i = Math.min(selection, points.length - 1);
  const current = points[i];
  const transform = (value: number) => log ? Math.log10(Math.max(value, 1)) : value;
  const max = Math.max(...points.map(point => Math.max(transform(point.value), transform(point.second ?? 0))), 1);
  const y = (value: number) => 112 - 91 * transform(value) / max;
  const x = (index: number) => 15 + index * (290 / Math.max(1, points.length - 1));
  const trace = (field: 'value' | 'second') => points.map((p, j) => `${x(j)},${y(p[field] ?? 0)}`).join(' ');
  return <figure aria-label={title}>
    <div className="chart-tools"><span>{points.length} points</span>
      <button type="button" className="quiet" onClick={() => setLog(!log)}>{log ? 'Log scale' : 'Linear scale'}</button></div>
    <svg className="trace" viewBox="0 0 320 126" role="img" aria-label={title}
      onPointerDown={event => {
        const matrix = event.currentTarget.getScreenCTM();
        if (matrix) {
          const position = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
          const index = Math.round((position.x - 15) * Math.max(1, points.length - 1) / 290);
          select(Math.max(0, Math.min(points.length - 1, index)));
        }
      }}>
      {[22, 52, 82, 112].map(line => <path className="gridline" d={`M15 ${line}H305`} key={line} />)}
      <path className="cursor" d={`M${x(i)} 13V113`} />
      <polyline points={trace('value')} className="actual" />
      {current.second !== undefined && <polyline points={trace('second')} className="predicted" />}
      <circle cx={x(i)} cy={y(current.value)} r="4" className="point" />
    </svg>
    <input type="range" aria-label={title + ' point'} min={0} max={points.length - 1} value={i}
      onChange={event => select(Number(event.target.value))} />
    <figcaption>{current.label} · {current.second !== undefined ? 'Actual ' : ''}{mult(current.value)}
      {current.second !== undefined && <> · <span className="green">Estimate {mult(current.second)}</span></>}</figcaption>
  </figure>;
}

function RoundList({rows}: {rows: Round[]}) {
  return rows.length ? <ul className="rows">{rows.map(row => <li key={row.occurrence_id ?? row.id}><div><strong>{row.id}</strong>
    <small>{when(row.started_utc)} Istanbul</small></div><b>{mult(row.multiplier)}</b></li>)}</ul> :
    <p className="muted">No verified completed rounds.</p>;
}

function Dashboard({connection, openScores}: {connection: Connection; openScores: () => void}) {
  const overview = useView<Overview>(connection, 'overview');
  const rounds = useView<Listing<Round>>(connection, 'rounds?limit=30');
  return <>
    <View view={overview}>{data =>
      <Panel title="Latest verified result" lead><div className="primary">{mult(data.latest?.multiplier)}</div>
        <p className="muted">{data.latest ? when(data.latest.started_utc) + ' Istanbul · ' + data.latest.id :
          'Waiting for a verified start and result.'}</p>
        <Metrics items={[[ 'Verified rounds', data.total], ['24-hour median', mult(data.summary.median)]]} />
      </Panel>}</View>
    <View view={rounds}>{data => <Panel title="Completed round history">
      <Chart title="Completed round history" points={data.items.slice().reverse().map(row => ({label: row.id, value: row.multiplier}))} />
      <RoundList rows={data.items.slice(0, 4)} />
      <button type="button" onClick={openScores}>Daily Scores</button></Panel>}</View>
    {overview.data && <Panel title="Collector"><p>{statuses[overview.data.collector.state]}</p>
      <Metrics items={[[ 'Overdue results', overview.data.quality.overdue], ['Recent gaps', overview.data.quality.gaps]]} /></Panel>}
  </>;
}

function Pager<T>({history, setHistory, next}: {history: T[]; setHistory: (value: T[]) => void; next?: T | null}) {
  return <div className="pager"><button disabled={history.length === 0} onClick={() => setHistory(history.slice(0, -1))}>Newer</button>
    <span>Page {history.length + 1}</span><button disabled={next == null}
      onClick={() => { if (next != null) setHistory([...history, next]); }}>Older</button></div>;
}

function LiveMonitor({connection}: {connection: Connection}) {
  const [tab, setTab] = useState('Completed');
  const [history, setHistory] = useState<[number, string][]>([]);
  const [saved, setSaved] = useState<number[]>([]);
  const [legacy, setLegacy] = useState<number[]>([]);
  const current = history.at(-1);
  const rounds = useView<Listing<Round, [number, string]>>(connection, tab === 'Completed'
    ? 'rounds?limit=30' + (current ? `&before=${current[0]}&identifier=${current[1]}` : '') : '', !current);
  const archive = tab === 'Archived estimates';
  const estimatedPath = archive ? 'estimates' + (saved.length ? '?before=' + saved.at(-1) : '')
    : tab === 'Legacy history' ? 'legacy' + (legacy.length ? '?offset=' + legacy.at(-1) : '') : '';
  const estimateCursor = archive ? saved : legacy;
  const estimates = useView<Listing<Estimate>>(connection, estimatedPath, !estimateCursor.length);
  return <>
    <Tabs values={['Completed', 'Archived estimates', 'Legacy history']} selected={tab} choose={setTab} />
    {tab === 'Completed' ? <View view={rounds}>{data => <Panel title="Verified observations">
      <p className="muted">{show(data.total)} completed rounds</p><RoundList rows={data.items} />
      <Pager history={history} setHistory={setHistory} next={data.next} /></Panel>}</View>
      : <View view={estimates}>{data => <Panel title={tab}>
        <p className="muted">Saved research. Timing and validation labels follow the Windows archive.</p>
        {!data.items.length && <p className="muted">No saved estimates.</p>}
        {data.items.map((row, i) => <details key={String(row.id ?? i)}><summary>{show(row.round_id)} · {show(row.status ?? row.kind)}</summary>
          <Info items={{published: when(row.created as string), cutoff: when(row.cutoff as string), actual: mult(row.actual),
            estimate: row.estimated_multiplier == null ? undefined : mult(row.estimated_multiplier),
            method: row.multiplier_method, lead_seconds: row.lead_seconds}} />
          {row.automatic && Object.keys(row.automatic).length > 0 && <><h3>Automatic formula</h3><Info items={row.automatic} /></>}
          {Object.entries(row.formulas ?? {}).map(([name, values]) => <div key={name}><h3>{name}</h3><Info items={values} /></div>)}
        </details>)}
        <Pager history={estimateCursor} setHistory={archive ? setSaved : setLegacy} next={data.next} />
      </Panel>}</View>}
  </>;
}

function Tabs({values, selected, choose}: {values: string[]; selected: string; choose: (name: string) => void}) {
  return <div className="tabs" aria-label="Workspace views">{values.map(value =>
    <button type="button" key={value} aria-pressed={value === selected} onClick={() => choose(value)}>{value}</button>)}</div>;
}

function PublishedResearch({connection}: {connection: Connection}) {
  const [history, setHistory] = useState<number[]>([]);
  const cursor = history.at(-1);
  const view = useView<Listing<PublishedReport>>(connection,
    'ai-reports' + (cursor ? '?before=' + cursor : ''), false);
  return <Panel title="Approved AI reports">
    {view.cached ? <p className="notice" role="status">Reconnect to Windows to read approved reports.</p>
      : <View view={view}>{data => <>
        {!data.items.length && <p className="muted">No approved reports on this page. Publish a Research Center export from Windows.</p>}
        {data.items.map(report => <details key={report.id}>
          <summary>{report.task}<small>{report.status.replaceAll('_', ' ')}</small></summary>
          <p>{report.question}</p>
          {report.findings.map((finding, index) => <section key={index}>
            <h3>{index + 1}. {finding.provider}</h3>
            <Info items={{execution: finding.execution, mathematical_claim: finding.claim ?? 'No displayable claim',
              independent_verification: finding.verification, approved_tool_calls: finding.tool_calls,
              ...finding.usage}} />
            <p>{finding.reference}</p>
          </section>)}
          {report.disagreements.length > 0 && <><h3>Archived disagreements</h3>
            <ul>{report.disagreements.map(item => <li key={item.left + ':' + item.right}>
              Findings {item.left} and {item.right} differ. {item.resolved ? 'Resolved by the reference.' : 'Unresolved.'}
            </li>)}</ul></>}
          <p className="muted">{report.limitations}</p>
        </details>)}
        <Pager history={history} setHistory={setHistory} next={data.next} />
      </>}</View>}
  </Panel>;
}

function SavedTemporal({report}: {report: TemporalSummary}) {
  const [first, setFirst] = useState('');
  const [second, setSecond] = useState('');
  const [selectedHour, setSelectedHour] = useState<number | null>(null);
  const reference = report.days.find(day => day.date === first) ?? report.days[0];
  const comparison = report.days.find(day => day.date === second) ?? report.days.at(-1);
  const rate = (n: number, hits: number) => n ? (100 * hits / n).toFixed(1) + '%' : '—';
  return <section className="saved-temporal">
    <p>{report.conclusion}</p>
    <p className="muted">Observed frequencies strictly above {report.threshold}× · {report.zone}</p>
    {!!reference && !!comparison && <>
      <div className="saved-temporal-dates">
        <label>Reference date<select value={reference.date} onChange={event => setFirst(event.target.value)}>
          {report.days.map(day => <option key={day.date}>{day.date}</option>)}</select></label>
        <label>Comparison date<select value={comparison.date} onChange={event => setSecond(event.target.value)}>
          {report.days.map(day => <option key={day.date}>{day.date}</option>)}</select></label>
      </div>
      <div className="saved-temporal-dates">
        {[reference, comparison].map((day, index) => {
          const cell = day.hours.find(item => item.hour === selectedHour);
          const n = selectedHour === null ? day.n : cell?.n ?? 0;
          const hits = selectedHour === null ? day.hits : cell?.hits ?? 0;
          return <div key={index}><strong>{day.date}</strong><br />{n} rounds · {rate(n, hits)}<br />
            <small>{selectedHour === null ? show(day.stage) : (cell?.occupied_minutes ?? 0) + '/60 occupied minutes'}</small></div>;
        })}
      </div>
      <p className="muted">Reference date by hour. Tap an hour to compare that hour on both dates.</p>
      <div className="saved-clock" aria-label="Observed hourly threshold rates">
        {Array.from({length: 24}, (_, hour) => {
          const cell = reference.hours.find(item => item.hour === hour);
          const frequency = cell ? cell.hits / cell.n : 0;
          return <button key={hour} type="button" aria-pressed={selectedHour === hour}
            aria-label={hour.toString().padStart(2, '0') + ':00, ' + (cell?.n ?? 0) + ' observed rounds'}
            style={cell ? {backgroundColor: 'rgba(21, 157, 150, ' + (.18 + .42 * frequency) + ')'} : undefined}
            onClick={() => setSelectedHour(selectedHour === hour ? null : hour)}>
            {hour.toString().padStart(2, '0')}<small>{cell ? rate(cell.n, cell.hits) : '—'}</small></button>;
        })}
      </div>
    </>}
    {!!report.patterns.length && <><h3>Archived pattern evidence</h3><ul>{report.patterns.map((item, index) =>
      <li key={index}>{item.window}
        {item.weekday != null && item.weekday >= 0 ? ' · ' + ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][item.weekday] : ''}
        {item.endpoint === 'median_log' ? ' · Median log' : item.threshold != null ? ' · >' + item.threshold + '×' : ''}
        {' · ' + item.status + ' · holdout n=' + item.holdout_n}</li>)}</ul></>}
  </section>;
}

function Lab({connection}: {connection: Connection}) {
  const [tab, setTab] = useState('Formula registry');
  const [filter, setFilter] = useState('');
  const [history, setHistory] = useState<number[]>([]);
  const registry = useView<{items: Item[]}>(connection, tab === 'Formula registry' ? 'registry?view=compact' : '', true, false);
  const research = useView<Listing<Research>>(connection, tab === 'Saved research'
    ? 'research' + (history.length ? '?before=' + history.at(-1) : '') : '', !history.length);
  const verified = useView<{items: VerifiedStudy[]}>(connection, tab === 'Verified studies' ? 'verified-studies' : '', true);
  return <><Tabs values={['Formula registry', 'Saved research', 'Verified studies', 'Approved AI reports']} selected={tab} choose={setTab} />
    {tab === 'Approved AI reports' ? (connection.status === 'Live' ? <PublishedResearch connection={connection} /> :
      <Panel title="Approved AI reports"><p className="notice" role="status">Reconnect to Windows to read approved reports.</p></Panel>) :
    tab === 'Verified studies' ? <View view={verified}>{data => <Panel title="Verified development studies">
      {!data.items.length && <p className="muted">No verified development studies are available from Windows.</p>}
      {data.items.map(row => <details key={String(row.result_sha256)}>
        <summary>{row.temporal ? 'Temporal Research' : show(row.method)}<small>{when(String(row.created))}</small></summary>
        <Info items={{version: row.version, sample_size: row.sample_size, result_sha256: row.result_sha256,
          verification_sha256: row.verification_sha256}} />
        {row.temporal && <SavedTemporal report={row.temporal} />}
      </details>)}
    </Panel>}</View> :
    tab === 'Formula registry' ? <View view={registry}>{data => <Panel title="Registered formulas">
      <label>Search formulas<input type="search" value={filter} onChange={event => setFilter(event.target.value)} /></label>
      {data.items.filter(item => (item.name + ' ' + item.family).toLowerCase().includes(filter.toLowerCase()))
        .map(item => <details key={item.key}><summary>{item.name}<small>{item.family} · {item.version}</small></summary>
          <p>{item.description}</p><p className="muted">{item.validation}</p>
          <Info items={{availability: item.availability, domain: item.domain, implementation: item.implementation}} />
        </details>)}</Panel>}</View> : <View view={research}>{data => <Panel title="Saved Windows research">
      {!data.items.length && <p className="muted">No archived research runs.</p>}
      {data.items.map((row, i) => <details key={String(row.id ?? i)}>
        <summary>{show(row.version)}<small>{when(row.created as string)} · {show(row.status)}</small></summary>
        <Info items={{id: row.id, ...row.dataset, tolerance_unit: row.unit, tolerance_limit: row.limit,
          shared_rounds: row.shared_rounds, reason: row.reason, threshold: row.threshold,
          selected_on_validation: row.selected_on_validation, eligible_for_live: row.eligible_for_live,
          holdout_improvement: row.single_holdout_improvement}} />
        {row.scores?.map((score, index) => <div key={index}><h3>{show(score.method)}</h3>
          <Info items={{...score, method: undefined}} /></div>)}
      </details>)}
      <Pager history={history} setHistory={setHistory} next={data.next} />
    </Panel>}</View>}
  </>;
}

function Compare({connection, ranking, selected, select, goto}: {connection: Connection; ranking: boolean;
  selected: string; select: (id: string) => void; goto: (page: Page) => void}) {
  const [unit, setUnit] = useState('absolute');
  const [limit, setLimit] = useState('0.20');
  const [applied, apply] = useState({unit, limit});
  const [offset, setOffset] = useState(0);
  const [from, setFrom] = useState('');
  const [through, setThrough] = useState('');
  const [family, setFamily] = useState('');
  const [validation, setValidation] = useState('');
  const [sort, setSort] = useState('mae');
  const query = new URLSearchParams({unit: applied.unit, tolerance: applied.limit});
  if (!ranking && selected) {
    query.set('formula', selected);
    query.set('offset', String(offset));
    if (from) query.set('day_from', from);
    if (through) query.set('day_to', through);
  }
  const result = useView<Review>(connection, 'comparison?' + query, offset === 0);
  const choices = useView<Review>(connection, 'comparison?unit=' + applied.unit + '&tolerance=' + applied.limit);
  const options = choices.data?.items ?? [];
  useEffect(() => {
    if (!ranking && !selected) {
      const first = options.find(item => item.has_trace);
      if (first) select(first.id);
    }
  }, [options, ranking, select, selected]);
  const chosen = options.find(item => item.id === selected);
  function tolerance(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    apply({unit, limit});
  }
  return <>
    <Panel title={ranking ? 'Leaderboard controls' : 'Replay controls'}>
      <form className="filters" onSubmit={tolerance}>
        <label>Tolerance unit<select value={unit} onChange={event => {
          setUnit(event.target.value); setLimit(event.target.value === 'absolute' ? '0.20' : '10');
        }}><option value="absolute">Absolute ×</option><option value="relative">Relative %</option></select></label>
        <label>Tolerance<input type="number" min="0" max="100" step="any" required value={limit}
          onChange={event => setLimit(event.target.value)} /></label><button type="submit">Apply tolerance</button>
      </form>
      {!ranking && <>
        <label>Formula<select value={selected} onChange={event => { select(event.target.value); setOffset(0); }}>
          <option value="">Choose formula</option>{options.filter(item => item.has_trace).map(item =>
            <option key={item.id} value={item.id}>{item.method ?? item.id}</option>)}</select></label>
        <details><summary>Filter by Istanbul date{from || through ? ' · Active' : ''}</summary>
          <div className="filters"><label>From date<input type="date" value={from} max={through || undefined}
            onChange={event => { setFrom(event.target.value); setOffset(0); }} /></label>
            <label>Through date<input type="date" value={through} min={from || undefined}
              onChange={event => { setThrough(event.target.value); setOffset(0); }} /></label>
          </div>
        </details>
      </>}
    </Panel>
    <View view={result}>{data => !data.archive ? <p className="notice">No verified saved holdout replay.</p> :
      <Panel title={ranking ? 'Matched holdout leaderboard' : 'Actual vs estimated'}>
        <p className="muted">{show(data.shared_rounds)} shared historical rounds · {show(data.archive.version)} · {applied.limit}{applied.unit === 'absolute' ? '×' : '%'}</p>
        {ranking ? <>
          <div className="filters">
            <label>Family<select value={family} onChange={event => setFamily(event.target.value)}><option value="">All families</option>
              {[...new Set(data.items.map(item => item.family))].sort().map(value => <option key={value}>{value}</option>)}</select></label>
            <label>Validation<select value={validation} onChange={event => setValidation(event.target.value)}><option value="">All statuses</option>
              {[...new Set(data.items.map(item => item.status).filter(Boolean))].sort().map(value => <option key={value}>{value}</option>)}</select></label>
            <label>Sort by<select value={sort} onChange={event => setSort(event.target.value)}>
              <option value="mae">MAE</option><option value="rmse">RMSE</option><option value="within_selected_pct">Within tolerance</option>
            </select></label>
          </div>
          {data.items.filter(item => (!family || item.family === family) && (!validation || item.status === validation))
            .sort((a, b) => {
              const left = a.metrics[sort], right = b.metrics[sort];
              if (typeof left !== 'number') return typeof right === 'number' ? 1 : 0;
              if (typeof right !== 'number') return -1;
              return sort === 'within_selected_pct' ? right - left : left - right;
            }).map(item => <details key={item.id}><summary>{item.method ?? item.id}
              <small>{item.status ?? 'Unavailable'} · MAE {mult(item.metrics.mae)}</small></summary>
              <p>{item.family} · {item.version} · {item.type.replaceAll('-', ' ')}</p>
              {item.expression && <code>{item.expression}</code>}<Info items={{...item.archived_metrics, ...item.metrics}} />
              {item.has_trace && <button onClick={() => { select(item.id); goto('Formula Comparison'); }}>Inspect replay</button>}
            </details>)}
        </> : <>
          {chosen && <Metrics items={[
            ['Scored rounds', (data.selected_metrics ?? chosen.metrics).rounds],
            ['MAE', mult((data.selected_metrics ?? chosen.metrics).mae)],
            ['Within tolerance', (data.selected_metrics ?? chosen.metrics).within_selected_pct != null
              ? show((data.selected_metrics ?? chosen.metrics).within_selected_pct) + '%' : '—']]} />}
          <Chart title="Actual and estimated multipliers" points={data.rows.map(row => ({
            label: row.id, value: row.actual, second: row.predicted}))} />
          <ul className="rows">{data.rows.map(row => <li key={row.id}><div><strong>{row.id}</strong>
            <small>{when(row.started_utc)} · {row.within ? 'Within tolerance' : 'Outside tolerance'} · Error {mult(row.error)}</small></div>
            <b>{mult(row.actual)} / {mult(row.predicted)}</b></li>)}</ul>
          <div className="pager"><button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</button>
            <span>Page {1 + offset / 50}</span><button disabled={data.next == null} onClick={() => setOffset(data.next ?? 0)}>Next</button></div>
        </>}
      </Panel>}</View>
  </>;
}

function Temporal({connection}: {connection: Connection}) {
  const [window, setWindow] = useState('86400');
  const [group, setGroup] = useState('0');
  const result = useView<Overview>(connection, `overview?temporal=true&window=${window}&group=${group}`);
  return <><Panel title="Istanbul time cohorts">
    <div className="filters"><label>Time window<select value={window} onChange={event => setWindow(event.target.value)}>
      {windows.map(([value, title]) => <option key={value} value={value}>{title}</option>)}</select></label>
      <label>Group by<select value={group} onChange={event => setGroup(event.target.value)}>
        {groups.map((name, index) => <option key={name} value={index}>{name}</option>)}</select></label></div>
  </Panel><View view={result}>{data => <Panel title="Historical distribution">
    <Metrics items={[[ 'Sample size', data.summary.count], ['Median', mult(data.summary.median)],
      ['25th percentile', mult(data.summary.q25)], ['75th percentile', mult(data.summary.q75)]]} />
    <Chart title="Median by Istanbul time cohort" points={data.groups.map(row => ({label: row.group, value: row.median}))} />
    {data.groups.map(row => <details key={row.group}><summary>{row.group} · {mult(row.median)}</summary>
      <Info items={{...row, group: undefined}} /></details>)}
  </Panel>}</View></>;
}

type Inventory = Fields & {rounds: Fields; sources: Fields; evidence: Fields; stages: Fields};
function Database({connection}: {connection: Connection}) {
  const result = useView<Inventory>(connection, 'database');
  return <View view={result}>{data => <><Panel title="SQLite inventory"><Metrics items={[
    ['Stored rounds', data.rounds.stored], ['Messages counted', data.messages],
    ['Schema version', data.schema_version], ['Journal mode', data.journal_mode]]} />
    <p className="muted">Read {when(data.as_of_utc as string)} Istanbul</p></Panel>
    <Panel title="Round evidence"><Info items={{...data.rounds, duplicate_observations: data.duplicate_observations,
      conflicting_ids: data.conflicting_ids, ...data.evidence}} /></Panel>
    <Panel title="Capture inventory"><Info items={{...data.sources, ...data.stages}} /></Panel></>}</View>;
}

function Browser({connection}: {connection: Connection}) {
  const result = useView<{collector: {state: string; observed_utc?: string}}>(connection, 'collector');
  return <Panel title="Windows capture source">
    <View view={result}>{data => <><p>{statuses[data.collector.state]}</p>
      <Info items={{observed: when(data.collector.observed_utc), source: 'Windows N_CRASH collector'}} /></>}</View>
    <p className="muted">To open the capture browser or change capture mode, use Browser in Windows Studio V3.</p>
  </Panel>;
}

function Settings({connection}: {connection: Connection}) {
  const [message, setMessage] = useState('');
  async function logout() {
    try { await api('logout', {method: 'POST'}); }
    catch { setMessage('Windows is unreachable. Revoke this installation from Windows Settings.'); return; }
    connection.rejectSession();
  }
  return <><Panel title="Connection diagnostics">
    <Info items={{endpoint: location.host, connection: connection.status, last_contact: when(connection.lastSeen),
      secure_context: isSecureContext ? 'Yes' : 'No', device: connection.device?.label,
      installation: matchMedia('(display-mode: standalone)').matches ? 'Home Screen' : 'Browser'}} />
    <button onClick={connection.retry}>Reconnect now</button>
  </Panel><Panel title="Device authorization"><p className="muted">Windows Settings manages mobile pairings and revocation.</p>
    <button onClick={() => void logout()}>Sign out and clear cached data</button>{message && <p className="notice">{message}</p>}
  </Panel></>;
}

let pairingLink = new URLSearchParams(location.hash.slice(1)).get('pair') ?? '';
if (pairingLink) history.replaceState(null, '', location.pathname);

function Pair({connection}: {connection: Connection}) {
  const [code, setCode] = useState(pairingLink);
  const [label, setLabel] = useState('iPhone');
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      await api('pair', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({code: code.trim(), label}), signal: controller.signal});
      pairingLink = '';
      setCode('');
      connection.retry();
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Unable to pair.'); }
    finally { clearTimeout(timeout); setBusy(false); }
  }
  return <main className="pair"><h1>Pair your iPhone</h1>
    <Panel title="Authorize this installation" lead>
      <p className="muted">In Windows, open Settings → Mobile Companion. Generate a pairing QR code or copy its code.</p>
      {connection.diagnostic && <p className="notice" role="status">{connection.diagnostic}</p>}
      <form onSubmit={submit}>
        <label>Device name<input autoComplete="off" maxLength={45} required value={label}
          onChange={event => setLabel(event.target.value)} /></label>
        <label>Pairing code<input type="password" autoComplete="off" spellCheck={false} minLength={43} maxLength={43}
          required value={code} onChange={event => setCode(event.target.value)} /></label>
        <button type="submit" className="primary-button" disabled={busy}>{busy ? 'Pairing…' : 'Pair device'}</button>
      </form>
      {pairingLink && code && <button type="button" onClick={async () => {
        try { await navigator.clipboard.writeText(code); setCopied(true); }
        catch { setError('Copy from Windows or enter the code on your iPhone.'); }
      }}>{copied ? 'Code copied' : 'Copy code for Home Screen'}</button>}
      {error && <p className="notice" role="alert">{error}</p>}
    </Panel></main>;
}

const navIcons = {
  Dashboard: '⌂', 'Live Monitor': '∿', 'Formula Comparison': '⇄', Leaderboard: '▥', More: '•••',
};
const navLabels: Record<string, string> = {'Live Monitor': 'Monitor', 'Formula Comparison': 'Compare'};

function App() {
  const connection = useConnection();
  const [page, setPage] = useState<Page>('Dashboard');
  const [historyReference, setHistoryReference] = useState<ReferenceRound>();
  const [more, setMore] = useState(false);
  const [formula, setFormula] = useState('');
  const [scoreFilters, setScoreFilters] = useState(initialDailyScoreFilters);
  const [scoreMinute, setScoreMinute] = useState(currentIstanbulMinute);
  useEffect(() => { setScoreFilters(initialDailyScoreFilters()); }, [connection.owner]);
  function goto(next: Page, reference?: ReferenceRound) {
    if (next === 'Round Comparison') setHistoryReference(reference);
    if (next === 'Daily Scores') setScoreMinute(currentIstanbulMinute());
    setPage(next); setMore(false); window.scrollTo(0, 0);
  }
  const views = {
    Dashboard: <Dashboard connection={connection} openScores={() => goto('Daily Scores')} />,
    'Daily Scores': <DailyScores connection={connection} filters={scoreFilters} setFilters={setScoreFilters} minute={scoreMinute} />,
    Browser: <Browser connection={connection} />,
    'Live Monitor': <LiveMonitor connection={connection} />,
    'Formula Laboratory': <Lab connection={connection} />,
    'Formula Comparison': <Compare key="replay" connection={connection} ranking={false} selected={formula} select={setFormula} goto={goto} />,
    Leaderboard: <Compare key="rank" connection={connection} ranking selected={formula} select={setFormula} goto={goto} />,
    'Round Comparison': <HistoricalRounds connection={connection} reference={historyReference} />,
    'Round Explorer': <RoundExplorer connection={connection} openReference={reference => goto('Round Comparison', reference)} />,
    'Temporal Analysis': <Temporal connection={connection} />,
    Database: <Database connection={connection} />,
    Settings: <Settings connection={connection} />,
  };
  const indicator = <div className={'connection ' + connection.status.toLowerCase()} role="status"><span />{connection.status}</div>;
  return <>
    <header className="app-header">
      <div className="mark" aria-hidden="true">N</div>
      <div className="brand"><strong>N_CRASH</strong><small>STUDIO V3</small></div>
      {page === 'Daily Scores' && connection.owner ? <div className="daily-header-indicators">
        {indicator}<IstanbulClock onMinute={setScoreMinute} />
      </div> : indicator}
    </header>
    {connection.owner ? <>
      <main className="workspace"><header className="workspace-header"><h1>{page === "Round Comparison" ? "Historical Round Comparison" : page}</h1><span>Istanbul</span></header>
        {connection.status !== 'Live' && <p className="notice" role="status">Connection interrupted. Data may be stale. {connection.diagnostic}</p>}
        {views[page]}
      </main>
      {more && <div className="menu-backdrop" onClick={() => setMore(false)}>
        <section className="menu" aria-label="More workspaces" onClick={event => event.stopPropagation()}>
          <div className="menu-title"><h2>Workspaces</h2><button onClick={() => setMore(false)} aria-label="Close More">×</button></div>
          {names.filter(name => !(name in navIcons)).map(name => <button key={name} onClick={() => goto(name)}
            aria-current={page === name ? 'page' : undefined}>{name}<span aria-hidden="true">›</span></button>)}
        </section>
      </div>}
      <nav className="navigation" aria-label="Workspaces">
        {Object.entries(navIcons).map(([name, glyph]) => <button key={name}
          aria-current={name === page ? 'page' : undefined} aria-expanded={name === 'More' ? more : undefined}
          aria-label={name} onClick={() => name === 'More' ? setMore(!more) : goto(name as Page)}>
          <span className="nav-glyph" aria-hidden="true">{glyph}</span>
          <span>{navLabels[name] ?? name}</span>
        </button>)}
      </nav>
    </> : connection.status === 'Checking' && !pairingLink
      ? <main className="pair"><h1>Connecting to Windows</h1></main> : <Pair connection={connection} />}
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
if ('serviceWorker' in navigator && isSecureContext) {
  void navigator.serviceWorker.register('/sw.js').catch(() => undefined);
}
