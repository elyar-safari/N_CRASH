import {useCallback, useEffect, useRef, useState} from 'react';
import {clearCache, readView, rememberDevice, rememberedDevice, writeView} from './cache';

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api/' + path, {cache: 'no-store', ...options});
  if (!response.ok) {
    const {detail} = await response.json().catch(() => ({}));
    const unavailable = [502, 503, 504].includes(response.status);
    throw new ApiError(response.status, typeof detail === 'string' ? detail : unavailable
      ? 'The Windows companion is unavailable. In Windows Settings, select Start server and Check remote connection.'
      : 'Windows could not complete the request.');
  }
  return response.json() as Promise<T>;
}

type Device = {id: string; label: string; expires: number};
type Status = 'Checking' | 'Live' | 'Reconnecting' | 'Offline' | 'Unpaired';

export function useConnection() {
  const [owner, setOwner] = useState(rememberedDevice);
  const [device, setDevice] = useState<Device>();
  const [status, setStatus] = useState<Status>('Checking');
  const [changed, setChanged] = useState(0);
  const [generation, bump] = useState(0);
  const [lastSeen, setLastSeen] = useState<string>();
  const [diagnostic, setDiagnostic] = useState('');
  const rejectSession = useCallback((detail = '') => {
    setOwner(null);
    setDevice(undefined);
    setStatus('Unpaired');
    setDiagnostic(detail);
    void clearCache();
  }, []);

  useEffect(() => {
    let active = true;
    let socket: WebSocket | undefined;
    let timeout: ReturnType<typeof setTimeout>;
    let stale: ReturnType<typeof setTimeout>;
    let refresh: ReturnType<typeof setTimeout>;
    let retry = 1000;
    let attempt = 0;
    let revision: string | undefined;
    let lastRefresh = 0;
    const controller = new AbortController();

    function reconnect() {
      if (!active || document.hidden) return;
      clearTimeout(timeout);
      setStatus(navigator.onLine ? 'Reconnecting' : 'Offline');
      timeout = setTimeout(() => void start(), retry + Math.random() * 250);
      retry = Math.min(15000, retry * 2);
    }

    function notify(next: string, immediate = false) {
      if (revision === next && !immediate) return;
      revision = next;
      clearTimeout(refresh);
      refresh = setTimeout(() => {
        lastRefresh = Date.now();
        setChanged(value => value + 1);
      }, immediate ? 0 : Math.max(0, 3500 - (Date.now() - lastRefresh)));
    }

    async function start() {
      const id = ++attempt;
      clearTimeout(timeout);
      clearTimeout(stale);
      socket?.close();
      socket = undefined;
      if (document.hidden || !active) return;
      if (!navigator.onLine) {
        setDiagnostic('Your iPhone is offline. Connect to Wi-Fi or cellular data and turn on Tailscale.');
        reconnect();
        return;
      }
      const probe = new AbortController();
      const cancel = () => probe.abort();
      controller.signal.addEventListener('abort', cancel, {once: true});
      const deadline = setTimeout(cancel, 7000);
      try {
        const session = await api<{device: Device; revision: string; as_of_utc: string}>('session', {signal: probe.signal});
        if (!active || id !== attempt) return;
        const previous = rememberedDevice();
        if (previous && previous !== session.device.id) await clearCache();
        if (!active || id !== attempt) return;
        rememberDevice(session.device);
        setDevice(session.device);
        setOwner(session.device.id);
        setLastSeen(session.as_of_utc);
        setDiagnostic('');
        notify(session.revision, true);
        const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const current = new WebSocket(protocol + '//' + location.host + '/api/sync');
        socket = current;
        const watchdog = () => {
          clearTimeout(stale);
          stale = setTimeout(() => current.close(), 14000);
        };
        watchdog();
        current.onmessage = message => {
          if (!active || socket !== current) return;
          const event = JSON.parse(message.data);
          retry = 1000;
          setStatus('Live');
          setLastSeen(event.as_of_utc);
          notify(event.revision);
          watchdog();
        };
        current.onclose = event => {
          if (!active || socket !== current) return;
          clearTimeout(stale);
          if (event.code === 4001) rejectSession('This device was revoked or its pairing expired. Generate a new pairing QR in Windows Settings.');
          else reconnect();
        };
      } catch (error) {
        if (!active || id !== attempt) return;
        if (error instanceof ApiError && error.status === 401) {
          rejectSession(rememberedDevice() ? error.message : '');
        } else {
          setDiagnostic(error instanceof ApiError ? error.message :
            'Windows is unreachable. Check that Tailscale is connected on both devices and the companion is running.');
          reconnect();
        }
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener('abort', cancel);
      }
    }
    function visibility() {
      if (document.hidden) {
        ++attempt;
        socket?.close();
        socket = undefined;
        clearTimeout(timeout);
        clearTimeout(stale);
      } else {
        retry = 1000;
        void start();
      }
    }
    const resume = () => { retry = 1000; void start(); };
    const disconnect = () => { void start(); };
    window.addEventListener('online', resume);
    window.addEventListener('offline', disconnect);
    window.addEventListener('pageshow', resume);
    document.addEventListener('visibilitychange', visibility);
    void start();
    return () => {
      active = false;
      controller.abort();
      socket?.close();
      clearTimeout(timeout);
      clearTimeout(stale);
      clearTimeout(refresh);
      window.removeEventListener('online', resume);
      window.removeEventListener('offline', disconnect);
      window.removeEventListener('pageshow', resume);
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [generation, rejectSession]);

  return {owner, device, status, changed, lastSeen, diagnostic, rejectSession,
    retry: () => bump(value => value + 1)};
}

export type Connection = ReturnType<typeof useConnection>;
type View<T> = {path: string; data?: T; saved?: number; cached?: boolean; error?: string};
type RoundPage = {items: {id: string}[]; snapshot?: string; order?: string[]};

async function loadView<T>(path: string, prior: T | undefined, signal: AbortSignal) {
  if (!path.startsWith('rounds?') || !prior || path.includes('&before=')) return api<T>(path, {signal});
  const previous = prior as unknown as RoundPage;
  if (!previous.snapshot) return api<T>(path, {signal});
  const result = await api<RoundPage>(path + '&known=' + previous.snapshot, {signal});
  if (!result.order) return result as T;
  const merged = new Map([...previous.items, ...result.items].map(item => [item.id, item]));
  const items = result.order.map(id => merged.get(id));
  if (items.some(item => !item)) return api<T>(path, {signal});
  const {order: _order, ...page} = result;
  return {...page, items} as T;
}

export function useView<T>(connection: Connection, path: string, cache = true, liveUpdates = true, refresh = 0,
  onSettled?: (refresh: number) => void) {
  const [view, setView] = useState<View<T>>({path});
  const previously = useRef(view);
  const {owner, rejectSession} = connection;
  const revision = liveUpdates ? connection.changed : 0;
  useEffect(() => {
    if (!owner || !path) return;
    let active = true;
    let synchronized = false;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    const show = (next: View<T>) => {
      if (active) { previously.current = next; setView(next); }
    };
    if (cache && (connection.status !== 'Live' || previously.current.path !== path || !previously.current.data)) {
      void readView<T>(path, owner).then(entry => {
        if (!synchronized && entry && (previously.current.path !== path || !previously.current.data || connection.status !== 'Live')) {
          show({path, ...entry, cached: true});
        }
      }).catch(() => undefined);
    }
    const prior = previously.current.path === path ? previously.current.data : undefined;
    loadView<T>(path, prior, controller.signal).then(data => {
      synchronized = true;
      show({path, data, saved: Date.now()});
      if (cache && active) void writeView(path, owner, data).catch(() => undefined);
    }).catch(error => {
      if (!active) return;
      if (error instanceof ApiError && error.status === 401) { rejectSession(error.message); return; }
      const prior = previously.current;
      const recent = prior.saved && Date.now() - prior.saved <= 86400_000;
      show(prior.path === path && prior.data && recent ? {...prior, cached: true} :
        {path, error: error instanceof ApiError ? error.message : 'Windows is unreachable. No saved copy for this view.'});
    }).finally(() => {
      clearTimeout(timer);
      if (active) onSettled?.(refresh);
    });
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [owner, path, revision, cache, rejectSession, connection.status, refresh, onSettled]);
  useEffect(() => {
    if (!view.cached || !view.saved) return;
    const expiry = setTimeout(() => {
      const next = {path: view.path, error: 'This saved copy expired. Reconnect to Windows to refresh it.'};
      previously.current = next;
      setView(next);
    }, Math.max(0, view.saved + 86400_000 - Date.now()));
    return () => clearTimeout(expiry);
  }, [view.cached, view.path, view.saved]);
  return view.path === path ? view : {path};
}
