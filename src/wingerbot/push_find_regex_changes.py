#!/usr/bin/env python3

from wingerbot import blib
from wingerbot.blib import msg


# process_text_on_page() callback. `index` is the index of the page whose title is `pagetitle`. `curtext` is the
# actual current text of the page. `contents` is the desired text of the page (or of the specific language section if
# --lang-only or --subset-of-langs), and `origcontents` is the previous text of the page (or of the specific language
# section) from which `contents` was derived. We need `origcontents` so we can check to see if the page (or specific
# language section) was changed by someone else in the meantime; if so, we can't save.
def process_text_on_page(p, contents, prev_comment, origcontents):
    args = p.args

    def normalize_text(text):
        if text is None:
            return text
        return blib.normalize_text_for_save(text).rstrip("\n")

    if normalize_text(contents) == normalize_text(origcontents):
        p.msg("Skipping contents because no change")
        return
    if args.verbose:
        p.msg("For [[%s]]:" % p.title)
        p.msg("------- begin text --------")
        # Strip final newline because msg() adds one.
        contents_minus_newline = contents
        if contents_minus_newline.endswith("\n"):
            contents_minus_newline = contents_minus_newline[:-1]
        msg(contents_minus_newline)
        msg("------- end text --------")
    # An existing page can be empty. Determine existence independently of
    # its text and of the number of worker threads. In concurrent mode this
    # is the existence of the exact revision used for conflict protection.
    page_exists = p.concurrent_page_exists
    if page_exists is None:
        page_exists = p.page.exists()
    if not page_exists:
        if origcontents is not None:
            p.errandmsg("WARNING: Page from original snapshot no longer exists, not recreating")
            return
        if args.lang_only or args.subset_of_langs or not args.allow_page_creation:
            p.errandmsg(
                "WARNING: Trying to create page when --lang-only, --subset-of-langs or not --allow-page-creation"
            )
            return
    else:
        if origcontents is None:
            p.errandmsg("WARNING: Existing page has no original snapshot, skipping")
            return
        if args.lang_only or args.subset_of_langs:
            secs = blib.split_text_into_sections(p.text, p.msg)
            sections = secs.sections
            sections_by_lang = secs.sections_by_lang

            def replace_lang_section(lang, newsectext, origsectext):
                newsectext = blib.normalize_text_for_save(newsectext)
                supposed_cursectext = blib.normalize_text_for_save(origsectext)
                if sum(name == lang for _, name in secs.lang_list) > 1:
                    p.errandmsg("WARNING: Multiple live %s sections, skipping page" % lang)
                    return False
                if lang not in sections_by_lang:
                    p.errandmsg("WARNING: Couldn't find %s section, skipping page; showing our changes:" % lang)
                    blib.show_diff(supposed_cursectext, newsectext)
                    return False
                langsec = sections_by_lang[lang]
                cursectext = sections[langsec]
                if not args.origfile_no_lang_header:
                    cursectext = sections[langsec - 1] + cursectext
                cursectext = blib.normalize_text_for_save(cursectext)
                # If we're editing the last language of the page, there won't be a newline in the page text but there's always
                # one in the find_regex content, so we have to add one to make the comparisons work. It won't matter if we add
                # an extra newline at the end of the page because it will be stripped by MediaWiki.
                if not cursectext.endswith("\n"):
                    cursectext += "\n"
                if cursectext != supposed_cursectext:
                    if args.verbose:
                        p.msg("actual current text=<<%s>>; supposed current text=<<%s>>" % (cursectext, supposed_cursectext))
                    if cursectext == newsectext:
                        p.msg("%s section has already been changed to new text, not saving" % lang)
                    else:
                        p.errandmsg(
                            "WARNING: %s text has changed from supposed original text, not saving; showing our changes:"
                            % lang
                        )
                        blib.show_diff(supposed_cursectext, newsectext)
                    return False
                if not args.origfile_no_lang_header:
                    sections[langsec - 1] = ""
                sections[langsec] = newsectext
                return True

            if args.lang_only:
                # Don't allow an accidental full-page or wrong-language block
                # to insert unrelated language sections into the live page.
                expected = [] if args.origfile_no_lang_header else [args.lang_only]
                for block in (origcontents, contents):
                    block_sections = blib.split_text_into_sections(block, p.msg)
                    block_langs = [lang for _, lang in block_sections.lang_list]
                    if block_langs != expected or (expected and block_sections.sections[0]):
                        p.errandmsg("WARNING: Language headings don't match --lang-only, skipping page")
                        return
                changed = replace_lang_section(args.lang_only, contents, origcontents)
                if not changed:
                    return
            else:
                origsec = blib.split_text_into_sections(origcontents, p.msg)
                origcontents_sections = origsec.sections
                origcontents_sections_by_lang = origsec.sections_by_lang
                contentssec = blib.split_text_into_sections(contents, p.msg)
                contents_sections = contentssec.sections
                contents_sections_by_lang = contentssec.sections_by_lang
                if (not origsec.lang_list or origsec.lang_list != contentssec.lang_list
                    or origcontents_sections[0] or contents_sections[0]
                    or len(origsec.lang_list) != len(origcontents_sections_by_lang)
                    or len(contentssec.lang_list) != len(contents_sections_by_lang)):
                    p.errandmsg(
                        "WARNING: Languages differ, have been rearranged or are duplicated in original and replacement text, not saving"
                    )
                    return
                for lang, langsec in origcontents_sections_by_lang.items():
                    lang_origcontents = origcontents_sections[langsec - 1] + origcontents_sections[langsec]
                    newlangsec = contents_sections_by_lang[lang]
                    lang_contents = contents_sections[newlangsec - 1] + contents_sections[newlangsec]
                    if lang_origcontents == lang_contents:
                        p.msg("Skipping contents for %s because no change" % lang)
                    elif not replace_lang_section(lang, lang_contents, lang_origcontents):
                        return
            contents = "".join(sections)
        else:
            nfc_curtext = normalize_text(p.text)
            supposed_nfc_curtext = normalize_text(origcontents)
            contents = normalize_text(contents)
            if nfc_curtext != supposed_nfc_curtext:
                if nfc_curtext == contents:
                    p.msg("Page has already been changed to new text, not saving")
                else:
                    p.errandmsg(
                        "WARNING: Text has changed from supposed original text, not saving; showing our changes:"
                    )
                    blib.show_diff(supposed_nfc_curtext, contents)
                return
    if not prev_comment and not args.comment:
        p.errandmsg("WARNING: Trying to save page and neither previous comment not --comment available")
        return
    if not prev_comment:
        comment = args.comment
    elif not args.comment:
        comment = prev_comment
    elif args.comment in prev_comment or args.comment_only_when_no_existing:
        comment = prev_comment
    else:
        comment = "%s; %s" % (prev_comment, args.comment)
    return contents.rstrip("\n"), comment


def main(argv=None):
    parser = blib.create_argparser(
        "Push changes made to find_regex.py output files", supports_concurrent_edits=True,
    )
    parser.add_argument("--direcfile", help="File containing new text of pages.")
    parser.add_argument("--origfile", help="File containing original (unchanged) text of pages.")
    parser.add_argument("--origfile-no-lang-header", help="Original text does not contain the language header in it.",
        action="store_true")
    parser.add_argument("--comment", help="Comment to use (in addition to any existing comment).")
    parser.add_argument(
        "--comment-only-when-no-existing",
        help="Use the comment in --comment only when no existing comment is available.",
        action="store_true",
    )
    parser.add_argument("--lang-only", help="Change applies only to the specified language section.")
    parser.add_argument(
        "--subset-of-langs",
        action="store_true",
        help="find_regex.py output contains a subset of all languages on the page.",
    )
    parser.add_argument("--allow-page-creation", action="store_true", help="Allow page creation.")
    args = parser.parse_args(argv)
    if args.lang_only and args.subset_of_langs:
        parser.error("--lang-only and --subset-of-langs cannot be combined")
    if args.subset_of_langs and args.origfile_no_lang_header:
        parser.error("--subset-of-langs requires language headers")
    if args.edit_preload and (args.jobs is None or args.preload):
        parser.error("--edit-preload requires --jobs and cannot be combined with --preload")
    start, end = blib.parse_start_end(args.start, args.end)

    origpages = {}

    if args.origfile:
        with open(args.origfile, "r", encoding="utf-8") as origlines:
            for index, pagetitle, text, comment in blib.yield_text_from_find_regex(origlines, args.verbose):
                if args.jobs is not None and pagetitle in origpages and origpages[pagetitle] != text:
                    raise ValueError(f"Conflicting original snapshots for {pagetitle}")
                origpages[pagetitle] = text

    with open(args.direcfile, "r", encoding="utf-8") as lines:
        if blib.args_has_non_default_pages(args):
            newpages = {}
            for index, pagetitle, text, comment in blib.yield_text_from_find_regex(lines, args.verbose):
                if args.jobs is not None and pagetitle in newpages and newpages[pagetitle] != (text, comment):
                    raise ValueError(f"Conflicting replacement blocks for {pagetitle}")
                newpages[pagetitle] = (text, comment)

            def do_process_text_on_page(p):
                origcontents = origpages.get(p.title, None)
                newtext, comment = newpages.get(p.title, (None, None))
                if not newtext:
                    p.msg("Skipping because not found in among new page contents")
                    return
                if origcontents == newtext:
                    p.msg("Skipping contents because no change")
                    return
                return process_text_on_page(p, newtext, comment, origcontents)

            blib.do_pagefile_cats_refs(args, start, end, do_process_text_on_page)

        else:
            if args.preload:
                parser.error("--preload requires explicit read-only live page sources; use --edit-preload with --jobs")
            if args.jobs is not None and any(
                getattr(args, flag, False) for flag in ("stdin", "find_regex", "begin_end", "find_regex_output")
            ):
                parser.error("Concurrent editing supports live pages only")

            def candidate_changes():
                records = blib.yield_text_from_find_regex(lines, args.verbose)
                for index, (_, pagetitle, newtext, comment) in blib.iter_items(
                    records, start, end, get_name=lambda x: x[1],
                    get_index=None if args.ignore_embedded_page_indices else lambda x: x[0],
                ):
                    origcontents = origpages.get(pagetitle, None)
                    if origcontents == newtext:
                        msg("Page %s %s: Skipping contents because no change" % (index, pagetitle))
                    else:
                        yield index, pagetitle, newtext, comment, origcontents

            with blib.concurrent_edit.editing(args, blib.site, blib.errmsg) as pool:
                candidates = candidate_changes()
                if args.edit_preload:
                    prepared = blib.iter_preloaded_pages(
                        candidates, args.edit_preload, lambda record: record[1], edit_pool=pool, templates=True,
                    )
                else:
                    prepared = ((record, None) for record in candidates)
                for (index, pagetitle, newtext, comment, origcontents), page in prepared:
                    def do_process_page(p, newtext=newtext, comment=comment, origcontents=origcontents):
                        return process_text_on_page(p, newtext, comment, origcontents)

                    if pool is None:
                        blib.do_edit(args, index, pagetitle, do_process_page)
                    else:
                        title = page.title() if page is not None else blib.Page(blib.site, pagetitle).title()
                        pool.submit(title, lambda index=index, title=title, callback=do_process_page, page=page:
                            blib.concurrent_do_edit(args, index, title, callback, preloaded=page))

            blib.elapsed_time()


if __name__ == "__main__":
    main()
