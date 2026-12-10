/**
 * Live refresh over Frappe's own socket.io server.
 *
 * Frappe publishes `list_update` to a doctype's room whenever one of its
 * records is saved, inserted or deleted (and the backend calls
 * utils.live.live_update after its frappe.db.set_value writes). A page names
 * the doctypes it shows with useLive(); when one changes it reloads, a moment
 * later and once for a burst, instead of waiting for its next poll.
 *
 * One socket for the whole app, opened on first use. The socket server checks
 * the session cookie and read permission before joining a room, so nobody
 * hears about records they could not list anyway. If the socket cannot
 * connect, nothing breaks: pages keep their own polling as the fallback.
 */
import { useEffect, useRef } from "react";
import { io, type Socket } from "socket.io-client";
import { bootstrap } from "@/lib/frappe";

type Listener = () => void;

let socket: Socket | null = null;
const rooms = new Map<string, Set<Listener>>();
const reconnectListeners = new Set<Listener>();

function socketUrl(): string | null {
  const site = bootstrap().site_name;
  if (!site) return null;
  const port = (window.SECURITY?.bootstrap as { socketio_port?: number } | undefined)?.socketio_port;
  // Behind nginx (live) the socket is served on the page's own origin; a bare
  // bench (local, http://site:8000) serves it on its own port.
  const origin = window.location.port && port ? `${window.location.protocol}//${window.location.hostname}:${port}` : window.location.origin;
  return `${origin}/${site}`;
}

function ensureSocket(): Socket | null {
  if (socket) return socket;
  const url = socketUrl();
  if (!url) return null;
  let seenOnce = false;
  socket = io(url, { withCredentials: true, reconnectionAttempts: Infinity, reconnectionDelayMax: 30_000 });
  socket.on("connect", () => {
    for (const dt of rooms.keys()) socket?.emit("doctype_subscribe", dt);
    // Changes made while the socket was down were missed: catch up once.
    if (seenOnce) reconnectListeners.forEach((f) => f());
    seenOnce = true;
  });
  socket.on("list_update", (msg: { doctype?: string }) => {
    if (msg?.doctype) rooms.get(msg.doctype)?.forEach((f) => f());
  });
  return socket;
}

function join(doctype: string, f: Listener) {
  let set = rooms.get(doctype);
  if (!set) {
    set = new Set();
    rooms.set(doctype, set);
    const s = ensureSocket();
    if (s?.connected) s.emit("doctype_subscribe", doctype);
  }
  set.add(f);
  return () => {
    set.delete(f);
    if (!set.size) {
      rooms.delete(doctype);
      socket?.emit("doctype_unsubscribe", doctype);
    }
  };
}

/**
 * Reload when any record of these doctypes changes. `onChange` may change
 * every render (it is read through a ref); `doctypes` is compared by value.
 * Bursts (a batch check-out, a bulk import) collapse into one reload.
 */
export function useLive(doctypes: string[], onChange: () => void, delayMs = 700) {
  const cb = useRef(onChange);
  cb.current = onChange;
  const key = doctypes.join("|");
  useEffect(() => {
    let t: number | undefined;
    const fire = () => {
      if (t) window.clearTimeout(t);
      t = window.setTimeout(() => {
        t = undefined;
        if (document.visibilityState === "visible") cb.current();
        else pending = true;
      }, delayMs);
    };
    // A hidden tab defers its reload until it is looked at again.
    let pending = false;
    const onVisible = () => {
      if (pending && document.visibilityState === "visible") {
        pending = false;
        cb.current();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    const leaves = key.split("|").filter(Boolean).map((dt) => join(dt, fire));
    reconnectListeners.add(fire);
    return () => {
      if (t) window.clearTimeout(t);
      document.removeEventListener("visibilitychange", onVisible);
      reconnectListeners.delete(fire);
      leaves.forEach((leave) => leave());
    };
  }, [key, delayMs]);
}
