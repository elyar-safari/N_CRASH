import {type Dispatch, Fragment, type SetStateAction, useCallback, useEffect, useState} from 'react';
import {type Connection, useView} from './connection';

type Order = 'newest' | 'oldest';
type CalendarRange = {day: string; start: string; end: string};
type DailyFilters = {draft: CalendarRange; applied: CalendarRange; order: Order};
type Cursor = [number, number];
type Score = {id: string; occurrence_id?: string; completed_istanbul: string; multiplier: number;
  started_istanbul?: string | null; received_istanbul?: string | null; timing_approximate?: boolean};
type ScorePage = {
  as_of_utc: string; total: number; next: Cursor | null;
  first_started_istanbul: string | null; last_started_istanbul: string | null;
  items: Score[];
};

const allDay = {start: '00:00', end: '23:59'};
const zone = 'Europe/Istanbul';
const calendar = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'});
const syncTime = new Intl.DateTimeFormat('en-GB', {timeZone: zone, dateStyle: 'medium', timeStyle: 'medium', hourCycle: 'h23'});
const clockTime = new Intl.DateTimeFormat('en-GB', {timeZone: zone, hour: '2-digit', minute: '2-digit',
  second: '2-digit', hourCycle: 'h23'});
const civilDate = new Intl.DateTimeFormat('en-GB', {timeZone: 'UTC', day: '2-digit', month: 'short', year: 'numeric'});
const count = new Intl.NumberFormat('en-GB');

export function initialDailyScoreFilters(): DailyFilters {
  const draft = {day: 'today', ...allDay};
  return {draft, applied: draft, order: 'newest'};
}

function localToday(now: number) {
  const parts = calendar.formatToParts(now);
  const part = (name: string) => parts.find(entry => entry.type === name)!.value;
  return `${part('year')}-${part('month')}-${part('day')}`;
}

function localTime(value: string) {
  return value.split('T')[1].split(/[+-]/)[0];
}

function RoundTime({value}: {value: string}) {
  // The API already converted the instant to Istanbul. Intl formats only the
  // calendar date here so JavaScript never truncates the stored fractional time.
  const date = civilDate.format(new Date(`${value.slice(0, 10)}T00:00:00Z`));
  return <time className="daily-round-time" dateTime={value}><span>{date} · </span>
    <span>{localTime(value)}</span></time>;
}

function RoundTimes({round}: {round: Score}) {
  const rows = [
    {label: round.timing_approximate ? 'Chart start observed at' : 'Round started at', value: round.started_istanbul},
    {label: round.timing_approximate ? 'Chart crash observed at' : 'Crash occurred at', value: round.completed_istanbul},
    {label: 'Result received by collector at', value: round.received_istanbul},
  ];
  return <dl className="daily-round-times">{rows.map(({label, value}) => <div key={label}>
    <dt>{label}</dt><dd>{value ? <RoundTime value={value} /> : 'Unavailable'}</dd>
  </div>)}</dl>;
}

function dateFor(day: string, today: string) {
  return day === 'today' ? today : day;
}

function fullDay(range: CalendarRange) {
  return range.start === allDay.start && range.end === allDay.end;
}

export const currentIstanbulMinute = () => Math.floor(Date.now() / 60_000);

export function IstanbulClock({onMinute}: {onMinute: (minute: number) => void}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const update = () => {
      const instant = Date.now();
      setNow(instant);
      onMinute(Math.floor(instant / 60_000));
    };
    update();
    const timer = window.setInterval(update, 1000);
    document.addEventListener('visibilitychange', update);
    window.addEventListener('pageshow', update);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', update);
      window.removeEventListener('pageshow', update);
    };
  }, [onMinute]);
  return <time className="daily-header-clock" role="timer" aria-label="Live Istanbul clock"
    dateTime={new Date(now).toISOString()}>{clockTime.format(now)}</time>;
}

export function DailyScores({connection, filters, setFilters, minute}: {connection: Connection; filters: DailyFilters; minute: number;
  setFilters: Dispatch<SetStateAction<DailyFilters>>}) {
  const [request, setRequest] = useState({revision: 0, filterRevision: 0, applying: false});
  const [error, setError] = useState('');
  const today = localToday(minute * 60_000);
  const {draft, applied} = filters;
  const day = dateFor(applied.day, today);
  // The basis in the cache key keeps older completion-time pages out of start-time results.
  const parameters = new URLSearchParams({day, order: filters.order, basis: 'start'});
  if (!fullDay(applied)) {
    parameters.set('start', applied.start);
    parameters.set('end', applied.end);
  }
  const path = `daily-scores?${parameters}`;
  const refreshNow = () => setRequest(previous => ({...previous, revision: previous.revision + 1}));
  const requestFilters = () => setRequest(previous => ({revision: previous.revision + 1,
    filterRevision: previous.filterRevision + 1, applying: true}));
  const onSettled = useCallback((revision: number) => {
    setRequest(previous => previous.revision === revision && previous.applying ? {...previous, applying: false} : previous);
  }, []);
  function apply(next: CalendarRange) {
    setError('');
    setFilters(current => ({...current, applied: next, draft: next}));
    requestFilters();
  }
  function edit(change: Partial<CalendarRange>) {
    setError('');
    setFilters(current => ({...current, draft: {...current.draft, ...change}}));
  }
  return <>
    <section className="panel daily-filter" aria-label="Date and time filters" lang="en-GB">
      <form onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const selectedDay = String(form.get('day') ?? '');
        const start = String(form.get('start') ?? '');
        const end = String(form.get('end') ?? '');
        if (start > end) {
          setError('End time must be at or after start time on the selected Istanbul date.');
          return;
        }
        apply({day: draft.day === 'today' && selectedDay === today ? 'today' : selectedDay, start, end});
      }}>
        <label>Istanbul date<input type="date" name="day" min="1970-01-01" max={today} required
          value={dateFor(draft.day, today)} onChange={event => edit({day: event.target.value})} /></label>
        <div className="daily-time-fields">
          <label>Start time<input type="time" name="start" step={60} required value={draft.start}
            onChange={event => edit({start: event.target.value})} /></label>
          <label>End time<input type="time" name="end" step={60} required value={draft.end}
            onChange={event => edit({end: event.target.value})} /></label>
        </div>
        <p className="muted daily-sync" aria-label="Selected times">{draft.start || '—'}–{draft.end || '—'} Istanbul · End minute included</p>
        {error && <p className="notice" role="alert">{error}</p>}
        <div className="daily-filter-actions" role="group" aria-label="Filter actions">
          <button type="submit" className="primary-button" aria-busy={request.applying}>Apply</button>
          <button type="button" disabled={!draft.day} onClick={() => apply({day: draft.day, ...allDay})}>All day</button>
          <button type="button" onClick={() => { setError(''); setFilters(initialDailyScoreFilters()); requestFilters(); }}>Clear filters</button>
        </div>
        {request.applying && <p className="muted daily-sync" role="status">Applying filters…</p>}
      </form>
    </section>
    <DailyTable key={`${path}/${request.filterRevision}`} connection={connection} path={path} day={day} applied={applied}
      filters={filters} setFilters={setFilters} refreshNow={refreshNow} refresh={request.revision} onSettled={onSettled} />
  </>;
}

function DailyTable({connection, day, applied, path, filters, setFilters, refresh, refreshNow, onSettled}: {connection: Connection;
  day: string; applied: CalendarRange; path: string; filters: DailyFilters;
  setFilters: Dispatch<SetStateAction<DailyFilters>>; refresh: number; refreshNow: () => void;
  onSettled: (refresh: number) => void}) {
  const {order} = filters;
  const [history, setHistory] = useState<Cursor[]>([]);
  const [openRound, setOpenRound] = useState<string>();
  const cursor = history.at(-1);
  const suffix = cursor ? `&after=${cursor[0]}&tie=${cursor[1]}` : '';
  const view = useView<ScorePage>(connection, path + suffix, !cursor, true, refresh, onSettled);
  const data = view.data;

  return <section className="panel daily-scores" aria-label="Completed scores">
    <div className="daily-summary">
      <div><h2><time dateTime={day}>{day}</time></h2>
        <p aria-label="Applied Istanbul range">{fullDay(applied) ? 'All day · 00:00–23:59' : `${applied.start}–${applied.end}`}</p>
        {data && <p aria-live="polite"><strong>{count.format(data.total)}</strong> completed {data.total === 1 ? 'round' : 'rounds'}</p>}</div>
      <button type="button" className="quiet" onClick={refreshNow}>Refresh</button>
    </div>
    <p className="muted daily-sync" role="status">{data ? <>{view.cached && 'Cached · '}Last synced <time dateTime={data.as_of_utc}>
      {syncTime.format(new Date(data.as_of_utc))}</time> Istanbul</> : 'No successful sync for this view yet.'}</p>
    <label className="daily-order">Order<select value={order} onChange={event => {
      const value = event.target.value as Order;
      setFilters(current => ({...current, order: value}));
    }}><option value="newest">Newest first</option><option value="oldest">Oldest first</option></select></label>
    {view.error ? <p className="notice" role="status">{view.error}</p> : !data ?
      <p className="notice" role="status">Loading Daily Scores…</p> : <>
        {data.first_started_istanbul && data.last_started_istanbul && <dl className="daily-extents">
          <div><dt>Earliest start</dt><dd><RoundTime value={data.first_started_istanbul} /></dd></div>
          <div><dt>Latest start</dt><dd><RoundTime value={data.last_started_istanbul} /></dd></div>
        </dl>}
        {data.items.length ? <table className="score-table" aria-label="Daily Scores results">
          <thead><tr><th scope="col">Round start time</th><th scope="col">Crash multiplier</th></tr></thead>
          <tbody>{data.items.map(row => {
            const key = row.occurrence_id ?? row.id;
            return <Fragment key={key}>
            <tr><td><button className="daily-round-toggle" type="button" aria-expanded={openRound === key}
              onClick={() => setOpenRound(openRound === key ? undefined : key)}>
              {row.started_istanbul ? <RoundTime value={row.started_istanbul} /> : 'Unavailable'}</button></td>
              <td>{row.multiplier}×</td></tr>
            {openRound === key && <tr className="daily-expanded"><td colSpan={2}><RoundTimes round={row} /></td></tr>}
          </Fragment>; })}</tbody>
        </table> : <p className="muted">{cursor && data.total ? 'No results remain on this page.'
          : fullDay(applied) ? 'No completed rounds on this date.' : 'No completed rounds in this time range.'}</p>}
        <p className="muted daily-sync">Rounds with unavailable start times are excluded from the selected range.</p>
        {(cursor || data.next) && <div className="pager">
          <button type="button" disabled={!cursor} onClick={() => setHistory(history.slice(0, -1))}>Previous</button>
          <span>Page {history.length + 1}</span><button type="button" disabled={!data.next} onClick={() => {
            if (data.next) setHistory([...history, data.next]);
          }}>Next</button>
        </div>}
      </>}
  </section>;
}
