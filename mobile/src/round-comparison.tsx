import {Fragment, type FormEvent, useEffect, useRef, useState} from 'react';
import {api, ApiError, type Connection} from './connection';

type CapturedRound = {
  round_id: string; session_id: number; occurrence_id?: string; date: string; start: string; stop: string | null; received: string;
  start_original: string; stop_original: string | null; received_original: string;
  multiplier: number; duration_us: number | null; verification: string; scope: string;
};
export type ReferenceRound = Pick<CapturedRound, "round_id" | "date" | "start" | "multiplier">;
type Match = {date: string; round: CapturedRound | null; difference_us: number | null; status: string};
type Selection = {
  reference_date: string; dates: string[]; first?: string; last?: string; previous?: number; all_dates: boolean;
  mode: string; at: string; end?: string; reference_id: string; identifier: string;
  minimum?: number; maximum?: number; tolerance: number; order: string; weekday?: number; as_of?: string;
};
type Comparison = {reference: CapturedRound | null; rows: Match[]; next: number | null; limitations: string;
  selection: {as_of: string; comparison_dates: string[]; reference_date: string; tolerance_seconds: number; target_clock_us: number | null}};
type References = {items: CapturedRound[]; next: number | null; as_of: string; status: string; total: number};

const modes = [['score', 'Same start time across dates'], ['reference', 'Closest reference round'], ['exact', 'Exact clock target'], ['window', 'Time window'],
  ['chronological', 'Round-by-round'], ['same-clock', 'Same clock time'], ['custom', 'Custom tolerance and filters']];
const sorts = [['match', 'Closest match'], ['date', 'Date / oldest first'], ['newest', 'Date / newest first'],
  ['difference', 'Signed difference'], ['id', 'Round ID'], ['multiplier', 'Multiplier']];
const dayFormat = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Europe/Istanbul', year: 'numeric', month: '2-digit', day: '2-digit'});
function earlier(days: number) {
  const day = new Date(dayFormat.format(new Date()) + 'T12:00:00Z');
  day.setUTCDate(day.getUTCDate() - days);
  return day.toISOString().slice(0, 10);
}
const stamp = (value: string | null) => value ? value.replace('T', ' · ').replace(/\+\d\d:\d\d$/, '') : 'Unavailable';
const startTime = (value: string) => value.slice(11).replace(/\+\d\d:\d\d$/, '');
const score = (value: number) => String(value) + '×';
const seconds = (value: number | null, signed = false) => value === null ? 'Unavailable' :
  (signed && value > 0 ? '+' : '') + String(value / 1e6) + ' s';
const originalId = (value: string) => value.trim() && (/^[0-9]+$/.test(value.trim()) ? 'feed-' + value.trim() : value.trim());

function RoundDetails({round}: {round: CapturedRound}) {
  return <dl className="round-comparison-details">
    {[['Round ID', round.round_id], ['Final multiplier', score(round.multiplier)], ['Istanbul start', stamp(round.start)],
      ['Istanbul stop', stamp(round.stop)], ['Duration', seconds(round.duration_us)], ['Collector receipt', stamp(round.received)],
      ['Verification', round.verification], ['Stored start', round.start_original], ['Stored stop', round.stop_original ?? 'Unavailable'],
      ['Stored receipt', round.received_original], ['Capture session', round.session_id], ['Scope', round.scope]].map(([key, value]) =>
      <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
  </dl>;
}

export function RoundComparison({connection, initialMode = 'score', initialReference}: {connection: Connection; initialMode?: string; initialReference?: ReferenceRound}) {
  const [referenceDay, referenceDate] = useState(() => initialReference?.date ?? earlier(0));
  const [dayInput, chooseDay] = useState(() => earlier(1));
  const [dates, setDates] = useState(() => [earlier(1)]);
  const [first, setFirst] = useState(() => earlier(7));
  const [last, setLast] = useState(() => earlier(1));
  const [preset, choosePreset] = useState('7');
  const [mode, setMode] = useState(initialMode);
  const [advanced, setAdvanced] = useState(initialMode !== 'score');
  const [opened, openRecord] = useState<string>();
  const [at, setAt] = useState(() => initialReference ? startTime(initialReference.start) : '13:00:30');
  const [end, setEnd] = useState('14:00');
  const [picked, setPicked] = useState<ReferenceRound | undefined>(initialReference);
  const [refId, setRefId] = useState(initialReference?.round_id ?? '');
  const [tolerance, setTolerance] = useState('30');
  const [custom, setCustom] = useState('30');
  const [queryId, setQueryId] = useState('');
  const [minimum, setMinimum] = useState('');
  const [maximum, setMaximum] = useState('');
  const [order, setOrder] = useState('match');
  const [weekday, setWeekday] = useState('');
  const [references, setReferences] = useState<References>();
  const [looking, setLooking] = useState(false);
  const [result, setResult] = useState<Comparison>();
  const [active, setActive] = useState<Selection>();
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const controller = useRef<AbortController>(null);
  const referenceController = useRef<AbortController>(null);
  const exportController = useRef<AbortController>(null);
  const offline = connection.status === 'Offline' || connection.status === 'Reconnecting';
  const customFilters = advanced && mode !== 'score';

  useEffect(() => () => {
    controller.current?.abort();
    referenceController.current?.abort();
    exportController.current?.abort();
  }, []);
  function failed(error: unknown, signal: AbortSignal) {
    if (signal.aborted) return;
    if (error instanceof ApiError && error.status === 401) connection.rejectSession(error.message);
    setError(error instanceof Error ? error.message : 'The Windows companion could not complete the comparison.');
  }

  function clearReference() {
    referenceController.current?.abort();
    setLooking(false);
    setPicked(undefined);
    setRefId('');
    setReferences(undefined);
  }

  async function find(start = 0) {
    referenceController.current?.abort();
    const token = referenceController.current = new AbortController();
    setLooking(true);
    setError('');
    const params = new URLSearchParams({day: referenceDay, at, identifier: picked ? '' : originalId(refId),
      offset: String(start), limit: '15'});
    if (!at) params.delete('at');
    if (start && references) params.set('as_of', references.as_of);
    try {
      const reply = await api<References>('round-comparison/reference?' + params, {signal: token.signal});
      if (!token.signal.aborted) setReferences(start && references ? {...reply, items: [...references.items, ...reply.items]} : reply);
    } catch (error) { failed(error, token.signal); }
    finally { if (!token.signal.aborted) setLooking(false); }
  }

  async function run(selection: Selection, page: number) {
    controller.current?.abort();
    const token = controller.current = new AbortController();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const response = await api<Comparison>('round-comparison', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: token.signal,
        body: JSON.stringify({...selection, offset: page, limit: 25})
      });
      if (!token.signal.aborted) {
        setResult(response);
        setActive({...selection, as_of: response.selection.as_of});
        setOffset(page);
        openRecord(undefined);
      }
    } catch (error) { failed(error, token.signal); }
    finally { if (!token.signal.aborted) setBusy(false); }
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    void run({
      reference_date: referenceDay, dates: preset === 'dates' || customFilters ? dates : [], first: preset === 'range' ? first : undefined,
      last: preset === 'range' ? last : undefined, previous: /^\d+$/.test(preset) ? Number(preset) : undefined,
      all_dates: preset === 'all', mode, at, end: mode === 'window' && end ? end : undefined,
      reference_id: ['score', 'reference'].includes(mode) ? picked?.round_id ?? originalId(refId) : '',
      identifier: customFilters ? originalId(queryId) : '', minimum: customFilters && minimum ? Number(minimum) : undefined,
      maximum: customFilters && maximum ? Number(maximum) : undefined, tolerance: Number(tolerance === 'custom' ? custom : tolerance),
      order: customFilters ? order : 'match', weekday: !customFilters || weekday === '' ? undefined : Number(weekday)
    }, 0);
  }

  async function download(kind: string) {
    if (!active) return;
    const token = exportController.current = new AbortController();
    setExporting(true);
    setError('');
    setNotice('');
    try {
      const response = await fetch('/api/round-comparison/export/' + kind, {
        method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(active), signal: token.signal
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new ApiError(response.status, typeof body.detail === 'string' ? body.detail : 'Export failed.');
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = 'round-comparison.' + kind;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 20000);
      setNotice('Export ready.');
    } catch (error) { failed(error, token.signal); }
    finally { if (!token.signal.aborted) setExporting(false); }
  }

  function setReference(row: CapturedRound) {
    setPicked(row);
    setRefId(row.round_id);
    referenceDate(row.date);
    setAt(row.start.slice(11).split('+')[0]);
    setMode('score');
    setReferences(undefined);
  }

  return <section className="panel round-comparison">
    <p>{mode === 'chronological' ? 'List different Round IDs in chronological order by verified start time.' :
      'Compare rounds from different dates by their Istanbul start times.'}</p>
    {offline && <p role="status">The Windows companion is offline or reconnecting. Previously loaded results remain visible.</p>}
    <form onSubmit={apply}>
      <div className="round-comparison-fields">
        <label>Reference date<input type="date" required value={referenceDay}
          onChange={e => { referenceDate(e.target.value); clearReference(); }} /></label>
        <label>Reference time (Istanbul)<input required value={at} placeholder="HH:mm:ss.SSS"
          onChange={e => { setAt(e.target.value); clearReference(); }} /></label>
        {mode === 'window' && <label>Window end (exclusive)<input value={end} placeholder="Blank ends at midnight"
          onChange={e => setEnd(e.target.value)} /></label>}
        <label>Start tolerance<select value={tolerance} onChange={e => setTolerance(e.target.value)}>
          {[5, 10, 15, 30, 60, 120, 300].map(value => <option key={value} value={value}>±{value} seconds</option>)}
          <option value="custom">Custom seconds</option>
        </select></label>
        {tolerance === 'custom' && <label>Custom tolerance (seconds)<input type="number" required min="0" max="86400"
          value={custom} onChange={e => setCustom(e.target.value)} /></label>}
      </div>
      {['score', 'reference'].includes(mode) && <div className="round-comparison-subsection">
        {advanced && <label>Reference round ID<input value={refId} placeholder="Optional original round ID"
          onChange={e => { clearReference(); setRefId(e.target.value); }} /></label>}
        <button type="button" onClick={() => void find()} disabled={looking || offline}>
          {looking ? 'Finding rounds…' : 'Choose reference round'}</button>
        {picked && <p role="status">Selected {picked.round_id} · {stamp(picked.start)} · {score(picked.multiplier)}</p>}
        {references && <div className="round-comparison-list">
          {!references.items.length && <p>{references.status}</p>}
          {references.items.map(row => <button type="button" key={row.occurrence_id ?? row.round_id + '/' + row.session_id + '/' + row.start} onClick={() => setReference(row)}>
            {row.round_id} · {stamp(row.start)} · {score(row.multiplier)}
          </button>)}
          {references.next !== null && <button type="button" onClick={() => void find(references.next!)} disabled={looking}>More rounds</button>}
        </div>}
      </div>}
      <div className="round-comparison-subsection">
        <label>Comparison dates<select value={preset} onChange={e => choosePreset(e.target.value)}>
          <option value="dates">Selected dates</option><option value="1">Previous day (relative to reference)</option><option value="range">Consecutive / custom range</option>
          {[7, 14, 30, 90].map(n => <option key={n} value={n}>Previous {n} days</option>)}
          <option value="all">All captured dates</option>
        </select></label>
        {preset === 'range' && <div className="round-comparison-fields">
          <label>Range start<input type="date" required value={first} onChange={e => setFirst(e.target.value)} /></label>
          <label>Range end<input type="date" required value={last} onChange={e => setLast(e.target.value)} /></label>
        </div>}
        {(preset === 'dates' || customFilters) && <>
          <div className="round-comparison-fields">
            <label>Add a comparison date<input type="date" value={dayInput} onChange={e => chooseDay(e.target.value)} /></label>
            <button type="button" disabled={!dayInput || dates.includes(dayInput)}
              onClick={() => setDates([...dates, dayInput].sort())}>Add date</button>
          </div>
          <div className="round-comparison-dates">{dates.map(day => <button key={day} type="button"
            aria-label={'Remove ' + day} onClick={() => setDates(dates.filter(item => item !== day))}>{day} ×</button>)}</div>
        </>}
        <button type="button" onClick={() => {
          referenceDate(earlier(0)); choosePreset('1'); setDates([earlier(1)]); setMode('score');
          clearReference();
        }}>Today vs yesterday</button>
      </div>
      <details className="round-comparison-subsection" open={advanced} onToggle={e => {
        const visible = e.currentTarget.open;
        setAdvanced(visible);
        if (!visible) setMode(initialMode);
      }}>
        <summary>Advanced comparison options</summary>
        <div className="round-comparison-fields">
          <label>Comparison mode<select value={mode} onChange={e => setMode(e.target.value)}>
            {modes.map(([key, title]) => <option value={key} key={key}>{title}</option>)}
          </select></label>
          {customFilters && <>
            <label>Filter result by ID<input value={queryId} onChange={e => setQueryId(e.target.value)} /></label>
            <label>Sort within date<select value={order} onChange={e => setOrder(e.target.value)}>
              {sorts.map(([key, title]) => <option value={key} key={key}>{title}</option>)}
            </select></label>
            <label>Day of week<select value={weekday} onChange={e => setWeekday(e.target.value)}>
              <option value="">All days</option><option value="7">Weekdays</option><option value="8">Weekend</option>
              {['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map((day, index) =>
                <option key={day} value={index}>{day}</option>)}
            </select></label>
            <label>Minimum multiplier<input type="number" min="1" step="any" value={minimum} onChange={e => setMinimum(e.target.value)} /></label>
            <label>Maximum multiplier<input type="number" min="1" step="any" value={maximum} onChange={e => setMaximum(e.target.value)} /></label>
          </>}
        </div>
      </details>
      <div className="round-comparison-actions">
        <button type="submit" disabled={busy || offline}>{busy ? 'Comparing…' : 'Compare rounds'}</button>
        {busy && <button type="button" onClick={() => { controller.current?.abort(); setBusy(false); }}>Cancel</button>}
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {result && <>
      <h2>Results</h2>
      <details>
        <summary>Comparison dates · {result.selection.comparison_dates.length <= 3 ?
          result.selection.comparison_dates.join(', ') :
          result.selection.comparison_dates.length + ' dates from ' + result.selection.comparison_dates[0] +
            ' through ' + result.selection.comparison_dates[result.selection.comparison_dates.length - 1]}</summary>
        <p>{result.selection.comparison_dates.join(', ')}</p>
      </details>
      {result.selection.target_clock_us !== null && <p>
        Reference {result.selection.reference_date} · {result.reference ? startTime(result.reference.start) : active?.at} Istanbul
        {' · ±' + result.selection.tolerance_seconds + ' s'}
        {result.reference && ' · ' + result.reference.round_id}
      </p>}
      {result.reference && active?.mode !== 'score' && <details>
        <summary>Open reference round {result.reference.round_id}</summary><RoundDetails round={result.reference} />
      </details>}
      <div className="round-comparison-actions">
        <button type="button" disabled={offline || exporting} onClick={() => void download('csv')}>Export CSV</button>
        <button type="button" disabled={offline || exporting} onClick={() => void download('xlsx')}>Export Excel</button>
      </div>
      <table className="round-comparison-results round-score-table" aria-label="Round scores by Istanbul start time">
        <thead><tr><th scope="col">Round ID</th><th scope="col">Date</th><th scope="col">Actual start time</th>
          <th scope="col">Final score</th><th scope="col">Difference from reference</th></tr></thead>
        <tbody>{result.rows.map((match, index) => {
          const row = match.round;
          if (!row) return <tr className="score-no-match" key={match.date + index}>
            <td>{match.status}</td><td colSpan={4}><small>Date</small>{match.date}</td></tr>;
          const expanded = opened === row.round_id;
          return <Fragment key={row.occurrence_id ?? row.round_id + '/' + row.session_id + '/' + row.start}>
            <tr className="score-row">
              <td><small>Round ID</small><button type="button" className="score-record-button"
                aria-expanded={expanded} aria-label={'Open round ' + row.round_id}
                onClick={() => openRecord(expanded ? undefined : row.round_id)}>{row.round_id}</button></td>
              <td><small>Date</small>{match.date}</td>
              <td><small>Actual start</small>{startTime(row.start)}</td>
              <td className="score-multiplier"><small>Final score</small>{score(row.multiplier)}</td>
              <td><small>Difference</small>{seconds(match.difference_us, true)}
                {match.status === 'Reference round' && <span className="score-reference-tag">Reference round</span>}</td>
            </tr>
            {expanded && <tr className="score-expanded"><td colSpan={5}>
              <RoundDetails round={row} /><button type="button" onClick={() => {
                setReference(row);
                window.scrollTo(0, 0);
              }}>Use as reference</button>
            </td></tr>}
          </Fragment>;
        })}</tbody>
      </table>
      <div className="round-comparison-actions">
        <button type="button" disabled={busy || offline || offset === 0}
          onClick={() => active && void run(active, Math.max(0, offset - 25))}>Previous</button>
        <span>Page {offset / 25 + 1}</span>
        <button type="button" disabled={busy || offline || result.next === null}
          onClick={() => active && result.next !== null && void run(active, result.next)}>Next</button>
      </div>
    </>}
  </section>;
}

