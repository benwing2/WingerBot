"""Opt-in, fail-stop concurrent editing for Pywikibot 11.10.0."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from collections import deque, Counter, defaultdict
from contextlib import contextmanager
from copy import copy
from io import StringIO
import threading
import time
import re
import json
import os
import sys
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, parse_qs

local = threading.local()


# Only API operation names are retained, never titles, text, tokens or URLs.
_OPERATION_FIELDS = ("action", "prop", "meta", "list", "generator")


def api_operation(args, kwargs):
    """Classify the GET query or form-encoded POST used by Pywikibot."""
    try:
        url = args[1] if len(args) > 1 else kwargs.get("url", "")
        fields = {}
        for source in (urlsplit(url).query, kwargs.get("params"), kwargs.get("data")):
            if source is None:
                continue
            if isinstance(source, bytes):
                source = source.decode("ascii")
            if isinstance(source, str):
                source = parse_qs(source)
            for key, value in dict(source).items():
                if key not in _OPERATION_FIELDS:
                    continue
                values = value if isinstance(value, (list, tuple)) else [value]
                parts = [part for val in values for part in str(val).split("|")]
                fields[key] = "|".join(sorted(set(parts))) if all(
                    re.fullmatch(r"[a-zA-Z0-9_]{1,64}", part) for part in parts
                ) else "unknown"
        if "action" not in fields:
            return "unclassified"
        return ", ".join(f"{key}={fields[key]}" for key in _OPERATION_FIELDS if key in fields)
    except Exception:
        # Diagnostics must not interfere with a request.
        return "unclassified"


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = defaultdict(list)

    def add(self, name, duration):
        with self.lock:
            self.samples[name].append(duration)

    def report(self, report):
        import math
        import statistics
        for name, values in sorted(self.samples.items()):
            values = sorted(values)
            report(f"Timing {name}: n={len(values)}, total={sum(values):.3f}s, "
                   f"min={values[0]:.3f}s, avg={statistics.mean(values):.3f}s, "
                   f"median={statistics.median(values):.3f}s, p95={values[math.ceil(.95*len(values))-1]:.3f}s, "
                   f"max={values[-1]:.3f}s")


@contextmanager
def timed(name):
    start = time.monotonic()
    try:
        yield
    finally:
        metrics = getattr(local, "metrics", None)
        if metrics is not None:
            metrics.add(name, time.monotonic()-start)



@contextmanager
def processing_callback():
    """Disallow known/unknown write API actions from transformation callbacks."""
    previous = getattr(local, 'processing_callback', False)
    local.processing_callback = True
    try:
        yield
    finally:
        local.processing_callback = previous


def output(default, error=False):
    return getattr(local, 'err' if error else 'out', default)


class StopRun(BaseException):
    """Bypass Pywikibot's automatic retry handlers on uncertain responses."""


class NotSent(StopRun):
    """Cancelled before transmission."""


class AmbiguousEdit(StopRun):
    """An edit may have reached the server; never replay blindly."""


class DeferredRequest(StopRun):
    """Safe request exhausted its retries."""


class Trace:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.started = time.monotonic()
        self.lock = threading.Lock()

    def __call__(self, message):
        if self.enabled:
            with self.lock:
                print(f'{time.monotonic()-self.started:9.3f} {threading.current_thread().name}: {message}',
                      file=sys.stderr, flush=True)


def trace(message):
    callback = getattr(local, 'trace', None)
    if callback:
        callback(message)


def reconcile_edit(fetch, intended, original_revision, original_text):
    """Never replay an ambiguous write, even if the original revision remains."""
    try:
        revision, text = fetch()
    except DeferredRequest:
        return 'uncertain'
    if revision is not None and text == intended:
        return 'recovered-saved'
    if revision != original_revision or text != original_text:
        return 'uncertain-conflict'
    return 'uncertain'


class Backoff:
    """Shared cooldown; only retry explicit API rejection, never uncertain writes."""
    def __init__(self, stopped):
        self.stopped = stopped
        self.lock = threading.Lock()
        self.until = 0.0

    def defer(self, seconds):
        with self.lock:
            self.until = max(self.until, time.monotonic() + seconds)

    def wait(self):
        while True:
            with self.lock:
                delay = self.until - time.monotonic()
            if self.stopped.is_set():
                raise NotSent('Concurrent run stopped')
            if delay <= 0:
                return
            self.stopped.wait(delay)


def retry_delay(header, attempt):
    delay = min(60, 5 * 2 ** attempt)
    if header:
        try:
            requested = float(header)
        except ValueError:
            requested = parsedate_to_datetime(header).timestamp() - time.time()
        if not 0 <= requested <= 300:
            raise StopRun('Invalid or excessive Retry-After; stop and inspect')
        delay = max(delay, requested)
    return delay


class Journal:
    """Append-only run ledger; resume only confirmed saves, using the same inputs."""
    def __init__(self, path, resume=False, reviewed=False):
        self.saved = set()
        self.lock = threading.Lock()
        if resume:
            last = {}
            with open(path, encoding='utf-8') as f:
                for line in f:
                    record = json.loads(line)
                    last[record['title']] = record['status']
                    if record['status'] in {'saved', 'recovered-saved'}:
                        self.saved.add(record['title'])
            uncertain = [title for title, status in last.items() if status in {'started', 'failed-or-uncertain', 'uncertain', 'uncertain-conflict'}]
            if uncertain and not reviewed:
                raise ValueError(f'{len(uncertain)} uncertain pages; inspect ledger and live revisions before --reviewed-uncertain')
        self.file = open(path, 'a' if resume else 'x', encoding='utf-8')

    def record(self, title, status):
        with self.lock:
            self.file.write(json.dumps({'title': title, 'status': status}, ensure_ascii=False) + '\n')
            self.file.flush()
            os.fsync(self.file.fileno())

    def close(self):
        self.file.close()


class Sessions:
    def __init__(self, original, stopped, metrics=None, trace_callback=None, max_requests=1):
        self.original = original
        self.metrics = metrics
        self.stopped = stopped
        self.local = threading.local()
        self.sessions = []
        self.backoff = Backoff(stopped)
        self.trace = trace_callback or Trace()
        self.failures = deque()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(max_requests)

    def __getattr__(self, name):
        return getattr(self.original, name)

    @contextmanager
    def request_slot(self):
        """Share the HTTP limit across producers and workers, including retries."""
        self.backoff.wait()
        started = time.monotonic()
        while not self.slots.acquire(timeout=0.1):
            if self.stopped.is_set():
                raise NotSent('Concurrent run stopped; request not sent')
        try:
            if self.metrics is not None:
                self.metrics.add('HTTP slot wait', time.monotonic() - started)
            # A different request may have started a cooldown while we queued.
            self.backoff.wait()
            if self.stopped.is_set():
                raise NotSent('Concurrent run stopped; request not sent')
            yield
        except (AmbiguousEdit, DeferredRequest):
            raise
        except BaseException:
            # Publish fatal failures before releasing capacity to another request.
            self.stopped.set()
            raise
        finally:
            self.slots.release()

    def request(self, *args, **kwargs):
        if self.stopped.is_set():
            raise NotSent('Concurrent run stopped; request not sent')
        session = getattr(self.local, 'session', None)
        if session is None:
            import requests
            session = requests.Session()
            session.headers.update(self.original.headers)
            session.proxies.update(self.original.proxies)
            session.verify = self.original.verify
            session.cert = self.original.cert
            session.trust_env = self.original.trust_env
            for cookie in self.original.cookies:
                session.cookies.set_cookie(copy(cookie))
            self.local.session = session
            with self.lock:
                self.sessions.append(session)
        import requests
        try:
            operation = api_operation(args, kwargs)
            action = operation.split(",", 1)[0]
            if getattr(local, 'processing_callback', False) and action not in {
                'action=query', 'action=paraminfo', 'action=parse', 'action=expandtemplates',
            }:
                raise StopRun(f'Unsupported API operation inside page callback: {action}; '
                              'return a text change instead of writing directly')
            for attempt in range(5):
                with self.request_slot():
                    started = time.monotonic()
                    try:
                        self.trace(f'HTTP start {operation}')
                        response = session.request(*args, **kwargs)
                        self.trace(f'HTTP end {operation}: {response.status_code}')
                    except requests.exceptions.RequestException as exc:
                        kind = type(exc).__name__
                        self.trace(f'HTTP failure {operation}: {kind}')
                        # Count transport failures across all workers, including retries.
                        with self.lock:
                            now = time.monotonic()
                            while self.failures and now - self.failures[0] > 180:
                                self.failures.popleft()
                            self.failures.append(now)
                            trip = len(self.failures) >= 4
                        safe = isinstance(exc, requests.exceptions.ConnectTimeout) or (
                            action in {'action=query', 'action=paraminfo'} and isinstance(exc, (
                                requests.exceptions.Timeout, requests.exceptions.ConnectionError)))
                        if trip:
                            raise StopRun(f'Network circuit breaker: {kind}; inspect in-flight edits') from exc
                        if safe and attempt < 2:
                            self.backoff.defer(5 * 2 ** attempt)
                            continue
                        if safe:
                            raise DeferredRequest(f'{operation}: {kind}; retries exhausted') from exc
                        if action == 'action=edit':
                            self.backoff.defer(10)
                            raise AmbiguousEdit(f'{operation}: {kind}') from exc
                        raise StopRun(f'{operation}: {kind}') from exc
                    finally:
                        if self.metrics is not None:
                            duration = time.monotonic()-started
                            self.metrics.add("HTTP request", duration)
                            self.metrics.add(f"HTTP API {operation}", duration)
                    try:
                        data = response.json()
                    except ValueError:
                        raise StopRun('Non-JSON API response; edit outcome may be uncertain')
                    if not isinstance(data, dict):
                        raise StopRun('Unexpected API response')
                    code = data.get('error', {}).get('code', '')
                    header = response.headers.get('Retry-After')
                    # Explicit MediaWiki rejection, with no edit result: safe to replay.
                    if (code in {'maxlag', 'ratelimited'} and 'edit' not in data
                            and response.status_code in {200, 429, 503} and attempt < 4):
                        delay = retry_delay(header, attempt)
                        self.backoff.defer(delay)
                        if self.metrics is not None:
                            self.metrics.add('backoff requested', delay)
                        continue
                    if response.status_code >= 400 or header:
                        raise StopRun(f'HTTP {response.status_code} or Retry-After; stop and inspect')
                    if code and code != 'editconflict':
                        raise StopRun(f'API error {code}; stop and inspect')
                    return response
        except (AmbiguousEdit, DeferredRequest):
            raise
        except BaseException as exc:
            self.stopped.set()
            if isinstance(exc, (StopRun, KeyboardInterrupt, SystemExit)):
                raise
            raise StopRun(f'HTTP wrapper failure: {type(exc).__name__}') from exc

    def close_workers(self):
        for session in self.sessions:
            session.close()


def warmup_paraminfo(site, save):
    """Load the modules used by the push scripts on the producer thread.

    Pywikibot 11.10.0's Request._use_get() consults this shared cache even
    when the actual edit is POSTed. Other query modules may still be loaded
    lazily by scripts that do more than the two supported push workflows.
    """
    modules = {'query+info', 'query+revisions', 'query+templates',
               'query+categoryinfo', 'query+imageinfo'}
    if save:
        modules.add('edit')
    site._paraminfo.fetch(modules)


class Pool:
    def __init__(self, workers, stopped, report, metrics=None, journal=None, trace_callback=None):
        self.journal = journal
        self.trace = trace_callback or Trace()
        self.metrics = metrics
        self.executor = ThreadPoolExecutor(max_workers=workers)
        self.pending = {}  # Future -> title; only the producer mutates this.
        self.workers = workers
        self.limit = workers * 2
        self.stopped = stopped
        self.report = report
        self.seen = set()
        self.counts = Counter()
        self.started = time.monotonic()

    def check_running(self):
        if self.stopped.is_set():
            raise NotSent('Concurrent run stopped')

    @contextmanager
    def preloading(self, count):
        # Reap finished work but do not drain outstanding edits. The HTTP gate
        # bounds requests while the producer retrieves the next batch.
        self.collect(block=False)
        self.check_running()
        self.trace(f'Preload start: {count} pages')
        started = time.monotonic()
        try:
            yield
        finally:
            if self.metrics is not None:
                self.metrics.add('preload batch', time.monotonic() - started)
        self.trace(f'Preload end: {count} pages')

    def reserve(self, title):
        self.collect(block=False)
        self.check_running()
        if title in self.seen:
            raise ValueError(f'Duplicate page in concurrent run: {title}')
        self.seen.add(title)
        if self.journal and title in self.journal.saved:
            self.counts["resumed-saved"] += 1
            return False
        while len(self.pending) >= self.limit:
            self.collect()
            self.check_running()
        return True

    def submit(self, title, fn):
        if self.reserve(title):
            self.pending[self.executor.submit(self.run, fn, title, time.monotonic())] = title

    def submit_serial(self, title, prepare):
        """Prepare in source order on the producer, then transfer ownership to a saver."""
        if not self.reserve(title):
            return
        result = self.run(prepare, title, time.monotonic(), preparing=True)
        status, out, err, error = result
        if callable(status) and error is None:
            self.pending[self.executor.submit(self.run, status, title, time.monotonic(),
                                             initial_output=(out, err))] = title
        else:
            self.emit_result(title, result)
            if error:
                raise error

    def run(self, fn, title, queued, *, preparing=False, initial_output=('', '')):
        started = time.monotonic()
        if self.metrics is not None and not preparing:
            self.metrics.add('page queue', started - queued)
        local.out, local.err = StringIO(), StringIO()
        local.out.write(initial_output[0])
        local.err.write(initial_output[1])
        local.metrics = self.metrics
        local.trace = self.trace
        try:
            if self.stopped.is_set():
                return 'cancelled', *initial_output, None
            if self.journal and not preparing:
                self.journal.record(title, "started")
            self.trace(f"{'Prepare' if preparing else 'Page'} start {title}")
            return_value = fn()
            handed_off = preparing and callable(return_value)
            self.trace(f"{'Prepare' if preparing else 'Page'} end {title}: "
                       f"{'ready-to-save' if handed_off else return_value}")
            if self.journal and not handed_off:
                self.journal.record(title, return_value)
            error = None
        except DeferredRequest as exc:
            # A serial callback may have partly updated accumulated state.
            # Do not continue with subsequent transformations in that case.
            return_value, error = 'deferred', exc if preparing else None
            if preparing:
                self.stopped.set()
            local.err.write(f'DEFERRED {title}: {exc}\n')
            if self.journal:
                try:
                    self.journal.record(title, return_value)
                except Exception:
                    self.stopped.set()
                    raise
        except NotSent:
            return_value, error = 'cancelled', None
            # A cancellation can occur during reconciliation of an earlier write.
            if self.journal:
                try:
                    self.journal.record(title, 'failed-or-uncertain')
                except Exception:
                    self.stopped.set()
                    raise
        except BaseException as exc:
            self.stopped.set()
            return_value, error = 'failed', exc
            if self.journal:
                try:
                    self.journal.record(title, 'failed-or-uncertain')
                except Exception as journal_error:
                    error = journal_error
        finally:
            out, err = local.out.getvalue(), local.err.getvalue()
            del local.out, local.err, local.metrics, local.trace
            if self.metrics is not None:
                self.metrics.add('producer prepare' if preparing else 'page worker', time.monotonic() - started)
        return return_value, out, err, error

    def emit_result(self, title, result):
        status, out, err, error = result
        sys.stdout.write(out)
        sys.stderr.write(err)
        self.counts[status] += 1
        if error:
            self.stopped.set()
            self.report(f'FAILED {title}: {error}; verify live state before retrying')
        sys.stdout.flush()
        sys.stderr.flush()

    def collect(self, block=True):
        """Emit finished page blocks, without waiting for the oldest page."""
        done = [future for future in self.pending if future.done()]
        if not done and block and self.pending:
            # Check .done() above first, including cancelled futures; shutdown
            # can cancel queued futures without notifying concurrent.futures.wait.
            completed, _ = wait(self.pending, return_when=FIRST_COMPLETED)
            done = [future for future in self.pending if future in completed]
        first_error = None
        for future in done:
            title = self.pending.pop(future)
            if future.cancelled():
                self.counts['cancelled'] += 1
                continue
            try:
                status, out, err, error = future.result()
            except BaseException as exc:
                # For example, a journal write itself failed in Pool.run.
                status, out, err, error = 'failed', '', '', exc
            self.emit_result(title, (status, out, err, error))
            if error:
                first_error = first_error or error
        if done:
            sys.stdout.flush()
            sys.stderr.flush()
        if first_error:
            raise first_error

    def finish(self, abort=False):
        first_error = None
        if abort:
            self.stopped.set()
        else:
            # Keep reporting completed pages even in the final batch.
            while self.pending and not self.stopped.is_set():
                try:
                    self.collect()
                except BaseException as exc:
                    first_error = exc
                    self.stopped.set()
        self.executor.shutdown(wait=True, cancel_futures=abort or self.stopped.is_set())
        while self.pending:
            try:
                self.collect()
            except BaseException as exc:
                first_error = first_error or exc
        elapsed = time.monotonic() - self.started
        self.report(f'Concurrent results: {dict(self.counts)}; {elapsed:.2f}s')
        if self.metrics is not None:
            self.metrics.report(self.report)
            if elapsed:
                busy = sum(self.metrics.samples.get('page worker', ()))
                http = sum(self.metrics.samples.get('HTTP request', ()))
                capacity = self.workers * elapsed
                self.report(f'Worker utilization: {100 * busy / capacity:.1f}%; '
                            f'HTTP request utilization: {100 * http / capacity:.1f}% '
                            f'({self.workers} slots)')
        if first_error and not abort:
            raise first_error
        if self.stopped.is_set() and not abort:
            raise StopRun("Concurrent run stopped; inspect journal")


def validate_arguments(args):
    """Don't silently ignore journal/preload options on the legacy path."""
    jobs = getattr(args, "jobs", None)
    if getattr(args, "reviewed_uncertain", False) and not getattr(args, "resume_edits", False):
        raise ValueError("--reviewed-uncertain requires --resume-edits")
    if getattr(args, "resume_edits", False) and not getattr(args, "edit_journal", None):
        raise ValueError("--resume-edits requires --edit-journal")
    if getattr(args, "edit_journal", None) and (jobs is None or not args.save):
        raise ValueError("--edit-journal requires --jobs and --save")
    if getattr(args, "edit_preload", None) and (jobs is None or getattr(args, "preload", None)):
        raise ValueError("--edit-preload requires --jobs and cannot be combined with --preload")
    if jobs is not None and getattr(args, "concurrent_serial_only", False):
        args.serial_process = True
    if getattr(args, "serial_process", False):
        if jobs is None:
            raise ValueError("--serial-process requires --jobs")
        if getattr(args, "resume_edits", False):
            raise ValueError("--serial-process cannot resume a journal: skipped callbacks may change accumulated state")
    if getattr(args, "trace_concurrent", False) and jobs is None:
        raise ValueError("--trace-concurrent requires --jobs")


@contextmanager
def editing(args, site, report):
    import pywikibot
    from pywikibot.comms import http
    validate_arguments(args)
    if getattr(args, "jobs", None) is None:
        yield None
        return
    if pywikibot.__version__ != '11.10.0':
        raise ValueError('Concurrent mode audited only for Pywikibot 11.10.0')
    if not site.logged_in() or site.is_oauth_token_available():
        raise ValueError('Concurrent mode requires an existing cookie-based login')
    site.tokens['csrf']
    site.userinfo
    site.has_right('bot')
    original = http.session
    stopped = threading.Event()
    metrics = Metrics()
    tracer = Trace(getattr(args, "trace_concurrent", False))
    sessions = Sessions(original, stopped, metrics, tracer, max_requests=args.jobs)
    journal = Journal(args.edit_journal, args.resume_edits, args.reviewed_uncertain) if args.edit_journal else None
    pool = Pool(args.jobs, stopped, report, metrics, journal, tracer)
    http.session = sessions
    try:
        try:
            tracer('Paraminfo warmup start')
            started = time.monotonic()
            try:
                warmup_paraminfo(site, args.save)
            finally:
                metrics.add('paraminfo warmup', time.monotonic() - started)
            tracer('Paraminfo warmup end')
            yield pool
        except BaseException:
            pool.finish(abort=True)
            raise
        else:
            pool.finish()
    finally:
        http.session = original
        sessions.close_workers()
        if journal:
            journal.close()


def add_arguments(parser):
    parser.add_argument('--trace-concurrent', action='store_true', help='Immediate timestamped worker and HTTP diagnostics')
    parser.add_argument('--jobs', type=int, choices=range(1, 51), default=None,
                        help='Concurrent page workers (experimental; omit for legacy path)')
    parser.add_argument('--serial-process', action='store_true',
                        help='Run page transformations in input order on the main thread; overlap saves only')
    parser.add_argument('--edit-journal', help='New JSONL edit ledger (must not exist unless resuming)')
    parser.add_argument('--resume-edits', action='store_true', help='Skip confirmed saves in ledger; same inputs only')
    parser.add_argument('--reviewed-uncertain', action='store_true', help='Allow revalidation of uncertain pages after manual review')
    parser.add_argument('--edit-preload', type=int, choices=range(1, 501), metavar='N',
                        help='Preload up to 50 pages with revision and template metadata')
