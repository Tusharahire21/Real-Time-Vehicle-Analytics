import { useCallback, useEffect, useRef, useState } from "react";

const DEFAULT_WHEP_URL =
  import.meta.env.VITE_WEBRTC_WHEP_URL || "http://127.0.0.1:8889/traffic/whep";
const DEFAULT_HLS_URL =
  import.meta.env.VITE_HLS_URL || "http://127.0.0.1:8888/traffic/index.m3u8";
const RTSP_SOURCE_LABEL =
  import.meta.env.VITE_RTSP_SOURCE_URL || "rtsp://127.0.0.1:8554/traffic";
const ANNOTATED_STREAM_URL = (
  import.meta.env.VITE_ANNOTATED_STREAM_URL || ""
).trim();

const RETRY_DELAY_MS = 3000;

function parseIceServersFromLink(linkHeader) {
  if (!linkHeader) return [];
  const servers = [];
  for (const part of linkHeader.split(",")) {
    const match = part
      .trim()
      .match(
        /^<(.+?)>;\s*rel="ice-server"(?:;\s*username="(.*?)";\s*credential="(.*?)";\s*credential-type="password")?/i,
      );
    if (!match) continue;
    const entry = { urls: [match[1]] };
    if (match[2] !== undefined && match[3] !== undefined) {
      entry.username = match[2];
      entry.credential = match[3];
      entry.credentialType = "password";
    }
    servers.push(entry);
  }
  return servers;
}

function parseOfferMetadata(sdp) {
  let iceUfrag = "";
  let icePwd = "";
  const medias = [];
  for (const line of sdp.split("\r\n")) {
    if (line.startsWith("m=")) {
      medias.push(line.slice(2));
    } else if (!iceUfrag && line.startsWith("a=ice-ufrag:")) {
      iceUfrag = line.slice("a=ice-ufrag:".length);
    } else if (!icePwd && line.startsWith("a=ice-pwd:")) {
      icePwd = line.slice("a=ice-pwd:".length);
    }
  }
  return { iceUfrag, icePwd, medias };
}

function buildIceCandidateFragment(offerMeta, candidates) {
  let frag = `a=ice-ufrag:${offerMeta.iceUfrag}\r\na=ice-pwd:${offerMeta.icePwd}\r\n`;
  let prevMid = null;
  for (const c of candidates) {
    if (c.sdpMid !== prevMid) {
      prevMid = c.sdpMid;
      const mediaLine = offerMeta.medias[Number(c.sdpMid)] || "video 9 UDP/TLS/RTP/SAVPF 96";
      const mediaType = mediaLine.split(" ")[0];
      frag += `m=${mediaType} 9 RTP/AVP 0\r\na=mid:${c.sdpMid}\r\n`;
    }
    frag += `a=${c.candidate}\r\n`;
  }
  return frag;
}

export default function LiveVideoPanel() {
  const videoRef = useRef(null);
  const pcRef = useRef(null);
  const retryTimerRef = useRef(null);
  const sessionUrlRef = useRef(null);
  const unmountedRef = useRef(false);

  const [status, setStatus] = useState(
    ANNOTATED_STREAM_URL ? "CONNECTING" : "CONNECTING",
  );
  const [transport, setTransport] = useState(
    ANNOTATED_STREAM_URL ? "ANNOTATED" : "WEBRTC",
  );
  const [streamError, setStreamError] = useState("");
  const [reconnectTick, setReconnectTick] = useState(0);

  const cleanupPeer = useCallback(() => {
    if (retryTimerRef.current !== null) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    if (pcRef.current !== null) {
      try {
        pcRef.current.ontrack = null;
        pcRef.current.onicecandidate = null;
        pcRef.current.onconnectionstatechange = null;
        pcRef.current.close();
      } catch {
        // Ignore peer close errors during teardown
      }
      pcRef.current = null;
    }
    if (sessionUrlRef.current) {
      const urlToDelete = sessionUrlRef.current;
      sessionUrlRef.current = null;
      fetch(urlToDelete, { method: "DELETE" }).catch(() => {});
    }
    if (videoRef.current) {
      if (videoRef.current.srcObject) {
        videoRef.current.srcObject = null;
      }
      if (videoRef.current.getAttribute("src")) {
        videoRef.current.removeAttribute("src");
        videoRef.current.load();
      }
    }
  }, []);

  const triggerReconnect = useCallback(() => {
    setReconnectTick((n) => n + 1);
  }, []);

  useEffect(() => {
    unmountedRef.current = false;

    if (ANNOTATED_STREAM_URL) {
      setTransport("ANNOTATED");
      setStatus("CONNECTING");
      setStreamError("");
      return () => {
        unmountedRef.current = true;
      };
    }

    const abortController = new AbortController();
    let offerMeta = null;
    const queuedCandidates = [];

    const scheduleRetry = (reason) => {
      if (unmountedRef.current || abortController.signal.aborted) return;
      cleanupPeer();
      setStatus("DISCONNECTED");
      setStreamError(reason || "WebRTC stream disconnected.");
      retryTimerRef.current = setTimeout(() => {
        if (!unmountedRef.current) {
          setReconnectTick((n) => n + 1);
        }
      }, RETRY_DELAY_MS);
    };

    const sendCandidates = (candidates) => {
      if (!sessionUrlRef.current || !offerMeta || candidates.length === 0) return;
      fetch(sessionUrlRef.current, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/trickle-ice-sdpfrag",
          "If-Match": "*",
        },
        body: buildIceCandidateFragment(offerMeta, candidates),
        signal: abortController.signal,
      }).catch(() => {
        // Non-fatal if host ICE already succeeded locally
      });
    };

    const tryNativeHlsFallback = () => {
      const videoEl = videoRef.current;
      if (!videoEl) return false;
      const canPlayHls =
        Boolean(videoEl.canPlayType("application/vnd.apple.mpegurl")) ||
        Boolean(videoEl.canPlayType("application/x-mpegURL"));
      if (!canPlayHls) return false;

      cleanupPeer();
      setTransport("HLS");
      setStatus("CONNECTING");
      setStreamError("");
      videoEl.src = DEFAULT_HLS_URL;
      videoEl
        .play()
        .then(() => {
          if (!unmountedRef.current) setStatus("LIVE");
        })
        .catch(() => {
          if (!unmountedRef.current) {
            setStatus("DISCONNECTED");
            setStreamError("HLS playback failed to start.");
          }
        });
      return true;
    };

    async function connectWebRtc() {
      cleanupPeer();
      setTransport("WEBRTC");
      setStatus("CONNECTING");
      setStreamError("");

      try {
        let iceServers = [];
        try {
          const optRes = await fetch(DEFAULT_WHEP_URL, {
            method: "OPTIONS",
            signal: abortController.signal,
          });
          iceServers = parseIceServersFromLink(optRes.headers.get("Link"));
        } catch {
          // Proceed with empty ICE server list on localhost
        }

        if (unmountedRef.current || abortController.signal.aborted) return;

        const pc = new RTCPeerConnection({ iceServers });
        pcRef.current = pc;

        pc.addTransceiver("video", { direction: "recvonly" });
        pc.addTransceiver("audio", { direction: "recvonly" });
        pc.createDataChannel("");

        pc.ontrack = (evt) => {
          if (unmountedRef.current) return;
          const videoEl = videoRef.current;
          if (!videoEl) return;
          const stream =
            evt.streams && evt.streams[0]
              ? evt.streams[0]
              : new MediaStream([evt.track]);
          if (videoEl.srcObject !== stream) {
            videoEl.srcObject = stream;
            videoEl.play().catch(() => {});
          }
          setStatus("LIVE");
          setStreamError("");
        };

        pc.onicecandidate = (evt) => {
          if (!evt.candidate || !evt.candidate.candidate || unmountedRef.current) return;
          if (!sessionUrlRef.current) {
            queuedCandidates.push(evt.candidate);
          } else {
            sendCandidates([evt.candidate]);
          }
        };

        pc.onconnectionstatechange = () => {
          if (unmountedRef.current) return;
          if (pc.connectionState === "connected") {
            setStatus("LIVE");
            setStreamError("");
          } else if (
            pc.connectionState === "failed" ||
            pc.connectionState === "closed"
          ) {
            if (!tryNativeHlsFallback()) {
              scheduleRetry(`WebRTC connection ${pc.connectionState}. Retrying...`);
            }
          } else if (pc.connectionState === "disconnected") {
            setStatus("CONNECTING");
          }
        };

        const offer = await pc.createOffer();
        offerMeta = parseOfferMetadata(offer.sdp || "");
        await pc.setLocalDescription(offer);

        const postRes = await fetch(DEFAULT_WHEP_URL, {
          method: "POST",
          headers: { "Content-Type": "application/sdp" },
          body: offer.sdp,
          signal: abortController.signal,
        });

        if (!postRes.ok) {
          throw new Error(
            postRes.status === 404
              ? "MediaMTX stream /traffic is offline (HTTP 404)."
              : `MediaMTX WHEP returned HTTP ${postRes.status}`,
          );
        }

        const location = postRes.headers.get("location");
        if (location) {
          sessionUrlRef.current = new URL(location, DEFAULT_WHEP_URL).toString();
        }

        const answerSdp = await postRes.text();
        if (unmountedRef.current || abortController.signal.aborted) return;

        await pc.setRemoteDescription(
          new RTCSessionDescription({ type: "answer", sdp: answerSdp }),
        );

        if (queuedCandidates.length > 0) {
          const toFlush = queuedCandidates.splice(0, queuedCandidates.length);
          sendCandidates(toFlush);
        }
      } catch (err) {
        if (unmountedRef.current || abortController.signal.aborted) return;
        if (!tryNativeHlsFallback()) {
          const message =
            err instanceof Error ? err.message : "Unable to connect to MediaMTX WebRTC.";
          scheduleRetry(message);
        }
      }
    }

    connectWebRtc();

    return () => {
      unmountedRef.current = true;
      abortController.abort();
      cleanupPeer();
    };
  }, [cleanupPeer, reconnectTick]);

  const statusClass =
    status === "LIVE"
      ? "live"
      : status === "CONNECTING"
        ? "connecting"
        : "disconnected";

  return (
    <section className="panel video-panel" aria-label="Live Traffic Video">
      <div className="panel-header video-header">
        <div>
          <div className="video-title-row">
            <h2 className="panel-title">Live Traffic Feed</h2>
            <span className={`stream-badge ${statusClass}`}>
              <span className={`dot ${statusClass}`} />
              {status}
            </span>
            <span
              className={`overlay-badge ${
                ANNOTATED_STREAM_URL ? "annotated" : "raw"
              }`}
            >
              {ANNOTATED_STREAM_URL
                ? "Detection Overlay Active"
                : "Original Live Feed (No Detection Overlay)"}
            </span>
          </div>
          <p className="video-meta">
            Source: <code>{RTSP_SOURCE_LABEL}</code> &bull; Playback:{" "}
            <strong>
              {transport === "ANNOTATED"
                ? "Backend Annotated Stream"
                : transport === "HLS"
                  ? "MediaMTX HLS (:8888)"
                  : "MediaMTX WebRTC / WHEP (:8889)"}
            </strong>
          </p>
        </div>

        <div className="controls">
          <button
            type="button"
            className="btn"
            onClick={triggerReconnect}
            title="Reconnect live video stream"
          >
            Reconnect Stream
          </button>
        </div>
      </div>

      <div className="video-stage">
        {ANNOTATED_STREAM_URL ? (
          <img
            className="video-element"
            src={ANNOTATED_STREAM_URL}
            alt="Annotated live traffic video feed"
            onLoad={() => {
              setStatus("LIVE");
              setStreamError("");
            }}
            onError={() => {
              setStatus("DISCONNECTED");
              setStreamError("Annotated stream unavailable.");
            }}
          />
        ) : (
          <video
            ref={videoRef}
            className="video-element"
            autoPlay
            muted
            playsInline
            controls
            onPlaying={() => {
              setStatus("LIVE");
              setStreamError("");
            }}
            onWaiting={() => {
              if (status === "LIVE") setStatus("CONNECTING");
            }}
            onError={() => {
              setStatus("DISCONNECTED");
              setStreamError("Video playback error.");
            }}
          />
        )}

        {status !== "LIVE" && (
          <div className="video-overlay-msg">
            <span>
              {status === "CONNECTING"
                ? "Connecting to MediaMTX live stream..."
                : streamError || "Stream disconnected. Ensure MediaMTX and FFmpeg are running."}
            </span>
          </div>
        )}
      </div>

      <p className="video-note">
        {ANNOTATED_STREAM_URL ? (
          <>
            Displaying annotated frames with YOLO11n + ByteTrack bounding boxes,
            tracking IDs, vehicle labels, and colors.
          </>
        ) : (
          <>
            Displaying the live RTSP stream directly via MediaMTX WebRTC without
            browser-side bounding boxes. Vehicle detection boxes, tracking IDs,
            classes, and colors are processed in real time by{" "}
            <code>vehicle_analytics_pipeline.py</code> (visible in its OpenCV
            window) and synced below via PostgreSQL + Flask.
          </>
        )}
      </p>
    </section>
  );
}
