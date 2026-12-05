import { useCallback, useState, useSyncExternalStore } from "react";

/** Run `reset` (which sets this component's state) when `key` changes: a dialog that opens, a line that changes.
 *  Runs during render, so the first paint already shows fresh values, unlike a reset inside an effect. */
export function useResetOn(key: unknown, reset: () => void): void {
  const [prev, setPrev] = useState(key);
  if (!Object.is(prev, key)) {
    setPrev(key);
    reset();
  }
}

function subscribeHash(cb: () => void): () => void {
  window.addEventListener("hashchange", cb);
  return () => window.removeEventListener("hashchange", cb);
}

/** The URL fragment (without #) as state: links such as /settings#planning open that section, and choosing a
 *  section updates the address without adding history entries. Empty during server rendering. */
export function useHash(): [string, (h: string) => void] {
  const hash = useSyncExternalStore(
    subscribeHash,
    () => window.location.hash.slice(1),
    () => "",
  );
  const set = useCallback((h: string) => {
    window.history.replaceState(null, "", `#${h}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, []);
  return [hash, set];
}

/** The current minute (minutes since 1970), refreshed every 30 s: for prices that depend on the time of day. */
export function useMinute(): number {
  return useSyncExternalStore(
    (cb) => {
      const id = setInterval(cb, 30_000);
      return () => clearInterval(id);
    },
    () => Math.floor(Date.now() / 60_000),
    () => 0,
  );
}
