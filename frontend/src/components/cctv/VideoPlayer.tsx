import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Camera, Loader2, Maximize2, RotateCw } from "lucide-react";
import { isError, type Envelope } from "@/lib/frappe";
import type { StreamTicket } from "@/lib/cctv-api";
import { cn } from "@/lib/utils";

/**
 * Plays one stream from the site's media gateway (MediaMTX).
 *
 * WebRTC via WHEP first (sub-second delay); HLS where the browser plays it
 * natively (Safari / iOS) if WebRTC fails. The ticket - a short-lived token
 * for exactly this camera and path - comes from ERPNext each time a stream
 * starts; the browser never sees a camera address or password.
 */
async function startWhep(url: string, video: HTMLVideoElement): Promise<RTCPeerConnection> {
  const pc = new RTCPeerConnection({ iceServers: [] });
  pc.addTransceiver("video", { direction: "recvonly" });
  pc.addTransceiver("audio", { direction: "recvonly" });
  pc.ontrack = (e) => {
    if (video.srcObject !== e.streams[0]) video.srcObject = e.streams[0];
  };
  await pc.setLocalDescription(await pc.createOffer());
  // Wait (briefly) for ICE candidates so the single offer carries them.
  await new Promise<void>((resolve) => {
    if (pc.iceGatheringState === "complete") return resolve();
    const t = setTimeout(resolve, 1500);
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") {
        clearTimeout(t);
        resolve();
      }
    });
  });
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/sdp" }, body: pc.localDescription?.sdp });
  if (!res.ok) {
    pc.close();
    throw new Error(res.status === 401 ? "The viewing pass was refused or has expired." : `The camera gateway answered ${res.status}.`);
  }
  await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
  return pc;
}

type State = { kind: "connecting" } | { kind: "playing" } | { kind: "error"; message: string };

/** "Gate 1 · Zone A" at 2026-12-11 14:05:09 -> "Gate-1-Zone-A_2026-12-11_14-05-09.jpg" */
function snapshotName(label: string) {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  const stamp = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}_${p(d.getHours())}-${p(d.getMinutes())}-${p(d.getSeconds())}`;
  return `${label.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "camera"}_${stamp}.jpg`;
}

export function VideoPlayer({
  getTicket,
  label,
  className,
  muted = true,
  onTicket,
  overlay,
  recording = false,
}: {
  /** Asks ERPNext for a ticket; called on mount and on retry. */
  getTicket: () => Promise<Envelope<StreamTicket>>;
  label: string;
  className?: string;
  muted?: boolean;
  onTicket?: (t: StreamTicket) => void;
  overlay?: React.ReactNode;
  /** A recorded range, not live: show pause / seek controls and play from the start. */
  recording?: boolean;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const [state, setState] = useState<State>({ kind: "connecting" });
  const [attempt, setAttempt] = useState(0);
  const [flash, setFlash] = useState<string | null>(null);
  const retries = useRef(0);
  const ticketFn = useRef(getTicket);
  ticketFn.current = getTicket;
  const onTicketRef = useRef(onTicket);
  onTicketRef.current = onTicket;

  useEffect(() => {
    let pc: RTCPeerConnection | null = null;
    let hls: { destroy: () => void } | null = null;
    let renew: ReturnType<typeof setInterval> | null = null;
    let cancelled = false;
    const el = video.current;
    setState({ kind: "connecting" });
    (async () => {
      const t = await ticketFn.current();
      if (cancelled || !el) return;
      if (isError(t)) return setState({ kind: "error", message: t.error });
      onTicketRef.current?.(t);
      try {
        pc = await startWhep(t.whep_url, el);
        if (cancelled) return pc.close();
        pc.onconnectionstatechange = () => {
          if (pc?.connectionState === "failed" || pc?.connectionState === "disconnected") {
            setState({ kind: "error", message: "The stream dropped." });
          }
        };
      } catch (e) {
        // WebRTC needs the gateway's media ports reachable; a site behind an
        // HTTPS-only tunnel serves HLS instead. Safari plays it natively,
        // other browsers through hls.js (loaded only when needed).
        if (el.canPlayType("application/vnd.apple.mpegurl")) {
          el.crossOrigin = "anonymous"; // so a snapshot can read the frame
          el.src = t.hls_url;
        } else {
          const { default: Hls } = await import("hls.js");
          if (cancelled) return;
          if (!Hls.isSupported()) {
            return setState({ kind: "error", message: e instanceof Error ? e.message : "Could not reach the camera gateway." });
          }
          // HLS presents the ticket on every request and tickets are short-lived:
          // keep a fresh one in the background and put it on each request, so
          // the picture never stops when the first ticket expires.
          let token = t.token;
          renew = setInterval(async () => {
            const n = await ticketFn.current();
            if (!cancelled && !isError(n)) token = n.token;
          }, Math.max(30, (t.expires_in || 300) - 60) * 1000);
          const h = new Hls({
            // A recording plays from its start; live stays near the edge.
            // Live plays a few seconds behind the edge: on a slow farm uplink that
            // buffer is what keeps the picture going instead of stalling.
            ...(recording ? { startPosition: 0 } : { lowLatencyMode: false, liveSyncDurationCount: 3, liveMaxLatencyDurationCount: 10 }),
            manifestLoadingMaxRetry: 6,
            levelLoadingMaxRetry: 6,
            fragLoadingMaxRetry: 6,
            xhrSetup: (xhr, url) => xhr.open("GET", url.replace(/([?&]jwt=)[^&]*/, `$1${token}`), true),
          });
          hls = h;
          h.on(Hls.Events.ERROR, (_evt, data) => {
            if (!data.fatal) return;
            // A media hiccup is repaired in place; anything else (gateway restart,
            // network drop, slow uplink) reconnects by itself - it keeps trying,
            // waiting a little longer each time, so a tile never stays closed.
            if (data.type === Hls.ErrorTypes.MEDIA_ERROR && retries.current < 2) {
              retries.current += 1;
              return h.recoverMediaError();
            }
            retries.current += 1;
            setState({ kind: "connecting" });
            setTimeout(() => !cancelled && setAttempt((n) => n + 1), Math.min(30, 3 * retries.current) * 1000);
          });
          h.on(Hls.Events.FRAG_LOADED, () => {
            retries.current = 0;
          });
          h.loadSource(t.hls_url);
          h.attachMedia(el);
        }
      }
      el.play().catch(() => undefined);
    })();
    return () => {
      cancelled = true;
      pc?.close();
      hls?.destroy();
      if (renew) clearInterval(renew);
      if (el) {
        el.srcObject = null;
        el.removeAttribute("src");
      }
    };
  }, [attempt, recording]);

  /** Save the frame on screen as a JPG - the full stream resolution, not the tile size. */
  const snapshot = () => {
    const v = video.current;
    const say = (m: string) => {
      setFlash(m);
      setTimeout(() => setFlash(null), 2500);
    };
    if (!v || !v.videoWidth) return say("No picture to capture yet.");
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    c.getContext("2d")?.drawImage(v, 0, 0, c.width, c.height);
    try {
      c.toBlob((b) => {
        if (!b) return say("Could not capture this picture.");
        const a = document.createElement("a");
        a.href = URL.createObjectURL(b);
        a.download = snapshotName(label);
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        say("Snapshot saved");
      }, "image/jpeg", 0.92);
    } catch {
      say("This browser blocked the capture.");
    }
  };

  return (
    <div className={cn("relative overflow-hidden rounded-[var(--sd-radius)] bg-black", className)}>
      <video
        ref={video}
        className="h-full w-full object-contain"
        playsInline
        muted={muted}
        autoPlay
        controls={recording}
        aria-label={label}
        onPlaying={() => setState({ kind: "playing" })}
      />
      {state.kind === "connecting" && (
        <div className="absolute inset-0 flex items-center justify-center gap-2 text-[12px] text-white/80">
          <Loader2 className="h-4 w-4 animate-spin" /> {retries.current ? "Reconnecting…" : "Connecting…"}
        </div>
      )}
      {state.kind === "error" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 px-4 text-center text-[12px] text-white/85">
          <AlertTriangle className="h-5 w-5 text-[var(--sd-target)]" />
          <span>{state.message}</span>
          <button type="button" onClick={() => setAttempt((n) => n + 1)} className="inline-flex items-center gap-1 rounded-full bg-white/15 px-3 py-1 hover:bg-white/25">
            <RotateCw className="h-3 w-3" /> Try again
          </button>
        </div>
      )}
      <div className="pointer-events-none absolute inset-x-0 top-0 flex items-center justify-between gap-2 bg-gradient-to-b from-black/60 to-transparent px-2 py-1.5 text-[12px] text-white">
        <span className="truncate font-medium">{label}</span>
        <span className="flex items-center gap-0.5">
        <button
          type="button"
          aria-label="Take snapshot"
          title="Take snapshot"
          disabled={state.kind !== "playing"}
          className="pointer-events-auto rounded p-1 hover:bg-white/20 disabled:opacity-40"
          onClick={snapshot}
        >
          <Camera className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          aria-label="Full screen"
          className="pointer-events-auto rounded p-1 hover:bg-white/20"
          onClick={() => video.current?.parentElement?.requestFullscreen?.()}
        >
          <Maximize2 className="h-3.5 w-3.5" />
        </button>
        </span>
      </div>
      {flash && (
        <div className="pointer-events-none absolute inset-x-0 bottom-10 flex justify-center">
          <span className="rounded-full bg-black/70 px-3 py-1 text-[12px] text-white">{flash}</span>
        </div>
      )}
      {overlay}
    </div>
  );
}
