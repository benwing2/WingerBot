#!/usr/bin/env python3


from wingerbot import blib, lang_utils


def process_text_on_page(p):
    origtext = p.text
    p.msg("Processing")
    notes = []

    # Split into sections
    text, orig_secfinalnl = blib.force_two_newlines_in_secbody(p.text)
    secs = blib.split_text_into_sections(text, p.msg)
    sections = secs.sections
    sections_by_lang = secs.sections_by_lang
    lang_list = secs.lang_list
    pagehead = sections[0]

    if args.fromlang:
        # Make sure new language section not already present.
        if args.tolang in sections_by_lang:
            p.msg("WARNING: Already saw %s section, skipping" % args.tolang)
            return

        if args.fromlang not in sections_by_lang:
            p.msg("Didn't see %s section for existing language, skipping" % args.fromlang)
            return

        # Change language name. In case the old name appears twice, we iterate over lang_list.
        new_headers = []
        for j, lang in lang_list:
            if lang == args.fromlang:
                sections[j - 1] = "==%s==\n" % args.tolang
                new_headers.append((j, args.tolang))
            else:
                new_headers.append((j, lang))
    else:
        new_headers = lang_list

    p.msg("new_headers = %s" % new_headers)

    # Reorder sections by new language name, to make sure the new language section is in the right place.
    new_lang_list = sorted(new_headers, key=lambda x: lang_utils.langname_key(x[1]))
    p.msg("new_lang_list = %s" % new_lang_list)
    did_sort = new_lang_list != new_headers
    lang_list = new_lang_list

    text = pagehead + "".join(sections[j - 1] + sections[j] for j, secheader in lang_list)

    text = text.rstrip("\n") + orig_secfinalnl

    if text != origtext:
        noteparts = []
        if args.fromlang:
            noteparts.append("move %s section to %s" % (args.fromlang, args.tolang))
        if did_sort:
            noteparts.append("re-sort lang sections")
        notes.append(
            "%s%s" % (" and ".join(noteparts), " (%s)" % args.comment_tag if args.comment_tag else "")
        )
    return text, notes


parser = blib.create_argparser(
    "Move entries from one language to another or just re-sort headers.",
    supports_concurrent_edits="serial",
)
parser.add_argument("--fromlang", help="Existing language to rename.")
parser.add_argument("--tolang", help="New name of language.")
parser.add_argument("--comment-tag", help="Tag to add to changelog message indicating reason for renaming.")
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

if args.fromlang and not args.tolang:
    raise ValueError("If --fromlang is given, so must --tolang")
if args.tolang and not args.fromlang:
    raise ValueError("If --tolang is given, so must --fromlang")

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
