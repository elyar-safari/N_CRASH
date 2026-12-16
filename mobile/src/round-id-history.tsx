import {Fragment, type FormEvent, useEffect, useRef, useState} from 'react';
import {api, ApiError, type Connection} from './connection';
import {RoundComparison, type ReferenceRound} from './round-comparison';

type RecordRow = {
  round_id: string; session_id: number; occurrence_id?: string; observation_status?: string; date: string | null; start: string | null; stop: string | null;
  multiplier: number | null; date_basis: string; evidence: string; repeated_capture: boolean;
  start_original: string | null; stop_original: string | null; first_seen_original: string; result_receipt: string | null;
};
type Result = {
  rows: RecordRow[]; total: number; next: number | null; as_of: string;
  ids: {round_id: string; records: number; dates: string[]}[];
};
const unavailable = 'Unavailable';
const clock = (timestamp: string | null, day: string | null) => {
  if (!timestamp) return unavailable;
  const local = timestamp.split('+')[0];
  return timestamp.slice(0, 10) === day ? local.slice(11) : local.replace('T', ' ');
};
const score = (value: number | null) => value === null ? unavailable : String(value) + '×';
const occurrence = (count: number) => count > 0 ? String(count) + (count === 1 ? ' record' : ' records') : 'No permitted record';

export function HistoricalRounds({connection, reference}: {connection: Connection; reference?: ReferenceRound}) {
  const [view, chooseView] = useState('clock');
  return <>
    <div className="round-comparison-actions">
      <button type="button" aria-pressed={view === 'clock'} onClick={() => chooseView('clock')}>Same start time</button>
      <button type="button" aria-pressed={view === 'chronological'} onClick={() => chooseView('chronological')}>Chronological comparison</button>
      <button type="button" aria-pressed={view === 'ids'} onClick={() => chooseView('ids')}>Exact Round IDs</button>
    </div>
    {view === 'ids' ? <RoundIDLookup connection={connection} /> :
      <RoundComparison key={view} connection={connection} initialMode={view === 'chronological' ? 'chronological' : 'score'} initialReference={view === 'clock' ? reference : undefined} />}
  </>;
}

function RoundIDLookup({connection}: {connection: Connection}) {
  const [ids, setIDs] = useState('');
  const [filtered, filterDates] = useState(false);
  const [first, setFirst] = useState('');
  const [last, setLast] = useState('');
  const [sort, setSort] = useState('id');
  const [result, setResult] = useState<Result>();
  const [lastQuery, setLastQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const operation = useRef<AbortController>(null);
  const offline = connection.status === 'Offline' || connection.status === 'Reconnecting';
  useEffect(() => () => { operation.current?.abort(); }, []);

  async function run(query: string, page: number) {
    operation.current?.abort();
    const token = operation.current = new AbortController();
    setBusy(true);
    setError('');
    const params = new URLSearchParams(query);
    params.set('offset', String(page));
    params.set('limit', '25');
    try {
      const response = await api<Result>('round-id-history?' + params, {signal: token.signal});
      if (!token.signal.aborted) {
        setResult(response);
        params.set('as_of', response.as_of);
        setLastQuery(params.toString());
        setOffset(page);
        setSelected('');
      }
    } catch (error) {
      if (token.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) connection.rejectSession(error.message);
      setError(error instanceof Error ? error.message : 'Exact Round ID search failed.');
    } finally {
      if (!token.signal.aborted) setBusy(false);
    }
  }

  function search(event: FormEvent) {
    event.preventDefault();
    const query = new URLSearchParams({ids, order: sort});
    if (filtered) { query.set('first', first); query.set('last', last); }
    void run(query.toString(), 0);
  }

  return <section className="panel round-comparison">
    <p>Search original records by exact Round ID.</p>
    <form onSubmit={search}>
      <label>Exact Round IDs<input value={ids} required maxLength={4000}
        placeholder="e.g. 81000001, feed-82000002" onChange={event => setIDs(event.target.value)} /></label>
      <label className="round-id-range"><input type="checkbox" checked={filtered}
        onChange={event => filterDates(event.target.checked)} /> Filter by Istanbul date range</label>
      <div className="round-comparison-fields">
        {filtered && <>
          <label>First date<input type="date" value={first} required onChange={event => setFirst(event.target.value)} /></label>
          <label>Last date<input type="date" value={last} required onChange={event => setLast(event.target.value)} /></label>
        </>}
        <label>Sort records<select value={sort} onChange={event => setSort(event.target.value)}>
          <option value="id">Round ID</option><option value="newest">Date · newest</option>
          <option value="date">Date · oldest</option><option value="time">Start time of day</option>
          <option value="score">Final score · highest</option>
        </select></label>
      </div>
      <div className="round-comparison-actions">
        <button type="submit" disabled={busy || offline}>{busy ? 'Searching…' : 'Search Round IDs'}</button>
        {busy && <button type="button" onClick={() => { operation.current?.abort(); setBusy(false); }}>Cancel</button>}
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <h2>{result.total} {result.total === 1 ? 'record' : 'records'}</h2>
      <details open={result.ids.length <= 3}><summary>ID counts</summary>
        <ul>{result.ids.map(item => <li key={item.round_id}>{item.round_id} · {occurrence(item.records)}</li>)}</ul>
      </details>
      {result.rows.length > 0 && <table className="round-score-table round-id-table" aria-label="Original round records">
        <thead><tr><th scope="col">Round ID</th><th scope="col">Date</th><th scope="col">Start time</th>
          <th scope="col">Stop time</th><th scope="col">Final score</th></tr></thead>
        <tbody>{result.rows.map(row => {
          const key = row.occurrence_id ?? row.round_id + '/' + row.session_id;
          const opened = selected === key;
          return <Fragment key={key}>
            <tr className="score-row">
              <td><small>Round ID</small><button className="score-record-button" type="button" aria-expanded={opened}
                aria-label={'Open ' + row.round_id + ', capture session ' + row.session_id}
                onClick={() => setSelected(opened ? '' : key)}>{row.round_id}</button></td>
              <td><small>Date</small>{row.date ?? unavailable}</td>
              <td><small>Start time</small>{clock(row.start, row.date)}</td>
              <td><small>Stop time</small>{clock(row.stop, row.date)}</td>
              <td className="score-multiplier"><small>Final score</small>{score(row.multiplier)}</td>
            </tr>
            {opened && <tr className="score-expanded"><td colSpan={5}>
              <dl className="round-comparison-details">
                {[['Capture session', row.session_id], ['Evidence', row.evidence], ['Date basis', row.date_basis],
                  ['Original start', row.start_original], ['Original stop', row.stop_original],
                  ['First seen', row.first_seen_original], ['Result receipt (UTC)', row.result_receipt],
                  ['Repeated timed capture', row.repeated_capture ? 'Yes' : 'Unconfirmed']].map(([name, value]) =>
                  <div key={name}><dt>{name}</dt><dd>{value ?? unavailable}</dd></div>)}
              </dl>
            </td></tr>}
          </Fragment>;
        })}</tbody>
      </table>}
      <div className="round-comparison-actions">
        <button type="button" disabled={busy || offline || offset === 0}
          onClick={() => void run(lastQuery, offset - 25)}>Previous</button>
        <button type="button" disabled={busy || offline || result.next === null}
          onClick={() => void run(lastQuery, result.next!)}>Next</button>
      </div>
      <p>Protected research cohorts are excluded. An untimed record may still have a recorded score.</p>
    </>}
  </section>;
}

