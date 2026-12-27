"""Opt-in, fail-stop concurrent editing for Pywikibot 11.10.0."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from collections import deque, Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from copy import copy
from functools import wraps
from io import StringIO
import threading
import time
import re
import json
import math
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
        self.retry_attempts = Counter()
        self.retry_recoveries = Counter()
        self.backoff_counts = Counter()
        self.warning_pages = {}
        self.worker_throttle_seconds = 0.0

    def add(self, name, duration):
        with self.lock:
            self.samples[name].append(duration)

    def throttle_wait(self, write, duration, worker):
        name = 'Pywikibot write throttle' if write else 'Pywikibot read throttle'
        with self.lock:
            self.samples[name].append(duration)
            if worker:
                self.worker_throttle_seconds += duration

    def progress_snapshot(self):
        """Return only the aggregates needed by the periodic reporter."""
        names = ('HTTP request', 'HTTP API action=edit', 'page worker',
                 'Pywikibot read throttle', 'Pywikibot write throttle')
        with self.lock:
            timings = {name: (len(values), sum(values))
                       for name in names if (values := self.samples.get(name))}
            return timings, sum(self.retry_attempts.values()), sum(self.backoff_counts.values())

    def retry_attempt(self, action, reason, title=None, filter_id=None):
        """Count only additional HTTP attempts that reach the request call."""
        with self.lock:
            self.retry_attempts[(action, reason)] += 1
            if reason == 'abusefilter-warning' and title is not None:
                self.warning_pages.setdefault(title, (filter_id, 'no terminal page outcome'))

    def retry_recovered(self, action, reasons):
        """Count a successful HTTP operation once per distinct retry reason."""
        with self.lock:
            for reason in reasons:
                self.retry_recoveries[(action, reason)] += 1

    def requested_backoff(self, reason, delay):
        with self.lock:
            self.samples['backoff requested'].append(delay)
            self.backoff_counts[reason] += 1

    def page_outcome(self, title, status):
        with self.lock:
            if title in self.warning_pages:
                identifier, _ = self.warning_pages[title]
                self.warning_pages[title] = (identifier, status)

    def report_retries(self, report):
        if not self.retry_attempts and not self.backoff_counts:
            report('Retry summary: no retries or backoffs')
            return
        report('Retry summary (actual additional HTTP attempts):')
        if not self.retry_attempts:
            report('  none')
        for (action, reason), attempts in sorted(self.retry_attempts.items()):
            recovered = self.retry_recoveries[(action, reason)]
            report(f'  {action}, {reason}: attempts={attempts}, requests recovered={recovered}')
        for title, (identifier, outcome) in sorted(self.warning_pages.items()):
            detail = f' (filter {identifier})' if identifier is not None else ''
            report(f'  {title} — abusefilter-warning{detail}, {outcome} after retry')
        if self.backoff_counts:
            report('Backoff summary (cooldown requests, may overlap):')
            for reason, count in sorted(self.backoff_counts.items()):
                report(f'  {reason}: {count}')

    def report(self, report):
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



class TimingSession:
    """Observe the existing session without changing its transport or retries."""
    def __init__(self, original, metrics):
        self.original = original
        self.metrics = metrics

    def __getattr__(self, name):
        return getattr(self.original, name)

    def request(self, *args, **kwargs):
        operation = api_operation(args, kwargs)
        started = time.monotonic()
        try:
            return self.original.request(*args, **kwargs)
        finally:
            duration = time.monotonic() - started
            self.metrics.add("HTTP request", duration)
            self.metrics.add(f"HTTP API {operation}", duration)


@contextmanager
def serial_preload_timings(http, report):
    """Collect comparable timings while retaining the legacy serial behavior."""
    original = http.session
    previous = getattr(local, "metrics", None)
    metrics = Metrics()
    started = time.monotonic()
    http.session = TimingSession(original, metrics)
    local.metrics = metrics
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        http.session = original
        local.metrics = previous
        report(f"Sequential preload: {elapsed:.2f}s")
        metrics.report(report)


@contextmanager
def observe_throttle(throttle, metrics, report, client_throttle=None):
    """Time the audited Pywikibot throttle, including acquiring its locks.

    The optional override changes only the nominal delays on this Site for
    this run. It does not change retry_after, lag handling, timestamps, the
    HTTP concurrency gate, or our shared cooldown and retry policy.
    """
    throttle_type = type(throttle)
    original_call = throttle_type.__call__
    producer = threading.get_ident()
    defaults = throttle.mindelay, throttle.delay, throttle.writedelay

    @wraps(original_call)
    def measured(obj, *args, **kwargs):
        if obj is not throttle:
            return original_call(obj, *args, **kwargs)
        started = time.monotonic()
        try:
            return original_call(obj, *args, **kwargs)
        finally:
            worker = threading.get_ident() != producer and getattr(local, 'metrics', None) is metrics
            metrics.throttle_wait(kwargs.get('write', False), time.monotonic() - started, worker)

    try:
        if client_throttle is not None:
            throttle.mindelay = throttle.delay = throttle.writedelay = client_throttle
        source = 'configured defaults' if client_throttle is None else f'per-run nominal override={client_throttle:g}s'
        report(f'Pywikibot throttle: effective read={throttle.get_delay():.3f}s, '
               f'write={throttle.get_delay(write=True):.3f}s; {source}')
        # Special methods are looked up on the class, not on the instance.
        # Restrict the measurement to the actual shared Site throttle.
        throttle_type.__call__ = measured
        yield
    finally:
        throttle_type.__call__ = original_call
        if client_throttle is not None:
            throttle.mindelay, throttle.delay, throttle.writedelay = defaults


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


@dataclass(frozen=True)
class PageOutcome:
    status: str
    detail: str


class PageRejected(StopRun):
    """An explicit, page-local API rejection; no edit was accepted."""

    def __init__(self, code, *, status='rejected', filter_id=None):
        self.status = status
        self.detail = code + (f' (filter {filter_id})' if filter_id is not None else '')
        super().__init__(self.detail)


# Only these explicit, recognized conditions are page-local. Account blocks,
# authentication/authorization failures, CAPTCHAs and unknown API errors
# must still stop the run. Never try to circumvent a hard rejection.
_PAGE_REJECTIONS = {
    'abusefilter-disallowed', 'abusefilter-warning', 'protectedpage',
    'protectedtitle', 'cascadeprotected', 'titleblacklist-forbidden',
    'spamblacklist', 'filtered', 'contenttoobig',
}
_PAGE_CONFLICTS = {'editconflict', 'articleexists', 'pagedeleted', 'missingtitle'}
_RETRY_REJECTIONS = {'maxlag', 'ratelimited', 'readonly', 'internal_api_error_ReadOnlyError'}
_GLOBAL_REJECTIONS = {
    'assertuserfailed', 'assertbotfailed', 'assertanonfailed', 'notloggedin',
    'badtoken', 'blocked', 'autoblocked', 'writeapidenied', 'noapiwrite',
    'noedit', 'noedit-anon', 'readapidenied', 'permissiondenied', 'captcha',
}
_TRANSIENT_API = {
    'internal_api_error_DBConnectionError', 'internal_api_error_DBQueryError',
    'internal_api_error_DBQueryTimeoutError', 'internal_api_error_DBUnexpectedError',
    'lockmanager-fail-conflict',
}
_READ_ACTIONS = {'action=query', 'action=paraminfo', 'action=parse', 'action=expandtemplates'}
_TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
_ATTENTION_STATUSES = {
    'rejected', 'conflict', 'deferred', 'uncertain', 'uncertain-conflict',
    'failed', 'cancelled', 'bot-excluded', 'skipped',
}
_STOP_ON_PAGE_STATUSES = _ATTENTION_STATUSES - {'cancelled', 'bot-excluded', 'skipped'}


def abusefilter_id(error):
    """Retain only a public numeric identifier, never raw API response text."""
    metadata = error.get('abusefilter')
    if isinstance(metadata, dict):
        value = str(metadata.get('id', ''))
        if re.fullmatch(r'[0-9]{1,12}', value):
            return value
    return None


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


# These statuses indicate that the previous run could not establish whether
# an edit reached the wiki; none is proof that the edit failed.
_UNCERTAIN_STATUS_GUIDANCE = {
    'started': 'Run interrupted before a terminal outcome was recorded.',
    'failed-or-uncertain': 'An error or cancellation occurred; the save may or may not have reached the wiki.',
    'uncertain': 'Reconciliation could not confirm the intended save (original state observed or read failed).',
    'uncertain-conflict': 'Reconciliation found a different live revision or text; inspect intervening edits carefully.',
}
_SAVED_STATUSES = {'saved', 'recovered-saved'}


def resume_review_message(path, uncertain):
    lines = [
        f'{len(uncertain)} uncertain pages require review before resuming.',
        f'Journal: {path}',
        'PAGES REQUIRING REVIEW (latest journal status per page):',
    ]
    for title, record in uncertain.items():
        status = record['status']
        detail = record.get('detail')
        lines.append(f"  {title}: {status}" + (f" — {detail}" if detail else ""))
    lines.append('What the statuses mean:')
    for status, description in _UNCERTAIN_STATUS_GUIDANCE.items():
        if any(record['status'] == status for record in uncertain.values()):
            lines.append(f'  {status}: {description}')
    lines.extend([
        'Review the live wikitext and revision history/diffs for each page:',
        '  - First make sure the previous run and any outstanding requests have finished.',
        '  - If the intended edit is confirmed saved (or the intended result is already present),',
        "    add --confirmed-saved 'PAGE TITLE' for that page (repeat for each confirmed save).",
        '    The journal will record your confirmation and resume will skip that page.',
        '  - If the edit did NOT save and is still appropriate on the current revision, leave',
        '    the page unconfirmed. Resume will fetch it again and re-run the transformation.',
        '  - If there have been intervening edits, inspect their diffs and check that re-running',
        '    the original transformation is still safe. If not, resolve it manually; only',
        '    confirm saved if the desired result is present or the edit really did save.',
        '    If a page must instead be omitted, prepare a new selection and journal.',
        '    Do not resume while an outcome is still unknown.',
        'After reviewing ALL listed pages, repeat the original command with --resume-edits',
        'and --reviewed-uncertain, plus any --confirmed-saved options. Keep the same journal',
        'and original run inputs. Normal revision checks still apply to pages being retried.',
    ])
    return '\n'.join(lines)


class Journal:
    """Append-only run ledger; resume only confirmed saves, using the same inputs."""
    def __init__(self, path, resume=False, reviewed=False, confirmed_saved=()):
        self.saved = set()
        self.lock = threading.Lock()
        confirmations = []
        if confirmed_saved and not (resume and reviewed):
            raise ValueError('--confirmed-saved requires --resume-edits and --reviewed-uncertain')
        if resume:
            last = {}
            with open(path, encoding='utf-8') as f:
                for line in f:
                    record = json.loads(line)
                    last[record['title']] = record
            self.saved = {title for title, record in last.items() if record['status'] in _SAVED_STATUSES}
            uncertain = {title: record for title, record in last.items()
                         if record['status'] in _UNCERTAIN_STATUS_GUIDANCE}
            if uncertain and not reviewed:
                raise ValueError(resume_review_message(path, uncertain))
            # Validate every supplied title before writing anything. Accept an
            # already saved title as a no-op so repeating the command is safe.
            for title in dict.fromkeys(confirmed_saved):
                if title in uncertain:
                    confirmations.append(title)
                elif title not in self.saved:
                    raise ValueError(f'--confirmed-saved title {title!r} is not an uncertain or saved '
                                     'page in this journal; use its exact journal title')
        self.file = open(path, 'a' if resume else 'x', encoding='utf-8')
        try:
            for title in confirmations:
                self.record(title, 'recovered-saved', 'Manually confirmed by operator on resume')
                self.saved.add(title)
        except BaseException:
            self.file.close()
            raise

    def record(self, title, status, detail=None):
        record = {'title': title, 'status': status}
        if detail:
            record['detail'] = detail
        with self.lock:
            self.file.write(json.dumps(record, ensure_ascii=False) + '\n')
            self.file.flush()
            os.fsync(self.file.fileno())

    def close(self):
        self.file.close()


class Sessions:
    def __init__(self, original, stopped, metrics=None, trace_callback=None, max_requests=1,
                 retry_abusefilter_warnings=True):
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
        self.retry_abusefilter_warnings = retry_abusefilter_warnings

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
        except (AmbiguousEdit, DeferredRequest, PageRejected):
            raise
        except BaseException:
            # Publish fatal failures before releasing capacity to another request.
            self.stopped.set()
            raise
        finally:
            self.slots.release()

    def note_transport_failure(self, kind):
        # Include transport failures and transient HTTP responses. A site-wide
        # outage should not become an endless stream of page-local failures.
        with self.lock:
            now = time.monotonic()
            while self.failures and now - self.failures[0] > 180:
                self.failures.popleft()
            self.failures.append(now)
            if len(self.failures) >= 4:
                raise StopRun(f'Network circuit breaker: {kind}; inspect in-flight edits')

    def cooldown(self, delay, reason):
        self.backoff.defer(delay)
        if self.metrics is not None:
            self.metrics.requested_backoff(reason, delay)

    def warning_retry_message(self, error):
        identifier = abusefilter_id(error)
        detail = 'abusefilter-warning' + (f' (filter {identifier})' if identifier is not None else '')
        title = getattr(local, 'title', '(page)')
        message = f'RETRY {title}: {detail}; retrying the identical protected edit once'
        self.trace(message)
        print(message, file=output(sys.stderr, error=True), flush=True)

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
            if getattr(local, 'processing_callback', False) and action not in _READ_ACTIONS:
                raise StopRun(f'Unsupported API operation inside page callback: {action}; '
                              'return a text change instead of writing directly')
            # Separate bounded budgets: two safe transport/read retries, four
            # explicit server rejections and at most one warning acknowledgement.
            transport_retries = rejection_retries = 0
            warning_retried = False
            pending_retry = None
            retry_reasons = set()
            while True:
                with self.request_slot():
                    started = time.monotonic()
                    try:
                        self.trace(f'HTTP start {operation}')
                        if pending_retry is not None:
                            reason, identifier = pending_retry
                            retry_reasons.add(reason)
                            if self.metrics is not None:
                                self.metrics.retry_attempt(action, reason, getattr(local, 'title', None), identifier)
                            pending_retry = None
                        response = session.request(*args, **kwargs)
                        self.trace(f'HTTP end {operation}: {response.status_code}')
                    except requests.exceptions.RequestException as exc:
                        kind = type(exc).__name__
                        self.trace(f'HTTP failure {operation}: {kind}')
                        self.note_transport_failure(kind)
                        safe = isinstance(exc, requests.exceptions.ConnectTimeout) or (
                            action in _READ_ACTIONS and isinstance(exc, (
                                requests.exceptions.Timeout, requests.exceptions.ConnectionError)))
                        if safe and transport_retries < 2:
                            self.cooldown(5 * 2 ** transport_retries, kind)
                            transport_retries += 1
                            pending_retry = (kind, None)
                            continue
                        if safe:
                            raise DeferredRequest(f'{operation}: {kind}; retries exhausted') from exc
                        if action == 'action=edit':
                            self.cooldown(10, kind)
                            raise AmbiguousEdit(f'{operation}: {kind}') from exc
                        raise StopRun(f'{operation}: {kind}') from exc
                    finally:
                        if self.metrics is not None:
                            duration = time.monotonic()-started
                            self.metrics.add("HTTP request", duration)
                            self.metrics.add(f"HTTP API {operation}", duration)

                    http_status = response.status_code
                    header = response.headers.get('Retry-After')
                    try:
                        data = response.json()
                    except ValueError:
                        data = None
                    valid_json = isinstance(data, dict)
                    error = data.get('error', {}) if valid_json else {}
                    if not isinstance(error, dict):
                        error = {}
                    code = error.get('code', '')
                    if not isinstance(code, str) or (code and not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', code)):
                        code = 'unknown'
                    edit = data.get('edit') if valid_json else None
                    if code in _GLOBAL_REJECTIONS:
                        raise StopRun(f'API error {code}; stop and inspect')
                    if valid_json and 'error' in data and not code:
                        raise StopRun('Malformed API error; stop and inspect')
                    # A definite API rejection before an edit result is safe
                    # to retry. Persistent server-wide rejections are fatal.
                    if (code in _RETRY_REJECTIONS and 'edit' not in data
                            and http_status in {200, 429, 503}):
                        if rejection_retries >= 4:
                            raise StopRun(f'API {code}: retries exhausted; stop and inspect server state')
                        delay = retry_delay(header, rejection_retries)
                        rejection_retries += 1
                        self.trace(f'HTTP retry {operation}: {code}, cooldown {delay:.1f}s')
                        self.cooldown(delay, code)
                        pending_retry = (code, None)
                        continue

                    # A gateway failure or a lost/malformed success response
                    # does not prove a write was rejected. Read-only requests
                    # can be retried; an edit must be reconciled instead.
                    if (http_status in _TRANSIENT_HTTP or code in _TRANSIENT_API
                            or (http_status == 200 and not valid_json)):
                        kind = (f'API {code}' if code in _TRANSIENT_API else
                                f'HTTP {http_status}' if http_status != 200 else 'non-JSON response')
                        self.note_transport_failure(kind)
                        if action in _READ_ACTIONS:
                            if transport_retries >= 2:
                                raise DeferredRequest(f'{operation}: {kind}; retries exhausted')
                            self.cooldown(retry_delay(header, transport_retries), kind)
                            transport_retries += 1
                            pending_retry = (kind, None)
                            continue
                        if action == 'action=edit':
                            self.cooldown(max(10, retry_delay(header, 0)), kind)
                            raise AmbiguousEdit(f'{operation}: {kind}')
                        raise StopRun(f'{operation}: {kind}; stop and inspect')

                    if header:
                        raise StopRun(f'HTTP {http_status} with unexpected Retry-After; stop and inspect')
                    if action == 'action=edit' and valid_json and http_status in {200, 400, 403, 409}:
                        # MediaWiki normally reports errors at top level. Some
                        # edit failures are instead reported in edit.result.
                        failure = isinstance(edit, dict) and edit.get('result') == 'Failure'
                        if failure and not code:
                            if 'spamblacklist' in edit:
                                code = 'spamblacklist'
                            else:
                                nested_code = edit.get('code', '')
                                if isinstance(nested_code, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', nested_code):
                                    code = nested_code
                        if failure and 'captcha' in edit:
                            raise StopRun('CAPTCHA required; stop and inspect')
                        if ('edit' not in data or failure) and code:
                            if code == 'abusefilter-warning':
                                # Repeat only the exact same protected request,
                                # at most once; never retry a disallowed edit.
                                if self.retry_abusefilter_warnings and not warning_retried and http_status == 200:
                                    warning_retried = True
                                    self.warning_retry_message(error)
                                    pending_retry = (code, abusefilter_id(error))
                                    continue
                                raise PageRejected(code, filter_id=abusefilter_id(error))
                            if code in _PAGE_REJECTIONS:
                                raise PageRejected(code, filter_id=abusefilter_id(error))
                            if code in _PAGE_CONFLICTS:
                                raise PageRejected(code, status='conflict')

                    if http_status >= 400:
                        raise StopRun(f'HTTP {http_status}; stop and inspect')
                    if not valid_json:
                        raise StopRun('Unexpected API response; stop and inspect')
                    if code:
                        raise StopRun(f'API error {code}; stop and inspect')
                    if action == 'action=edit' and (not isinstance(edit, dict) or edit.get('result') != 'Success'):
                        if isinstance(edit, dict) and edit.get('result') == 'Failure':
                            # Unknown explicit failure might be an account or
                            # permission problem; do not assume it is local.
                            raise StopRun('Unknown edit failure; stop and inspect')
                        self.cooldown(10, 'missing edit result')
                        raise AmbiguousEdit('Missing or unexpected edit result')
                    if self.metrics is not None and retry_reasons:
                        self.metrics.retry_recovered(action, retry_reasons)
                    return response
        except (AmbiguousEdit, DeferredRequest, PageRejected):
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
    def __init__(self, workers, stopped, report, metrics=None, journal=None, trace_callback=None,
                 stop_on_page_failure=False):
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
        self.counts_lock = threading.Lock()
        self.progress_stop = threading.Event()
        self.progress_thread = None
        self.attention = []
        self.stop_on_page_failure = stop_on_page_failure
        self.started = time.monotonic()

    def progress_snapshot(self):
        with self.counts_lock:
            counts = self.counts.copy()
        timings, retries, backoffs = self.metrics.progress_snapshot()
        return time.monotonic(), counts, timings, retries, backoffs

    def report_progress(self, previous):
        now, counts, timings, retries, backoffs = self.progress_snapshot()
        before, old_counts, old_timings, old_retries, old_backoffs = previous
        interval = max(now - before, 1e-9)
        elapsed = max(now - self.started, 1e-9)
        saved = sum(counts[status] for status in _SAVED_STATUSES)
        saved_before = sum(old_counts[status] for status in _SAVED_STATUSES)

        def delta(name):
            n, total = timings.get(name, (0, 0))
            old_n, old_total = old_timings.get(name, (0, 0))
            return n - old_n, total - old_total

        def mean(name):
            n, total = delta(name)
            return f'{total / n:.3f}s' if n else '-'

        n_http, http_time = delta('HTTP request')
        _, worker_time = delta('page worker')
        self.report(
            f'Progress: {elapsed:.1f}s (+{interval:.1f}s); {dict(counts)}; '
            f'saves/s={(saved - saved_before) / interval:.2f} interval, {saved / elapsed:.2f} overall; '
            f'results/s={(sum(counts.values()) - sum(old_counts.values())) / interval:.2f}; '
            f'workers={100 * worker_time / (interval * self.workers):.1f}% busy; '
            f'HTTP={n_http / interval:.2f} req/s, {100 * http_time / (interval * self.workers):.1f}% slots; '
            f'edit avg={mean("HTTP API action=edit")}; '
            f'throttle avg read={mean("Pywikibot read throttle")}, write={mean("Pywikibot write throttle")}; '
            f'retries=+{retries - old_retries}, backoffs=+{backoffs - old_backoffs}'
        )
        return now, counts, timings, retries, backoffs

    def start_progress(self, interval):
        if not interval or self.metrics is None:
            return
        # The reporter does not touch pending futures, the wiki or the
        # journal. It can report even while the producer is preloading.
        initial = self.progress_snapshot()

        def run():
            previous = initial
            while not self.progress_stop.wait(interval):
                previous = self.report_progress(previous)

        self.progress_thread = threading.Thread(target=run, name='EditProgress', daemon=True)
        self.progress_thread.start()

    def stop_progress(self):
        self.progress_stop.set()
        if self.progress_thread is not None:
            self.progress_thread.join()
            self.progress_thread = None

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

    def register_title(self, title):
        if title in self.seen:
            raise ValueError(f'Duplicate page in concurrent run: {title}')
        self.seen.add(title)

    def skip_confirmed(self, title):
        """Consume a journal-confirmed page locally, before any content preload."""
        if not self.journal or title not in self.journal.saved:
            return False
        self.collect(block=False)
        self.check_running()
        self.register_title(title)
        with self.counts_lock:
            self.counts["resumed-saved"] += 1
        return True

    def reserve(self, title):
        # Keep the same skip behavior for callers without preloading.
        if self.skip_confirmed(title):
            return False
        self.collect(block=False)
        self.check_running()
        self.register_title(title)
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
        status, out, err, error, detail = result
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
        local.title = title
        detail = None
        try:
            if self.stopped.is_set():
                return 'cancelled', *initial_output, None, 'not started'
            if self.journal and not preparing:
                self.journal.record(title, "started")
            self.trace(f"{'Prepare' if preparing else 'Page'} start {title}")
            return_value = fn()
            if isinstance(return_value, PageOutcome):
                return_value, detail = return_value.status, return_value.detail
            handed_off = preparing and callable(return_value)
            self.trace(f"{'Prepare' if preparing else 'Page'} end {title}: "
                       f"{'ready-to-save' if handed_off else return_value}")
            if self.journal and not handed_off:
                self.journal.record(title, return_value, detail)
            error = None
        except PageRejected as exc:
            return_value, detail, error = exc.status, exc.detail, exc if preparing else None
            if preparing:
                self.stopped.set()
            local.err.write(f'NOT SAVED {title}: {detail}\n')
            if self.journal:
                try:
                    self.journal.record(title, return_value, detail)
                except Exception:
                    self.stopped.set()
                    raise
        except DeferredRequest as exc:
            # A serial callback may have partly updated accumulated state.
            # Do not continue with subsequent transformations in that case.
            return_value, error = 'deferred', exc if preparing else None
            if preparing:
                self.stopped.set()
            detail = str(exc)
            local.err.write(f'DEFERRED {title}: {detail}\n')
            if self.journal:
                try:
                    self.journal.record(title, return_value, detail)
                except Exception:
                    self.stopped.set()
                    raise
        except NotSent:
            return_value, error, detail = 'cancelled', None, 'stopped during active page; inspect journal'
            # A cancellation can occur during reconciliation of an earlier write.
            if self.journal:
                try:
                    self.journal.record(title, 'failed-or-uncertain', detail)
                except Exception:
                    self.stopped.set()
                    raise
        except BaseException as exc:
            self.stopped.set()
            return_value, error = 'failed', exc
            detail = str(exc) if isinstance(exc, StopRun) else type(exc).__name__
            if self.journal:
                try:
                    self.journal.record(title, 'failed-or-uncertain', detail)
                except Exception as journal_error:
                    error = journal_error
        finally:
            out, err = local.out.getvalue(), local.err.getvalue()
            del local.out, local.err, local.metrics, local.trace, local.title
            if self.metrics is not None:
                self.metrics.add('producer prepare' if preparing else 'page worker', time.monotonic() - started)
        if self.stop_on_page_failure and not callable(return_value) and return_value in _STOP_ON_PAGE_STATUSES:
            self.stopped.set()
            error = error or StopRun(f'Page outcome {return_value}; --stop-on-page-failure')
        return return_value, out, err, error, detail

    def emit_result(self, title, result):
        status, out, err, error, detail = result
        sys.stdout.write(out)
        sys.stderr.write(err)
        with self.counts_lock:
            self.counts[status] += 1
        if self.metrics is not None:
            self.metrics.page_outcome(title, status)
        if status in _ATTENTION_STATUSES:
            self.attention.append((title, status, detail))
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
                self.emit_result(title, ('cancelled', '', '', None, 'not started'))
                continue
            try:
                status, out, err, error, detail = future.result()
            except BaseException as exc:
                # For example, a journal write itself failed in Pool.run.
                status, out, err, error, detail = 'failed', '', '', exc, type(exc).__name__
            self.emit_result(title, (status, out, err, error, detail))
            if error:
                first_error = first_error or error
        if done:
            sys.stdout.flush()
            sys.stderr.flush()
        if first_error:
            raise first_error

    def drain(self):
        """Wait for all submitted work without closing the worker pool."""
        if self.pending:
            self.trace(f'Barrier start: {len(self.pending)} outstanding page tasks')
            while self.pending:
                self.collect()
                self.check_running()
            self.trace('Barrier end')
        self.check_running()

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
        self.stop_progress()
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
                if busy:
                    throttle_time = self.metrics.worker_throttle_seconds
                    self.report(f'Worker time in Pywikibot throttle: {throttle_time:.3f}s '
                                f'({100 * throttle_time / busy:.1f}% of worker time)')
        if self.metrics is not None:
            self.metrics.report_retries(self.report)
        if self.attention:
            self.report(f'PAGES NEEDING ATTENTION ({len(self.attention)}):')
            for title, status, detail in self.attention:
                self.report(f'  {status}: {title}' + (f' — {detail}' if detail else ''))
            self.report('Check these pages and the edit journal before retrying; '
                        'unsubmitted pages are not included.')
        if first_error and not abort:
            raise first_error
        if self.stopped.is_set() and not abort:
            raise StopRun("Concurrent run stopped; inspect journal")
        return first_error


def validate_arguments(args):
    """Don't silently ignore journal/preload options on the legacy path."""
    jobs = args.jobs
    if args.reviewed_uncertain and not args.resume_edits:
        raise ValueError("--reviewed-uncertain requires --resume-edits")
    if args.confirmed_saved and not (args.resume_edits and args.reviewed_uncertain):
        raise ValueError("--confirmed-saved requires --resume-edits and --reviewed-uncertain")
    if args.resume_edits and not args.edit_journal:
        raise ValueError("--resume-edits requires --edit-journal")
    if args.edit_journal and (jobs is None or not args.save):
        raise ValueError("--edit-journal requires --jobs and --save")
    if args.edit_preload and (jobs is None or args.preload):
        raise ValueError("--edit-preload requires --jobs and cannot be combined with --preload")
    if jobs is not None and args.concurrent_serial_only:
        args.serial_process = True
    if args.serial_process:
        if jobs is None:
            raise ValueError("--serial-process requires --jobs")
        if args.resume_edits:
            raise ValueError("--serial-process cannot resume a journal: skipped callbacks may change accumulated state")
    if jobs is None and (args.skip_abusefilter_warnings or args.stop_on_page_failure):
        raise ValueError("Concurrent failure-handling options require --jobs")
    if args.trace_concurrent and jobs is None:
        raise ValueError("--trace-concurrent requires --jobs")
    if args.stats_interval is not None and jobs is None:
        raise ValueError("--stats-interval requires --jobs")
    if args.client_throttle is not None and jobs is None:
        raise ValueError("--client-throttle requires --jobs")


@contextmanager
def editing(args, site, report):
    import pywikibot
    from pywikibot.comms import http
    validate_arguments(args)
    if args.jobs is None:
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
    tracer = Trace(args.trace_concurrent)
    sessions = Sessions(original, stopped, metrics, tracer, max_requests=args.jobs,
                        retry_abusefilter_warnings=not args.skip_abusefilter_warnings)
    journal = Journal(args.edit_journal, args.resume_edits, args.reviewed_uncertain,
                      args.confirmed_saved or ()) if args.edit_journal else None
    pool = Pool(args.jobs, stopped, report, metrics, journal, tracer,
                stop_on_page_failure=args.stop_on_page_failure)
    http.session = sessions
    try:
        with observe_throttle(site.throttle, metrics, report, args.client_throttle):
            try:
                pool.start_progress(60 if args.stats_interval is None else args.stats_interval)
                tracer('Paraminfo warmup start')
                started = time.monotonic()
                try:
                    warmup_paraminfo(site, args.save)
                finally:
                    metrics.add('paraminfo warmup', time.monotonic() - started)
                tracer('Paraminfo warmup end')
                yield pool
            except BaseException as exc:
                worker_error = pool.finish(abort=True)
                # If a producer was cancelled by a fatal worker response, surface
                # the real cause instead of just the later NotSent traceback.
                if isinstance(exc, NotSent) and worker_error is not None:
                    raise worker_error from exc
                raise
            else:
                pool.finish()
    finally:
        pool.stop_progress()
        http.session = original
        sessions.close_workers()
        if journal:
            journal.close()


def nonnegative_seconds(value):
    import argparse
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Expected a nonnegative number of seconds') from exc
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError('Expected a finite nonnegative number of seconds')
    return number


def add_arguments(parser, *, enabled=True, serial_only=False):
    # Every shared-driver Namespace has these attributes, even when the
    # script has not opted in to the concurrency options. Preserve the
    # existing preload default (or None for a standalone parser).
    parser.set_defaults(
        preload=parser.get_default('preload'),
        jobs=None,
        edit_preload=None,
        serial_process=False,
        concurrent_serial_only=serial_only,
        trace_concurrent=False,
        edit_journal=None,
        resume_edits=False,
        reviewed_uncertain=False,
        confirmed_saved=None,
        skip_abusefilter_warnings=False,
        stop_on_page_failure=False,
        stats_interval=None,
        client_throttle=None,
    )
    if not enabled:
        return
    parser.add_argument('--stats-interval', type=nonnegative_seconds, metavar='SECONDS',
                        help='Progress reporting interval (default 60; 0 disables intermediate reports)')
    parser.add_argument('--client-throttle', type=nonnegative_seconds, metavar='SECONDS',
                        help='Override nominal Pywikibot read/write delay for this run only; '
                             'server backoffs and concurrency limits still apply')
    parser.add_argument('--trace-concurrent', action='store_true', help='Immediate timestamped worker and HTTP diagnostics')
    parser.add_argument('--jobs', type=int, choices=range(1, 51), default=None,
                        help='Concurrent page workers (experimental; omit for legacy path)')
    parser.add_argument('--serial-process', action='store_true',
                        help='Run page transformations in input order on the main thread; overlap saves only')
    parser.add_argument('--edit-journal', help='New JSONL edit ledger (must not exist unless resuming)')
    parser.add_argument('--skip-abusefilter-warnings', action='store_true',
                        help='Skip warning-only filter rejections instead of acknowledging once')
    parser.add_argument('--stop-on-page-failure', action='store_true',
                        help='Stop after a rejected, conflicting, deferred or uncertain page')
    parser.add_argument('--confirmed-saved', action='append', metavar='TITLE',
                        help='On reviewed resume, mark this exact journal title as already saved (repeatable)')
    parser.add_argument('--resume-edits', action='store_true', help='Skip confirmed saves in ledger; same inputs only')
    parser.add_argument('--reviewed-uncertain', action='store_true', help='Allow revalidation of uncertain pages after manual review')
    parser.add_argument('--edit-preload', type=int, choices=range(1, 501), metavar='N',
                        help='Preload up to 50 pages with revision and template metadata')
