import {Fragment, type FormEvent, useEffect, useRef, useState} from 'react';
import {api, ApiError, type Connection} from './connection';
import {type ReferenceRound} from './round-comparison';

type RecordRow = {
  round_id: string | null; date: string; start: string; stop: string | null; duration_us: number | null;
  multiplier: number | null; session_id: number; occurrence_id?: string; observation_status?: string; evidence: string; start_original: string;
  stop_original: string | null; start_receipt: string; result_receipt: string | null; first_seen_original: string;
};
type Result = {rows: RecordRow[]; as_of: string; first: string; last: string; page: number; next: number | null};
type Settings = {start: string; end: string; quick: string; identifier: string; partial: boolean;
  id_state: string; minimum: string; maximum: string; order: string; descending: boolean};

const defaults: Settings = {start: '', end: '', quick: '24h', identifier: '', partial: false,
  id_state: 'all', minimum: '', maximum: '', order: 'start', descending: true};
const presets = [['', 'Custom window'], ['15m', 'Last 15 minutes'], ['1h', 'Last hour'], ['3h', 'Last 3 hours'],
  ['today', 'Today'], ['yesterday', 'Yesterday'], ['24h', 'Last 24 hours'], ['7d', 'Last 7 days']];
const unavailable = 'Unavailable';
const clock = (stamp: string | null, day: string) => {
  if (!stamp) return unavailable;
  const value = stamp.replace(/\+\d\d:\d\d$/, '');
  return value.slice(0, 10) === day ? value.slice(11) : value.replace('T', ' ');
};
const score = (value: number | null) => value === null ? unavailable : String(value) + '×';

export function RoundExplorer({connection, openReference}: {connection: Connection; openReference: (row: ReferenceRound) => void}) {
  const [draft, setDraft] = useState(defaults);
  const [applied, setApplied] = useState(defaults);
  const [result, setResult] = useState<Result>();
  const [selected, select] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const operation = useRef<AbortController>(null);
  const draftRevision = useRef(0);
  const offline = connection.status === 'Offline' || connection.status === 'Reconnecting';

  async function load(query: Settings, page = 0, snapshot?: string) {
    operation.current?.abort();
    const token = operation.current = new AbortController();
    const revision = draftRevision.current;
    setBusy(true);
    setError('');
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query))
      if (value !== '') params.set(key, String(value));
    params.set('page', String(page));
    if (snapshot) params.set('as_of', snapshot);
    try {
      const response = await api<Result>('round-explorer?' + params, {signal: token.signal});
      if (!token.signal.aborted) {
        const window = {...query, start: response.first.slice(0, 23), end: response.last.slice(0, 23)};
        setResult(response);
        setApplied(window);
        if (draftRevision.current === revision) setDraft(window);
        select('');
      }
    } catch (error) {
      if (token.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) connection.rejectSession(error.message);
      setError(error instanceof Error ? error.message : 'Round History could not load this window.');
    } finally {
      if (!token.signal.aborted) setBusy(false);
    }
  }

  useEffect(() => {
    if (!offline && !result && !operation.current) void load(defaults);
  }, [offline]);
  useEffect(() => () => { operation.current?.abort(); operation.current = null; }, []);

  function field<K extends keyof Settings>(key: K, value: Settings[K]) {
    draftRevision.current += 1;
    setDraft(current => ({...current, [key]: value}));
  }

  function editWindow(key: 'start' | 'end', part: 'date' | 'time', value: string) {
    draftRevision.current += 1;
    setDraft(current => {
      const [date, time = ''] = current[key].split('T');
      const updated = part === 'date' ? value + 'T' + time : date + 'T' + value;
      return {...current, [key]: updated, quick: ''};
    });
  }

  function shift(direction: number) {
    if (!result) return;
    // Work in the calendar values supplied by the server. No browser timezone conversion.
    const first = Date.parse(result.first + 'Z');
    const last = Date.parse(result.last + 'Z');
    const step = (last - first) * direction;
    const moved = (value: number) => new Date(value + step).toISOString().slice(0, 23);
    void load({...applied, quick: '', start: moved(first), end: moved(last)});
  }

  function apply(event: FormEvent) { event.preventDefault(); void load(draft); }

  return <section className="panel round-comparison">
    <p>Historical rounds by actual game-event start time in Europe/Istanbul.</p>
    <form onSubmit={apply}>
      <div className="round-comparison-fields">
        <label>Quick window<select value={draft.quick} onChange={event => {
          const quick = event.target.value;
          if (quick) void load({...draft, quick});
          else field('quick', quick);
        }}>
          {presets.map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        </select></label>
        {([['start', 'Start date', 'Start time'], ['end', 'End date', 'End time (exclusive)']] as const).map(
          ([key, dateLabel, timeLabel]) => {
            const [date, time = ''] = draft[key].split('T');
            return <Fragment key={key}>
              <label>{dateLabel}<input type="date" value={date} required={!draft.quick}
                onChange={event => editWindow(key, 'date', event.target.value)} /></label>
              <label>{timeLabel}<input type="time" step=".001" value={time} required={!draft.quick}
                onChange={event => editWindow(key, 'time', event.target.value)} /></label>
            </Fragment>;
          })}
      </div>
      <details className="round-comparison-subsection">
        <summary>Round ID, score and sorting filters</summary>
        <div className="round-comparison-fields">
          <label>Round ID<input value={draft.identifier} maxLength={21} onChange={event => field('identifier', event.target.value)} /></label>
          <label className="round-id-range"><input type="checkbox" checked={draft.partial}
            onChange={event => field('partial', event.target.checked)} /> Partial ID</label>
          <label>ID quality<select value={draft.id_state} onChange={event => field('id_state', event.target.value)}>
            <option value="all">All IDs</option><option value="missing">Missing IDs</option><option value="duplicate">Duplicate IDs</option>
          </select></label>
          <label>Minimum score<input type="number" min="1" step="any" value={draft.minimum}
            onChange={event => field('minimum', event.target.value)} /></label>
          <label>Maximum score<input type="number" min="1" step="any" value={draft.maximum}
            onChange={event => field('maximum', event.target.value)} /></label>
          <label>Sort column<select value={draft.order} onChange={event => field('order', event.target.value)}>
            <option value="id">Round ID</option><option value="date">Date</option><option value="start">Start time</option>
            <option value="stop">Stop time</option><option value="duration">Duration</option><option value="score">Final score</option>
          </select></label>
          <label>Sort direction<select value={draft.descending ? 'desc' : 'asc'}
            onChange={event => field('descending', event.target.value === 'desc')}>
            <option value="desc">Descending</option><option value="asc">Ascending</option>
          </select></label>
        </div>
      </details>
      <div className="round-comparison-actions">
        <button type="submit" disabled={busy || offline}>{busy ? 'Loading…' : 'Apply'}</button>
        <button type="button" disabled={busy || offline} onClick={() => void load(defaults)}>Clear filters</button>
        <button type="button" disabled={busy || offline || !result} onClick={() => void load(applied)}>Refresh</button>
        <button type="button" disabled={busy || offline || !result} onClick={() => shift(-1)}>Previous window</button>
        <button type="button" disabled={busy || offline || !result} onClick={() => shift(1)}>Next window</button>
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    {offline && <p role="status">Companion offline or reconnecting. Loaded rows may be stale.</p>}
    {result && <>
      <p>{result.first.replace('T', ' ')} to {result.last.replace('T', ' ')} Istanbul · end excluded</p>
      {result.rows.length ? <table className="round-score-table" aria-label="Captured round starts">
        <thead><tr><th scope="col">Round ID</th><th scope="col">Date</th><th scope="col">Start time</th>
          <th scope="col">Stop time</th><th scope="col">Duration</th><th scope="col">Final score</th></tr></thead>
        <tbody>{result.rows.map(row => {
          const key = row.occurrence_id ?? row.round_id + '/' + row.session_id + '/' + row.start;
          return <Fragment key={key}>
            <tr className="score-row">
              <td><small>Round ID</small><button type="button" className="score-record-button"
                aria-expanded={selected === key} aria-label={'Open ' + (row.round_id ?? 'round')}
                onClick={() => select(selected === key ? '' : key)}>{row.round_id ?? unavailable}</button></td>
              <td><small>Date</small>{row.date}</td>
              <td><small>Start time</small>{clock(row.start, row.date)}</td>
              <td><small>Stop time</small>{clock(row.stop, row.date)}</td>
              <td><small>Duration</small>{row.duration_us === null ? unavailable : String(row.duration_us / 1e6) + ' s'}</td>
              <td className="score-multiplier"><small>Final score</small>{score(row.multiplier)}</td>
            </tr>
            {selected === key && <tr className="score-expanded"><td colSpan={6}>
              <dl className="round-comparison-details">
                {[['Original start',row.start_original], ['Original stop',row.stop_original],
                  ['Collector start receipt (UTC)',row.start_receipt], ['Collector result receipt (UTC)',row.result_receipt],
                  ['Evidence',row.evidence], ['Capture session',row.session_id]].map(([name,value]) =>
                  <div key={name}><dt>{name}</dt><dd>{value ?? unavailable}</dd></div>)}
              </dl>
              {row.round_id && row.multiplier !== null && <button type="button"
                onClick={() => openReference({round_id:row.round_id!, date:row.date, start:row.start, multiplier:row.multiplier!})}>
                Use as reference round</button>}
            </td></tr>}
          </Fragment>;
        })}</tbody>
      </table> : <p>No permitted captured starts in this window.</p>}
      <div className="round-comparison-actions">
        <button type="button" disabled={busy || offline || result.page < 1}
          onClick={() => void load(applied, result.page - 1, result.as_of)}>Previous page</button>
        <span>Page {result.page + 1}</span>
        <button type="button" disabled={busy || offline || result.next === null}
          onClick={() => void load(applied, result.next!, result.as_of)}>Next page</button>
      </div>
    </>}
  </section>;
}

