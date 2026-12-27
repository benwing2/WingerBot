#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, pname, tname

def process_text_on_page(p):
    notes = []

    text = p.text
    p.msg("Processing")

    parsed = blib.parse_text(text)
    for t in parsed.filter_templates():
        tn = tname(t)
        #p.msg("Saw {{%s}}" % tn)
        if tn == "#invoke:quote":
            max_lspace = 0
            new_max_lspace = 0
            num_normalized_whitespace = 0
            prev_param = None
            prev_param_origvalue = None
            for param in t.params:
                pn = str(param.name) # not pname(), so we can examine the right-side whitespace
                pv = str(param.value) # not pvalue(); we don't want to strip
                if len(re.sub("[^{]", "", pv)) > len(re.sub("[^}]", "", pv)):
                    # This should not happen. It happens in mwparserfromhell 0.7.2 due to a bug.
                    break
                #if (
                #    re.search("^[0-9]+$", pn.strip()) and prev_param is not None and
                #    pname(prev_param) != "template" and not re.search("^[0-9]+$", pname(prev_param))
                #):
                #    # This should not happen. It happens in mwparserfromhell 0.7.2 due to a bug.
                #    prev_param.value = prev_param_origvalue
                #    break
                prev_param = param
                prev_param_origvalue = pv
                #p.msg("Saw %s=<<%s>>" % (pn, pv))
                # Leave alone bare <!---->, which may be an intentional section separator
                pv = re.sub(r"<!--(\s+)-->(\s*)\Z", r"\1\2", pv)
                pv = pv.lstrip()
                if re.search(r"\s\Z", pn):
                    pv = " " + pv
                m = re.search(r"\A(.*?)(\s*)\Z", pv, flags=re.S)
                assert m
                paramtext, param_rightspace = m.groups()
                param_rightspace = param_rightspace.lstrip(" \t")
                if not paramtext.endswith("-->"):
                    if "\n" not in param_rightspace:
                        param_rightspace = "\n" + param_rightspace
                    m = re.search(r"\n(\s*)\Z", param_rightspace)
                    assert m
                    max_lspace = max(max_lspace, new_max_lspace)
                    new_max_lspace = len(m.group(1))
                new_param_value = paramtext + param_rightspace
                normalized_whitespace = False
                newpn = pn.lstrip()
                if newpn != pn:
                    param.name = newpn
                    normalized_whitespace = True
                if str(param.value) != new_param_value:
                    normalized_whitespace = True
                if normalized_whitespace:
                    num_normalized_whitespace += 1
                new_value = paramtext + param_rightspace
                new_value_newline_collapsed = re.sub(r"\n+", "\n", new_value)
                if new_value != new_value_newline_collapsed:
                    notes.append("collapse 2+ newlines into one")
                param.value = new_value_newline_collapsed
                prev_param = param
            if num_normalized_whitespace:
                notes.append("normalized whitespace for %s param%s in {{#invoke:quote|%s}}" % (
                    num_normalized_whitespace, "s" if num_normalized_whitespace > 1 else "", getparam(t, "1").strip()
                ))
            if max_lspace > 0:
                # Conceptually "max_lspace" is the maximum common amount of whitespace on the left side of the line,
                # before the |. But in reality the space is at the end of the preceding parameter.
                prev_param = None
                for param in t.params:
                    if prev_param is not None:
                        pv = str(prev_param.value) # not pvalue(); we don't want to strip
                        m = re.search(r"\A(.*?\n)(\s*)((?:-->)?)\Z", pv, flags=re.S)
                        if not m:
                            p.msg("WARNING: Something wrong, parameter %s=%s doesn't have a newline after normalization" % (
                                pname(param), pv
                            ))
                        else:
                            paramtext, param_rightspace, close_comment = m.groups()
                            param_rightspace = param_rightspace[max_lspace:]
                            prev_param.value = paramtext + param_rightspace + close_comment
                    prev_param = param
                notes.append("removed %s-character common whitespace from left side of each line in {{#invoke:quote|%s}}" % (
                    max_lspace, getparam(t, "1").strip()
                ))

    text = str(parsed)

    return text, notes    

parser = blib.create_argparser(
    "Clean and normalize whitespace in {{#invoke:quote|...}} templates",
    supports_concurrent_edits="serial",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
