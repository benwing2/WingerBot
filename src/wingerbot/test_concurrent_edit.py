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
        session.request.return_value.json.return_value = {}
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
        with self.assertRaises(StopRun):
            sessions.request('POST', 'https://example.org/api.php', data='action=edit')
        self.assertEqual(session.request.call_count, 1)

    def test_transport_recovery(self):
        from unittest.mock import Mock
        from requests.exceptions import ConnectTimeout, ReadTimeout
        from concurrent_edit import AmbiguousEdit
        for error, action, retries in [(ConnectTimeout, 'edit', True),
                                       (ReadTimeout, 'query', True),
                                       (ReadTimeout, 'edit', False)]:
            sessions = Sessions(None, threading.Event())
            sessions.backoff = Mock()
            session = Mock()
            sessions.local.session = session
            ok = Mock(status_code=200, headers={})
            ok.json.return_value = {}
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


if __name__ == '__main__':
    unittest.main()
