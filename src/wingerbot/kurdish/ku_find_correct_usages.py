#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, tname
from wingerbot.lang_utils import arabic_charset

templates_seen = {}
templates_changed = {}


def process_text_on_page(p):
    p.msg("Processing")

    notes = []

    def process_param(obj):
        notes = []
        t = obj.t

        def getp(param):
            return getparam(t, param)

        if args.find:
            p.msg("Found param %s: %s" % str(t))
            return
        foreign = None
        latin = None
        match obj.param:
            case ("separate", foreign, latin):
                pval = getp(foreign)
                if not pval or pval == "-":
                    p.msg("Leaving %s as ku: %s" % (obj.param, str(t)))
                    return
                foreign = getp(foreign)
                latin = getp(latin)
            case ("separate-title", foreign_dest, latin):
                p.msg("WARNING: Skipping param %s referencing page title: %s" % (obj.param, str(t)))
            case ("inline", foreign_param, foreign_mod, latin_mod, inline_mod):
                foreign = inline_mod.mainval if foreign_mod is None else inline_mod.get_modifier(foreign_mod)
                latin = inline_mod.get_modifier(latin_mod)
            case ("notforeign"):
                p.msg("WARNING: Skipping template with not-foreign text, needs manual review: %s" % str(t))
            case _:
                p.msg("WARNING: Unrecognized obj.param structure: %s" % obj.param)
        if not foreign or not latin or latin in ["-", "?"]:
            p.msg("Skipped: foreign=%s, latin=%s in %s" % (foreign, latin, str(obj.t)))
        else:
            newlatin = do_convert_g_breve(latin)
            if latin == newlatin:
                p.msg("Skipped: foreign=%s, latin=%s in %s" % (foreign, latin, str(obj.t)))
            else:

                def make_orig_template(foreignparam, foreign):
                    if obj.langparam == "1":
                        return "{{%s|%s|...|%s=%s}}" % (tname(obj.t), obj.tlang, foreignparam, foreign)
                    else:
                        return "{{%s|...|%s|...|%s=%s}}" % (tname(obj.t), obj.tlang, foreignparam, foreign)

                match obj.param:
                    case ("separate" | "separate-title", foreignparam, latinparam):
                        origtemp = make_orig_template(foreignparam, foreign)
                        p.msg("In %s, replacing %s=%s with %s" % (origtemp, latinparam, latin, newlatin))
                        notes.append("replace %s=%s with %s in %s" % (latinparam, latin, newlatin, origtemp))
                        addparam(obj.t, latinparam, newlatin)
                    case ("inline", foreign_param, foreign_mod, latin_mod, inline_mod):
                        origtemp = make_orig_template(foreign_param, getp(foreign_param))
                        p.msg("In %s, replacing <%s:%s> with %s" % (origtemp, latin_mod, latin, newlatin))
                        notes.append("replace <%s:%s> with %s in %s" % (latin_mod, latin, newlatin, origtemp))
                        inline_mod.set_modifier(latin_mod, newlatin)
                        addparam(obj.t, foreign_param, inline_mod.reconstruct_param())
                    case _:
                        p.msg("WARNING: Unrecognized obj.param structure: %s" % obj.param)
                return notes
        return None
        origt = str(t)
        lpar = obj.langparam
        if re.search("[%s]" % arabic_charset, getparam(t, obj.param)):
            if getparam(t, lpar) != "ku":
                p.msg(
                    "WARNING: %s=%s not ku, don't know how to change language: %s" % (lpar, getparam(t, lpar), str(t))
                )
                return
            t.add(lpar, "ckb")
            p.msg("Replaced %s with %s" % (origt, str(t)))
            return ["convert {{%s|ku}} to lang ckb based on Arabic script in param" % tname(t)]
        if getparam(t, lpar) != "ku":
            p.msg("WARNING: %s=%s not ku, don't know how to change language: %s" % (lpar, getparam(t, lpar), str(t)))
            return
        t.add(lpar, "kmr")
        p.msg("Replaced %s with %s" % (origt, str(t)))
        return ["convert {{%s|ku}} to lang kmr based on Latin script in param" % tname(t)]

    return blib.process_one_page_links(
        p, ["ku"], process_param, templates_seen, templates_changed, include_notforeign=True
    )


parser = blib.create_argparser(
    "Find or correct usages of language code 'ku'"
)
parser.add_argument("--find", action="store_true", help="Find usages only")
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
blib.output_process_links_template_counts(templates_seen, templates_changed)
