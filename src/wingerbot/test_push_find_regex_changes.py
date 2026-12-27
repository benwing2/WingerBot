"""Offline integration tests for the real blib and push_find_regex_changes paths.

Use in-memory wiki pages and stand-ins for the two external packages so
importing blib cannot log in or contact a wiki.
"""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, current_thread, main_thread
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
import importlib
import re
import sys
import unittest


class NoPageError(Exception):
    pass


class EditConflictError(Exception):
    pass


class FakeSite:
    def __init__(self, texts):
        self.revisions = {title: (1, text) for title, text in texts.items()}
        self.preloads = []
        self.saves = []
        self.conflict_after_preload = None
        self.lock = Lock()

    def username(self):
        return 'TestBot'

    def preloadpages(self, pages, *, groupsize, templates):
        pages = list(pages)
        self.preloads.append((tuple(p.title() for p in pages), groupsize, templates))
        # Yield in reverse order to verify that the caller restores input order.
        for page in reversed(pages):
            page.load()
            yield page
        if self.conflict_after_preload:
            title = self.conflict_after_preload
            if title in {p.title() for p in pages}:
                self.revisions[title] = (2, 'intervening revision')
                self.conflict_after_preload = None


class FakePage:
    def __init__(self, site, title):
        self.site = site
        self._title = title.replace('_', ' ')
        self._link = SimpleNamespace(_text=title)
        self.loaded = False

    def title(self):
        return self._title

    def load(self):
        self.snapshot = self.site.revisions.get(self._title)
        self.loaded = True

    def get(self, get_redirect=False):
        if not self.loaded:
            self.load()
        if self.snapshot is None:
            raise NoPageError(self._title)
        return self.snapshot[1]

    @property
    def text(self):
        if hasattr(self, 'new_text'):
            return self.new_text
        try:
            return self.get()
        except NoPageError:
            return ''

    @text.setter
    def text(self, text):
        # Pywikibot 11.10.0 checks bot exclusion even on an assignment.
        self.botMayEdit()
        self.new_text = text

    def exists(self):
        if not self.loaded:
            self.load()
        return self.snapshot is not None

    @property
    def latest_revision_id(self):
        return self.snapshot[0]

    @property
    def latest_revision(self):
        return SimpleNamespace(timestamp=f'time-{self.latest_revision_id}')

    def botMayEdit(self):
        return True

    def save(self, **kwargs):
        with self.site.lock:
            current = self.site.revisions.get(self._title)
            if kwargs.get('nocreate') and (
                not current or kwargs['baserevid'] != current[0]
                or kwargs['basetimestamp'] != f'time-{current[0]}'
            ):
                raise EditConflictError(self._title)
            if kwargs.get('createonly') and current is not None:
                raise EditConflictError(self._title)
            self.site.saves.append((self._title, self.text, kwargs))
            self.site.revisions[self._title] = ((current[0] + 1) if current else 1, self.text)


class SimpleTemplate:
    """Test-only stand-in for flat templates if mwparserfromhell is absent."""
    def __init__(self, contents):
        fields = contents.split('|')
        self.name = fields[0]
        self.params = []
        positional = 0
        for field in fields[1:]:
            if '=' in field:
                name, value = field.split('=', 1)
                showkey = True
            else:
                positional += 1
                name, value, showkey = str(positional), field, False
            self.params.append(SimpleNamespace(name=name, value=value, showkey=showkey))

    def has(self, name):
        return any(str(p.name).strip() == name for p in self.params)

    def get(self, name):
        return next(p for p in self.params if str(p.name).strip() == name)

    def remove(self, name):
        self.params = [p for p in self.params if str(p.name).strip() != name]

    def add(self, name, value, before=None, after=None, **kwargs):
        if self.has(name):
            self.get(name).value = value
            return
        p = SimpleNamespace(name=name, value=value, showkey=True)
        if before is not None:
            self.params.insert(self.params.index(self.get(before)), p)
        elif after is not None:
            self.params.insert(self.params.index(self.get(after)) + 1, p)
        else:
            self.params.append(p)

    def __str__(self):
        return '{{' + self.name + ''.join('|' + ((str(p.name) + '=') if p.showkey else '') +
            str(p.value) for p in self.params) + '}}'


class SimpleWikicode:
    def __init__(self, text):
        self.parts = []
        last = 0
        for m in re.finditer(r'\{\{([^{}]*)\}\}', text):
            self.parts.extend([text[last:m.start()], SimpleTemplate(m.group(1))])
            last = m.end()
        self.parts.append(text[last:])

    def filter_templates(self):
        return [part for part in self.parts if isinstance(part, SimpleTemplate)]

    def __str__(self):
        return ''.join(map(str, self.parts))


class PushFindRegexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Isolate the test package, even if an installed wingerbot has already
        # been imported by other tests.
        package = ModuleType('wingerbot')
        package.__path__ = [str(Path(__file__).resolve().parent)]
        pywikibot = ModuleType('pywikibot')
        pywikibot.Site = lambda: FakeSite({})
        pywikibot.Page = pywikibot.Category = FakePage
        pywikibot.output = lambda _: None
        pywikibot.exceptions = SimpleNamespace(NoPageError=NoPageError, EditConflictError=EditConflictError)
        comms = ModuleType('pywikibot.comms')
        http = ModuleType('pywikibot.comms.http')
        http.session = SimpleNamespace(request=lambda *args, **kwargs: object())
        comms.http = http
        modules = {'wingerbot': package, 'pywikibot': pywikibot,
                   'pywikibot.comms': comms, 'pywikibot.comms.http': http}
        try:
            importlib.import_module('mwparserfromhell')
            cls.real_wikitext_parser = True
        except ImportError:
            cls.real_wikitext_parser = False
            for name in ('mwparserfromhell', 'mwparserfromhell.nodes',
                         'mwparserfromhell.nodes.extras', 'mwparserfromhell.wikicode'):
                modules[name] = ModuleType(name)
            for name, attr in (('mwparserfromhell.nodes', 'Template'),
                               ('mwparserfromhell.nodes.extras', 'Parameter'),
                               ('mwparserfromhell.wikicode', 'Wikicode')):
                setattr(modules[name], attr, type(attr, (), {}))
        # Restoring sys.modules after this class leaves other test suites alone.
        patcher = patch.dict(sys.modules, modules)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        for name in ('wingerbot.blib', 'wingerbot.concurrent_edit', 'wingerbot.push_find_regex_changes'):
            sys.modules.pop(name, None)
        cls.blib = importlib.import_module('wingerbot.blib')
        cls.push = importlib.import_module('wingerbot.push_find_regex_changes')

    def run_push(self, orig, repl, texts, *flags, conflict=None, journal=None):
        def write_blocks(path, records):
            with path.open('w', encoding='utf-8') as f:
                for index, title, text in records:
                    f.write(f'Page {index} {title}: -------- begin text --------\n')
                    if text:
                        f.write(text.rstrip('\n') + '\n')
                    f.write('-------- end text --------\n')

        site = FakeSite(texts)
        site.conflict_after_preload = conflict
        concurrent = self.blib.concurrent_edit
        pools = []

        @contextmanager
        def editing(args, site, report):
            concurrent.validate_arguments(args)
            if args.jobs is None:
                yield None
                return
            pool = concurrent.Pool(args.jobs, Event(), report, journal=journal)
            pools.append(pool)
            try:
                yield pool
            except BaseException:
                pool.finish(abort=True)
                raise
            else:
                pool.finish()

        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            origfile, replfile = Path(directory) / 'original', Path(directory) / 'replacement'
            write_blocks(origfile, orig)
            write_blocks(replfile, repl)
            with patch.object(self.blib, 'site', site), patch.object(concurrent, 'editing', editing):
                self.push.main(['--origfile', str(origfile), '--direcfile', str(replfile),
                                '--comment', 'test', *flags])
        return site, pools, out.getvalue(), err.getvalue()

    @contextmanager
    def resume_journal(self, records):
        concurrent = self.blib.concurrent_edit
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'edits.jsonl'
            journal = concurrent.Journal(path)
            for title, status in records:
                journal.record(title, status)
            journal.close()
            journal = concurrent.Journal(path, resume=True, reviewed=True)
            try:
                yield journal
            finally:
                journal.close()

    def test_directive_resume_prefilters_confirmed_before_preload(self):
        orig = [(10, 'outside', 'old'), (20, 'already_saved', 'old'),
                (30, 'retry', 'old'), (40, 'recovered', 'old'),
                (50, 'yet to save', 'old'), (60, 'already done', 'old')]
        repl = [(i, title, 'new') for i, title, _ in orig]
        records = [('outside', 'saved'), ('already saved', 'saved'),
                   ('recovered', 'recovered-saved'), ('already done', 'saved'),
                   ('retry', 'failed-or-uncertain')]
        with self.resume_journal(records) as journal:
            site, pools, out, _ = self.run_push(
                orig, repl, {title.replace('_', ' '): 'old' for _, title, _ in orig},
                '--jobs', '2', '--edit-preload', '2', '--save', '20', '60', journal=journal)
        # Use canonical titles from Page.title(), preserve original indices,
        # and request only unfinished pages, packed into one batch.
        self.assertEqual(site.preloads, [(('retry', 'yet to save'), 2, True)])
        self.assertCountEqual([x[:2] for x in site.saves], [('retry', 'new'), ('yet to save', 'new')])
        self.assertEqual(pools[0].counts, {'saved': 2, 'resumed-saved': 3})
        self.assertIn('Page 30 retry:', out)
        self.assertIn('Page 50 yet to save:', out)
        self.assertNotIn('Page 20 already', out)
        self.assertEqual(site.revisions['already saved'], (1, 'old'))

    def test_directive_preload_embedded_range_and_conflict_check(self):
        orig = [(5, 'outside', 'x'), (13, 'one', 'old'), (18, 'unchanged', 'same'),
                (24, 'stale', 'old'), (30, 'also outside', 'x')]
        repl = [(5, 'outside', 'y'), (13, 'one', 'new'), (18, 'unchanged', 'same'),
                (24, 'stale', 'new'), (30, 'also outside', 'y')]
        site, pools, out, _ = self.run_push(
            orig, repl, {'outside': 'x', 'one': 'old', 'unchanged': 'same', 'stale': 'someone else',
                         'also outside': 'x'},
            '--jobs', '3', '--edit-preload', '2', '--save', '13', '24')
        self.assertEqual(site.preloads, [(('one', 'stale'), 2, True)])
        self.assertEqual([x[:2] for x in site.saves], [('one', 'new')])
        self.assertEqual(site.saves[0][2]['baserevid'], 1)
        self.assertEqual(site.saves[0][2]['basetimestamp'], 'time-1')
        self.assertTrue(site.saves[0][2]['nocreate'])
        self.assertEqual(pools[0].counts, {'saved': 1, 'unchanged-or-skipped': 1})
        self.assertIn('Page 13 one:', out)
        self.assertIn('Page 18 unchanged:', out)
        self.assertIn('Page 24 stale:', out)

    def test_directive_preload_ordinal_range(self):
        orig = [(10, 'a', 'old'), (20, 'b', 'old'), (30, 'c', 'old')]
        repl = [(10, 'a', 'new-a'), (20, 'b', 'new-b'), (30, 'c', 'new-c')]
        site, pools, out, _ = self.run_push(
            orig, repl, {'a': 'old', 'b': 'old', 'c': 'old'},
            '--jobs', '1', '--edit-preload', '1', '--ignore-embedded-page-indices', '--save', '2', '3')
        self.assertEqual(site.preloads, [(('b',), 1, True), (('c',), 1, True)])
        self.assertEqual([x[:2] for x in site.saves], [('b', 'new-b'), ('c', 'new-c')])
        self.assertIn('Page 2 b:', out)
        self.assertIn('Page 3 c:', out)

    def test_revision_changed_after_preload(self):
        site, pools, _, _ = self.run_push(
            [(1, 'a', 'old')], [(1, 'a', 'new')], {'a': 'old'},
            '--jobs', '1', '--edit-preload', '10', '--save', conflict='a')
        self.assertEqual(site.saves, [])
        self.assertEqual(site.revisions['a'], (2, 'intervening revision'))
        self.assertEqual(pools[0].counts, {'conflict': 1})

    def test_explicit_page_list_existence_and_creation_protection(self):
        # The explicit-list path constructs a second ProcessPageParams for
        # the callback. It must retain the fetched revision's existence flag.
        site, pools, _, err = self.run_push(
            [(1, 'deleted', 'old')], [(1, 'deleted', 'new'), (2, 'existing', 'new'),
                                     (3, 'newpage', 'new')],
            {'existing': 'existing text'},
            '--pages', 'deleted,existing,newpage', '--allow-page-creation',
            '--jobs', '2', '--edit-preload', '10', '--save')
        self.assertEqual([x[:2] for x in site.saves], [('newpage', 'new')])
        self.assertTrue(site.saves[0][2]['createonly'])
        self.assertIn('no longer exists', err)
        self.assertIn('no original snapshot', err)

    def test_legacy_and_jobs_one_existing_empty_page(self):
        for flags in ((), ('--jobs', '1'), ('--jobs', '2', '--edit-preload', '10')):
            with self.subTest(flags=flags):
                site, _, _, _ = self.run_push(
                    [(1, 'a', '')], [(1, 'a', 'new')], {'a': ''}, '--save', *flags)
                self.assertEqual([x[:2] for x in site.saves], [('a', 'new')])

    def test_single_language_preserves_other_current_sections(self):
        orig = [(7, 'a', '==Spanish==\nold')]
        repl = [(7, 'a', '==Spanish==\nnew')]
        site, _, _, _ = self.run_push(
            orig, repl, {'a': '==English==\nnew unrelated text\n==Spanish==\nold'},
            '--lang-only', 'Spanish', '--jobs', '3', '--edit-preload', '10', '--save')
        self.assertEqual(site.saves[0][1], '==English==\nnew unrelated text\n==Spanish==\nnew')

    def test_wrong_language_replacement_and_duplicate_live_language(self):
        orig = [(7, 'a', '==Spanish==\nold')]
        site, _, _, _ = self.run_push(
            orig, [(7, 'a', '==French==\nnew')], {'a': '==Spanish==\nold'},
            '--lang-only', 'Spanish', '--jobs', '2', '--edit-preload', '10', '--save')
        self.assertEqual(site.saves, [])
        site, _, _, _ = self.run_push(
            orig, [(7, 'a', '==Spanish==\nnew')], {'a': '==Spanish==\nold\n==Spanish==\nother'},
            '--lang-only', 'Spanish', '--jobs', '2', '--edit-preload', '10', '--save')
        self.assertEqual(site.saves, [])

    def test_headerless_single_language(self):
        site, _, _, _ = self.run_push(
            [(7, 'a', 'old')], [(7, 'a', 'new')], {'a': '==English==\nother\n==Spanish==\nold'},
            '--lang-only', 'Spanish', '--origfile-no-lang-header', '--jobs', '1',
            '--edit-preload', '10', '--save')
        self.assertEqual(site.saves[0][1], '==English==\nother\n==Spanish==\nnew')

    def test_multiple_language_sections_preserve_headers_and_other_text(self):
        orig = [(7, 'a', '==English==\nold en\n==Spanish==\nold es')]
        repl = [(7, 'a', '==English==\nnew en\n==Spanish==\nnew es')]
        live = '==English==\nold en\n==French==\nother\n==Spanish==\nold es'
        site, _, _, _ = self.run_push(
            orig, repl, {'a': live}, '--subset-of-langs', '--jobs', '3', '--edit-preload', '10', '--save')
        self.assertEqual(site.saves[0][1],
                         '==English==\nnew en\n==French==\nother\n==Spanish==\nnew es')
        # An intervening change in either selected language must prevent the
        # entire save, including a change already prepared for another language.
        site, _, _, _ = self.run_push(
            orig, repl, {'a': live.replace('old es', 'intervening')},
            '--subset-of-langs', '--jobs', '3', '--edit-preload', '10', '--save')
        self.assertEqual(site.saves, [])

    def test_dry_run(self):
        with patch.object(FakePage, 'botMayEdit', side_effect=AssertionError('dry-run bot exclusion check')):
            site, pools, _, _ = self.run_push(
                [(1, 'a', 'old')], [(1, 'a', 'new')], {'a': 'old'},
                '--jobs', '2', '--edit-preload', '10')
        self.assertEqual(site.preloads, [(('a',), 10, False)])
        self.assertEqual(site.saves, [])
        self.assertEqual(pools[0].counts, {'would-save': 1})

    def test_edit_preload_templates_only_for_saves(self):
        for serial in ([], ['--serial-process']):
            for save in (False, True):
                with self.subTest(serial=serial, save=save):
                    site = FakeSite({'a': 'old'})
                    flags = ['--pages', 'a', '--jobs', '2', '--edit-preload', '10', *serial]
                    if save:
                        flags.append('--save')
                    with patch.object(FakePage, 'botMayEdit', return_value=False) as check:
                        pool = self.run_driver(site, lambda p: ('new', 'test'), flags)
                    self.assertEqual(site.preloads, [(('a',), 10, save)])
                    self.assertEqual(site.saves, [])
                    if save:
                        check.assert_called_once_with()
                        self.assertEqual(pool.counts, {'bot-excluded': 1})
                    else:
                        check.assert_not_called()
                        self.assertEqual(pool.counts, {'would-save': 1})

    def test_shared_preload_validates_whole_batch(self):
        site = FakeSite({'a': 'a', 'b': 'b'})

        def omit_last(pages, **kwargs):
            for page in pages[:1]:
                page.load()
                yield page

        with patch.object(self.blib, 'site', site), patch.object(site, 'preloadpages', omit_last):
            pages = self.blib.iter_preloaded_pages([(1, 'a'), (2, 'b')], 10, lambda item: item[1])
            with self.assertRaisesRegex(RuntimeError, 'Preload omitted page: b'):
                next(pages)

    def test_generic_opt_in_and_validation(self):
        parser = self.blib.create_argparser('example', no_beginning_line=True, supports_concurrent_edits=True)
        args = parser.parse_args(['--jobs', '3', '--edit-preload', '10', '--save', '--pages', 'a'])
        self.assertEqual(args.jobs, 3)
        self.assertEqual(args.edit_preload, 10)
        with self.assertRaisesRegex(ValueError, 'requires --jobs'):
            self.blib.do_pagefile_cats_refs(
                parser.parse_args(['--edit-journal', 'journal', '--save']), None, None, lambda p: None)

    def test_shared_argument_defaults_keep_options_opt_in(self):
        concurrent_options = (
            '--jobs', '--edit-preload', '--edit-journal', '--serial-process',
            '--trace-concurrent', '--resume-edits', '--reviewed-uncertain',
            '--confirmed-saved', '--skip-abusefilter-warnings', '--stop-on-page-failure',
            '--stats-interval', '--client-throttle',
        )
        expected = dict(
            jobs=None, edit_preload=None, serial_process=False, trace_concurrent=False,
            edit_journal=None, resume_edits=False, reviewed_uncertain=False,
            confirmed_saved=None, skip_abusefilter_warnings=False, stop_on_page_failure=False,
            stats_interval=None, client_throttle=None,
            stdin=False, find_regex=False, begin_end=False, only_lang=None,
            find_regex_output=False, prefix_pages='-', prefix_namespace=None,
            no_track_seen=False, allow_page_creation=False, preload=None,
        )
        for supports in (False, True, "serial"):
            for omitted in ({}, dict(no_include_stdin=True, no_include_pagefile=True)):
                with self.subTest(supports=supports, omitted=omitted):
                    parser = self.blib.create_argparser(
                        'example', no_beginning_line=True, supports_concurrent_edits=supports, **omitted)
                    args = parser.parse_args([])
                    for name, value in expected.items():
                        self.assertEqual(vars(args)[name], value, name)
                    self.assertEqual(args.concurrent_serial_only, supports == "serial")
                    self.blib.concurrent_edit.validate_arguments(args)
                    help_text = parser.format_help()
                    for flag in concurrent_options:
                        # A disabled option may still be mentioned by another
                        # option's help (e.g. "--preload ... no --jobs").
                        listed = re.search(r"^  " + re.escape(flag) + r"(?=\s|,|$)", help_text, re.M)
                        self.assertEqual(bool(listed), bool(supports), flag)
                    if not supports:
                        with redirect_stderr(StringIO()):
                            for flags in (['--jobs', '2'], ['--edit-preload', '2'],
                                          ['--edit-journal', 'journal'], ['--trace-concurrent'],
                                          ['--serial-process'], ['--resume-edits'],
                                          ['--reviewed-uncertain'], ['--confirmed-saved', 'a'],
                                          ['--skip-abusefilter-warnings'], ['--stop-on-page-failure'],
                                          ['--stats-interval', '15'], ['--client-throttle', '0']):
                                with self.assertRaises(SystemExit):
                                    parser.parse_args(flags)
                    with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                        parser.parse_args(['--allow-page-creation'])
                    if omitted:
                        with redirect_stderr(StringIO()):
                            for flags in (['--stdin'], ['--find-regex'], ['--begin-end'],
                                          ['--only-lang', 'English'], ['--find-regex-output'],
                                          ['--prefix-pages', 'a'], ['--no-track-seen']):
                                with self.assertRaises(SystemExit):
                                    parser.parse_args(flags)



    def test_legacy_driver_without_stdin_or_concurrency_options(self):
        parser = self.blib.create_argparser(
            'example', no_beginning_line=True, no_include_stdin=True)
        for preload in ([], ['--preload', '2']):
            with self.subTest(preload=preload):
                site = FakeSite({'a': 'old', 'b': 'old'})
                args = parser.parse_args(['--pages', 'a,b', *preload])
                calls = []
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()), \
                        patch.object(self.blib, 'site', site):
                    self.blib.do_pagefile_cats_refs(
                        args, None, None, lambda p: calls.append((p.title, p.text)))
                self.assertEqual(calls, [('a', 'old'), ('b', 'old')])
                self.assertEqual(site.preloads, [(('a', 'b'), 2, False)] if preload else [])
                self.assertEqual(site.saves, [])

    def run_driver(self, site, callback, flags, *, journal=None, **kwargs):
        concurrent = self.blib.concurrent_edit
        parser = self.blib.create_argparser('example', no_beginning_line=True, supports_concurrent_edits=True)
        args = parser.parse_args(flags)
        pool = concurrent.Pool(args.jobs, Event(), lambda _: None, concurrent.Metrics(), journal=journal)

        @contextmanager
        def editing(args, site, report):
            try:
                yield pool
            except BaseException:
                pool.finish(abort=True)
                raise
            else:
                pool.finish()

        with redirect_stdout(StringIO()), redirect_stderr(StringIO()), \
                patch.object(self.blib, 'site', site), patch.object(concurrent, 'editing', editing):
            self.blib.do_pagefile_cats_refs(args, None, None, callback, **kwargs)
        return pool

    def test_generic_pagefile_resume_prefilters_confirmed_before_preload(self):
        names = list('abcdefgh')
        records = [('a', 'saved'), ('b', 'unchanged-or-skipped'), ('c', 'saved'),
                   ('d', 'recovered-saved'), ('e', 'rejected'), ('f', 'saved'), ('h', 'saved')]
        with TemporaryDirectory() as directory, self.resume_journal(records) as journal:
            pagefile = Path(directory) / 'pages.txt'
            pagefile.write_text('\n'.join(names) + '\n', encoding='utf-8')
            site = FakeSite(dict.fromkeys(names, 'old'))
            calls = []
            def callback(p):
                calls.append((p.index, p.title))
                return 'new', 'test'
            pool = self.run_driver(site, callback,
                ['--pagefile', str(pagefile), '--jobs', '2', '--edit-preload', '2', '--save'],
                journal=journal)
        self.assertEqual(site.preloads, [(('b', 'e'), 2, True), (('g',), 2, True)])
        self.assertCountEqual(calls, [(2, 'b'), (5, 'e'), (7, 'g')])
        self.assertCountEqual([x[0] for x in site.saves], ['b', 'e', 'g'])
        self.assertEqual(pool.counts, {'resumed-saved': 5, 'saved': 3})

    def test_resume_all_confirmed_no_content_requests(self):
        for preload in ([], ['--edit-preload', '2']):
            with self.subTest(preload=preload), self.resume_journal(
                    [('a', 'saved'), ('b', 'recovered-saved')]) as journal:
                site = FakeSite({'a': 'old', 'b': 'old'})
                pool = self.run_driver(site, lambda _: self.fail('confirmed callback ran'),
                    ['--pages', 'a,b', '--jobs', '2', '--save', *preload], journal=journal)
                self.assertEqual(site.preloads, [])
                self.assertEqual(site.saves, [])
                self.assertEqual(pool.counts, {'resumed-saved': 2})
                self.assertNotIn('read', pool.metrics.samples)

    def test_duplicate_confirmed_title_not_silently_counted_twice(self):
        concurrent = self.blib.concurrent_edit
        with self.resume_journal([('a b', 'saved')]) as journal:
            site = FakeSite({'a b': 'old'})
            pool = concurrent.Pool(2, Event(), lambda _: None, journal=journal)
            with patch.object(self.blib, 'site', site):
                with self.assertRaisesRegex(ValueError, 'Duplicate page'):
                    list(self.blib.iter_preloaded_pages(
                        [(1, 'a_b'), (2, 'a b')], 10, lambda item: item[1], edit_pool=pool))
            pool.finish()
            self.assertEqual(pool.counts, {'resumed-saved': 1})
            self.assertEqual(site.preloads, [])

    def run_read_driver(self, site, callback, flags, **kwargs):
        parser = self.blib.create_argparser('read test', no_beginning_line=True,
                                            supports_concurrent_edits=True)
        args = parser.parse_args(flags)
        start, end = self.blib.parse_start_end(args.start, args.end)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
                patch.object(self.blib, 'site', site):
            self.blib.do_pagefile_cats_refs(args, start, end, callback, **kwargs)
        self.last_read_err = err.getvalue()
        return out.getvalue()

    def test_read_preload_preview_does_not_assign_or_check_bot_exclusion(self):
        from pywikibot.comms import http
        site = FakeSite({'a': 'old', 'b': 'same'})
        pages = []
        original_preload = site.preloadpages
        original_session = http.session

        def preload(pages_to_load, **kwargs):
            # Simulate one transport request per batch.
            http.session.request('GET', 'https://example.org/api.php?action=query&prop=revisions')
            yield from original_preload(pages_to_load, **kwargs)

        def callback(p):
            pages.append(p.page)
            return ('new', 'test') if p.title == 'a' else None

        with patch.object(site, 'preloadpages', preload), patch.object(FakePage, 'botMayEdit', return_value=True) as check:
            out = self.run_read_driver(site, callback, ['--pages', 'a,b', '--preload', '2', '--diff'])
        check.assert_not_called()
        self.assertEqual([page.text for page in pages], ['old', 'same'])
        self.assertEqual(site.saves, [])
        self.assertIn('Would save with comment = test', out)
        self.assertIn('Sequential preload:', self.last_read_err)
        self.assertIn('Timing preload batch: n=1', self.last_read_err)
        self.assertIn('Timing HTTP API action=query, prop=revisions: n=1', self.last_read_err)
        self.assertIn('Timing read: n=2', self.last_read_err)
        self.assertIn('Timing process: n=2', self.last_read_err)
        self.assertNotIn('Timing ', out)
        self.assertIs(http.session, original_session)

        # The legacy path retains the historical in-memory assignment.
        with patch.object(FakePage, 'botMayEdit', return_value=True) as check:
            self.run_read_driver(site, callback, ['--pages', 'a,b'])
        check.assert_called_once_with()
        self.assertEqual(pages[-2].text, 'new')
        self.assertNotIn('Sequential preload:', self.last_read_err)

    def test_read_preload_mixed_live_sources_and_filters(self):
        site = FakeSite(dict.fromkeys(('a', 'b', 'c', 'd', 'skip', 'e'), 'old'))
        calls = []
        filters = []
        class CategoryPage(FakePage):
            pass
        def categories(cat, start, end, *, seen, **kwargs):
            self.assertTrue(kwargs['recurse'])
            for index, title in ((4, 'a'), (5, 'b'), (6, 'skip')):
                if title not in seen:
                    seen.add(title)
                    yield index, CategoryPage(site, title)
        def refs(ref, start, end, **kwargs):
            self.assertTrue(kwargs['templates_first'])
            for index, title in ((7, 'b'), (8, 'c'), (9, 'd')):
                yield index, FakePage(site, title)
        def filter_pages(title):
            filters.append(title)
            return title != 'skip'
        def callback(p):
            self.assertIs(current_thread(), main_thread())
            self.assertTrue(p.page.loaded)
            self.assertEqual(p.text, 'old')
            calls.append((p.index, p.title, type(p.page)))
        with TemporaryDirectory() as directory:
            catfile = Path(directory) / 'cats.txt'
            catfile.write_text('Y\n', encoding='utf-8')
            with patch.object(self.blib, 'cat_articles', categories), patch.object(self.blib, 'references', refs):
                self.run_read_driver(site, callback,
                    ['--pages', 'e', '--cats', 'X', '--category-file', str(catfile),
                     '--refs', 'Template:Y', '--recursive', '--templates-first', '--preload', '3'],
                    filter_pages=filter_pages)
        self.assertEqual(site.preloads, [(('e', 'a', 'b'), 3, False), (('c', 'd'), 3, False)])
        self.assertEqual(calls, [(1, 'e', FakePage), (4, 'a', CategoryPage),
                                (5, 'b', CategoryPage), (8, 'c', FakePage), (9, 'd', FakePage)])
        self.assertEqual(filters, ['e', 'a', 'b', 'skip', 'c', 'd'])
        self.assertEqual(site.saves, [])

    def test_read_preload_remaining_live_sources(self):
        site = FakeSite(dict.fromkeys(('a', 'b', 'c', 'd', 'e', 'f'), 'old'))
        calls = []
        def callback(p):
            calls.append((p.index, p.title))
        def refs(ref, start, end, **kwargs):
            self.assertTrue(kwargs['include_page'])
            yield 4, FakePage(site, 'b')
        def specials(*args, **kwargs):
            yield 6, FakePage(site, 'c')
        def contribs(*args, **kwargs):
            yield 7, {'title': 'd'}
        def prefix(prefix, start, end, namespace, **kwargs):
            self.assertEqual(prefix, 'foo')
            self.assertEqual(namespace, '0')
            yield 8, FakePage(site, 'e')
        with TemporaryDirectory() as directory:
            previous = Path(directory) / 'previous'
            previous.write_text('Page 3 a: sample output\n', encoding='utf-8')
            find_regex = Path(directory) / 'find-regex'
            find_regex.write_text('Page 11 f: -------- begin text --------\nold\n-------- end text --------\n',
                                  encoding='utf-8')
            with patch.object(self.blib, 'references', refs), patch.object(self.blib, 'query_special_pages', specials), \
                    patch.object(self.blib, 'query_usercontribs', contribs), patch.object(self.blib, 'prefix_pages', prefix):
                self.run_read_driver(site, callback, [
                    '--pages-from-previous-output', str(previous), '--pages-from-find-regex', str(find_regex),
                    '--pages-and-refs', 'Template:X', '--specials', 'X', '--contribs', 'User',
                    '--prefix-pages', 'foo', '--prefix-namespace', '0', '--preload', '4'])
        self.assertEqual(site.preloads, [(('f', 'a', 'b', 'c'), 4, False), (('d', 'e'), 4, False)])
        self.assertEqual(calls, [(11, 'f'), (3, 'a'), (4, 'b'), (6, 'c'), (7, 'd'), (8, 'e')])

    def test_read_preload_default_sources_and_range(self):
        site = FakeSite(dict.fromkeys(('a', 'b', 'c', 'd'), 'old'))
        calls = []
        def categories(cat, start, end, *, seen, **kwargs):
            for index, page in self.blib.iter_items([FakePage(site, 'c'), FakePage(site, 'd')], start, end):
                if page.title() not in seen:
                    seen.add(page.title())
                    yield index, page
        with patch.object(self.blib, 'cat_articles', categories):
            self.run_read_driver(site, lambda p: calls.append((p.index, p.title)),
                ['--preload', '10', '2', '2'], default_pages=['a', 'b'], default_cats=['X'])
        self.assertEqual(site.preloads, [(('b', 'd'), 10, False)])
        self.assertEqual(calls, [(2, 'b'), (2, 'd')])

    def test_read_preload_namespace_only(self):
        site = FakeSite({'a': 'old'})
        calls = []
        def prefix(prefix, start, end, namespace, **kwargs):
            self.assertIsNone(prefix)
            self.assertEqual(namespace, 0)
            yield 1, FakePage(site, 'a')
        with patch.object(self.blib, 'prefix_pages', prefix), \
                patch.object(FakePage, 'namespace', lambda self: SimpleNamespace(id=0), create=True):
            self.run_read_driver(site, lambda p: calls.append(p.title), ['--namespaces', '0', '--preload', '5'])
        self.assertEqual(site.preloads, [(('a',), 5, False)])
        self.assertEqual(calls, ['a'])

    def test_read_preload_no_track_seen_duplicate(self):
        site = FakeSite({'a': 'old', 'b': 'old'})
        calls = []
        def callback(p):
            calls.append((p.index, p.title, p.text))
            return 'changed', 'test'
        self.run_read_driver(site, callback, ['--pages', 'a,b,a', '--no-track-seen', '--preload', '5'])
        self.assertEqual(site.preloads, [(('a', 'b'), 5, False), (('a',), 5, False)])
        self.assertEqual(calls, [(1, 'a', 'old'), (2, 'b', 'old'), (3, 'a', 'old')])
        self.assertEqual(site.saves, [])

    def test_read_preload_find_regex_output(self):
        site = FakeSite({'a': 'old'})
        output = self.run_read_driver(site, lambda p: (p.text + '!', 'test'),
                                      ['--pages', 'a', '--preload', '10', '--find-regex-output'])
        self.assertIn('Page 1 a: -------- begin text --------\nold!\n-------- end text --------', output)
        self.assertEqual(site.preloads, [(('a',), 10, False)])
        self.assertEqual(site.saves, [])

    def test_read_preload_find_regex_cli_matches_legacy(self):
        import runpy
        outputs = []
        for preload in ([], ['--preload', '2']):
            site = FakeSite({'a': 'inline=1', 'b': 'other', 'c': 'inline=1 again'})
            def refs(*args, **kwargs):
                yield from enumerate((FakePage(site, title) for title in ('a', 'b', 'c')), 1)
            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()), \
                    patch.object(self.blib, 'site', site), patch.object(self.blib, 'references', refs), \
                    patch.object(sys, 'argv', ['find_regex.py', '--refs', 'Template:X', '-e', 'inline',
                                               '--text', *preload]):
                runpy.run_module('wingerbot.find_regex', run_name='__main__')
            outputs.append([line for line in out.getvalue().splitlines()
                            if not line.startswith(('Beginning at ', 'Elapsed time: ', 'Ending at '))])
            self.assertEqual(site.preloads, [(('a', 'b'), 2, False), (('c',), 2, False)] if preload else [])
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn('Page 1 a: Found match for regex: inline', outputs[1])
        self.assertIn('Page 3 c: Found match for regex: inline', outputs[1])

    def test_read_preload_rejects_non_live_or_title_only_modes(self):
        site = FakeSite({'a': 'old'})
        for more in (['--save'], ['--jobs', '2'], ['--stdin'], ['--find-regex'], ['--begin-end']):
            with self.subTest(more=more), self.assertRaisesRegex(ValueError, 'read-only live'):
                self.run_read_driver(site, lambda _: self.fail('called'), ['--pages', 'a', '--preload', '2', *more])
        with self.assertRaisesRegex(ValueError, 'fetching page text'):
            self.run_read_driver(site, lambda _: self.fail('called'),
                                 ['--pages', 'a', '--preload', '2'], no_fetch_text=True)
        self.assertEqual(site.preloads, [])

    def test_preload_mixed_categories_refs_filters_and_indices(self):
        site = FakeSite({name: 'old' for name in ('a', 'b', 'c', 'd', 'skip')})
        calls, filtered = [], []

        def categories(cat, start, end, *, seen, **kwargs):
            # Category traversal has already registered the page in seen.
            for index, title in ((4, 'a'), (5, 'b'), (6, 'skip')):
                if title not in seen:
                    seen.add(title)
                    yield index, FakePage(site, title)

        def refs(ref, start, end, **kwargs):
            for index, title in ((7, 'b'), (8, 'c'), (9, 'd')):
                yield index, FakePage(site, title)

        def callback(p):
            calls.append((p.index, p.title))
            return p.text + '!', 'test'

        def filter_pages(title):
            self.assertIs(current_thread(), main_thread())
            filtered.append(title)
            return title != 'skip'

        for flags, defaults in (
            (['--cats', 'X', '--refs', 'Template:Y'], {}),
            ([], {'default_cats': ['X'], 'default_refs': ['Template:Y']}),
        ):
            with self.subTest(flags=flags):
                site = FakeSite({name: 'old' for name in ('a', 'b', 'c', 'd', 'skip')})
                calls.clear()
                filtered.clear()
                with patch.object(self.blib, 'cat_articles', categories), patch.object(self.blib, 'references', refs):
                    pool = self.run_driver(site, callback,
                        ['--jobs', '2', '--edit-preload', '3', '--save', *flags],
                        filter_pages=filter_pages, process_index=lambda i: f'[{i}]', **defaults)
                self.assertEqual(site.preloads, [(('a', 'b', 'c'), 3, True), (('d',), 3, True)])
                self.assertCountEqual(calls, [('[4]', 'a'), ('[5]', 'b'), ('[8]', 'c'), ('[9]', 'd')])
                self.assertEqual(filtered, ['a', 'b', 'skip', 'c', 'd'])
                self.assertEqual(pool.counts, {'saved': 4})
                self.assertEqual(site.revisions['skip'], (1, 'old'))

    def test_serial_driver_order_and_concurrent_saves(self):
        from threading import Barrier
        site = FakeSite({'a': 'old', 'b': 'old', 'c': 'old', 'd': 'old'})
        original_save = FakePage.save
        barrier = Barrier(2, timeout=5)
        order = []
        def save(page, **kwargs):
            self.assertIsNot(current_thread(), main_thread())
            if page.title() in ('a', 'b'):
                barrier.wait()
            return original_save(page, **kwargs)

        def callback(p):
            self.assertIs(current_thread(), main_thread())
            order.append(p.title)
            if p.title == 'c':
                return
            # The generated text depends on preceding callbacks.
            return p.text + ':' + ','.join(order), 'test'

        with patch.object(FakePage, 'save', save):
            pool = self.run_driver(site, callback,
                ['--pages', 'a,b,c,d', '--jobs', '2', '--serial-process', '--edit-preload', '2', '--save'])
        self.assertEqual(order, ['a', 'b', 'c', 'd'])
        self.assertEqual(site.revisions, {'a': (2, 'old:a'), 'b': (2, 'old:a,b'),
                                         'c': (1, 'old'), 'd': (2, 'old:a,b,c,d')})
        self.assertEqual(pool.counts, {'saved': 3, 'unchanged-or-skipped': 1})
        self.assertEqual(len(pool.metrics.samples['producer prepare']), 4)
        self.assertEqual(len(pool.metrics.samples['page worker']), 3)

    def test_page_local_failures_and_reconciliation_in_both_modes(self):
        concurrent = self.blib.concurrent_edit
        original_save = FakePage.save
        def save(page, **kwargs):
            title = page.title()
            if title == 'blocked':
                raise concurrent.PageRejected('protectedpage')
            if title == 'uncertain':
                raise concurrent.AmbiguousEdit('HTTP 502')
            original_save(page, **kwargs)
            if title == 'lost':
                raise concurrent.AmbiguousEdit('ReadTimeout')

        for serial in (False, True):
            with self.subTest(serial=serial):
                site = FakeSite(dict.fromkeys(('a', 'blocked', 'lost', 'uncertain', 'b'), 'old'))
                flags = ['--pages', 'a,blocked,lost,uncertain,b', '--jobs', '2',
                         '--edit-preload', '2', '--save']
                if serial:
                    flags.append('--serial-process')
                with patch.object(FakePage, 'save', save):
                    pool = self.run_driver(site, lambda p: ('new', 'test'), flags)
                self.assertEqual(pool.counts, {'saved': 2, 'rejected': 1,
                                               'recovered-saved': 1, 'uncertain': 1})
                self.assertEqual(site.revisions,
                    {'a': (2, 'new'), 'b': (2, 'new'), 'lost': (2, 'new'),
                     'blocked': (1, 'old'), 'uncertain': (1, 'old')})
                self.assertCountEqual(pool.attention, [
                    ('blocked', 'rejected', 'protectedpage'),
                    ('uncertain', 'uncertain', 'HTTP 502')])

    def test_serial_push_directives(self):
        site, pools, _, _ = self.run_push(
            [(1, 'a', 'old'), (2, 'b', 'old')],
            [(1, 'a', 'new'), (2, 'b', 'new')], {'a': 'old', 'b': 'old'},
            '--jobs', '2', '--serial-process', '--edit-preload', '2', '--save')
        self.assertCountEqual([x[:2] for x in site.saves], [('a', 'new'), ('b', 'new')])
        self.assertEqual(pools[0].counts, {'saved': 2})

    def test_serial_conflict_after_preload(self):
        site, pools, _, _ = self.run_push(
            [(1, 'a', 'old')], [(1, 'a', 'new')], {'a': 'old'},
            '--jobs', '2', '--serial-process', '--edit-preload', '10', '--save', conflict='a')
        self.assertEqual(site.saves, [])
        self.assertEqual(pools[0].counts, {'conflict': 1})

    def test_serial_only_opt_in(self):
        parser = self.blib.create_argparser('example', no_beginning_line=True, supports_concurrent_edits="serial")
        args = parser.parse_args(['--jobs', '2'])
        self.blib.concurrent_edit.validate_arguments(args)
        self.assertTrue(args.serial_process)
        args = parser.parse_args([])
        self.blib.concurrent_edit.validate_arguments(args)
        self.assertFalse(args.serial_process)
        with self.assertRaisesRegex(ValueError, 'requires --jobs'):
            self.blib.concurrent_edit.validate_arguments(parser.parse_args(['--serial-process']))
        with self.assertRaisesRegex(ValueError, 'cannot resume'):
            self.blib.concurrent_edit.validate_arguments(parser.parse_args(
                ['--jobs', '2', '--save', '--edit-journal', 'j', '--resume-edits']))



    def run_rewrite_template(self, site, flags, *, journal=None, rename=None):
        """Exercise the command's real parsing, callback and live editing driver."""
        import runpy
        from contextlib import nullcontext
        concurrent = self.blib.concurrent_edit
        pools = []
        rename_module = ModuleType('wingerbot.rename')
        rename_module.rename_page = rename or (lambda *args: self.fail('unexpected page move'))
        @contextmanager
        def editing(args, site, report):
            pool = concurrent.Pool(args.jobs, Event(), report, concurrent.Metrics(), journal=journal,
                                   stop_on_page_failure=args.stop_on_page_failure)
            pools.append(pool)
            try:
                yield pool
            except BaseException:
                pool.finish(abort=True)
                raise
            else:
                pool.finish()

        path = Path(__file__).resolve().parent / 'rewrite_template.py'
        parse_context = nullcontext() if self.real_wikitext_parser else patch.object(
            self.blib, 'parse_text', SimpleWikicode)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
                patch.object(self.blib, 'site', site), patch.object(concurrent, 'editing', editing), \
                patch.dict(sys.modules, {'wingerbot.rename': rename_module}), parse_context, \
                patch.object(sys, 'argv', [str(path), *flags]):
            try:
                result = runpy.run_path(str(path), run_name='__main__')
            except SystemExit:
                # Provide argparse's diagnostic to the test while retaining
                # the normal nonzero command exit.
                self.last_rewrite_error = err.getvalue()
                raise
        return result, pools, out.getvalue()

    def test_rewrite_template_concurrent_invocations_and_parameters(self):
        from threading import Barrier
        texts = {'a': '# {{uxi|en|one|inline=1}}', 'b': '# {{uxa|en|two|inline=1}}',
                 'c': '# {{ux|en|three}}', 'd': '# {{uxi|en|four}}'}
        flags = ['-t', 'uxi,uxa', '-n', 'ux', '--remove', 'inline', '--filter', 'inline=1',
                 '--pages', 'a,b,c,d', '--save']
        legacy = FakeSite(texts)
        self.run_rewrite_template(legacy, flags)
        site = FakeSite(texts)
        original_save = FakePage.save
        barrier = Barrier(2, timeout=5)
        def save(page, **kwargs):
            self.assertIsNot(current_thread(), main_thread())
            barrier.wait()
            original_save(page, **kwargs)
        with patch.object(FakePage, 'save', save):
            _, pools, _ = self.run_rewrite_template(site, flags + ['--jobs', '2', '--edit-preload', '2'])
        self.assertEqual(site.revisions, legacy.revisions)
        self.assertEqual(site.revisions['a'], (2, '# {{ux|en|one}}'))
        self.assertEqual(site.revisions['b'], (2, '# {{ux|en|two}}'))
        self.assertEqual(pools[0].counts, {'saved': 2, 'unchanged-or-skipped': 2})
        self.assertTrue(all(kwargs['baserevid'] == 1 and kwargs['nocreate']
                            for _, _, kwargs in site.saves))

    def test_rewrite_template_directive_reference_only_and_delete_candidates(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'directives'
            deletion_path = Path(directory) / 'candidate-deletions'
            path.write_text('uxi ||| ux ||| rewrite\nTemplate:uxa ||| Template:ux ||| delete-all\n',
                            encoding='utf-8')
            site = FakeSite({'a': '{{uxi|en|one}} {{uxa|en|two}}'})
            _, pools, out = self.run_rewrite_template(site,
                ['--direcfile', str(path), '--pages', 'a', '--jobs', '2', '--edit-preload', '10',
                 '--save', '--output-pages-to-delete', str(deletion_path)])
            self.assertEqual(site.revisions['a'], (2, '{{ux|en|one}} {{ux|en|two}}'))
            self.assertEqual(pools[0].counts, {'saved': 1})
            self.assertEqual(deletion_path.read_text(encoding='utf-8'), 'Template:uxa\n')
            self.assertIn('Deletion candidates only', out)

    def test_rewrite_template_moving_modes_rejected_before_editing(self):
        site = FakeSite({'a': '{{uxi|en|one}}'})
        for more in ([], ['--serial-process']):
            with self.subTest(flags=more), self.assertRaises(SystemExit) as cm:
                self.run_rewrite_template(site, ['-t', 'uxi', '-n', 'ux', '--rename-templates',
                                                 '--pages', 'a', '--save', '--jobs', '2', *more])
            self.assertEqual(cm.exception.code, 2)
            self.assertIn('--rename-templates moves wiki pages', self.last_rewrite_error)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'directives'
            for move in ('uxi ||| ux', 'uxi ||| ux ||| rename', 'uxi,uxa ||| ux ||| delete-butfirst'):
                with self.subTest(move=move), self.assertRaises(SystemExit) as cm:
                    path.write_text('unrelated ||| target ||| rewrite\n' + move + '\n', encoding='utf-8')
                    self.run_rewrite_template(site, ['--direcfile', str(path), '--pages', 'a',
                                                     '--save', '--jobs', '2'])
                self.assertEqual(cm.exception.code, 2)
                self.assertIn('moves wiki pages', self.last_rewrite_error)
        self.assertEqual(site.saves, [])
        self.assertEqual(site.preloads, [])

    def test_rewrite_template_conflicting_mapping_rejected(self):
        site = FakeSite({'a': '{{uxi|en|one}}'})
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'directives'
            path.write_text('uxi ||| ux ||| rewrite\nuxi ||| other ||| rewrite\n', encoding='utf-8')
            with self.assertRaises(SystemExit):
                self.run_rewrite_template(site, ['--direcfile', str(path), '--pages', 'a',
                                                 '--save', '--jobs', '2'])
            self.assertIn('Conflicting new names', self.last_rewrite_error)
        self.assertFalse(site.saves)

    def test_rewrite_template_move_legacy_path_remains_available(self):
        site = FakeSite({'a': '{{old|one}}', 'Template:old': 'source'})
        moves = []
        def rename(p, title, comment):
            moves.append((p.title, title))
            return True
        self.run_rewrite_template(site,
            ['-t', 'old', '-n', 'new', '--rename-templates', '--pages', 'a', '--save'],
            rename=rename)
        self.assertEqual(moves, [('Template:old', 'Template:new')])
        self.assertEqual(site.revisions['a'], (2, '{{new|one}}'))

    def test_rewrite_template_refs_wait_for_template_saves_and_next_source(self):
        for flags in ([], ['--edit-preload', '3']):
            with self.subTest(flags=flags):
                site = FakeSite({'Template:wrapper': '{{uxi|en|one}} {{uxa|en|two}}',
                                 'a': '{{uxi|en|word}} {{uxa|en|example}}',
                                 'b': '{{uxa|en|last}}'})
                order = []
                def refs(page, *, namespaces, **kwargs):
                    if page.title() == 'Template:uxi':
                        if namespaces == ['Template']:
                            yield FakePage(site, 'Template:wrapper')
                        else:
                            # The wrapper must be saved before the ordinary
                            # backlinks are even enumerated.
                            self.assertEqual(site.revisions['Template:wrapper'][0], 2)
                            order.append('ordinary uxi')
                            yield FakePage(site, 'a')
                    elif page.title() == 'Template:uxa':
                        self.assertEqual(site.revisions['a'][0], 2)
                        if namespaces == ['Template']:
                            yield FakePage(site, 'Template:wrapper')
                        else:
                            order.append('ordinary uxa')
                            yield FakePage(site, 'a')
                            yield FakePage(site, 'b')
                with patch.object(FakePage, 'getReferences', refs, create=True):
                    _, pools, out = self.run_rewrite_template(site,
                        ['-t', 'uxi,uxa', '-n', 'ux', '--jobs', '2', '--save', *flags])
                self.assertEqual(order, ['ordinary uxi', 'ordinary uxa'])
                self.assertEqual([title for title, _, _ in site.saves], ['Template:wrapper', 'a', 'b'])
                self.assertEqual(pools[0].counts, {'saved': 3})
                self.assertIn('Page 1 Template:wrapper:', out)
                self.assertIn('Page 2 a:', out)
                self.assertIn('Page 3 b:', out)
                if flags:
                    self.assertEqual(site.preloads, [(('Template:wrapper',), 3, True),
                                                      (('a',), 3, True), (('b',), 3, True)])

    def test_rewrite_template_dry_run_and_serial_process(self):
        site = FakeSite({'a': '{{uxi|en|one}}', 'b': '{{ux|en|two}}'})
        _, pools, out = self.run_rewrite_template(site,
            ['-t', 'uxi', '-n', 'ux', '--pages', 'a,b', '--jobs', '2',
             '--serial-process', '--edit-preload', '2', '--diff'])
        self.assertEqual(site.saves, [])
        self.assertEqual(site.preloads, [(('a', 'b'), 2, False)])
        self.assertEqual(pools[0].counts, {'would-save': 1, 'unchanged-or-skipped': 1})
        self.assertIn('Would save', out)

    def test_rewrite_template_barrier_respects_stop_on_page_failure(self):
        concurrent = self.blib.concurrent_edit
        site = FakeSite({'Template:wrapper': '{{uxi|en|one}}', 'a': '{{uxi|en|one}}'})
        ordinary_queried = []
        def refs(page, *, namespaces, **kwargs):
            if namespaces == ['Template']:
                yield FakePage(site, 'Template:wrapper')
            else:
                ordinary_queried.append(True)
                yield FakePage(site, 'a')
        def save(page, **kwargs):
            raise concurrent.PageRejected('protectedpage')
        with patch.object(FakePage, 'getReferences', refs, create=True), patch.object(FakePage, 'save', save):
            with self.assertRaises(concurrent.StopRun):
                self.run_rewrite_template(site,
                    ['-t', 'uxi', '-n', 'ux', '--jobs', '2', '--edit-preload', '10',
                     '--save', '--stop-on-page-failure'])
        self.assertEqual(ordinary_queried, [])
        self.assertEqual(site.saves, [])

    def test_rewrite_template_resume_skips_confirmed_before_preloading(self):
        with self.resume_journal([('a', 'saved')]) as journal:
            site = FakeSite({'a': '{{uxi|en|one}}', 'b': '{{uxi|en|two}}'})
            _, pools, _ = self.run_rewrite_template(site,
                ['-t', 'uxi', '-n', 'ux', '--pages', 'a,b', '--jobs', '2', '--edit-preload', '10',
                 '--save'], journal=journal)
        self.assertEqual(site.preloads, [(('b',), 10, True)])
        self.assertEqual(pools[0].counts, {'saved': 1, 'resumed-saved': 1})
        self.assertEqual(site.revisions['a'], (1, '{{uxi|en|one}}'))
        self.assertEqual(site.revisions['b'], (2, '{{ux|en|two}}'))

    def run_migrated_script(self, script, site, flags):
        """Execute a real opted-in command, replacing only live wiki access."""
        import runpy
        concurrent = self.blib.concurrent_edit
        pools = []

        @contextmanager
        def editing(args, site, report):
            # The shared driver must select serial processing automatically,
            # even if --serial-process was not given on the command line.
            self.assertTrue(args.serial_process)
            pool = concurrent.Pool(args.jobs, Event(), report, concurrent.Metrics())
            pools.append(pool)
            try:
                yield pool
            except BaseException:
                pool.finish(abort=True)
                raise
            else:
                pool.finish()

        path = Path(__file__).resolve().parent / script
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()), \
                patch.object(self.blib, 'site', site), patch.object(concurrent, 'editing', editing), \
                patch.object(sys, 'argv', [str(path), *flags]):
            result = runpy.run_path(str(path), run_name='__main__')
        return result, pools, out.getvalue()

    def test_migrated_rewrite_legacy_and_serial_save(self):
        from threading import Barrier
        flags = ['--pages', 'a,b,c', '--from', 'old', '--to', 'new', '--save']
        texts = {'a': 'old a', 'b': 'old b', 'c': 'unchanged'}
        legacy = FakeSite(texts)
        _, pools, _ = self.run_migrated_script('rewrite.py', legacy, flags)
        self.assertFalse(pools)
        self.assertEqual(legacy.revisions, {'a': (2, 'new a'), 'b': (2, 'new b'),
                                           'c': (1, 'unchanged')})
        concurrent = FakeSite(texts)
        barrier = Barrier(2, timeout=5)
        original_save = FakePage.save

        def save(page, **kwargs):
            self.assertIsNot(current_thread(), main_thread())
            barrier.wait()
            return original_save(page, **kwargs)

        with patch.object(FakePage, 'save', save):
            _, pools, _ = self.run_migrated_script('rewrite.py', concurrent,
                                                  flags + ['--jobs', '2', '--edit-preload', '2'])
        self.assertEqual(concurrent.revisions, legacy.revisions)
        self.assertEqual(pools[0].counts, {'saved': 2, 'unchanged-or-skipped': 1})
        self.assertEqual(len(pools[0].metrics.samples['producer prepare']), 3)
        self.assertTrue(all(kwargs['baserevid'] == 1 and kwargs['nocreate']
                            for _, _, kwargs in concurrent.saves))

    def test_migrated_stateful_clean_etym_text(self):
        texts = {'a': 'From {{m|en|one}}\n\n', 'b': 'From {{m|en|two}}\n\n'}
        legacy, concurrent = FakeSite(texts), FakeSite(texts)
        flags = ['--pages', 'a,b', '--save']
        legacy_result, _, _ = self.run_migrated_script('clean_etym_text.py', legacy, flags)
        result, pools, out = self.run_migrated_script('clean_etym_text.py', concurrent,
                                                     flags + ['--jobs', '2', '--edit-preload', '2'])
        self.assertEqual(dict(legacy_result['lastcats_seen']), {'m': 2})
        self.assertEqual(result['lastcats_seen'], legacy_result['lastcats_seen'])
        self.assertEqual(concurrent.revisions, legacy.revisions)
        self.assertIn('= 2', out)
        self.assertEqual(pools[0].counts, {'saved': 2})

    def test_migrated_default_refs_dry_run(self):
        site = FakeSite({'a': '{{was wotd|1}}\n==English==\nword',
                         'b': '==English==\nword'})
        def refs(ref, start, end, **kwargs):
            self.assertEqual(ref, 'Template:was wotd')
            yield 1, FakePage(site, 'a')
            yield 2, FakePage(site, 'b')

        with patch.object(self.blib, 'references', refs):
            _, pools, out = self.run_migrated_script('fix_was_wotd.py', site,
                                                    ['--jobs', '3', '--edit-preload', '50', '--diff'])
        self.assertEqual(site.preloads, [(('a', 'b'), 50, False)])
        self.assertFalse(site.saves)
        self.assertEqual(pools[0].counts, {'would-save': 1, 'unchanged-or-skipped': 1})
        self.assertIn('Would save', out)


if __name__ == '__main__':
    unittest.main()
