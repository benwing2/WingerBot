#!/usr/bin/env python3

import pywikibot, re

from wingerbot import blib
from wingerbot.blib import msg, errmsg, errandmsg, site

parser = blib.create_argparser("List pages, lemmas and/or non-lemmas",
                               no_include_pagefile=True, no_include_stdin=True)
parser.add_argument("--tempfile", help="Templates to do", required=True)
parser.add_argument("--include-refs", help="Include column for template references", action="store_true")
parser.add_argument("--ref-namespaces", help="List of namespaces to restrict references to")
parser.add_argument("--include-disposition", help="Include column for disposition", action="store_true")
parser.add_argument("--raw-refs", help="References are raw instead of in Template space", action="store_true")
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)
ref_namespaces = args.ref_namespaces and args.ref_namespaces.split(",") or None

msg('{|class="wikitable"')
msg(
    "! Aliased template !! Canonical template !! #Uses%s%s"
    % (" !! Refs" if args.include_refs else "", " !! Suggested disposition" if args.include_disposition else "")
)
for lineno, mainref in blib.iter_items_from_file(args.tempfile):
    if not args.raw_refs:
        mainref = "Template:%s" % mainref
    aliases = []
    for i, subpage in blib.references(
        mainref, namespaces=None if args.raw_refs else [10], only_template_inclusion=False, filter_redirects=True
    ):
        aliases.append(subpage.title())
    refs = [(mainref, None, aliases)]
    for alias in aliases:
        refs.append((alias, mainref, []))
    for alias, mainref, aliases in refs:
        def errandpagemsg(txt):
            errandmsg("Page %s %s: %s" % (lineno, alias, txt))

        errmsg("Processing references to: %s%s" % (alias, " (with aliases %s)" % ",".join(aliases) if aliases else ""))
        exists = blib.safe_page_exists(pywikibot.Page(site, alias), errandpagemsg)

        def maybe_strikethru(txt):
            return txt if exists else "<s>%s</s>" % txt

        template_refs = list(blib.references(alias, start, end, namespaces=ref_namespaces))
        num_refs = len(template_refs)
        msg("|-")
        msg(
            "| %s || %s || %s%s%s"
            % (
                maybe_strikethru("[[%s]]" % alias if mainref else "'''[[%s]]'''" % alias),
                "[[%s]]" % mainref if mainref else "'''[[%s]]'''" % alias,
                num_refs,
                (
                    " || %s" % ", ".join("[[%s]]" % ref.title() for i, ref in template_refs)
                    if args.include_refs
                    else ""
                ),
                " || ?" if args.include_disposition else "",
            )
        )
msg("|}")
