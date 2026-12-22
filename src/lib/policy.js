// Who may read and who may write: the server's one access policy (docs/WEB.md "Who may write").
//
// Reads: any request whose Host header is a loopback name; with HOST opting in to the LAN
// (HOST=0.0.0.0, the Docker `web` service), any Host.
//
// Writes (PUT / PATCH / POST: corrections, calibration points, match facts, worker requests,
// uploads) are allowed from any device on the LAN or the tailnet (Scott, 2026-12-22: everything
// a match needs happens in the web app, from the phone too). A write needs:
//   * no Tailscale-Funnel-Request header: a request that came in through a Tailscale Funnel came from the
//     public internet, whatever address it arrives from.
//   * a client address on a private network: loopback, 10/8, 172.16/12, 192.168/16, the tailnet's
//     100.64/10, link-local, IPv6 ULA / link-local. A public client is refused even if the port is
//     ever forwarded. A reverse proxy on this machine (Caddy, `tailscale serve`) connects from loopback
//     for every client, so a request carrying X-Forwarded-For, Forwarded or X-Real-IP is refused,
//     unless $WRITE_TRUST_PROXY=1: then a private peer is taken to be a trusted proxy and the
//     client is the last X-Forwarded-For entry (the address that proxy saw), which must be private.
//   * a Host that cannot be a DNS-rebinding page: a loopback name, an IP literal, a single-label name
//     (`homeserver`, MagicDNS / LAN names) or a name under a private suffix (WRITE_HOST_SUFFIXES, or
//     $WRITE_HOSTS: comma-separated names, ".suffix" entries match subdomains). A public name such as
//     evil.example that resolves to this machine is refused, and so is a *.ts.net name by default (a
//     Funnel makes it public; add a tailnet-only one to $WRITE_HOSTS).
//   * an Origin (when the browser sends one) equal to that Host, and no Sec-Fetch-Site: cross-site,
//     so a page on another site cannot post here even from a trusted device.
//   * the route's Content-Type (application/json; an upload chunk application/octet-stream), which a
//     cross-site form cannot send without a CORS preflight this server never answers.
"use strict";
const net = require("node:net");

const HOST = process.env.HOST || "127.0.0.1";
const LAN = !["127.0.0.1", "localhost", "::1"].includes(HOST);

const LOOPBACK_NAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);
/** Name suffixes nobody outside can register, so a rebinding page cannot have them. */
const WRITE_HOST_SUFFIXES = [".homeserver", ".local", ".lan", ".home.arpa", ".internal"];
/** Headers a reverse proxy adds; the socket's peer is then the proxy, not the client. */
const FORWARD_HEADERS = ["x-forwarded-for", "forwarded", "x-real-ip"];

/** Host name (lower case, without port) of a Host header or an origin URL's host. */
function hostName(host) {
  const m = /^(\[[^\]]*\]|[^:]*)(?::\d+)?$/.exec(String(host ?? "").trim().toLowerCase());
  return m ? m[1] : "";
}

/** DNS-rebinding guard for every request: a page on evil.example resolving to 127.0.0.1 sends Host: evil.example. */
function hostAllowed(req) {
  return LAN || LOOPBACK_NAMES.has(hostName(req.headers.host));
}

const v4 = (a) => a.split(".").map(Number);
/** Is a socket address loopback, private (RFC 1918), the tailnet's CGNAT range, link-local or IPv6 ULA? */
function privateAddress(addr) {
  let a = String(addr || "").toLowerCase();
  if (a.startsWith("::ffff:") && net.isIPv4(a.slice(7))) a = a.slice(7);
  if (net.isIPv4(a)) {
    const [x, y] = v4(a);
    return x === 127 || x === 10 || (x === 172 && y >= 16 && y <= 31) || (x === 192 && y === 168)
      || (x === 100 && y >= 64 && y <= 127) || (x === 169 && y === 254);
  }
  if (net.isIPv6(a)) return a === "::1" || /^f[cd]/.test(a) || /^fe[89ab]/.test(a);
  return false;
}

function extraHosts() {
  return String(process.env.WRITE_HOSTS ?? "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
}

/**
 * The client address a write is judged by: the socket's peer, or behind a trusted proxy ($WRITE_TRUST_PROXY)
 * the last X-Forwarded-For entry. null when the request was proxied and the proxy is not trusted.
 */
function writeClient(req, trustProxy = /^(1|true|yes)$/i.test(process.env.WRITE_TRUST_PROXY ?? "")) {
  const peer = req.socket?.remoteAddress ?? "";
  if (!FORWARD_HEADERS.some((h) => req.headers[h] !== undefined)) return peer;
  if (!trustProxy || !privateAddress(peer)) return null;
  const xff = String(req.headers["x-forwarded-for"] ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  return xff.at(-1)?.replace(/^\[|\]$/g, "") ?? null;
}

/** May a write arrive under this Host name? (see the header) */
function writeHostTrusted(name) {
  if (!name) return false;
  if (LOOPBACK_NAMES.has(name)) return true;
  if (net.isIPv4(name) || (name.startsWith("[") && net.isIPv6(name.slice(1, -1)))) return true;
  if (/^[a-z0-9-]+$/.test(name)) return true;                      // single label: LAN / MagicDNS short name
  const suffixes = [...WRITE_HOST_SUFFIXES, ...extraHosts().filter((s) => s.startsWith("."))];
  return extraHosts().includes(name) || suffixes.some((s) => name.endsWith(s) && name.length > s.length);
}

/**
 * Checks shared by every write. Returns an error [status, message] or null.
 * `type`: the Content-Type the route takes.
 */
function writeRefused(req, { type = "application/json" } = {}) {
  if (req.headers["tailscale-funnel-request"] !== undefined) return [403, "Changes are not accepted through a Tailscale Funnel"];
  const client = writeClient(req);
  if (client === null) return [403, `Changes are not accepted through a reverse proxy unless WRITE_TRUST_PROXY is set (docs/WEB.md "Who may write")`];
  if (!privateAddress(client)) return [403, "Changes are accepted only from the local network or the tailnet"];
  if (!writeHostTrusted(hostName(req.headers.host))) {
    return [403, `Changes are not accepted under the name ${hostName(req.headers.host) || "?"} (docs/WEB.md "Who may write")`];
  }
  const origin = req.headers.origin;
  if (origin !== undefined) {
    let o;
    try { o = new URL(origin); } catch { return [403, "Bad Origin"]; }
    if (o.host.toLowerCase() !== String(req.headers.host).toLowerCase()) return [403, "Cross-origin write refused"];
  }
  if (req.headers["sec-fetch-site"] === "cross-site") return [403, "Cross-site request refused"];
  const got = String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase();
  if (got !== type) return [415, `Content-Type must be ${type}`];
  return null;
}

/** Who sent a request, for the worker's log (`by` of a request). */
const clientLabel = (req) => `web ${String(writeClient(req) || req.socket.remoteAddress || "?").replace(/^::ffff:/, "")}`;

module.exports = { HOST, LAN, hostAllowed, writeRefused, writeClient, privateAddress, writeHostTrusted, hostName, clientLabel };
