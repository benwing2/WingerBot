#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname
from wingerbot.remove_redundant_sc import check_script_agrees
from dataclasses import dataclass
from collections import defaultdict

@dataclass
class Template:
    term: str
    alt: str | None
    numgloss: str | None
    termlang: str = "1"

lite_templates_with_term = {
    "l-lite": Template("2", "3", "4"),
    "l-self-lite": Template("2", "3", "4"),
    "m-lite": Template("2", "3", "4"),
    "cog-lite": Template("2", "3", "4"),
    "ncog-lite": Template("2", "3", "4"),
    "inh-lite": Template("3", "4", "5", termlang="2"),
    "der-lite": Template("3", "4", "5", termlang="2"),
    "bor-lite": Template("3", "4", "5", termlang="2"),
    "lang-lite": Template("2", None, None),
}

def process_text_on_page(p):
    notes = []
    def note_and_msg(txt):
        p.msg(txt)
        notes.append(txt)

    parsed = blib.parse_text(p.text)
    for t in parsed.filter_templates():
        tn = tname(t)
        origt = str(t)
        def getp(param):
            return getparam(t, param).strip()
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
                p.msg("WARNING: Overriding {{uxa}} with |inline=%s" % inline)
                newtn = "uxi"
            elif tn in ["collocation", "co", "coi"]:
                newtn = "coi"
            elif tn == "coa":
                p.msg("WARNING: Overriding {{coa}} with |inline=%s" % inline)
                newtn = "coi"
            elif tn in ["quote", "quotei"]:
                newtn = "quotei"
            elif tn == "quotea":
                p.msg("WARNING: Overriding {{quotea}} with |inline=%s" % inline)
                newtn = "quotei"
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
            p.msg("WARNING: Unrecognized value inline=%s: %s" % (inline, str(t)))
            continue
        if str(t) != origt:
            p.msg("Replaced %s with %s" % (origt, str(t)))
    return str(parsed), notes

if __name__ == "__main__":
    parser = blib.create_argparser("Convert ux/co/quote templates with |inline= to inline/auto equivalent")
    args = parser.parse_args()
    start, end = blib.parse_start_end(args.start, args.end)

    blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
