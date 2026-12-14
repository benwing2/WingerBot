#!/usr/bin/env python3

import re, json

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname, pname, msg

def process_text_on_page(p):
    parsed = blib.parse_text(p.text)

    notes = []

    for t in parsed.filter_templates():
        tn = tname(t)
        origt = str(t)

        def getp(param):
            return getparam(t, param).strip()

        if tn == "mul-letter":
            sc = getp("sc")
            upper = getp("upper")
            lower = getp("lower")
            jsonpropstr = p.expand_text("{{letter|mul|json=1}}")
            if not jsonpropstr:
                continue
            props = json.loads(jsonpropstr)
            if sc:
                if sc == props["default_script"]:
                    p.msg("Redundant sc=%s: %s" % (sc, origt))
                    rmparam(t, "sc")
                    notes.append("remove redundant sc=%s from {{mul-letter}}" % sc)
                else:
                    p.msg("Non-redundant sc=%s, default=%s: %s" % (sc, props["default_script"], origt))
            if upper:
                if upper == props["default_uppage"]:
                    p.msg("Redundant upper=%s: %s" % (upper, origt))
                    rmparam(t, "upper")
                    notes.append("remove redundant upper=%s from {{mul-letter}}" % upper)
                else:
                    p.msg("Non-redundant upper=%s, default=%s: %s" % (upper, props["default_uppage"], origt))
            if lower:
                if lower == props["default_lopage"]:
                    p.msg("Redundant lower=%s: %s" % (lower, origt))
                    rmparam(t, "lower")
                    notes.append("remove redundant lower=%s from {{mul-letter}}" % lower)
                else:
                    p.msg("Non-redundant lower=%s, default=%s: %s" % (lower, props["default_lopage"], origt))
            params = []
            for param in t.params:
                pn = pname(param)
                pv = str(param.value).strip()
                params.append((pn, pv))
            del t.params[:]
            blib.set_template_name(t, "letter")
            t.add("1", "mul")
            for pn, pv in params:
                if pn == "1":
                    p.msg("WARNING: Skipping 1=%s: %s" % (pv, origt))
                else:
                    t.add(pn, pv, preserve_spacing=False)
            notes.append("convert {{mul-letter}} to {{letter|mul}}")

    text = str(parsed)
    return text, notes

parser = blib.create_argparser(
    "Convert {{mul-letter}} to {{letter|mul}}",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
