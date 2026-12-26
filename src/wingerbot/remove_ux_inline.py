#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname

uxquote_templates = {"ux", "usex", "uxi", "uxa", "collocation", "co", "coi", "coa", "quote", "quotei", "quotea"}

def process_text_on_page(p):
    notes = []
    def note_and_msg(txt):
        p.msg(txt)
        notes.append(txt)

    text = p.text
    if "inline" not in text:
        return
    parsed = blib.parse_text(text)
    for t in parsed.filter_templates():
        tn = tname(t)
        origt = str(t)
        def getp(param):
            return getparam(t, param).strip()
        if tn not in uxquote_templates:
            continue
        if not t.has("inline"):
            continue
        inline = getp("inline")
        if not inline:
            rmparam(t, "inline")
            note_and_msg("remove blank {{%s}} 3=" % tn)
        elif inline.lower() in ["1", "t", "true", "y", "yes", "on"]:
            newtn = None
            if tn in ["ux", "usex", "uxi"]:
                newtn = "uxi"
            elif tn == "uxa":
                p.msg("WARNING: Not overriding {{uxa}} with |inline=%s" % inline)
                newtn = "uxa"
            elif tn in ["collocation", "co", "coi"]:
                newtn = "coi"
            elif tn == "coa":
                p.msg("WARNING: Not overriding {{coa}} with |inline=%s" % inline)
                newtn = "coa"
            elif tn in ["quote", "quotei"]:
                newtn = "quotei"
            elif tn == "quotea":
                p.msg("WARNING: Not overriding {{quotea}} with |inline=%s" % inline)
                newtn = "quotea"
            else:
                continue
            blib.set_template_name(t, newtn)
            note_and_msg("replace {{%s|inline=%s}} with %s" % (tn, inline, newtn))
            rmparam(t, "inline")
        elif inline.lower() in ["0", "f", "false", "n", "no", "off"]:
            newtn = None
            if tn in ["ux", "usex"]:
                newtn = "ux"
            elif tn in ["uxi", "uxa"]:
                p.msg("WARNING: Overriding {{%s}} with |inline=%s" % (tn, inline))
                newtn = "ux"
            elif tn in ["collocation", "co"]:
                newtn = "co"
            elif tn in ["coi", "coa"]:
                p.msg("WARNING: Overriding {{%s}} with |inline=%s" % (tn, inline))
                newtn = "co"
            elif tn in ["quote"]:
                newtn = "quote"
            elif tn in ["quotei", "quotea"]:
                p.msg("WARNING: Overriding {{%s}} with |inline=%s" % (tn, inline))
                newtn = "quote"
            else:
                continue
            blib.set_template_name(t, newtn)
            note_and_msg("replace {{%s|inline=%s}} with %s" % (tn, inline, newtn))
            rmparam(t, "inline")
        elif inline.lower() == "auto":
            newtn = None
            if tn in ["ux", "usex", "uxa"]:
                newtn = "uxa"
            elif tn == "uxi":
                p.msg("WARNING: Overriding {{uxi}} with |inline=%s" % inline)
                newtn = "uxa"
            elif tn in ["collocation", "co", "coa"]:
                newtn = "coa"
            elif tn == "coi":
                p.msg("WARNING: Overriding {{coi}} with |inline=%s" % inline)
                newtn = "coa"
            elif tn in ["quote", "quotea"]:
                newtn = "quotea"
            elif tn == "quotei":
                p.msg("WARNING: Overriding {{quotei}} with |inline=%s" % inline)
                newtn = "quotea"
            else:
                continue
            blib.set_template_name(t, newtn)
            note_and_msg("replace {{%s|inline=%s}} with %s" % (tn, inline, newtn))
            rmparam(t, "inline")
        else:
            p.msg("WARNING: Unrecognized value inline=%s: %s" % (inline, str(t).replace("\n", r"\n")))
            continue
        if str(t) != origt:
            p.msg("Replaced %s with %s" % (origt.replace("\n", r"\n"), str(t).replace("\n", r"\n")))
    return str(parsed), notes

if __name__ == "__main__":
    parser = blib.create_argparser("Convert ux/co/quote templates with |inline= to inline/auto equivalent",
                                   supports_concurrent_edits=True)
    args = parser.parse_args()
    start, end = blib.parse_start_end(args.start, args.end)

    blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
