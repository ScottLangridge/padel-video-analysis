// Frame thumbnails from the proxy video: one hidden <video> and a canvas, a queue (one seek at a
// time, newest requests first so what is on screen comes first), and an in-memory cache for the
// page's lifetime. Used by the Serves view's gallery.
//
//   grabFrame(url, tVideo, { crop, w, h }) -> Promise<dataURL | null>   (null: could not grab)
//   cropRect(px, src, aspect, zoom)       -> the source rectangle around a point (pure)

const cache = new Map();          // key -> Promise<string | null>
const queue = [];                 // [{ key, url, t, opts, resolve }]
let busy = false, video = null, canvas = null, failedUrl = null;
const TIMEOUT = 5000;

/**
 * A source-pixel rectangle {x, y, w, h} of the given aspect, centred on px (falls back to the
 * frame centre), `zoom` times smaller than the frame, kept inside the frame.
 */
export function cropRect(px, src, aspect = 16 / 9, zoom = 2.5) {
  const W = src?.[0] > 0 ? src[0] : 1920, H = src?.[1] > 0 ? src[1] : 1080;
  let w = W / Math.max(1, zoom), h = w / aspect;
  if (h > H) { h = H; w = h * aspect; }
  const cx = Number.isFinite(px?.[0]) ? px[0] : W / 2, cy = Number.isFinite(px?.[1]) ? px[1] : H / 2;
  const x = Math.max(0, Math.min(W - w, cx - w / 2)), y = Math.max(0, Math.min(H - h, cy - h * 0.6));
  return { x, y, w, h };
}

/** Number of cached (or pending) frames. */
export const cachedFrames = () => cache.size;

export function grabFrame(url, t, opts = {}) {
  if (!url || !Number.isFinite(t) || typeof document === "undefined") return Promise.resolve(null);
  const key = `${url}|${t.toFixed(2)}|${JSON.stringify(opts.crop ?? null)}|${opts.w ?? 192}`;
  if (!cache.has(key)) {
    cache.set(key, new Promise((resolve) => { queue.push({ key, url, t, opts, resolve }); pump(); }));
  }
  return cache.get(key);
}

function pump() {
  if (busy || !queue.length) return;
  const job = queue.pop();                       // newest first
  if (job.url === failedUrl) { job.resolve(null); pump(); return; }
  busy = true;
  grab(job).then((url) => { if (url == null) cache.delete(job.key); job.resolve(url); }, () => { cache.delete(job.key); job.resolve(null); })
    .finally(() => { busy = false; pump(); });
}

function grab({ url, t, opts }) {
  video ??= Object.assign(document.createElement("video"), { muted: true, preload: "auto", playsInline: true });
  canvas ??= document.createElement("canvas");
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (done) return; done = true; clearTimeout(timer); video.removeEventListener("seeked", onSeeked); video.removeEventListener("error", onError); resolve(v); };
    const onError = () => { failedUrl = url; finish(null); };
    const onSeeked = () => {
      try {
        const vw = video.videoWidth, vh = video.videoHeight;
        if (!vw || !vh) return finish(null);
        const c = opts.crop ?? { x: 0, y: 0, w: opts.src?.[0] ?? vw, h: opts.src?.[1] ?? vh };
        const sx = vw / (opts.src?.[0] ?? vw), sy = vh / (opts.src?.[1] ?? vh);   // crop is in source pixels; the proxy is smaller
        const w = opts.w ?? 192, h = Math.round(w * (c.h / c.w));
        canvas.width = w; canvas.height = h;
        canvas.getContext("2d").drawImage(video, c.x * sx, c.y * sy, c.w * sx, c.h * sy, 0, 0, w, h);
        finish(canvas.toDataURL("image/jpeg", 0.72));
      } catch { finish(null); }
    };
    const timer = setTimeout(() => finish(null), TIMEOUT);
    video.addEventListener("seeked", onSeeked);
    video.addEventListener("error", onError);
    const seek = () => { video.currentTime = Math.max(0, t); };
    if (video.getAttribute("src") !== url) {
      video.src = url;
      video.addEventListener("loadedmetadata", seek, { once: true });
    } else seek();
  });
}
