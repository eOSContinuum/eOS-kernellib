#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Measure the platform's baseline timings on this machine.

Boots the platform cold, grows the in-memory image in steps by parking
integer arrays in a scratch object's dataspace, and records at
each step the client-observed snapshot pause (the window between sending
the `snapshot` verb and the console answering again -- the operationally
relevant number, since the driver blocks during the dump). Then stops the
driver cold, times a restore boot against the final snapshot, and drives
sequential HTTP requests against the deployed application for a
throughput figure. That application is the bundled http-app unless
--app-dir names another (see Application targets below).

With --tls it adds a second capacity figure beside the plain-HTTP one: a
dedicated boot of the reference HTTPS application over the native TLS 1.3
stack, reporting TLS handshake latency and sequential HTTPS throughput on
the labeled https port. That stack runs in interpreted LPC, so the number
is the honest cost of native termination on this machine -- the figure the
retired-reverse-proxy posture stands or falls on.

Four standalone shapes skip the growth/snapshot phases; giving any of
their flags runs only the requested shapes. Two measure the platform
under parallel clients instead of the sequential loop, booting
clean-slate instances with the http-app deployed:

    --concurrent  for each client count, that many parallel clients each
                  drive a serial loop of GET /health requests; reports
                  aggregate requests/second and per-request latency.
    --headline    head-of-line probe: one background client samples
                  /health latency at a modest fixed rate while the admin
                  console injects a burst of busy tasks, each an
                  empty-loop calibrated live against the default 20M-tick
                  budget so it completes rather than erroring; reports
                  the latency the probing client observes before, during,
                  and after the burst -- the serialization price
                  docs/execution-model.md describes.

The third standalone shape measures a workload that touches persistent
state, because GET /health exercises none -- it answers from the
connection object without reaching a daemon:

    --state-workload  boots a clean slate with the composite-app
                  deployed (WWW + Inventory, the self-exiting test
                  driver stripped; needs LPC_EXT_CRYPTO for the
                  identity substrate), provisions a principal on the
                  admin console (identity mint + session mint), then
                  drives N sequential authenticated POST
                  /inventory/items writes -- each request paying
                  bearer-token validation, the persistent daemon
                  mutation, and the synchronous Merry audit observer
                  in one task -- and reports throughput and latency
                  beside a same-boot GET /inventory/health figure
                  (the same machinery under the zero-work shape).

The fourth standalone shape measures occupancy rather than time:

    --capacity    reads object-table and connection-slot occupancy
                  through status() on the admin console, against the
                  three different things called a ceiling: IN USE (what
                  the workload consumes now), CONFIGURED (what the .dgd
                  allocates; a one-way ratchet across a restore), and
                  COMPILE-TIME (what the stock driver permits at all:
                  65535 objects and swap sectors from UINDEX_MAX, 255
                  connections from EINDEX_MAX). Conflating the second
                  with the third is the error it exists to prevent.
                  Against the bundled composite-app (WWW + Inventory,
                  needs LPC_EXT_CRYPTO) it first mints principals and
                  drives authenticated writes in batches, reporting the
                  object slots each costs per batch so a linear cost and
                  a one-time allocation read differently. Against
                  --app-dir it measures the floor and the connection
                  phase only. The connection phase HOLDS sockets open,
                  each sending a partial request line so the server waits
                  for the rest, rather than driving load: the servers
                  release a slot when a response completes, so a fast
                  route recycles slots faster than a console probe
                  samples and a driven peak is sampling luck. Each held
                  step is read once the users count stops moving -- two
                  consecutive equal samples, not a fixed sleep, because
                  the kernel completes TCP handshakes before the driver's
                  accept loop takes a slot for each, and probing straight
                  after opening reports the accept ramp, which reads
                  exactly like the server refusing connections.

Both parallel shapes budget their TOTAL request count per boot, and
--concurrent boots a fresh instance per client count. The budget is a
regression detector, not a workaround: the example servers release each
connection's user slot when the response completes (doneRequest), so
slots recycle -- but a release regression would otherwise walk the run
into the config `users` cap, where the driver stops servicing ALL ports
silently (new connections are accepted by the kernel but never
answered). Bounding the per-boot request count keeps that failure mode
loud (this rig refusing to exceed its budget) instead of silent, and
the users= evidence line printed beside each measurement is the live
check that slots are being reclaimed.

Every number is wall-clock as observed from outside the driver, on the
machine the report names. Nothing here is a guarantee; it is one measured
run of one workload shape.

Usage:
    DGD_BIN=/path/to/dgd scripts/measure-baseline.py [--sizes 4,12,28]
                                                     [--requests 200]
    LPC_EXT_CRYPTO=/path/to/crypto DGD_BIN=/path/to/dgd \
        scripts/measure-baseline.py --tls [--tls-requests 200]
                                          [--handshakes 50]
    DGD_BIN=/path/to/dgd scripts/measure-baseline.py --concurrent 2,8,32
                                            [--concurrent-requests 100]
    DGD_BIN=/path/to/dgd scripts/measure-baseline.py --headline
    LPC_EXT_CRYPTO=/path/to/crypto DGD_BIN=/path/to/dgd \
        scripts/measure-baseline.py --state-workload 200
    DGD_BIN=/path/to/dgd scripts/measure-baseline.py --app-dir ../my-app
                                                    [--app-route /orders]
    LPC_EXT_CRYPTO=/path/to/crypto DGD_BIN=/path/to/dgd \
        scripts/measure-baseline.py --capacity [--connections 8,32,250]
    DGD_BIN=/path/to/dgd scripts/measure-baseline.py --capacity \
                                                    --app-dir ../my-app

  --sizes     cumulative `code` growth calls per step (each call parks
              about 8 MB of integer arrays in the scratch object; the
              default steps land near +34 MB, +100 MB, +235 MB over the
              base image; the snapshot file size printed per step is the
              ground truth)
  --requests  sequential GET /health requests for the throughput figure
  --tls       add the native-TLS capacity figure (needs LPC_EXT_CRYPTO and
              a DGD build carrying the crypto extension ABI)
  --tls-requests  sequential HTTPS GET /health requests for the TLS
                  throughput figure (default 200)
  --handshakes    fresh TLS 1.3 handshakes to time for the latency figure
                  (default 50)
  --concurrent    comma-separated parallel client counts (e.g. 2,8,32);
                  each client is a serial loop of fresh-connection
                  requests, so the count is the number of connections in
                  flight; each count gets its own boot
  --concurrent-requests  GET /health requests per client per count;
                         default 0 = auto, splitting the per-boot user
                         slot budget across the clients
  --headline      run the head-of-line probe
  --state-workload  sequential authenticated POST /inventory/items
                    writes for the state-touching figure (needs
                    LPC_EXT_CRYPTO, like --tls)
  --capacity      run the occupancy shape (needs LPC_EXT_CRYPTO unless
                  --app-dir names the target)
  --connections   comma-separated counts of sockets to hold open at once
                  for --capacity (default 8,32,64,128,250; a count at or
                  past the configured users cap is skipped, since the
                  console holds one slot)
  --principals, --principal-batch  principals --capacity mints against
                  the composite-app, and the batch size its per-principal
                  cost is reported at (default 20 in batches of 5)
  --records, --record-batch  authenticated inventory writes --capacity
                  drives, and the batch size (default 100 in batches of 25)
  --app-dir       deploy this directory as the measured application
                  instead of the bundled http-app
  --app-mount     src/usr mount name for --app-dir (default WWW; see
                  Application targets below before overriding it)
  --app-health    route that signals the application is ready
                  (default /health)
  --app-route     route the throughput figures drive (default: the
                  --app-health route)
  --app-module    loadable module the application needs, appended to
                  the generated config

Application targets. --app-dir measures an application other than the
bundled one, across the default, --concurrent, and --capacity shapes.
Three limits
shape what it can answer:

  * The mount defaults to WWW and an HTTP application answers on no
    other name. The HTTP/1 bootstrap (src/usr/System/sys/http_server.c)
    clones the application at the kernel-defined path
    /usr/WWW/obj/server, so a domain deployed elsewhere boots cleanly,
    reports console-ready, and then never answers its health route.
    --app-mount is for a domain that is not the HTTP entry point, and
    carries that constraint as its own problem.
  * The load is unauthenticated GETs. A workload behind a bearer token
    or shaped by a request body needs a driver of its own; the
    --state-workload shape is what an authenticated path looks like
    here, and it is bundled-only, as are --capacity's principal and
    record phases.
  * --tls, --headline, and --state-workload refuse --app-dir. Each
    measures fixed platform machinery against its own example rather
    than the application under test.

The bundled sequential path keeps its unwarmed shape deliberately, so
the figure docs/configuration.md publishes stays the same measurement it
has always been; only a non-bundled target waits on its health route
before the timed window opens.

The growth run also samples the driver process RSS (ps -o rss=) at the
base image and each growth step, printed beside the snapshot-pause line:
the resident-memory cost of the image the snapshot file sizes on disk.

The ports default to this harness's smoke-tier values, 48023/48080
(48443 for --tls) -- SMOKE_TELNET_PORT, SMOKE_BINARY_PORT,
SMOKE_HTTPS_PORT if set, else the built-in defaults -- and can be
shifted further still with MEASURE_TELNET_PORT, MEASURE_HTTP_PORT,
MEASURE_HTTPS_PORT when even those are held; the generated configs
follow the resolved values.

Writes the report to stdout and the raw transcript beside the boot logs
under state/. Run from the repository root, like the other scripts here.
"""

import argparse
import json
import re
import ssl
import sys

sys.dont_write_bytecode = True
import importlib.util
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.request

HOST = "127.0.0.1"
# The smoke-tier defaults (scripts/README.md Port allocation on a shared
# machine) so this rig coexists with a live default-port instance; the
# MEASURE_* variables override on top, same as before.
_SMOKE_TELNET_DEFAULT = os.environ.get("SMOKE_TELNET_PORT", "48023")
_SMOKE_BINARY_DEFAULT = os.environ.get("SMOKE_BINARY_PORT", "48080")
_SMOKE_HTTPS_DEFAULT = os.environ.get("SMOKE_HTTPS_PORT", "48443")
TELNET_PORT = int(os.environ.get("MEASURE_TELNET_PORT", _SMOKE_TELNET_DEFAULT))
SECTOR_SIZE = int(os.environ.get("MEASURE_SECTOR_SIZE", "8192"))
HTTP_PORT = int(os.environ.get("MEASURE_HTTP_PORT", _SMOKE_BINARY_DEFAULT))
HTTPS_PORT = int(os.environ.get("MEASURE_HTTPS_PORT", _SMOKE_HTTPS_DEFAULT))
TLS_DATA_DIR = "src/usr/System/data/tls"
TLS_CERT = "/usr/System/data/tls/cert.pem"
PARK = "/usr/admin/park"
PARK_SRC = "mixed *d; void park(mixed v) { d += ({ v }); }" \
           " void create() { d = ({ }); }"
CHUNK_EXPR = ("(" + " ".join(
    ['"%s"->park(allocate_int(32767)),' % PARK] * 32) + " 1)")
BURN = "/usr/admin/burn"
BURN_SRC = "int burn(int n) { int i; for (i = 0; i < n; i++) { } return i; }"
HEALTH_URL = "http://%s:%d/health" % (HOST, HTTP_PORT)
STATUS_URL = "http://%s:%d/status" % (HOST, HTTP_PORT)
INV_HEALTH_URL = "http://%s:%d/inventory/health" % (HOST, HTTP_PORT)
ITEMS_URL = "http://%s:%d/inventory/items" % (HOST, HTTP_PORT)
PROBE_INTERVAL = 0.08		# head-of-line probe pacing between samples
HEADLINE_QUIET = 3.0		# quiet sampling before and after the burst
HEADLINE_WINDOW = 2.0		# target injection-burst duration
USER_BUDGET = 220		# per-boot request bound: a slot-release
				# regression in the deployed example would
				# wedge the driver at the 255-slot users
				# cap (see the docstring); bounding here
				# keeps that failure loud, with margin for
				# warm-up, status reads, and the console
WARM_REQUESTS = 4		# warm-up requests (each spends a slot)
# The compile-time ceilings --capacity reports beside the configured ones,
# from the stock driver's index widths: UINDEX_MAX bounds the object and
# swap-sector tables, EINDEX_MAX the connection table. A driver rebuilt
# with wider types (docs/building.md) raises the first; status() does not
# expose either, so the report names them as the stock build's.
UINDEX_MAX = 65535
EINDEX_MAX = 255

_dv_spec = importlib.util.spec_from_file_location(
    "drive_verbs", os.path.join(os.path.dirname(__file__), "drive-verbs.py"))
drive_verbs = importlib.util.module_from_spec(_dv_spec)
_dv_spec.loader.exec_module(drive_verbs)


BASE_MOUNTS = ("Cascade", "Chat", "Inventory", "MerryApp", "MyApp",
               "Reload", "SignalApp", "WWW", "testop")
# src/usr names the platform owns; an application target may not land on
# one, because clean_slate would then delete a kernel or audit domain
# between boots rather than the application's own mount.
RESERVED_MOUNTS = ("System", "admin", "Merry")


class Target:
    """What a measured run deploys, and which routes it answers on.

    Every shape in this rig already assembles the same four parts by
    hand: the source trees to mount under src/usr, an optional loadable
    module the domain needs in the generated config, the route that
    signals readiness, and the route the throughput figures drive. This
    names that tuple once so an adopter can supply their own via the
    --app-* flags instead of measuring the bundled example."""

    def __init__(self, label, sources, module=None, health_path="/health",
                 route_path=None, post_deploy=None):
        self.label = label
        self.sources = sources		# [(source dir, src/usr mount), ...]
        self.module = module
        self.health_path = health_path
        self.route_path = route_path or health_path
        # A bundled target can need its copied tree adjusted before boot
        # (the composite example's self-exiting test driver); an
        # adopter's --app-dir is deployed as given.
        self.post_deploy = post_deploy

    @property
    def mounts(self):
        return [mount for _, mount in self.sources]

    def url(self, path):
        return "http://%s:%d%s" % (HOST, HTTP_PORT, path)

    @property
    def health_url(self):
        return self.url(self.health_path)

    @property
    def route_url(self):
        return self.url(self.route_path)

    def deploy(self, root):
        """Copy each source tree onto its mount. A relative source
        resolves against the repository root; os.path.join leaves an
        absolute one alone, which is what an --app-dir outside this
        checkout needs."""
        for src, mount in self.sources:
            dst = os.path.join(root, "src/usr", mount)
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(os.path.join(root, src), dst)
        if self.post_deploy:
            self.post_deploy(root)


BUNDLED_HTTP = Target("http-app", [("examples/http-app", "WWW")])


def strip_composite_test_driver(root):
    """Remove the composite example's self-exiting boot-time test driver
    from the deployed Inventory domain, so the instance stays up for the
    measured window (the interactive shape demo-composite.sh uses)."""
    os.remove(os.path.join(root, "src/usr/Inventory/sys/test.c"))
    initd = os.path.join(root, "src/usr/Inventory/initd.c")
    with open(initd) as f:
        lines = [ln for ln in f
                 if 'compile_object("sys/test")' not in ln]
    with open(initd, "w") as f:
        f.writelines(lines)


COMPOSITE = Target("composite-app",
                   [("examples/composite-app/WWW", "WWW"),
                    ("examples/composite-app/Inventory", "Inventory")],
                   health_path="/inventory/health",
                   post_deploy=strip_composite_test_driver)


def clean_slate(root, target=BUNDLED_HTTP):
    for mount in sorted(set(BASE_MOUNTS) | set(target.mounts)):
        shutil.rmtree(os.path.join(root, "src/usr", mount),
                      ignore_errors=True)
    for f in ("snapshot", "snapshot.old", "swap", "measure-boot1.log",
              "measure-boot2.log", "measure.dgd", "measure-transcript.log",
              "measure-concurrent-boot.log", "measure-headline-boot.log",
              "measure-headline-transcript.log", "measure-state.dgd",
              "measure-state-boot.log", "measure-state-transcript.log",
              "measure-capacity.dgd", "measure-capacity-boot.log",
              "measure-capacity-transcript.log"):
        try:
            os.remove(os.path.join(root, "state", f))
        except FileNotFoundError:
            pass
    try:
        os.remove(os.path.join(root, "src/kernel/data/access.data"))
    except FileNotFoundError:
        pass
    for d in ("src/usr/System/log", "src/usr/Merry/log", "src/usr/Merry/tmp"):
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    target.deploy(root)


def write_config(root, dst_name="measure.dgd", module=None):
    """example.dgd localized for a measurement boot: base directory,
    ports (which follow the MEASURE_* overrides), a raised sector size,
    and optionally a loadable module appended (the checked-in
    example.dgd stays module-less)."""
    src = os.path.join(root, "example.dgd")
    dst = os.path.join(root, "state", dst_name)
    with open(src) as f, open(dst, "w") as out:
        for line in f:
            if line.startswith("directory"):
                line = 'directory\t= "%s";\n' % os.path.join(root, "src")
            elif line.startswith("telnet_port"):
                line = 'telnet_port\t= ([ "localhost" : %d ]);\n' \
                       % TELNET_PORT
            elif line.startswith("binary_port"):
                line = 'binary_port\t= ([ "localhost" : %d ]);\n' % HTTP_PORT
            elif line.startswith("sector_size"):
                line = "sector_size\t= %d;\t/* raised for measurement" \
                       " runs: the stock build caps swap_size at 65535" \
                       " sectors, so capacity scales via sector size */\n" \
                       % SECTOR_SIZE
            out.write(line)
        if module:
            out.write('modules\t\t= ([ "%s" : "" ]);\n' % module)
    return dst


def require_crypto(flag):
    module = os.environ.get("LPC_EXT_CRYPTO")
    if not module or not os.path.isfile(module):
        raise SystemExit("%s needs LPC_EXT_CRYPTO=/path/to/crypto module"
                         " (build with `make crypto` in the lpc-ext"
                         " worktree)" % flag)
    return module


def wait_port(port, proc, deadline=30.0):
    start = time.monotonic()
    while time.monotonic() - start < deadline:
        if proc.poll() is not None:
            raise SystemExit("driver exited during boot; read the boot log")
        try:
            socket.create_connection((HOST, port), 1).close()
            return time.monotonic() - start
        except OSError:
            time.sleep(0.05)
    raise SystemExit("port %d not accepting within %ds" % (port, deadline))


def roundtrip(sess, timeout=600.0):
    """One code round trip; the driver answers only after any pending
    end-of-task work (a queued dump) completes."""
    t0 = time.monotonic()
    sess.send_line("code 1")
    sess.read_until([r"\$\d+ = 1"], timeout=timeout)
    return time.monotonic() - t0


def snapshot_pause(sess, root):
    """Client-observed dump cost: issue snapshot, then time the next
    round trip (which the dump blocks), minus a no-dump baseline."""
    base = roundtrip(sess)
    sess.send_line("snapshot")
    sess.read_until([r"#"], timeout=15.0)
    blocked = roundtrip(sess)
    size = os.path.getsize(os.path.join(root, "state/snapshot"))
    return max(0.0, blocked - base), size


def grow(sess, calls):
    for _ in range(calls):
        sess.send_line("code " + CHUNK_EXPR)
        text = sess.read_until([r"\$\d+ = 1"], timeout=30.0)
        if "Error" in text:
            raise SystemExit("growth call failed: " + text.strip()[-200:])


def status_line(sess, label):
    sess.send_line("status")
    text = sess.read_until([r"Uptime"], timeout=15.0)
    for ln in text.splitlines():
        if "dynamic:" in ln:
            print("  [%s] %s" % (label, ln.strip()))


def http_throughput(n, url):
    t0 = time.monotonic()
    ok = 0
    for _ in range(n):
        with urllib.request.urlopen(url, timeout=5) as r:
            if r.status == 200:
                ok += 1
    dt = time.monotonic() - t0
    return ok, n, dt


def latency_stats(times):
    """(median, p95, max) over per-request wall-clock seconds."""
    s = sorted(times)
    return (s[len(s) // 2], s[min(len(s) - 1, (len(s) * 95) // 100)], s[-1])


def rss_mb(pid):
    """The driver process's resident set size in MB, sampled from
    outside via ps (which reports 1024-byte units on macOS and Linux
    alike)."""
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)],
                         capture_output=True, text=True).stdout.strip()
    return int(out) * 1024 / 1e6


def warm_http(proc, url=HEALTH_URL, deadline=30.0):
    """Wait until the deployed app answers its health route (the binary
    port accepts before the WWW domain finishes compiling on a cold boot),
    then run a short sequential warm-up so the measured window never pays
    first-request compilation."""
    start = time.monotonic()
    while True:
        if proc.poll() is not None:
            raise SystemExit("driver exited during warm-up; read the"
                             " boot log")
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    break
        except OSError:
            pass
        if time.monotonic() - start > deadline:
            raise SystemExit("health route not answering within %ds"
                             % deadline)
        time.sleep(0.1)
    for _ in range(WARM_REQUESTS - 1):
        urllib.request.urlopen(url, timeout=5).close()


def users_line():
    """The deployed app's users=used/cap headroom line, printed beside
    each measurement as live evidence that connection slots recycle."""
    with urllib.request.urlopen(STATUS_URL, timeout=5) as r:
        body = r.read().decode("ascii", "replace")
    for ln in body.splitlines():
        if ln.startswith("users="):
            return ln
    return "users=?"


def console_users_line(sess):
    """users=used/cap via the admin console's code verb (the composite
    deploy has no /status route; status() through the console is the
    same live evidence that connection slots recycle). Refuses to let
    the run continue if slots are visibly not being reclaimed -- the
    loud form of the failure the per-phase budget exists for."""
    sess.send_line("code ({ status()[ST_NUSERS], status()[ST_UTABSIZE] })")
    text = sess.read_until([r"\$\d+ = \(\{ \d+, \d+ \}\)"], timeout=15.0)
    m = re.search(r"\(\{ (\d+), (\d+) \}\)", text)
    if not m:
        raise SystemExit("console status() probe failed: "
                         + text.strip()[-200:])
    used, cap = int(m.group(1)), int(m.group(2))
    if used > 20:
        raise SystemExit("connection slots not recycling (users=%d/%d);"
                         " refusing to drive the next phase into the"
                         " users cap" % (used, cap))
    return "users=%d/%d" % (used, cap)


def deploy_composite(root):
    """Deploy the composite example's two domains as WWW + Inventory in
    the interactive shape demo-composite.sh uses: the self-exiting
    boot-time test driver stripped, so the instance stays up for the
    measured window."""
    for mount in ("WWW", "Inventory"):
        shutil.rmtree(os.path.join(root, "src/usr", mount),
                      ignore_errors=True)
        shutil.copytree(os.path.join(root, "examples/composite-app", mount),
                        os.path.join(root, "src/usr", mount))
    strip_composite_test_driver(root)


def mint_principal(sess):
    """Provision a measurement principal operator-side: a synthetic
    identity and a console-minted bearer session for it
    (docs/identity.md's operator plane; no WebAuthn ceremony -- the
    workload measures the request path, not registration). Returns
    (uuid, session token)."""
    sess.send_line("identity mint 1")
    text = sess.read_until([r"minted identity:[0-9a-f-]+"], timeout=15.0)
    m = re.search(r"minted identity:([0-9a-f-]+)", text)
    if not m:
        raise SystemExit("identity mint failed: " + text.strip()[-200:])
    uuid = m.group(1)
    sess.send_line("session mint identity:%s" % uuid)
    text = sess.read_until([r"session: token [A-Za-z0-9_-]+"], timeout=15.0)
    m = re.search(r"session: token ([A-Za-z0-9_-]+)", text)
    if not m:
        raise SystemExit("session mint failed: " + text.strip()[-200:])
    return uuid, m.group(1)


def timed_requests(n, make_request):
    """n sequential one-connection requests via make_request (which
    returns True on the expected status), returning (ok, wall seconds,
    per-request latency list)."""
    lat = []
    ok = 0
    t0 = time.monotonic()
    for _ in range(n):
        t1 = time.monotonic()
        if make_request():
            ok += 1
            lat.append(time.monotonic() - t1)
    return ok, time.monotonic() - t0, lat


def inventory_write(token, name, qty):
    req = urllib.request.Request(
        ITEMS_URL,
        data=json.dumps({"name": name, "qty": qty}).encode("ascii"),
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status == 201


def measure_state_workload(dgd, root, n):
    """Boot a clean slate with the composite-app deployed, provision a
    principal on the admin console, and drive n sequential authenticated
    inventory writes over HTTP -- each request paying bearer-token
    validation at the handler, the persistent inventoryd mutation, and
    the synchronous Merry audit observer in one task -- then the
    same-boot GET /inventory/health figure for the zero-work comparison.
    Each phase is bounded by USER_BUDGET separately, with the console
    users= probe between phases as the live evidence that slots recycled
    before the next bounded phase begins."""
    if n + WARM_REQUESTS + 1 > USER_BUDGET:
        raise SystemExit("--state-workload %d exceeds the per-phase"
                         " request budget of %d (see the docstring)"
                         % (n, USER_BUDGET - WARM_REQUESTS - 1))
    module = require_crypto("--state-workload")
    print("== state workload: clean slate, composite-app deployed as"
          " WWW+Inventory ==")
    clean_slate(root)
    deploy_composite(root)
    config = write_config(root, "measure-state.dgd", module=module)

    boot_log = open(os.path.join(root, "state/measure-state-boot.log"), "w")
    proc = subprocess.Popen([dgd, config], stdout=boot_log, stderr=boot_log,
                            cwd=root)
    try:
        t_boot = wait_port(TELNET_PORT, proc)
        print("cold boot to console-ready (crypto build): %.2fs" % t_boot)
        warm_http(proc, INV_HEALTH_URL)

        sess = drive_verbs.Session(
            HOST, TELNET_PORT,
            os.path.join(root, "state/measure-state-transcript.log"))
        drive_verbs.login(sess, "admin", "drive-verbs")
        uuid, token = mint_principal(sess)
        print("principal identity:%s, bearer session minted on the"
              " console" % uuid)

        # one warm write, so the measured window never pays the POST
        # path's first-request compilation
        if not inventory_write(token, "warm-up", 1):
            raise SystemExit("warm-up write refused; read the transcript")
        print("  pre-write %s" % console_users_line(sess))

        ok, wall, times = timed_requests(
            n, lambda: inventory_write(token, "measured item", 1))
        if not times:
            raise SystemExit("no successful writes; read the transcript")
        med, p95, worst = latency_stats(times)
        print("composite-app POST /inventory/items (authenticated write,"
              " audited): %d/%d ok in %.2fs (%.0f req/s, sequential"
              " one-connection-per-request; latency median %.1f ms,"
              " p95 %.1f ms, max %.1f ms)"
              % (ok, n, wall, ok / wall, med * 1e3, p95 * 1e3, worst * 1e3))
        print("  post-write %s" % console_users_line(sess))

        def health():
            with urllib.request.urlopen(INV_HEALTH_URL, timeout=5) as r:
                return r.status == 200

        ok, wall, times = timed_requests(n, health)
        if not times:
            raise SystemExit("no successful health reads; read the"
                             " transcript")
        med, p95, worst = latency_stats(times)
        print("composite-app GET /inventory/health (same boot, zero-work"
              " comparison): %d/%d ok in %.2fs (%.0f req/s, sequential"
              " one-connection-per-request; latency median %.1f ms,"
              " p95 %.1f ms, max %.1f ms)"
              % (ok, n, wall, ok / wall, med * 1e3, p95 * 1e3, worst * 1e3))
        print("  post-health %s" % console_users_line(sess))

        sess.send_line("shutdown")
        time.sleep(1.0)
        sess.close()
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        boot_log.close()


CAPACITY_PROBE = ("code ({ status()[ST_NOBJECTS], status()[ST_OTABSIZE],"
                  " status()[ST_NUSERS], status()[ST_UTABSIZE] })")
SWAP_PROBE = ("code ({ status()[ST_SWAPUSED], status()[ST_SWAPSIZE],"
              " status()[ST_NCOSHORT] + status()[ST_NCOLONG],"
              " status()[ST_COTABSIZE] })")
FOUR_INTS_RE = r"\(\{ (\d+), (\d+), (\d+), (\d+) \}\)"
SETTLE_DEADLINE = 20.0		# seconds a held step may take to stop moving
# Sockets opened per burst before waiting for the driver to accept them.
# The driver listens with a backlog of 64 (Connection::listen in its
# host/unix/connect.cpp), so a burst past that overflows the queue and the
# host resets the excess connects -- observed as a 128-to-250 step stopping
# short at a different count each run. Half the backlog leaves margin.
HOLD_WAVE = 32


class Occupancy:
    """One status() sample: object-table and connection-table use against
    the configured sizes, with the object figure also read against the
    stock compile-time ceiling."""

    def __init__(self, objects, otab, users, utab):
        self.objects = objects
        self.otab = otab
        self.users = users
        self.utab = utab

    def __str__(self):
        return ("objects=%d/%d (%.1f%% of config, %.1f%% of the %d"
                " compile-time ceiling), users=%d/%d"
                % (self.objects, self.otab, 100.0 * self.objects / self.otab,
                   100.0 * self.objects / UINDEX_MAX, UINDEX_MAX,
                   self.users, self.utab))


def four_ints(sess, probe, what):
    sess.send_line(probe)
    text = sess.read_until([FOUR_INTS_RE], timeout=20.0)
    m = re.search(FOUR_INTS_RE, text)
    if not m:
        raise SystemExit("%s probe failed: %s" % (what, text.strip()[-300:]))
    return [int(g) for g in m.groups()]


def occupancy(sess):
    return Occupancy(*four_ints(sess, CAPACITY_PROBE, "capacity"))


def report_occupancy(label, sample, base=None, units=0, unit_name=""):
    line = "  [%-22s] %s" % (label, sample)
    if base is not None and units:
        line += "\n%28s +%d objects over the floor, %.2f per %s" % (
            "", sample.objects - base.objects,
            (sample.objects - base.objects) / float(units), unit_name)
    print(line)


def hold_connections(n, socks, path):
    """Open n more sockets on the HTTP port and keep them, appending to
    socks. Each sends a request line with no terminating blank line, so
    the server holds the connection awaiting the rest of the request
    instead of answering and releasing the slot. Stops at the first
    connection that fails and returns its error (None when all n opened),
    so the caller reports the shortfall and its cause rather than a
    smaller count that reads as a measurement."""
    for _ in range(n):
        try:
            s = socket.create_connection((HOST, HTTP_PORT), timeout=5)
        except OSError as e:
            return "connect: %s" % e
        try:
            s.sendall(("GET %s HTTP/1.1\r\n" % path).encode("ascii"))
        except OSError as e:
            s.close()
            return "send: %s" % e
        socks.append(s)
    return None


def settle(sess):
    """Probe until the users count stops moving: two consecutive equal
    samples, the marker, rather than a fixed sleep that could be too short
    on a slower machine. Returns (sample, probes taken, settled). An
    unsettled step is reported as such rather than as a measurement --
    the accept ramp it would otherwise print looks like a refusal."""
    start = time.monotonic()
    prev = occupancy(sess)
    probes = 1
    while time.monotonic() - start < SETTLE_DEADLINE:
        time.sleep(0.25)
        cur = occupancy(sess)
        probes += 1
        if cur.users == prev.users:
            return cur, probes, True
        prev = cur
    return prev, probes, False


def measure_capacity(dgd, root, target, module, args):
    """Boot the target and read occupancy against the three ceilings:
    the floor, then (bundled composite-app only) the marginal object cost
    per authenticated principal and per stored record in batches, then
    connection slots with sockets held open, then the release. Every
    number is one run of one workload shape on this machine."""
    bundled = target is COMPOSITE
    conn_steps = [int(x) for x in args.connections.split(",")]
    print("== capacity: clean slate, %s deployed as %s =="
          % (target.label, "+".join(target.mounts)))
    clean_slate(root, target)
    config = write_config(root, "measure-capacity.dgd", module=module)

    boot_log = open(os.path.join(root, "state/measure-capacity-boot.log"),
                    "w")
    proc = subprocess.Popen([dgd, config], stdout=boot_log, stderr=boot_log,
                            cwd=root)
    socks = []
    try:
        t_boot = wait_port(TELNET_PORT, proc)
        print("cold boot to console-ready: %.2fs" % t_boot)
        warm_http(proc, target.health_url)

        sess = drive_verbs.Session(
            HOST, TELNET_PORT,
            os.path.join(root, "state/measure-capacity-transcript.log"))
        drive_verbs.login(sess, "admin", "drive-verbs")

        print("\n-- floor: platform plus the deployed application --")
        floor = occupancy(sess)
        report_occupancy("floor", floor)
        used, size, callouts, cotab = four_ints(sess, SWAP_PROBE, "swap")
        print("  [%-22s] swap=%d/%d sectors (%.1f%% of the %d compile-time"
              " ceiling), call_outs=%d/%d"
              % ("floor", used, size, 100.0 * used / UINDEX_MAX, UINDEX_MAX,
                 callouts, cotab))
        before_conn = floor

        if bundled:
            print("\n-- marginal cost per authenticated principal --")
            principals = []
            while len(principals) < args.principals:
                batch = min(args.principal_batch,
                            args.principals - len(principals))
                for _ in range(batch):
                    principals.append(mint_principal(sess))
                report_occupancy("%d principals" % len(principals),
                                 occupancy(sess), floor, len(principals),
                                 "principal")
            after_principals = occupancy(sess)

            print("\n-- marginal cost per stored record --")
            token = principals[0][1]
            if not inventory_write(token, "warm-up", 1):
                raise SystemExit("warm-up write refused; read the"
                                 " transcript")
            written = 0
            while written < args.records:
                batch = min(args.record_batch, args.records - written)
                for i in range(batch):
                    if not inventory_write(token, "item-%d" % (written + i),
                                           1):
                        raise SystemExit("write refused at record %d"
                                         % (written + i))
                written += batch
                report_occupancy("%d records" % written, occupancy(sess),
                                 after_principals, written, "record")
            before_conn = occupancy(sess)

        print("\n-- connection slots: sockets held open simultaneously --")
        unsettled = 0
        short = 0
        for step in conn_steps:
            label = "%d connections" % step
            if step >= before_conn.utab:
                print("  [%-22s] skipped: at or past the configured cap of"
                      " %d (the console holds one slot)"
                      % (label, before_conn.utab))
                continue
            err = None
            while len(socks) < step and not err:
                err = hold_connections(min(HOLD_WAVE, step - len(socks)),
                                       socks, target.health_path)
                settle(sess)		# let the accept loop drain the queue
            if err:
                short += 1
                print("  [%-22s] SHORT: opened %d of %d sockets; the next"
                      " one failed with %s" % (label, len(socks), step, err))
            sample, probes, settled = settle(sess)
            accepted = sample.users - 1		# the console's own slot
            print("  [%-22s] users=%d/%d in use with %d sockets held"
                  " (console holds one of them); objects=%d, +%d over the"
                  " pre-connection floor, %.2f objects per accepted"
                  " connection; %s after %d probes"
                  % (label, sample.users, sample.utab, len(socks),
                     sample.objects, sample.objects - before_conn.objects,
                     (sample.objects - before_conn.objects) / float(accepted)
                     if accepted > 0 else 0.0,
                     "settled" if settled else "NOT SETTLED", probes))
            if not settled:
                unsettled += 1
        for s in socks:
            s.close()
        socks = []
        time.sleep(2.0)
        report_occupancy("after release", occupancy(sess))

        print("\n-- summary against the three ceilings --")
        print("  objects in use at the floor:        %d" % floor.objects)
        if bundled:
            print("  objects after %d principals + %d records: %d"
                  % (args.principals, args.records, before_conn.objects))
        print("  configured object table:            %d" % floor.otab)
        print("  compile-time object ceiling:        %d (stock build)"
              % UINDEX_MAX)
        print("  configured connection table:        %d" % floor.utab)
        print("  compile-time connection ceiling:    %d (stock build)"
              % EINDEX_MAX)

        sess.send_line("shutdown")
        time.sleep(1.0)
        sess.close()
        if unsettled or short:
            raise SystemExit("%d connection step(s) did not settle within"
                             " %ds and %d could not open every socket; those"
                             " figures are not the occupancy their step"
                             " names" % (unsettled, SETTLE_DEADLINE, short))
    finally:
        for s in socks:
            try:
                s.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        boot_log.close()


def concurrent_load(n, per_client, url):
    """n parallel clients, each a serial loop of per_client GETs against
    the target's route on a fresh connection (the server closes per
    response, so n is the number of connections in flight). Returns (ok,
    errors, wall seconds, per-request latency list)."""
    barrier = threading.Barrier(n + 1)
    lat = [[] for _ in range(n)]
    err = [0] * n

    def client(k):
        barrier.wait()
        for _ in range(per_client):
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    if r.status == 200:
                        lat[k].append(time.monotonic() - t0)
                    else:
                        err[k] += 1
            except OSError:
                err[k] += 1

    threads = [threading.Thread(target=client, args=(k,)) for k in range(n)]
    for t in threads:
        t.start()
    barrier.wait()
    t0 = time.monotonic()
    for t in threads:
        t.join()
    wall = time.monotonic() - t0
    times = [x for per in lat for x in per]
    return len(times), sum(err), wall, times


def measure_concurrent(dgd, root, counts, per_client, target=BUNDLED_HTTP):
    """Drive parallel load against the target's route at each client
    count, reporting aggregate throughput and per-request latency. Each
    count gets its own clean-slate boot, and the request total stays
    inside USER_BUDGET (the slot-release regression bound; docstring)."""
    for n in counts:
        clients = per_client or max(1, (USER_BUDGET - WARM_REQUESTS) // n)
        print("== concurrent load, %d clients: clean slate, %s deployed"
              " as %s ==" % (n, target.label, "+".join(target.mounts)))
        clean_slate(root, target)
        config = write_config(root, module=target.module)

        boot_log = open(os.path.join(root,
                                     "state/measure-concurrent-boot.log"),
                        "w")
        proc = subprocess.Popen([dgd, config], stdout=boot_log,
                                stderr=boot_log, cwd=root)
        try:
            t_boot = wait_port(TELNET_PORT, proc)
            print("cold boot to console-ready: %.2fs" % t_boot)
            warm_http(proc, target.health_url)

            ok, errors, wall, times = concurrent_load(n, clients,
                                                      target.route_url)
            if not times:
                print("  %2d clients: no successful requests (%d errors)"
                      % (n, errors))
                continue
            med, p95, worst = latency_stats(times)
            line = ("  %2d clients x %d requests: %d ok in %.2fs"
                    " (%.0f req/s aggregate; latency median %.1f ms,"
                    " p95 %.1f ms, max %.1f ms)"
                    % (n, clients, ok, wall, ok / wall,
                       med * 1e3, p95 * 1e3, worst * 1e3))
            if errors:
                line += " [%d ERRORS]" % errors
            print(line)
            print("  %2d clients: post-run %s" % (n, users_line()))
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            boot_log.close()


def calibrate_burn(sess):
    """Size the busy task against the documented default budget of
    20,000,000 ticks per execution: probe rising empty-loop iteration
    counts through the console `code` verb until the driver answers Out
    of ticks, and keep the largest count that completed. Returns
    (iterations, round-trip seconds) for the chosen size."""
    sess.send_line('code compile_object("%s", "%s")' % (BURN, BURN_SRC))
    sess.read_until([r"\$\d+ = "], timeout=15.0)

    chosen = None
    hit_ceiling = False
    print("burn calibration against the default 20M-tick budget:")
    for n in (100000, 300000, 1000000, 1500000, 2000000, 2500000,
              3000000, 4000000, 6000000, 10000000):
        t0 = time.monotonic()
        sess.send_line('code "%s"->burn(%d)' % (BURN, n))
        # a budget hit surfaces as a bare "Out of ticks" plus a stack
        # trace, not through cmd_code's Error: prefix -- the whole input
        # task is aborted, so the catch never runs
        text = sess.read_until([r"\$\d+ = \d+", r"Out of ticks",
                                r"Error:"], timeout=60.0)
        dt = time.monotonic() - t0
        if "Out of ticks" in text or "Error" in text:
            print("  %8d iterations: out of ticks (task aborted after"
                  " %.1f ms of driver time)" % (n, dt * 1e3))
            hit_ceiling = True
            break
        print("  %8d iterations: completes in %.1f ms" % (n, dt * 1e3))
        chosen = (n, dt)
    if chosen is None:
        raise SystemExit("even the smallest burn ran out of ticks")
    if not hit_ceiling:
        print("  (budget ceiling not reached in the probed range)")
    # drain one round trip so a trailing error trace or prompt never
    # bleeds into the burst's reads
    sess.send_line("code 1")
    sess.read_until([r"\$\d+ = 1"], timeout=15.0)
    print("  -> burn size %d iterations, ~%.0f ms per task"
          % (chosen[0], chosen[1] * 1e3))
    return chosen


def measure_headline(dgd, root):
    """Boot a clean slate with the http-app deployed, then measure what a
    steadily-probing HTTP client observes while the admin console runs a
    burst of near-budget busy tasks back to back: the head-of-line
    latency price docs/execution-model.md describes, reported before /
    during / after the burst."""
    print("== head-of-line probe: clean slate, http-app deployed as WWW ==")
    clean_slate(root)
    config = write_config(root)

    boot_log = open(os.path.join(root, "state/measure-headline-boot.log"),
                    "w")
    proc = subprocess.Popen([dgd, config], stdout=boot_log, stderr=boot_log,
                            cwd=root)
    try:
        t_boot = wait_port(TELNET_PORT, proc)
        print("cold boot to console-ready: %.2fs" % t_boot)
        warm_http(proc)

        sess = drive_verbs.Session(
            HOST, TELNET_PORT,
            os.path.join(root, "state/measure-headline-transcript.log"))
        drive_verbs.login(sess, "admin", "drive-verbs")
        burn_n, burn_wall = calibrate_burn(sess)

        samples = []		# (start, duration, ok) per probe request
        stop = threading.Event()

        def probe():
            # bounded like every shape: a slot-release regression should
            # stop the rig loudly, never wedge the driver silently
            while not stop.is_set() and len(samples) < USER_BUDGET - 20:
                t0 = time.monotonic()
                ok = 0
                try:
                    with urllib.request.urlopen(HEALTH_URL, timeout=30) as r:
                        ok = int(r.status == 200)
                except OSError:
                    pass
                samples.append((t0, time.monotonic() - t0, ok))
                stop.wait(PROBE_INTERVAL)

        prober = threading.Thread(target=probe)
        prober.start()
        time.sleep(HEADLINE_QUIET)

        win_start = time.monotonic()
        burn_walls = []
        while time.monotonic() - win_start < HEADLINE_WINDOW:
            t0 = time.monotonic()
            sess.send_line('code "%s"->burn(%d)' % (BURN, burn_n))
            text = sess.read_until([r"\$\d+ = \d+", r"Out of ticks",
                                    r"Error:"], timeout=60.0)
            if "Out of ticks" in text or "Error" in text:
                raise SystemExit("burn errored mid-burst: "
                                 + text.strip()[-200:])
            burn_walls.append(time.monotonic() - t0)
        win_end = time.monotonic()
        time.sleep(HEADLINE_QUIET)
        stop.set()
        prober.join()
        slots = users_line()

        sess.send_line("shutdown")
        time.sleep(1.0)
        sess.close()

        bw = sorted(burn_walls)
        print("injected %d busy tasks of %d iterations over %.2fs"
              " (per-task wall median %.1f ms, max %.1f ms)"
              % (len(bw), burn_n, win_end - win_start,
                 bw[len(bw) // 2] * 1e3, bw[-1] * 1e3))
        buckets = (
            ("before", [s for s in samples if s[0] + s[1] < win_start]),
            ("during", [s for s in samples
                        if s[0] <= win_end and s[0] + s[1] >= win_start]),
            ("after", [s for s in samples if s[0] > win_end]))
        for label, bucket in buckets:
            times = [s[1] for s in bucket if s[2]]
            errs = len(bucket) - len(times)
            if not times:
                print("  %-6s: no successful samples (%d errors)"
                      % (label, errs))
                continue
            med, p95, worst = latency_stats(times)
            line = ("  %-6s: %3d samples, latency median %.1f ms,"
                    " p95 %.1f ms, max %.1f ms"
                    % (label, len(times), med * 1e3, p95 * 1e3, worst * 1e3))
            if errs:
                line += " [%d ERRORS]" % errs
            print(line)
        print("  post-run %s" % slots)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        boot_log.close()


def tls_client_context():
    """A TLS 1.3 client that accepts the run's self-signed cert. The point
    is to time the server's handshake and request handling, not to verify
    a chain, so hostname and trust checks are off by design."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    return ctx


def write_tls_config(root):
    """example.dgd localized for a TLS boot: a second binary port for the
    https label and the crypto module loaded (the checked-in example.dgd
    stays module-less; the module path comes from LPC_EXT_CRYPTO)."""
    module = require_crypto("--tls")
    src = os.path.join(root, "example.dgd")
    dst = os.path.join(root, "state", "measure-tls.dgd")
    with open(src) as f, open(dst, "w") as out:
        for line in f:
            if line.startswith("directory"):
                line = 'directory\t= "%s";\n' % os.path.join(root, "src")
            elif line.startswith("telnet_port"):
                line = 'telnet_port\t= ([ "localhost" : %d ]);\n' \
                       % TELNET_PORT
            elif line.startswith("binary_port"):
                line = ('binary_port\t= ([ "*" : %d, "*" : %d ]);\n'
                        % (HTTP_PORT, HTTPS_PORT))
            out.write(line)
        out.write('modules\t\t= ([ "%s" : "" ]);\n' % module)
    return dst


def deploy_https(root):
    """Deploy the reference HTTPS application as the WWW domain."""
    shutil.rmtree(os.path.join(root, "src/usr/WWW"), ignore_errors=True)
    shutil.copytree(os.path.join(root, "examples/https-app"),
                    os.path.join(root, "src/usr/WWW"))


def generate_cert(root):
    """A short-lived self-signed ECDSA P-256 cert at the configured paths,
    exactly as https-smoke.sh provisions one."""
    d = os.path.join(root, TLS_DATA_DIR)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    key = os.path.join(d, "key.pem")
    cert = os.path.join(d, "cert.pem")
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey",
                    "-noout", "-out", key], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["openssl", "req", "-x509", "-key", key, "-out", cert,
                    "-days", "2", "-subj", "/CN=localhost"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def tls_reload(sess):
    """Drive the operator tls-cert reload verb; the https manager registers
    on the labeled port without a restart."""
    sess.send_line("tls-cert reload")
    sess.read_until([r"registered as the https manager"], timeout=15.0)


def tls_handshake_latency(n, ctx):
    """Time n fresh TLS 1.3 handshakes (new TCP connection each), returning
    the per-handshake wall-clock seconds."""
    times = []
    for _ in range(n):
        raw = socket.create_connection((HOST, HTTPS_PORT), 5)
        t0 = time.monotonic()
        tls = ctx.wrap_socket(raw, server_hostname=HOST)
        times.append(time.monotonic() - t0)
        tls.close()
    return times


def https_throughput(n, ctx):
    t0 = time.monotonic()
    ok = 0
    for _ in range(n):
        with urllib.request.urlopen(
                "https://%s:%d/health" % (HOST, HTTPS_PORT),
                timeout=5, context=ctx) as r:
            if r.status == 200:
                ok += 1
    dt = time.monotonic() - t0
    return ok, n, dt


def measure_tls(dgd, root, tls_requests, handshakes):
    """Boot the HTTPS reference app over native TLS, activate the cert via
    the operator reload verb, and report handshake latency and throughput
    on the labeled https port, beside the plain-HTTP figure above."""
    print("== native TLS: clean slate, https-app deployed as WWW ==")
    clean_slate(root)
    deploy_https(root)
    config = write_tls_config(root)

    boot_log = open(os.path.join(root, "state/measure-tls-boot.log"), "w")
    proc = subprocess.Popen([dgd, config], stdout=boot_log, stderr=boot_log,
                            cwd=root)
    try:
        t_boot = wait_port(TELNET_PORT, proc)
        print("cold boot to console-ready (TLS build): %.2fs" % t_boot)

        sess = drive_verbs.Session(
            HOST, TELNET_PORT,
            os.path.join(root, "state/measure-tls-transcript.log"))
        drive_verbs.login(sess, "admin", "drive-verbs")

        # The https manager stands down until a certificate is present;
        # provision one and activate it through hot reload.
        generate_cert(root)
        tls_reload(sess)
        wait_port(HTTPS_PORT, proc)

        ctx = tls_client_context()
        hs = tls_handshake_latency(handshakes, ctx)
        hs_sorted = sorted(hs)
        mean = sum(hs) / len(hs)
        median = hs_sorted[len(hs) // 2]
        print("TLS 1.3 handshake latency over %d handshakes: mean %.1f ms,"
              " median %.1f ms, min %.1f ms, max %.1f ms"
              % (len(hs), mean * 1e3, median * 1e3,
                 hs_sorted[0] * 1e3, hs_sorted[-1] * 1e3))

        ok, n, dt = https_throughput(tls_requests, ctx)
        print("https-app GET /health over TLS 1.3: %d/%d ok in %.2fs"
              " (%.0f req/s, sequential one-connection-per-request)"
              % (ok, n, dt, n / dt))

        sess.send_line("shutdown")
        time.sleep(1.0)
        sess.close()
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        boot_log.close()
        shutil.rmtree(os.path.join(root, TLS_DATA_DIR), ignore_errors=True)


def build_target(args):
    """BUNDLED_HTTP, or an adopter's own domain built from the --app-*
    flags. Everything is validated here rather than at first use, so a
    typo fails before a boot instead of surfacing thirty seconds later as
    a health-route timeout with a live driver to clean up."""
    dependents = (("--app-mount", args.app_mount),
                  ("--app-route", args.app_route),
                  ("--app-module", args.app_module))
    if args.app_dir is None:
        for flag, value in dependents:
            if value is not None:
                raise SystemExit("%s has no effect without --app-dir" % flag)
        if args.app_health != "/health":
            raise SystemExit("--app-health has no effect without --app-dir")
        return BUNDLED_HTTP

    if args.tls or args.headline or args.state_workload:
        raise SystemExit("--app-dir drives the default, --concurrent, and"
                         " --capacity shapes only; --tls, --headline, and"
                         " --state-workload measure fixed platform"
                         " machinery against their own bundled examples")
    for flag, value in (("--principals", args.principals),
                        ("--principal-batch", args.principal_batch),
                        ("--records", args.records),
                        ("--record-batch", args.record_batch)):
        if value is not None:
            raise SystemExit("%s drives the composite-app's authenticated"
                             " write path and has no effect with --app-dir,"
                             " which --capacity measures for its floor and"
                             " connections only" % flag)

    src = os.path.abspath(os.path.expanduser(args.app_dir))
    if not os.path.isdir(src):
        raise SystemExit("--app-dir %s is not a directory" % args.app_dir)
    # WWW, not the directory basename. The platform's HTTP/1 bootstrap
    # (src/usr/System/sys/http_server.c) clones the application at the
    # kernel-defined path /usr/WWW/obj/server, so an HTTP application
    # answers on no other mount: deploying examples/http-app as "Shop"
    # boots the driver fine and then never answers its health route.
    # --app-mount exists for a domain that is not the HTTP entry point,
    # and carries that constraint as its own problem.
    mount = args.app_mount or "WWW"
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", mount):
        raise SystemExit("--app-mount %r is not usable: an src/usr domain"
                         " must start with a letter and contain only"
                         " letters, digits, and underscores" % mount)
    if mount in RESERVED_MOUNTS:
        raise SystemExit("--app-mount %s is a platform-owned src/usr name"
                         " (%s); pick another" % (mount,
                                                  ", ".join(RESERVED_MOUNTS)))
    for flag, path in (("--app-health", args.app_health),
                       ("--app-route", args.app_route)):
        if path is not None and not path.startswith("/"):
            raise SystemExit("%s must be a route beginning with / (got %r)"
                             % (flag, path))
    if args.app_module and not os.path.isfile(args.app_module):
        raise SystemExit("--app-module %s is not a file" % args.app_module)
    return Target(os.path.basename(src.rstrip(os.sep)), [(src, mount)],
                  module=args.app_module, health_path=args.app_health,
                  route_path=args.app_route)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="4,12,28")
    ap.add_argument("--requests", type=int, default=200)
    ap.add_argument("--tls", action="store_true")
    ap.add_argument("--tls-requests", type=int, default=200)
    ap.add_argument("--handshakes", type=int, default=50)
    ap.add_argument("--concurrent", default=None,
                    help="comma-separated parallel client counts, e.g."
                         " 2,8,32; runs the concurrent shape only")
    ap.add_argument("--concurrent-requests", type=int, default=0,
                    help="requests per client (default 0 = split the"
                         " per-boot user slot budget across the clients)")
    ap.add_argument("--headline", action="store_true",
                    help="run the head-of-line probe only")
    ap.add_argument("--state-workload", type=int, default=0,
                    metavar="N",
                    help="drive N sequential authenticated inventory"
                         " writes against the composite-app (needs"
                         " LPC_EXT_CRYPTO); runs this shape only")
    ap.add_argument("--capacity", action="store_true",
                    help="measure object-table and connection-slot"
                         " occupancy against the configured and"
                         " compile-time ceilings; runs this shape only"
                         " (needs LPC_EXT_CRYPTO unless --app-dir)")
    ap.add_argument("--connections", default=None, metavar="N,N,...",
                    help="sockets to hold open at once for --capacity"
                         " (default 8,32,64,128,250)")
    ap.add_argument("--principals", type=int, default=None, metavar="N",
                    help="principals --capacity mints (default 20)")
    ap.add_argument("--principal-batch", type=int, default=None,
                    metavar="N", help="per-principal cost reported every N"
                                      " (default 5)")
    ap.add_argument("--records", type=int, default=None, metavar="N",
                    help="authenticated writes --capacity drives"
                         " (default 100)")
    ap.add_argument("--record-batch", type=int, default=None, metavar="N",
                    help="per-record cost reported every N (default 25)")
    ap.add_argument("--app-dir", default=None, metavar="PATH",
                    help="deploy this directory as the measured"
                         " application instead of the bundled http-app;"
                         " drives the default and --concurrent shapes")
    ap.add_argument("--app-mount", default=None, metavar="NAME",
                    help="src/usr mount name for --app-dir (default WWW,"
                         " the kernel-defined path an HTTP application"
                         " must answer on)")
    ap.add_argument("--app-health", default="/health", metavar="ROUTE",
                    help="route that signals the application is ready"
                         " (default /health)")
    ap.add_argument("--app-route", default=None, metavar="ROUTE",
                    help="route the throughput figures drive (default:"
                         " --app-health)")
    ap.add_argument("--app-module", default=None, metavar="PATH",
                    help="loadable module the application needs, appended"
                         " to the generated config")
    args = ap.parse_args()
    steps = [int(x) for x in args.sizes.split(",")]
    capacity_flags = (("--connections", args.connections),
                      ("--principals", args.principals),
                      ("--principal-batch", args.principal_batch),
                      ("--records", args.records),
                      ("--record-batch", args.record_batch))
    if not args.capacity:
        for flag, value in capacity_flags:
            if value is not None:
                raise SystemExit("%s has no effect without --capacity" % flag)
    target = build_target(args)
    if args.capacity:
        if args.connections is None:
            args.connections = "8,32,64,128,250"
        try:
            counts = [int(x) for x in args.connections.split(",")]
        except ValueError:
            counts = []
        if not counts or any(c < 1 for c in counts) or counts != sorted(counts):
            raise SystemExit("--connections %r must be ascending positive"
                             " counts, e.g. 8,32,250" % args.connections)
        for name, default in (("principals", 20), ("principal_batch", 5),
                              ("records", 100), ("record_batch", 25)):
            if getattr(args, name) is None:
                setattr(args, name, default)
            elif getattr(args, name) < 1:
                raise SystemExit("--%s must be at least 1"
                                 % name.replace("_", "-"))

    dgd = os.environ.get("DGD_BIN") or shutil.which("dgd")
    if not dgd or not os.access(dgd, os.X_OK):
        raise SystemExit("set DGD_BIN=/path/to/dgd")
    root = os.getcwd()

    if args.concurrent or args.headline or args.state_workload \
            or args.capacity:
        if args.concurrent:
            counts = [int(x) for x in args.concurrent.split(",")]
            measure_concurrent(dgd, root, counts, args.concurrent_requests,
                               target)
        if args.headline:
            measure_headline(dgd, root)
        if args.state_workload:
            measure_state_workload(dgd, root, args.state_workload)
        if args.capacity:
            # The bundled capacity target is the composite-app, not the
            # http-app the other shapes default to: its authenticated
            # write path is the workload the published figures describe.
            if target is BUNDLED_HTTP:
                measure_capacity(dgd, root, COMPOSITE,
                                 require_crypto("--capacity"), args)
            else:
                measure_capacity(dgd, root, target, target.module, args)
        print("== done; transcript and boot logs under state/ ==")
        return

    print("== measure-baseline: clean slate, %s deployed as %s =="
          % (target.label, "+".join(target.mounts)))
    clean_slate(root, target)
    config = write_config(root, module=target.module)

    boot_log = open(os.path.join(root, "state/measure-boot1.log"), "w")
    proc = subprocess.Popen([dgd, config], stdout=boot_log, stderr=boot_log)
    t_boot = wait_port(TELNET_PORT, proc)
    print("cold boot to console-ready: %.2fs" % t_boot)

    sess = drive_verbs.Session(HOST, TELNET_PORT,
                               os.path.join(root,
                                            "state/measure-transcript.log"))
    drive_verbs.login(sess, "admin", "drive-verbs")

    sess.send_line('code compile_object("%s", "%s")' % (PARK, PARK_SRC))
    sess.read_until([r"\$\d+ = "], timeout=15.0)

    status_line(sess, "base image")
    pause, size = snapshot_pause(sess, root)
    print("snapshot pause, base image: %.3fs (snapshot file %.1f MB,"
          " dgd RSS %.0f MB)" % (pause, size / 1e6, rss_mb(proc.pid)))

    done = 0
    for cum in steps:
        grow(sess, cum - done)
        done = cum
        status_line(sess, "+%d chunks (~%d MB parked)" % (cum, cum * 8))
        pause, size = snapshot_pause(sess, root)
        print("snapshot pause at +%d chunks: %.3fs (snapshot file %.1f MB,"
              " dgd RSS %.0f MB)" % (cum, pause, size / 1e6,
                                     rss_mb(proc.pid)))

    sess.send_line("shutdown")
    time.sleep(1.0)
    sess.close()
    proc.wait(timeout=30)
    boot_log.close()

    boot_log2 = open(os.path.join(root, "state/measure-boot2.log"), "w")
    t0 = time.monotonic()
    proc2 = subprocess.Popen([dgd, config, "state/snapshot"],
                             stdout=boot_log2, stderr=boot_log2, cwd=root)
    t_restore = wait_port(TELNET_PORT, proc2)
    print("restore boot to console-ready (final image): %.2fs" % t_restore)

    if target is not BUNDLED_HTTP:
        # An arbitrary application domain may still be compiling when the
        # restore boot answers the console. The bundled path deliberately
        # keeps its unwarmed shape, so the figure docs/configuration.md
        # publishes stays the same measurement it has always been.
        warm_http(proc2, target.health_url)

    ok, n, dt = http_throughput(args.requests, target.route_url)
    print("%s GET %s: %d/%d ok in %.2fs (%.0f req/s, sequential"
          " one-connection-per-request)"
          % (target.label, target.route_path, ok, n, dt, n / dt))

    proc2.send_signal(signal.SIGINT)
    try:
        proc2.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc2.kill()
    boot_log2.close()

    if args.tls:
        measure_tls(dgd, root, args.tls_requests, args.handshakes)

    print("== done; transcript and boot logs under state/ ==")


if __name__ == "__main__":
    main()
