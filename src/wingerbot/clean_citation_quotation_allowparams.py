#!/usr/bin/env python3

import re
import mwparserfromhell
import mwparserfromhell.nodes

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, pname, tname

TEMP1 = "\uFFF1"
TEMP2 = "\uFFF2"
TEMP3 = "\uFFF3"
TEMP4 = "\uFFF4"
TEMP5 = "\uFFF5"
TEMP6 = "\uFFF6"
TEMP7 = "\uFFF7"

param_groups = {
    "text": ({"passage", "norm", "normalization", "normurl", "normalizationurl", "ll", "lb"}, True),
    "page": ({"pages", "page_plain"}, False),
    "t": ({"translation", "gloss", "turl", "translationurl", "lit", "liturl"}, False), # not always False!
    "sc": ({"normsc"}, False),
    "tr": ({"transliteration", "subst"}, False), # not always False!
    "ts": ({"transcription"}, False),
    "chapter": ({"chapter_number", "chapter_plain", "trans-chapter"}, False),
    "volume": ({"vol", "volume_number", "vol_number", "volume_plain", "vol_plain"}, False),
}

def process_text_on_page(p):
    notes = []

    text = p.text
    p.msg("Processing")

    issued_warnings = False
    def process_param_list(val):
        val = val.strip()
        if not val:
            return set()
        val = re.sub("<!--.*?-->", "", val).strip()
        return set(re.split(r"\s*,\s*", val))

    text = text.replace("{{#ifexpr:", "{{fooqqqifexpr|")
    text = text.replace("{{#expr:", "{{fooqqqexpr|")
    text = text.replace("{{#if:", "{{fooqqqif|")
    text = text.replace("{{#ifeq:", "{{fooqqqifeq|")
    text = text.replace("{{#switch:", "{{fooqqqswitch|")
    text = re.sub(r"(\} *[<>]?)=", r"\1" + TEMP5, text)
    text = re.sub(r"(\} *)<([^!])", r"\1" + TEMP6 + r"\2", text)
    text = re.sub(r"(\} *)>", r"\1" + TEMP7, text)
    text = (text.replace("[[", TEMP1).replace("]]", TEMP2).replace("[", TEMP3).replace("]", TEMP4)
            .replace(TEMP1, "[[").replace(TEMP2, "]]"))
    parsed = blib.parse_text(text)
    for t in parsed.filter_templates():
        def getp(param):
            return getparam(t, param).strip()
        tn = tname(t)
        #p.msg("Saw {{%s}}" % tn)
        if tn == "#invoke:quote":
            if str(t.params[0].value).strip() not in ["call_template", "call_quote_template"]:
                continue
            allowparams = process_param_list(getp("allowparams"))
            #p.msg("Saw allowparams=%s" % allowparams)
            if not allowparams:
                if re.search(r"\| *allowparams *=", str(t)):
                    p.msg("WARNING: Saw allowparams= in template but parser wrongly skipped it")
                #p.msg("Saw params=%s" % t.params)
                continue
            seen_params = set()
            tcode = blib.parse_text(str(t))
            for varref in tcode.ifilter(recursive=True, forcetype=mwparserfromhell.nodes.Argument):
                seen_params.add(re.sub("<includeonly>.*</includeonly>", "", re.sub("<noinclude>.*</noinclude>", "", str(varref.name))).strip())
            other_params = set()
            other_params |= process_param_list(getp("copyparams")) | process_param_list(getp("propagateparams"))
            for group, (assocparams, copy_group) in param_groups.items():
                group_params = set()
                aliases = process_param_list(getp(group + "alias")) | process_param_list(getp(group + "param"))
                if aliases:
                    copy_group = True
                copy_group_spec = getp("copy" + group)
                if copy_group_spec:
                    if copy_group_spec.lower() in ["0", "false", "no"]:
                        copy_group = False
                    else:
                        copy_group = True
                other_params |= aliases
                if copy_group:
                    other_params |= {group} | assocparams
            seen_params -= other_params
            allowparams -= other_params
            if seen_params == allowparams:
                rmparam(t, "allowparams")
                notes.append("remove allowparams= equal to seen params")
            unseen_allowed = allowparams - seen_params
            if unseen_allowed:
                p.msg("WARNING: unseen but allowed param(s) %s" % ",".join(sorted(list(unseen_allowed))))
                issued_warnings = True
            seen_disallowed = seen_params - allowparams
            if seen_disallowed:
                p.msg("WARNING: seen but disallowed param(s) %s" % ",".join(sorted(list(seen_disallowed))))
                issued_warnings = True

    text = str(parsed)
    if not issued_warnings and re.search(r"\| *allowparams *=", text):
        p.msg("WARNING: allowparams= and no warnings issued")
        #p.msg("Text follows: <<<%s>>>" % text)
    text = text.replace("{{fooqqqifexpr|", "{{#ifexpr:")
    text = text.replace("{{fooqqqexpr|", "{{#expr:")
    text = text.replace("{{fooqqqif|", "{{#if:")
    text = text.replace("{{fooqqqifeq|", "{{#ifeq:")
    text = text.replace("{{fooqqqswitch|", "{{#switch:")
    text = text.replace("{{fooqqquc|", "{{uc:")
    text = text.replace("{{fooqqqucfirst|", "{{ucfirst:")
    text = text.replace(TEMP3, "[")
    text = text.replace(TEMP4, "]")
    text = text.replace(TEMP5, "=")
    text = text.replace(TEMP6, "<")
    text = text.replace(TEMP7, ">")

    return text, notes    

parser = blib.create_argparser(
    "Remove allowparams= equal to params used in {{#invoke:quote|call_template}} templates",
    supports_concurrent_edits="serial",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
