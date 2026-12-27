#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname, pname, pvalue


def process_text_on_page(p):
    notes = []
    parsed = blib.parse_text(p.text)
    for t in parsed.filter_templates():
        def getp(param):
            return getparam(t, param).strip()
        tn = tname(t)
        origt = str(t)
        if tn in ["ang-noun", "ang-proper noun", "ang-prop"]:
            heads = blib.fetch_param_chain(t, "head")
            id = getp("id")
            genders = blib.fetch_param_chain(t, ["1", "g"], "g")
            pls = blib.fetch_param_chain(t, "2", "pl")
            must_continue = False
            for param in t.params:
                pn = pname(param)
                if pn not in ["1", "2", "id"] and not re.search("^(head|g|pl)[0-9]*$", pn):
                    p.msg("WARNING: Unrecognized param %s=%s in %s" % (pn, pvalue(param), str(t)))
                    must_continue = True
                    break
            if must_continue:
                continue
            del t.params[:]
            heads = ",".join(heads)
            genders = ",".join(genders)
            pls = ",".join(pls)
            if heads or genders or pls:
                t.add("1", heads)
            if genders or pls:
                t.add("2", genders)
            if pls:
                t.add("3", pls)
            if id:
                t.add("id", id)
            if origt != str(t):
                notes.append("reorganize {{%s}} params" % tn)
        elif tn in ["ang-verb"]:
            heads = blib.fetch_param_chain(t, [1, "head"], "head")
            id = getp("id")
            must_continue = False
            for param in t.params:
                pn = pname(param)
                if pn not in ["1", "id"] and not re.search("^(head)[0-9]*$", pn):
                    p.msg("WARNING: Unrecognized param %s=%s in %s" % (pn, pvalue(param), str(t)))
                    must_continue = True
                    break
            if must_continue:
                continue
            del t.params[:]
            heads = ",".join(heads)
            if heads:
                t.add("1", heads)
            if id:
                t.add("id", id)
            if origt != str(t):
                notes.append("reorganize {{ang-verb}} params")
        elif tn in ["ang-adj", "ang-adv"]:
            heads = blib.fetch_param_chain(t, ["1", "head"], "head")
            comps = blib.fetch_param_chain(t, ["2", "comp"], "comp")
            sups = blib.fetch_param_chain(t, ["3", "sup"], "sup")
            advs = blib.fetch_param_chain(t, "adv")
            id = getp("id")
            indecl = getp("indecl")
            must_continue = False
            for param in t.params:
                pn = pname(param)
                if pn not in ["1", "2", "3", "id", "indecl"] and not re.search("^(head|comp|sup|adv)[0-9]*$", pn):
                    p.msg("WARNING: Unrecognized param %s=%s in %s" % (pn, pvalue(param), str(t)))
                    must_continue = True
                    break
            if must_continue:
                continue
            del t.params[:]
            heads = ",".join(heads)
            comps = ",".join(comps)
            sups = ",".join(sups)
            if heads or comps or sups:
                t.add("1", heads)
            if comps or sups:
                t.add("2", comps)
            if sups:
                t.add("3", sups)
            # Adverbs don't have indecl= or adv= but we just won't trigger on those params in that case.
            if indecl:
                t.add("indecl", indecl)
            if advs:
                t.add("adv", advs)
            if id:
                t.add("id", id)
            if origt != str(t):
                notes.append("reorganize {{%s}} params" % tn)
        elif tn in ["ang-adj-comp", "ang-adj-sup", "ang-adv-comp", "ang-adv-sup"]:
            heads = blib.fetch_param_chain(t, ["1", "head"], "head")
            positives = blib.fetch_param_chain(t, "positive")
            comps = blib.fetch_param_chain(t, "comp")
            sups = blib.fetch_param_chain(t, "sup")
            id = getp("id")
            indecl = getp("indecl")
            must_continue = False
            for param in t.params:
                pn = pname(param)
                if pn not in ["1", "id", "indecl"] and not re.search("^(head|comp|sup|positive)[0-9]*$", pn):
                    # comp only exists for *-sup and vice-versa, but occurrences of the other should throw an error in
                    # Lua.
                    p.msg("WARNING: Unrecognized param %s=%s in %s" % (pn, pvalue(param), str(t)))
                    must_continue = True
                    break
            if must_continue:
                continue
            del t.params[:]
            heads = ",".join(heads)
            positives = ",".join(positives)
            comps = ",".join(comps)
            sups = ",".join(sups)
            if heads:
                t.add("1", heads)
            if positives:
                t.add("positive", positives)
            if comps:
                t.add("comp", comps)
            if sups:
                t.add("sup", sups)
            if indecl:
                t.add("indecl", indecl)
            if id:
                t.add("id", id)
            if origt != str(t):
                notes.append("reorganize {{%s}} params" % tn)

        if str(t) != origt:
            p.msg("Replaced %s with %s" % (origt, str(t)))
    return str(parsed), notes


parser = blib.create_argparser(
    "Convert Old English headwords to new format",
    supports_concurrent_edits="serial",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(
    args, start, end, process_text_on_page, default_cats=["Old English lemmas", "Old English non-lemma forms"]
)
