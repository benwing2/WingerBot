#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname, pname, pvalue


def page_is_var(title):
    return re.search("ness$|n[iy]ss?$|ð", title)
def process_text_on_page(p):
    notes = []
    if not page_is_var(p.title):
        return
    parsed = blib.parse_text(p.text)
    for t in parsed.filter_templates():
        def getp(param):
            return getparam(t, param).strip()
        tn = tname(t)
        origt = str(t)
        if (tn in ["ang-noun", "ang-proper noun", "ang-prop", "ang-propn", "ang-verb"] or
            tn.startswith("ang-adj") or tn.startswith("ang-adv") or tn == "head" and getp("1") == "ang") and (
            not getp("var")):
            t.add("var", "1")
            notes.append("add var=1 to Old English variant form")

        if str(t) != origt:
            p.msg("Replaced %s with %s" % (origt, str(t)))
    return str(parsed), notes


parser = blib.create_argparser("Add var=1 to Old English variant forms", supports_concurrent_edits="serial")
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(
    args, start, end, process_text_on_page, default_cats=["Old English lemmas", "Old English non-lemma forms"]
)
