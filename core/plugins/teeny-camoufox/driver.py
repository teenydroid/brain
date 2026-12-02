#!/usr/bin/env python3
"""The Camoufox driver: one long-lived Camoufox (a hardened Firefox) for the browser operator.

OpenClaw's own browser is Chromium over CDP, and some sites refuse it as a bot. Camoufox is a Firefox
build that hides those tells, but it speaks Playwright's Juggler protocol, not CDP, so it cannot be
OpenClaw's browser. teeny-camoufox (index.ts) runs this program instead and talks to it in JSON lines:
one request per line on stdin, `{"id", "op", ...}`, one answer per line on stdout, `{"id", "ok", ...}`.

The fences live in index.ts: which agent may call, which pages it may open, the keychain, masking and
the pictures. This program only adds the one fence it alone can hold: a document (a page or a frame)
whose URL is not public https, or whose host is on the deny list, is never requested at all, whatever
clicked or redirected to it. The deny list is re-read at most every few seconds; an unreadable list
refuses every page, as the rest of the browser does.

Run: driver.py '<json config>' with keys profile_dir, deny_file, headless, and optionally
executable_path, geoip_db and proxy_file (a 0600 file holding the proxy URL, never put on the command line).
"""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import socket
import sys
import time
from urllib.parse import urlsplit

SNAPSHOT_TEXT = 6000
MAX_ELEMENTS = 250
DENY_TTL = 5.0

# Visible, interactive elements, each tagged data-teeny-ref so a later call can find it again.
SNAPSHOT_SCRIPT = r"""
(start) => {
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link],'
    + ' [role=checkbox], [role=radio], [role=tab], [role=menuitem], [role=option], [role=switch], [role=combobox],'
    + ' [contenteditable=""], [contenteditable=true]';
  const out = [];
  let n = start;
  for (const el of document.querySelectorAll('[data-teeny-ref]')) el.removeAttribute('data-teeny-ref');
  // What is on screen first, then the rest, so a form scrolled to is not crowded out by the links above it.
  const seen = [];
  const rest = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    const on = r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
    (on ? seen : rest).push(el);
    if (seen.length >= __MAX__) break;
  }
  for (const el of seen.concat(rest)) {
    if (out.length >= __MAX__) break;
    const ref = 'e' + (++n);
    el.setAttribute('data-teeny-ref', ref);
    const tag = el.tagName.toLowerCase();
    const label = (el.labels && el.labels[0] && el.labels[0].innerText) || '';
    const name = (el.getAttribute('aria-label') || label || el.innerText || el.getAttribute('placeholder')
      || el.getAttribute('title') || el.getAttribute('name') || el.getAttribute('alt') || '').trim().replace(/\s+/g, ' ').slice(0, 120);
    const item = { ref, tag, name };
    const role = el.getAttribute('role'); if (role) item.role = role;
    if (tag === 'input') item.type = (el.getAttribute('type') || 'text').toLowerCase();
    if (tag === 'a') item.href = el.href.slice(0, 200);
    if ((tag === 'input' || tag === 'textarea') && item.type !== 'password' && el.value) item.value = String(el.value).slice(0, 80);
    if (tag === 'input' && (item.type === 'checkbox' || item.type === 'radio')) item.checked = !!el.checked;
    if (tag === 'select') item.options = Array.from(el.options).slice(0, 30).map((o) => o.text.trim());
    if (el.disabled) item.disabled = true;
    out.push(item);
  }
  return { elements: out, next: n };
}
""".replace("__MAX__", str(MAX_ELEMENTS))


def private_host(host: str) -> bool:
    h = host.rstrip(".").lower().strip("[]")
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return h == "localhost" or h.endswith((".localhost", ".local", ".internal"))
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return True
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved or ip in ipaddress.ip_network("100.64.0.0/10")


def read_hosts(path: str) -> list[str]:
    hosts: list[str] = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip().lower().strip(".")
            if line and line not in hosts:
                hosts.append(line)
    return hosts


def on_list(host: str, hosts: list[str]) -> bool:
    h = host.lower().rstrip(".")
    return any(h == e or h.endswith("." + e) for e in hosts)


class DenyList:
    """The deny list, re-read at most every DENY_TTL seconds; None while it cannot be read."""

    def __init__(self, path: str | None, clock=time.monotonic):
        self.path, self.clock = path, clock
        self.hosts: list[str] | None = None
        self.read_at = float("-inf")

    def current(self) -> list[str] | None:
        if self.clock() - self.read_at >= DENY_TTL:
            self.read_at = self.clock()
            try:
                self.hosts = read_hosts(self.path) if self.path else None
            except OSError:
                self.hosts = None
        return self.hosts


def resolves_public(host: str, resolve=socket.getaddrinfo) -> bool:
    """True when every address `host` resolves to is public. A name that does not resolve is refused."""
    try:
        infos = resolve(host.strip("[]"), None)
    except OSError:
        return False
    addrs = {i[4][0].split("%", 1)[0] for i in infos}
    return bool(addrs) and not any(private_host(a) for a in addrs)


def document_allowed(url: str, deny: list[str] | None, resolve=None) -> bool:
    """May a page or frame load `url`: public https not on the deny list; about:, data: and blob: frames too.

    With `resolve` (a getaddrinfo), the name must also resolve only to public addresses, so a public-looking name
    cannot point the browser at the box's own network. Behind a proxy the proxy resolves, so the caller leaves it off."""
    scheme = url.split(":", 1)[0].lower()
    if scheme in ("about", "data", "blob"):
        return True
    if deny is None:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = parts.hostname or ""
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    if private_host(host) or on_list(host, deny):
        return False
    return resolve is None or resolves_public(host, resolve)


def read_proxy(path: str | None) -> dict | None:
    """Playwright's proxy setting from a file holding one URL (http://user:pass@host:port), or None when none is set (no file, or `unset`)."""
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read().strip()
    except OSError:
        # A proxy file the core wrote but this process cannot read must not mean a direct connection.
        raise ValueError("the proxy file cannot be read") from None
    if not raw or raw == "unset":
        return None
    p = urlsplit(raw)
    if not p.hostname or not p.port:
        # Never fall back to a direct connection on a bad setting, and never put the URL (it may hold a password) in the error.
        raise ValueError("the configured proxy URL needs a host and a port")
    out = {"server": f"{p.scheme or 'http'}://{p.hostname}:{p.port}"}
    if p.username:
        from urllib.parse import unquote
        out["username"] = unquote(p.username)
        out["password"] = unquote(p.password or "")
    return out


def rescale(png: bytes, scale: float) -> bytes:
    """The PNG resized by `scale` (Firefox screenshots cannot scale, and the captcha solver's Jev reads 280 to 1568 px a side)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
        out = io.BytesIO()
        im.resize(size, Image.LANCZOS).save(out, format="PNG")
        return out.getvalue()


class Driver:
    def __init__(self, config: dict):
        self.config = config
        self.deny = DenyList(config.get("deny_file"))
        self.manager = None
        self.context = None
        self.pages: list = []
        self.active = None
        self.proxied = False
        self.tab_ids: dict = {}  # page -> "tN", fixed when the page is adopted, so closing a tab renumbers nothing
        self.tab_seq = 0
        self.refs: dict[str, int] = {}  # ref -> index of its frame in page.frames at snapshot time

    # --- the browser ---------------------------------------------------------------------------
    def start(self):
        if self.context is not None:
            return
        from camoufox.sync_api import Camoufox

        proxy = read_proxy(self.config.get("proxy_file"))
        options = dict(
            persistent_context=True,
            user_data_dir=self.config["profile_dir"],
            headless=bool(self.config.get("headless", True)),
            humanize=True,
            block_webrtc=True,
            i_know_what_im_doing=True,
        )
        if self.config.get("executable_path"):
            options["executable_path"] = self.config["executable_path"]
        self.proxied = bool(proxy)
        if proxy:
            options["proxy"] = proxy
            if self.config.get("geoip_db"):
                # The locale and time zone follow the proxy's exit, so the page sees one consistent place.
                options["geoip"] = True
                options["geoip_db"] = self.config["geoip_db"]
        os.makedirs(self.config["profile_dir"], exist_ok=True)
        self.manager = Camoufox(**options)
        self.context = self.manager.__enter__()
        self.context.route("**/*", self._route)
        self.context.on("page", self._adopt)
        self.pages = []
        for p in self.context.pages:
            self._adopt(p)
        self.active = self.pages[-1] if self.pages else None

    def _route(self, route):
        req = route.request
        if req.resource_type == "document" and not self._allowed(req.url):
            route.abort("blockedbyclient")
        else:
            route.continue_()

    def _allowed(self, url: str) -> bool:
        return document_allowed(url, self.deny.current(), None if self.proxied else socket.getaddrinfo)

    def _adopt(self, page):
        # A popup (a sign-in window, a link with target=_blank) becomes the tab the next call works on.
        self.tab_seq += 1
        self.tab_ids[page] = f"t{self.tab_seq}"
        self.pages.append(page)
        self.active = page
        page.on("close", lambda p=page: self._forget(p))

    def _forget(self, page):
        self.tab_ids.pop(page, None)
        if page in self.pages:
            self.pages.remove(page)
        if self.active is page:
            self.active = self.pages[-1] if self.pages else None

    def page(self):
        self.start()
        if self.active is None or self.active.is_closed():
            self.active = self.context.new_page()
        return self.active

    def stop(self):
        if self.manager is not None:
            try:
                self.manager.__exit__(None, None, None)
            finally:
                self.manager = self.context = self.active = None
                self.pages = []

    # --- what a call sees --------------------------------------------------------------------------
    def where(self) -> dict:
        p = self.active
        if p is None or p.is_closed():
            return {"url": "about:blank", "title": ""}
        try:
            title = p.title()
        except Exception:
            title = ""
        return {"url": p.url, "title": title}

    def tab_id(self, page) -> str:
        return self.tab_ids.get(page, "t?")

    def frame_of(self, ref: str):
        if ref not in self.refs:
            raise ValueError(f"no element {ref} in the last snapshot: take a snapshot")
        frames = self.page().frames
        i = self.refs[ref]
        if i >= len(frames):
            raise ValueError(f"the frame of {ref} is gone: take a snapshot")
        return frames[i]

    def locate(self, ref: str):
        return self.frame_of(ref).locator(f'[data-teeny-ref="{ref}"]').first

    def settle(self):
        try:
            self.page().wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass

    # --- the operations ------------------------------------------------------------------------
    def op_url(self, _):
        self.start()
        return self.where()

    def op_open(self, a):
        p = self.page()
        try:
            r = p.goto(a["url"], wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            if "blockedbyclient" in str(e).lower() or "NS_ERROR_" in str(e):
                return {**self.where(), "status": None, "error": "the page was refused or could not load"}
            raise
        p.wait_for_timeout(1500)
        return {**self.where(), "status": r.status if r else None}

    def op_back(self, _):
        self.page().go_back(wait_until="domcontentloaded", timeout=30000)
        return self.where()

    def op_snapshot(self, _):
        p = self.page()
        self.refs = {}
        elements: list = []
        n = 0
        for i, frame in enumerate(p.frames):
            if len(elements) >= MAX_ELEMENTS:
                break
            try:
                if i > 0 and not self._allowed(frame.url):
                    continue
                got = frame.evaluate(SNAPSHOT_SCRIPT, n)
            except Exception:
                continue
            n = got["next"]
            for el in got["elements"]:
                self.refs[el["ref"]] = i
                if i > 0:
                    el["frame"] = i
            elements.extend(got["elements"])
        try:
            text = p.inner_text("body", timeout=5000)
        except Exception:
            text = ""
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        return {**self.where(), "tab": self.tab_id(p), "text": text[:SNAPSHOT_TEXT], "truncated": len(text) > SNAPSHOT_TEXT, "elements": elements[:MAX_ELEMENTS]}

    def op_click(self, a):
        self.locate(a["ref"]).click(timeout=10000)
        self.page().wait_for_timeout(800)
        self.settle()
        return self.where()

    def op_type(self, a):
        site = a.get("keychain_site")
        if site:
            # A password goes only into a frame of the site it belongs to, checked here, at the point of typing:
            # the page may embed another site's frame, and the plugin sees only the top-level URL.
            frame = self.frame_of(a["ref"])
            for url in (self.page().url, frame.url):
                host = (urlsplit(url).hostname or "").lower().rstrip(".")
                if urlsplit(url).scheme != "https" or not (host == site or host.endswith("." + site)):
                    raise ValueError("the keychain password is typed only into a frame of its own site")
        el = self.locate(a["ref"])
        el.click(timeout=10000)
        if a.get("clear", True):
            el.fill("", timeout=10000)
        el.press_sequentially(a["text"], delay=40, timeout=60000)
        if a.get("submit"):
            el.press("Enter")
            self.page().wait_for_timeout(1000)
            self.settle()
        return self.where()

    def op_select(self, a):
        self.locate(a["ref"]).select_option(label=a["value"], timeout=10000)
        return self.where()

    def op_press(self, a):
        self.page().keyboard.press(a["key"])
        self.page().wait_for_timeout(600)
        self.settle()
        return self.where()

    def op_scroll(self, a):
        self.page().mouse.wheel(0, int(a.get("dy", 600)))
        self.page().wait_for_timeout(400)
        return self.where()

    def op_wait(self, a):
        self.page().wait_for_timeout(min(int(a.get("ms", 1000)), 15000))
        return self.where()

    def op_screenshot(self, a):
        p = self.page()
        clip = a.get("clip")
        png = p.screenshot(type="png", clip=clip, timeout=15000) if clip else p.screenshot(type="png", timeout=15000)
        scale = float(a.get("scale", 1))
        if clip and abs(scale - 1) > 1e-3:
            png = rescale(png, scale)
        return {**self.where(), "png": base64.b64encode(png).decode("ascii")}

    def op_tabs(self, _):
        self.start()
        return {"tabs": [{"tab": self.tab_id(p), "url": p.url, "active": p is self.active} for p in self.pages if not p.is_closed()]}

    def op_tab(self, a):
        self.start()
        for p in self.pages:
            if self.tab_id(p) == a["tab"]:
                self.active = p
                p.bring_to_front()
                self.refs = {}
                return self.where()
        raise ValueError(f"no tab {a['tab']}")

    def op_close(self, a):
        self.start()
        target = self.active
        if a.get("tab"):
            target = next((p for p in self.pages if self.tab_id(p) == a["tab"]), None)
            if target is None:
                raise ValueError(f"no tab {a['tab']}")
        if target is not None and not target.is_closed():
            target.close()
        self.refs = {}
        return self.where()

    # Only for the plugin's captcha step, never offered to the agent as such.
    def op_eval(self, a):
        return {"value": self.page().evaluate(a["script"])}

    def op_mouse(self, a):
        self.page().mouse.click(float(a["x"]), float(a["y"]))
        return {}

    def op_stop(self, _):
        self.stop()
        return {}


def main() -> int:
    config = json.loads(sys.argv[1])
    driver = Driver(config)
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        rid = req.get("id")
        fn = getattr(driver, "op_" + str(req.get("op")), None)
        try:
            if fn is None:
                raise ValueError(f"no operation {req.get('op')}")
            res = {"id": rid, "ok": True, **fn(req)}
        except Exception as e:  # the plugin decides what the agent reads
            res = {"id": rid, "ok": False, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:300] if str(e) else ''}"}
        out.write(json.dumps(res) + "\n")
        out.flush()
        if req.get("op") == "stop":
            break
    driver.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
