import threading
import unittest
from concurrent_edit import Pool, StopRun, Sessions, api_operation, Metrics, Journal, Backoff, retry_delay


class Tests(unittest.TestCase):
    def test_metrics_summary(self):
        metrics = Metrics()
        for value in (1, 2, 3, 40):
            metrics.add('save', value)
        metrics.add('single', 0.125)
        lines = []
        metrics.report(lines.append)
        self.assertEqual(lines, [
            'Timing save: n=4, total=46.000s, min=1.000s, avg=11.500s, '
            'median=2.500s, p95=40.000s, max=40.000s',
            'Timing single: n=1, total=0.125s, min=0.125s, avg=0.125s, '
            'median=0.125s, p95=0.125s, max=0.125s',
        ])

    def test_serial_preload_timings_preserve_session_and_errors(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from concurrent_edit import serial_preload_timings, timed, local
        original = Mock()
        http = SimpleNamespace(session=original)
        lines = []
        failure = RuntimeError('request failed')
        response = object()
        original.request.side_effect = [response, failure]

        with self.assertRaises(RuntimeError) as raised:
            with serial_preload_timings(http, lines.append):
                with timed('read'):
                    self.assertIs(http.session.request('GET', 'https://example.org/api.php?action=query'), response)
                http.session.request('POST', 'https://example.org/api.php', data='action=query&prop=info')
        self.assertIs(raised.exception, failure)
        self.assertIs(http.session, original)
        self.assertIsNone(getattr(local, 'metrics', None))
        self.assertEqual(original.request.call_count, 2)
        self.assertTrue(any(line.startswith('Timing HTTP request: n=2') for line in lines))
        self.assertTrue(any(line.startswith('Timing read: n=1') for line in lines))
        self.assertTrue(any(line.startswith('Timing HTTP API action=query, prop=info: n=1') for line in lines))

    def test_observe_throttle_measures_original_and_restores_override(self):
        from concurrent_edit import observe_throttle

        class FakeThrottle:
            def __init__(self):
                self.mindelay, self.delay, self.writedelay = 0.1, 0.1, 0.5
                self.retry_after = 2.0
                self.calls = []

            def get_delay(self, *, write=False):
                return max(self.mindelay, self.writedelay if write else self.delay, self.retry_after)

            def __call__(self, *, write=False):
                self.calls.append((write, self.get_delay(write=write)))
                return 'original return'

        target, other = FakeThrottle(), FakeThrottle()
        original = FakeThrottle.__call__
        metrics, lines = Metrics(), []
        with self.assertRaisesRegex(RuntimeError, 'test error'):
            with observe_throttle(target, metrics, lines.append, 0):
                self.assertEqual((target.mindelay, target.delay, target.writedelay), (0, 0, 0))
                self.assertEqual(target.get_delay(write=True), 2.0)  # server delay still enforced
                self.assertEqual(target(), 'original return')
                other(write=True)  # only the target Site is measured
                pool = Pool(1, threading.Event(), lines.append, metrics)
                def save():
                    self.assertEqual(target(write=True), 'original return')
                    return 'saved'
                pool.submit('a', save)
                pool.finish()
                self.assertEqual(pool.counts, {'saved': 1})
                self.assertEqual(target.calls, [(False, 2.0), (True, 2.0)])
                self.assertEqual(len(metrics.samples['Pywikibot read throttle']), 1)
                self.assertEqual(len(metrics.samples['Pywikibot write throttle']), 1)
                self.assertEqual(metrics.worker_throttle_seconds, metrics.samples['Pywikibot write throttle'][0])
                self.assertTrue(any(line.startswith('Worker time in Pywikibot throttle:') for line in lines))
                # A server can change this value during the run.
                target.retry_after = 3.0
                raise RuntimeError('test error')
        self.assertIs(FakeThrottle.__call__, original)
        self.assertEqual((target.mindelay, target.delay, target.writedelay), (0.1, 0.1, 0.5))
        self.assertEqual(target.retry_after, 3.0)
        with observe_throttle(target, metrics, lines.append):
            self.assertEqual((target.mindelay, target.delay, target.writedelay), (0.1, 0.1, 0.5))

    def test_progress_reports_without_producer_activity_and_stops(self):
        metrics, lines = Metrics(), []
        reported = threading.Event()
        def report(line):
            lines.append(line)
            if line.startswith('Progress:'):
                reported.set()
        pool = Pool(2, threading.Event(), report, metrics)
        initial = pool.progress_snapshot()
        metrics.add('HTTP request', 0.5)
        metrics.add('HTTP API action=edit', 0.5)
        metrics.throttle_wait(True, 0.1, False)
        metrics.retry_attempt('action=edit', 'maxlag')
        metrics.requested_backoff('maxlag', 5)
        pool.emit_result('a', ('saved', '', '', None, None))
        pool.report_progress(initial)
        self.assertIn("'saved': 1", lines[-1])
        self.assertIn('edit avg=0.500s', lines[-1])
        self.assertIn('write=0.100s', lines[-1])
        self.assertIn('retries=+1, backoffs=+1', lines[-1])
        reported.clear()
        pool.start_progress(0.01)
        try:
            self.assertTrue(reported.wait(2))
        finally:
            pool.finish()
        self.assertIsNone(pool.progress_thread)
        final_summary = next(i for i, line in enumerate(lines) if line.startswith('Concurrent results:'))
        self.assertFalse(any(line.startswith('Progress:') for line in lines[final_summary:]))

    def test_progress_and_throttle_options(self):
        from argparse import ArgumentParser
        from contextlib import redirect_stderr
        from io import StringIO
        from concurrent_edit import add_arguments, validate_arguments
        parser = ArgumentParser()
        parser.add_argument('--save', action='store_true')
        add_arguments(parser)
        for flag in ('--stats-interval', '--client-throttle'):
            with self.subTest(flag=flag):
                with self.assertRaisesRegex(ValueError, 'requires --jobs'):
                    validate_arguments(parser.parse_args([flag, '0']))
                for value in ('-1', 'nan', 'inf', 'not-a-number'):
                    with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                        parser.parse_args(['--jobs', '3', flag, value])
        args = parser.parse_args(['--jobs', '3', '--stats-interval', '15', '--client-throttle', '0'])
        validate_arguments(args)
        self.assertEqual(args.stats_interval, 15)
        self.assertEqual(args.client_throttle, 0)

    def test_api_operations(self):
        url = 'https://example.org/w/api.php'
        self.assertEqual(api_operation(('GET', url + '?action=query&prop=revisions%7Cinfo&titles=Secret'), {}),
                         'action=query, prop=info|revisions')
        self.assertEqual(api_operation(('POST', url), {'data': b'action=edit&text=secret&token=secret'}), 'action=edit')
        self.assertEqual(api_operation((), {'url': url, 'params': {'action': 'query', 'meta': ['tokens']}}),
                         'action=query, meta=tokens')
        self.assertEqual(api_operation(('GET', url), {}), 'unclassified')
        self.assertEqual(api_operation(('POST', url), {'data': 'action=bad%20value'}), 'action=unknown')
        self.assertEqual(api_operation(('POST', url), {'data': object()}), 'unclassified')

    def test_operation_metrics(self):
        from unittest.mock import Mock
        metrics = Metrics()
        sessions = Sessions(None, threading.Event(), metrics)
        session = Mock()
        sessions.local.session = session
        session.request.return_value.status_code = 200
        session.request.return_value.headers = {}
        session.request.return_value.json.return_value = {'edit': {'result': 'Success'}}
        sessions.request('POST', 'https://example.org/w/api.php', data='action=edit&token=secret')
        self.assertEqual(len(metrics.samples['HTTP request']), 1)
        self.assertEqual(metrics.samples['HTTP request'], metrics.samples['HTTP API action=edit'])
        session.request.side_effect = OSError('network failure')
        with self.assertRaises(StopRun):
            sessions.request('GET', 'https://example.org/w/api.php?action=query&prop=info')
        self.assertEqual(len(metrics.samples['HTTP request']), 2)
        self.assertEqual(len(metrics.samples['HTTP API action=query, prop=info']), 1)
        self.assertTrue(sessions.stopped.is_set())

    def test_explicit_rejection_retry(self):
        from unittest.mock import Mock
        sessions = Sessions(None, threading.Event(), Metrics())
        sessions.backoff = Mock()
        session = Mock()
        sessions.local.session = session
        rejected, ok = Mock(), Mock()
        for response in (rejected, ok):
            response.status_code = 200
            response.headers = {}
        rejected.json.return_value = {'error': {'code': 'maxlag'}}
        ok.json.return_value = {'edit': {'result': 'Success'}}
        session.request.side_effect = [rejected, ok]
        self.assertIs(sessions.request('POST', 'https://example.org/api.php', data='action=edit'), ok)
        sessions.backoff.defer.assert_called_once_with(5)
        self.assertEqual(session.request.call_count, 2)
        self.assertFalse(sessions.stopped.is_set())

    def test_ambiguous_http_not_retried(self):
        from unittest.mock import Mock
        sessions = Sessions(None, threading.Event())
        session = Mock()
        sessions.local.session = session
        session.request.return_value.status_code = 503
        session.request.return_value.headers = {'Retry-After': '5'}
        session.request.return_value.json.return_value = {}
        from concurrent_edit import AmbiguousEdit
        with self.assertRaises(AmbiguousEdit):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 1)
        self.assertFalse(sessions.stopped.is_set())

    def test_transport_recovery(self):
        from unittest.mock import Mock
        from requests.exceptions import ConnectTimeout, ReadTimeout
        from concurrent_edit import AmbiguousEdit
        for error, action, retries in [(ConnectTimeout, 'edit', True),
                                       (ReadTimeout, 'query', True),
                                       (ReadTimeout, 'paraminfo', True),
                                       (ReadTimeout, 'edit', False)]:
            sessions = Sessions(None, threading.Event())
            sessions.backoff = Mock()
            session = Mock()
            sessions.local.session = session
            ok = Mock(status_code=200, headers={})
            ok.json.return_value = {'edit': {'result': 'Success'}} if action == 'edit' else {}
            session.request.side_effect = [error('timeout'), ok]
            if retries:
                self.assertIs(sessions.request('POST', 'https://example.org/api.php', data='action='+action), ok)
                self.assertEqual(session.request.call_count, 2)
            else:
                with self.assertRaises(AmbiguousEdit):
                    sessions.request('POST', 'https://example.org/api.php', data='action='+action)
                self.assertEqual(session.request.call_count, 1)
            self.assertFalse(sessions.stopped.is_set())

    def test_reconcile(self):
        from concurrent_edit import reconcile_edit, DeferredRequest
        self.assertEqual(reconcile_edit(lambda: (2, 'new'), 'new', 1, 'old'), 'recovered-saved')
        self.assertEqual(reconcile_edit(lambda: (1, 'old'), 'new', 1, 'old'), 'uncertain')
        self.assertEqual(reconcile_edit(lambda: (2, 'other'), 'new', 1, 'old'), 'uncertain-conflict')
        def fail():
            raise DeferredRequest('timeout')
        self.assertEqual(reconcile_edit(fail, 'new', 1, 'old'), 'uncertain')

    def test_circuit_breaker(self):
        from unittest.mock import Mock
        from requests.exceptions import ConnectTimeout
        from concurrent_edit import DeferredRequest
        sessions = Sessions(None, threading.Event())
        sessions.backoff = Mock()
        session = Mock()
        sessions.local.session = session
        session.request.side_effect = ConnectTimeout('timeout')
        with self.assertRaises(DeferredRequest):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 3)
        with self.assertRaisesRegex(StopRun, 'circuit breaker'):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertTrue(sessions.stopped.is_set())

    def test_journal_resume(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'edits.jsonl'
            journal = Journal(path)
            journal.record('a', 'started')
            journal.record('a', 'saved')
            journal.record('b', 'started')
            journal.close()
            with self.assertRaises(ValueError):
                Journal(path, resume=True)
            journal = Journal(path, resume=True, reviewed=True)
            pool = Pool(1, threading.Event(), lambda _: None, journal=journal)
            pool.submit('a', lambda: self.fail('confirmed save repeated'))
            pool.submit('b', lambda: 'saved')
            pool.finish()
            self.assertEqual(pool.counts['resumed-saved'], 1)
            self.assertEqual(pool.counts['saved'], 1)
            journal.close()

    def test_resume_review_lists_latest_status_and_instructions(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'edits.jsonl'
            journal = Journal(path)
            journal.record('done', 'started')
            journal.record('done', 'saved')
            journal.record('усын', 'started')
            journal.record('усын', 'failed-or-uncertain', 'request not sent')
            journal.record('Wiktionary:Grease pit/2014/June', 'failed-or-uncertain')
            journal.record('without terminal status', 'started')
            journal.record('incomplete reconciliation', 'uncertain')
            journal.record('intervening edit', 'uncertain-conflict')
            journal.record('explicit rejection', 'rejected')
            journal.close()
            before = path.read_bytes()
            with self.assertRaises(ValueError) as cm:
                Journal(path, resume=True)
            message = str(cm.exception)
            self.assertIn('5 uncertain pages require review', message)
            self.assertIn('усын: failed-or-uncertain — request not sent', message)
            self.assertIn('Wiktionary:Grease pit/2014/June: failed-or-uncertain', message)
            self.assertIn('without terminal status: started', message)
            self.assertIn('incomplete reconciliation: uncertain', message)
            self.assertIn('intervening edit: uncertain-conflict', message)
            self.assertNotIn('done: ', message)
            self.assertNotIn('explicit rejection: ', message)
            self.assertIn('revision history/diffs', message)
            self.assertIn('--confirmed-saved', message)
            self.assertIn('--reviewed-uncertain', message)
            self.assertIn('did NOT save', message)
            self.assertEqual(path.read_bytes(), before)

    def test_resume_manually_confirmed_saves(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'edits.jsonl'
            journal = Journal(path)
            journal.record('saved before', 'saved')
            journal.record('усын', 'failed-or-uncertain')
            journal.record('retry me', 'uncertain')
            journal.record('not saved', 'rejected')
            journal.close()
            before = path.read_bytes()
            for title in ('typo', 'not saved'):
                with self.assertRaisesRegex(ValueError, 'exact journal title'):
                    Journal(path, resume=True, reviewed=True, confirmed_saved=['усын', title])
                self.assertEqual(path.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, 'requires --resume-edits and --reviewed-uncertain'):
                Journal(path, resume=True, confirmed_saved=['усын'])
            self.assertEqual(path.read_bytes(), before)
            journal = Journal(path, resume=True, reviewed=True, confirmed_saved=['усын', 'усын', 'saved before'])
            self.assertEqual(journal.saved, {'усын', 'saved before'})
            pool = Pool(1, threading.Event(), lambda _: None, journal=journal)
            pool.submit('усын', lambda: self.fail('manually confirmed save repeated'))
            pool.submit('saved before', lambda: self.fail('confirmed save repeated'))
            pool.submit('retry me', lambda: 'saved')
            pool.finish()
            self.assertEqual(pool.counts, {'resumed-saved': 2, 'saved': 1})
            journal.close()
            records = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
            confirmed = [r for r in records if r['title'] == 'усын' and r['status'] == 'recovered-saved']
            self.assertEqual(len(confirmed), 1)
            self.assertIn('Manually confirmed', confirmed[0]['detail'])
            before = path.read_bytes()
            # Repeating the same command does not add a duplicate confirmation.
            journal = Journal(path, resume=True, reviewed=True, confirmed_saved=['усын'])
            self.assertEqual(journal.saved, {'усын', 'saved before', 'retry me'})
            journal.close()
            self.assertEqual(path.read_bytes(), before)

    def test_resume_uses_latest_record_for_saved_set(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'edits.jsonl'
            journal = Journal(path)
            journal.record('a', 'saved')
            journal.record('a', 'uncertain')
            journal.close()
            journal = Journal(path, resume=True, reviewed=True)
            self.assertNotIn('a', journal.saved)
            journal.close()

    def test_confirmed_saved_cli_validation(self):
        from argparse import ArgumentParser
        from concurrent_edit import add_arguments, validate_arguments
        parser = ArgumentParser()
        parser.add_argument('--save', action='store_true')
        add_arguments(parser)
        base = ['--jobs', '2', '--save', '--edit-journal', 'ledger']
        for more in ([], ['--resume-edits']):
            with self.assertRaisesRegex(ValueError, '--confirmed-saved requires'):
                validate_arguments(parser.parse_args(base + more + ['--confirmed-saved', 'a']))
        args = parser.parse_args(base + ['--resume-edits', '--reviewed-uncertain',
                                          '--confirmed-saved', 'усын', '--confirmed-saved', 'Title with spaces'])
        validate_arguments(args)
        self.assertEqual(args.confirmed_saved, ['усын', 'Title with spaces'])
        # Standalone parsers may omit --preload.
        args = parser.parse_args(['--jobs', '2', '--edit-preload', '10'])
        validate_arguments(args)
        self.assertIsNone(args.preload)
        self.assertIsNone(args.confirmed_saved)

    def test_backoff_cancel(self):
        stopped = threading.Event()
        backoff = Backoff(stopped)
        backoff.defer(30)
        stopped.set()
        with self.assertRaises(StopRun):
            backoff.wait()
        self.assertEqual(retry_delay('12', 0), 12)

    def test_overlap(self):
        barrier = threading.Barrier(2, timeout=3)
        pool = Pool(2, threading.Event(), lambda _: None)
        def work():
            barrier.wait()
            return 'saved'
        pool.submit('a', work)
        pool.submit('b', work)
        pool.finish()
        self.assertEqual(pool.counts['saved'], 2)

    def test_slow_first_page_does_not_block_queue_or_preload(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from concurrent_edit import local
        metrics = Metrics()
        pool = Pool(2, threading.Event(), lambda _: None, metrics)
        slow_started = threading.Event()
        release_slow = threading.Event()
        fast_finished = threading.Event()
        def slow():
            slow_started.set()
            if not release_slow.wait(5):
                raise AssertionError('head-of-line stall')
            local.out.write('slow\n')
            return 'saved'
        def fast():
            local.out.write('fast\n')
            fast_finished.set()
            return 'saved'
        out = StringIO()
        with redirect_stdout(out):
            try:
                pool.submit('slow', slow)
                self.assertTrue(slow_started.wait(3))
                # More pages than the bounded submission queue can hold.
                # Sustained progress requires reaping something other than slow.
                for i in range(8):
                    pool.submit(f'fast-{i}', fast)
                    self.assertLessEqual(len(pool.pending), pool.limit)
                self.assertTrue(fast_finished.wait(3))
                with pool.preloading(10):
                    self.assertFalse(release_slow.is_set())
                    self.assertNotIn('slow', out.getvalue())
                    self.assertIn('fast', out.getvalue())
                    pool.submit('next-batch', fast)
                self.assertFalse(release_slow.is_set())
            finally:
                release_slow.set()
                pool.finish()
        self.assertEqual(pool.counts['saved'], 10)
        self.assertEqual(len(metrics.samples['page worker']), 10)
        self.assertEqual(len(metrics.samples['page queue']), 10)
        self.assertEqual(len(metrics.samples['preload batch']), 1)

    def test_shared_http_limit_includes_producer(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import Mock
        jobs = 3
        metrics = Metrics()
        sessions = Sessions(None, threading.Event(), metrics, max_requests=jobs)
        entered = [threading.Event() for _ in range(jobs + 1)]
        release = [threading.Event() for _ in entered]
        producer_attempted = threading.Event()
        lock = threading.Lock()
        active = peak = 0
        def request(i):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            entered[i].set()
            try:
                if not release[i].wait(5):
                    raise AssertionError('HTTP gate test stalled')
                response = Mock(status_code=200, headers={})
                response.json.return_value = {} if i == jobs else {'edit': {'result': 'Success'}}
                return response
            finally:
                with lock:
                    active -= 1
        def send(i):
            sessions.local.session = Mock()
            sessions.local.session.request.side_effect = lambda *a, **kw: request(i)
            if i == jobs:
                producer_attempted.set()
                return sessions.request('GET', 'https://example.org/api.php?action=query')
            return sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        with ThreadPoolExecutor(max_workers=jobs + 1) as executor:
            try:
                futures = [executor.submit(send, i) for i in range(jobs)]
                for event in entered[:jobs]:
                    self.assertTrue(event.wait(3))
                futures.append(executor.submit(send, jobs))
                self.assertTrue(producer_attempted.wait(3))
                self.assertFalse(entered[jobs].wait(0.1), 'producer exceeded HTTP slot limit')
                release[0].set()
                self.assertTrue(entered[jobs].wait(3))
                self.assertEqual(peak, jobs)
            finally:
                for event in release:
                    event.set()
            for future in futures:
                future.result(timeout=3)
        self.assertEqual(len(metrics.samples['HTTP request']), jobs + 1)
        self.assertEqual(len(metrics.samples['HTTP slot wait']), jobs + 1)

    def test_fatal_response_stops_waiting_request(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import Mock
        from concurrent_edit import NotSent
        sessions = Sessions(None, threading.Event(), max_requests=1)
        entered = threading.Event()
        release = threading.Event()
        second_attempted = threading.Event()
        second_sent = threading.Event()
        def first():
            entered.set()
            if not release.wait(5):
                raise AssertionError('HTTP gate test stalled')
            response = Mock(status_code=200, headers={})
            response.json.return_value = {'error': {'code': 'assertuserfailed'}}
            return response
        def send(fn, attempted=None):
            sessions.local.session = Mock()
            sessions.local.session.request.side_effect = lambda *a, **kw: fn()
            if attempted:
                attempted.set()
            return sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        with ThreadPoolExecutor(max_workers=2) as executor:
            try:
                a = executor.submit(send, first)
                self.assertTrue(entered.wait(3))
                b = executor.submit(send, second_sent.set, second_attempted)
                self.assertTrue(second_attempted.wait(3))
                self.assertFalse(second_sent.wait(0.1))
            finally:
                release.set()
            with self.assertRaisesRegex(StopRun, 'assertuserfailed'):
                a.result(timeout=3)
            with self.assertRaises(NotSent):
                b.result(timeout=3)
        self.assertFalse(second_sent.is_set())

    def test_completed_failure_not_hidden_by_slow_page(self):
        pool = Pool(2, threading.Event(), lambda _: None)
        started = threading.Event()
        release = threading.Event()
        def slow():
            started.set()
            if not release.wait(5):
                raise AssertionError('failure hidden by slow first page')
            return 'saved'
        def fail():
            raise StopRun('fatal later page')
        try:
            pool.submit('slow', slow)
            self.assertTrue(started.wait(3))
            pool.submit('fail', fail)
            with self.assertRaisesRegex(StopRun, 'fatal later page'):
                pool.collect()
            self.assertFalse(release.is_set())
            self.assertTrue(pool.stopped.is_set())
        finally:
            release.set()
            pool.finish(abort=True)
        self.assertEqual(pool.counts['failed'], 1)
        self.assertEqual(pool.counts['saved'], 1)

    def test_preload_not_started_after_stop(self):
        from concurrent_edit import NotSent
        pool = Pool(2, threading.Event(), lambda _: None)
        pool.stopped.set()
        try:
            with self.assertRaises(NotSent):
                with pool.preloading(10):
                    self.fail('Preload started after stop')
        finally:
            pool.finish(abort=True)

    def test_paraminfo_warmup(self):
        from concurrent_edit import warmup_paraminfo
        from unittest.mock import Mock
        site = Mock()
        warmup_paraminfo(site, True)
        modules, = site._paraminfo.fetch.call_args.args
        self.assertEqual(modules, {'edit', 'query+info', 'query+revisions',
                                   'query+templates', 'query+categoryinfo', 'query+imageinfo'})
        warmup_paraminfo(site, False)
        self.assertNotIn('edit', site._paraminfo.fetch.call_args.args[0])

    def test_duplicate(self):
        pool = Pool(2, threading.Event(), lambda _: None)
        pool.submit('a', lambda: 'saved')
        with self.assertRaises(ValueError):
            pool.submit('a', lambda: 'saved')
        pool.finish()

    def test_failure(self):
        stopped = threading.Event()
        pool = Pool(2, stopped, lambda _: None)
        def fail():
            raise StopRun('test')
        pool.submit('a', fail)
        with self.assertRaises(StopRun):
            pool.finish()
        self.assertTrue(stopped.is_set())
        with self.assertRaises(StopRun):
            Sessions(None, stopped).request('GET', 'unused')


    def test_callback_guard(self):
        from unittest.mock import Mock
        from concurrent_edit import processing_callback
        for action in ('edit', 'delete', 'move', 'protect', 'login', 'unclassified'):
            sessions = Sessions(None, threading.Event())
            session = Mock()
            sessions.local.session = session
            with processing_callback(), self.assertRaises(StopRun):
                sessions.request('POST', 'https://example.org/api.php',
                                 data='' if action == 'unclassified' else 'action=' + action)
            session.request.assert_not_called()
            self.assertTrue(sessions.stopped.is_set())
        sessions = Sessions(None, threading.Event())
        session = Mock()
        sessions.local.session = session
        session.request.return_value.status_code = 200
        session.request.return_value.headers = {}
        session.request.return_value.json.return_value = {}
        with processing_callback():
            sessions.request('GET', 'https://example.org/api.php?action=query')
        session.request.return_value.json.return_value = {'edit': {'result': 'Success'}}
        sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 2)

    def test_serial_journal_and_output(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from concurrent_edit import local
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as out:
            path = Path(directory) / 'journal.jsonl'
            journal = Journal(path)
            pool = Pool(2, threading.Event(), lambda _: None, journal=journal)
            def prepare():
                self.assertIs(threading.current_thread(), threading.main_thread())
                local.out.write('preparing\n')
                self.assertEqual(path.read_text(), '')
                def save():
                    self.assertIsNot(threading.current_thread(), threading.main_thread())
                    self.assertIn('"started"', path.read_text())
                    local.out.write('saving\n')
                    return 'saved'
                return save
            try:
                pool.submit_serial('a', prepare)
                pool.submit_serial('b', lambda: 'unchanged-or-skipped')
                pool.finish()
            finally:
                journal.close()
            records = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([r['status'] for r in records if r['title'] == 'a'], ['started', 'saved'])
            self.assertEqual([r['status'] for r in records if r['title'] == 'b'], ['unchanged-or-skipped'])
            self.assertEqual(out.getvalue(), 'preparing\nsaving\n')
            self.assertEqual(pool.counts, {'saved': 1, 'unchanged-or-skipped': 1})

    def test_serial_deferred_preparation_stops(self):
        from concurrent_edit import DeferredRequest
        pool = Pool(2, threading.Event(), lambda _: None)
        def prepare():
            raise DeferredRequest('read failed')
        try:
            with self.assertRaises(DeferredRequest):
                pool.submit_serial('a', prepare)
            self.assertTrue(pool.stopped.is_set())
            self.assertEqual(pool.counts, {'deferred': 1})
        finally:
            pool.finish(abort=True)


    def mock_response(self, data, status=200, headers=None):
        from unittest.mock import Mock
        response = Mock(status_code=status, headers=headers or {})
        if isinstance(data, Exception):
            response.json.side_effect = data
        else:
            response.json.return_value = data
        return response

    def mock_session(self, *responses, **kwargs):
        from unittest.mock import Mock
        sessions = Sessions(None, threading.Event(), **kwargs)
        sessions.backoff = Mock()
        session = Mock()
        session.request.side_effect = responses
        sessions.local.session = session
        return sessions, session

    def test_warning_retry_same_protected_edit(self):
        from concurrent_edit import PageRejected
        from contextlib import redirect_stderr
        from io import StringIO
        warning = self.mock_response({'error': {'code': 'abusefilter-warning',
            'info': 'unbalanced template tagging', 'abusefilter': {'id': '42'}}})
        ok = self.mock_response({'edit': {'result': 'Success', 'newrevid': 2}})
        payload = 'action=edit&title=X&text=updated&baserevid=1&basetimestamp=old&nocreate=1&assertuser=Bot&assert=user'
        for responses, retry, expected_count, saved in [
            ([warning, ok], True, 2, True),
            ([warning, warning], True, 2, False),
            ([warning], False, 1, False),
        ]:
            with self.subTest(retry=retry, saved=saved), redirect_stderr(StringIO()) as err:
                sessions, session = self.mock_session(*responses, retry_abusefilter_warnings=retry)
                if saved:
                    self.assertIs(sessions.request('POST', 'https://example.org/api.php', data=payload), ok)
                else:
                    with self.assertRaisesRegex(PageRejected, r'abusefilter-warning \(filter 42\)'):
                        sessions.request('POST', 'https://example.org/api.php', data=payload)
                self.assertEqual(session.request.call_count, expected_count)
                self.assertTrue(all(call == session.request.call_args_list[0]
                                    for call in session.request.call_args_list))
                self.assertEqual('retrying the identical protected edit once' in err.getvalue(), retry)
                self.assertFalse(sessions.stopped.is_set())

    def test_warning_retry_is_reported_with_final_page_outcome(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from types import SimpleNamespace
        warning = self.mock_response({'error': {'code': 'abusefilter-warning',
            'abusefilter': {'id': '47'}}})
        ok = self.mock_response({'edit': {'result': 'Success', 'newrevid': 2}})
        for response, status in ((ok, 'saved'), (warning, 'rejected')):
            with self.subTest(status=status), redirect_stderr(StringIO()):
                metrics = Metrics()
                sessions, session = self.mock_session(warning, response, metrics=metrics)
                # One worker, with the fake HTTP session exposed to it.
                sessions.local = SimpleNamespace(session=session)
                reports = []
                pool = Pool(1, sessions.stopped, reports.append, metrics)
                def edit():
                    sessions.request('POST', 'https://example.org/api.php', data='action=edit')
                    return 'saved'
                pool.submit('Wiktionary:Grease pit/2014/June', edit)
                pool.finish()
                self.assertEqual(pool.counts, {status: 1})
                self.assertEqual(metrics.retry_attempts, {('action=edit', 'abusefilter-warning'): 1})
                expected = 1 if status == 'saved' else 0
                self.assertTrue(any(f'action=edit, abusefilter-warning: attempts=1, requests recovered={expected}'
                                    in x for x in reports))
                self.assertTrue(any(f'Wiktionary:Grease pit/2014/June — abusefilter-warning (filter 47), {status} after retry'
                                    in x for x in reports))
                self.assertEqual(metrics.backoff_counts, {})

    def test_retry_summary_mixed_reasons_and_ambiguous_backoff(self):
        from requests.exceptions import ConnectTimeout
        from concurrent_edit import AmbiguousEdit
        metrics = Metrics()
        maxlag = self.mock_response({'error': {'code': 'maxlag'}}, headers={'Retry-After': '7'})
        ok = self.mock_response({'query': {}})
        sessions, session = self.mock_session(ConnectTimeout('timeout'), maxlag, ok, metrics=metrics)
        self.assertIs(sessions.request('GET', 'https://example.org/api.php?action=query'), ok)
        self.assertEqual(session.request.call_count, 3)
        self.assertEqual(metrics.retry_attempts, {('action=query', 'ConnectTimeout'): 1,
                                                  ('action=query', 'maxlag'): 1})
        self.assertEqual(metrics.retry_recoveries, metrics.retry_attempts)
        # A cooldown caused by an ambiguous write is NOT an HTTP retry.
        bad = self.mock_response(ValueError('not json'), 502)
        sessions, session = self.mock_session(bad, metrics=metrics)
        with self.assertRaises(AmbiguousEdit):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 1)
        self.assertEqual(metrics.backoff_counts, {'ConnectTimeout': 1, 'maxlag': 1, 'HTTP 502': 1})
        self.assertEqual(metrics.samples['backoff requested'], [5, 7, 10])
        self.assertNotIn(('action=edit', 'HTTP 502'), metrics.retry_attempts)
        reports = []
        metrics.report_retries(reports.append)
        self.assertTrue(any('action=query, maxlag: attempts=1, requests recovered=1' in x for x in reports))
        self.assertTrue(any('HTTP 502: 1' in x for x in reports))

    def test_retry_summary_exhausted_retries_and_distinct_request_counts(self):
        from concurrent_edit import DeferredRequest
        metrics = Metrics()
        bad = self.mock_response(ValueError('not json'), 503)
        ok = self.mock_response({'query': {}})
        sessions, session = self.mock_session(bad, bad, ok, metrics=metrics)
        self.assertIs(sessions.request('GET', 'https://example.org/api.php?action=query'), ok)
        sessions, session = self.mock_session(bad, bad, bad, metrics=metrics)
        with self.assertRaises(DeferredRequest):
            sessions.request('GET', 'https://example.org/api.php?action=query')
        self.assertEqual(metrics.retry_attempts, {('action=query', 'HTTP 503'): 4})
        self.assertEqual(metrics.retry_recoveries, {('action=query', 'HTTP 503'): 1})
        self.assertEqual(metrics.backoff_counts, {'HTTP 503': 4})

    def test_retry_cancelled_prior_to_transmission_is_not_counted(self):
        from concurrent_edit import NotSent
        from unittest.mock import Mock
        metrics = Metrics()
        warning = self.mock_response({'error': {'code': 'abusefilter-warning'}})
        sessions, session = self.mock_session(warning, metrics=metrics)
        sessions.warning_retry_message = Mock(side_effect=lambda _: sessions.stopped.set())
        with self.assertRaises(NotSent):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 1)
        self.assertEqual(metrics.retry_attempts, {})
        self.assertEqual(metrics.retry_recoveries, {})

    def test_hard_rejections_and_conflicts_are_page_local(self):
        from concurrent_edit import PageRejected
        for code in ('abusefilter-disallowed', 'protectedpage', 'protectedtitle', 'cascadeprotected',
                     'spamblacklist', 'titleblacklist-forbidden', 'contenttoobig',
                     'editconflict', 'pagedeleted', 'articleexists', 'missingtitle'):
            with self.subTest(code=code):
                sessions, session = self.mock_session(self.mock_response({'error': {'code': code}}))
                with self.assertRaises(PageRejected) as cm:
                    sessions.request('POST', 'https://example.org/api.php', data='action=edit')
                self.assertEqual(cm.exception.status, 'conflict' if code in {
                    'editconflict', 'pagedeleted', 'articleexists', 'missingtitle'} else 'rejected')
                self.assertEqual(cm.exception.detail, code)
                self.assertEqual(session.request.call_count, 1)
                self.assertFalse(sessions.stopped.is_set())

    def test_nested_edit_failure_and_captcha(self):
        from concurrent_edit import PageRejected
        sessions, session = self.mock_session(self.mock_response({'edit': {
            'result': 'Failure', 'spamblacklist': 'x'}}))
        with self.assertRaisesRegex(PageRejected, 'spamblacklist'):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertFalse(sessions.stopped.is_set())
        sessions, session = self.mock_session(self.mock_response({'edit': {
            'result': 'Failure', 'captcha': {'id': '1'}}}))
        with self.assertRaisesRegex(StopRun, 'CAPTCHA'):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertTrue(sessions.stopped.is_set())
        self.assertEqual(session.request.call_count, 1)

    def test_read_retry_after_transient_http(self):
        from concurrent_edit import DeferredRequest
        bad = self.mock_response(ValueError('not json'), 503, {'Retry-After': '7'})
        ok = self.mock_response({'query': {}})
        sessions, session = self.mock_session(bad, bad, ok)
        self.assertIs(sessions.request('GET', 'https://example.org/api.php?action=query'), ok)
        self.assertEqual(session.request.call_count, 3)
        self.assertEqual([c.args[0] for c in sessions.backoff.defer.call_args_list], [7, 10])
        self.assertFalse(sessions.stopped.is_set())
        sessions, session = self.mock_session(bad, bad, bad)
        with self.assertRaises(DeferredRequest):
            sessions.request('GET', 'https://example.org/api.php?action=query')
        self.assertEqual(session.request.call_count, 3)
        self.assertFalse(sessions.stopped.is_set())

    def test_ambiguous_edit_response_never_retried(self):
        from concurrent_edit import AmbiguousEdit
        for response in (self.mock_response(ValueError('not json')),
                         self.mock_response(ValueError('not json'), 502),
                         self.mock_response({}, 503, {'Retry-After': '20'}),
                         self.mock_response({}),
                         self.mock_response({'error': {'code': 'internal_api_error_DBQueryTimeoutError'}})):
            sessions, session = self.mock_session(response)
            with self.assertRaises(AmbiguousEdit):
                sessions.request('POST', 'https://example.org/api.php', data='action=edit')
            self.assertEqual(session.request.call_count, 1)
            self.assertFalse(sessions.stopped.is_set())
            self.assertTrue(sessions.backoff.defer.called)

    def test_readonly_retry_and_persistent_global_rejection(self):
        for code in ('readonly', 'maxlag', 'ratelimited'):
            bad = self.mock_response({'error': {'code': code}})
            ok = self.mock_response({'edit': {'result': 'Success'}})
            sessions, session = self.mock_session(bad, ok)
            self.assertIs(sessions.request('POST', 'https://example.org/api.php', data='action=edit'), ok)
            sessions, session = self.mock_session(*([bad] * 5))
            with self.assertRaisesRegex(StopRun, 'retries exhausted'):
                sessions.request('POST', 'https://example.org/api.php', data='action=edit')
            self.assertTrue(sessions.stopped.is_set())
            self.assertEqual(session.request.call_count, 5)

    def test_page_failure_summary_and_journal(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from concurrent_edit import PageRejected, PageOutcome, DeferredRequest
        from contextlib import redirect_stderr
        from io import StringIO
        with TemporaryDirectory() as directory, redirect_stderr(StringIO()):
            path = Path(directory) / 'edits.jsonl'
            journal = Journal(path)
            reports = []
            pool = Pool(2, threading.Event(), reports.append, journal=journal)
            def rejected():
                raise PageRejected('abusefilter-disallowed', filter_id='42')
            def deferred():
                raise DeferredRequest('action=edit: ConnectTimeout; retries exhausted')
            pool.submit('a', rejected)
            pool.submit('b', lambda: 'saved')
            pool.submit('c', deferred)
            pool.submit('d', lambda: PageOutcome('uncertain', 'HTTP 502'))
            pool.submit('e', lambda: 'saved')
            pool.finish()
            journal.close()
            self.assertEqual(pool.counts, {'rejected': 1, 'saved': 2, 'deferred': 1, 'uncertain': 1})
            self.assertFalse(pool.stopped.is_set())
            self.assertTrue(any('PAGES NEEDING ATTENTION (3)' in x for x in reports))
            self.assertTrue(any('rejected: a' in x and 'filter 42' in x for x in reports))
            self.assertTrue(any('deferred: c' in x for x in reports))
            self.assertTrue(any('uncertain: d' in x for x in reports))
            records = {r['title']: r for r in map(json.loads, path.read_text().splitlines())}
            self.assertEqual(records['a']['status'], 'rejected')
            self.assertEqual(records['a']['detail'], 'abusefilter-disallowed (filter 42)')
            self.assertEqual(records['d']['status'], 'uncertain')
            # A definite rejection does not require uncertain-outcome review.
            # This run also contains an uncertain outcome, so resume must refuse.
            with self.assertRaises(ValueError):
                Journal(path, resume=True)
            journal = Journal(path, resume=True, reviewed=True)
            self.assertEqual(journal.saved, {'b', 'e'})
            journal.close()

    def test_stop_on_page_failure(self):
        from concurrent_edit import PageRejected
        from contextlib import redirect_stderr
        from io import StringIO
        pool = Pool(1, threading.Event(), lambda _: None, stop_on_page_failure=True)
        def rejected():
            raise PageRejected('protectedpage')
        with redirect_stderr(StringIO()):
            pool.submit('a', rejected)
            with self.assertRaisesRegex(StopRun, 'stop-on-page-failure'):
                pool.finish()
        self.assertTrue(pool.stopped.is_set())
        self.assertEqual(pool.counts, {'rejected': 1})


if __name__ == '__main__':
    unittest.main()
