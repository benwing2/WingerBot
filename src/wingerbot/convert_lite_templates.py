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
        if tn == "vi-l-lite":
            if t.has("3"):
                gloss = getp("3")
                if not gloss:
                    rmparam(t, "3")
                    note_and_msg("remove blank {{%s}} 3=" % tn)
            blib.set_template_name(t, "vi-l")
            note_and_msg("rename {{%s}} to {{vi-l}}" % tn)
        elif tn == "hanja form of-lite":
            blib.set_template_name(t, "ko-hanja form of")
            note_and_msg("rename {{%s}} to {{ko-hanja form of}}" % tn)
        elif re.search("^list:Latin script letter(s| names)/.*/simple$", tn):
            new_name = re.sub("/simple$", "", tn)
            blib.set_template_name(t, new_name)
            note_and_msg("rename {{%s}} to {{%s}}" % (tn, new_name))
        elif tn in ["IPA-lite", "IPAchar-lite", "n-g-lite", "q-lite", "gloss-lite", "langname-lite", "sense-lite",
                    "ux-lite", "rfe-lite", "ng-lite", "qualifier-lite", "vi-Han form of-lite", "vi-Nom form of-lite"]:
            new_name = re.sub("-lite$", "", tn)
            blib.set_template_name(t, new_name)
            note_and_msg("rename {{%s}} to {{%s}}" % (tn, new_name))
        elif tn in lite_templates_with_term:
            lite_props = lite_templates_with_term[tn]
            lang = getp(lite_props.termlang)
            altparam = lite_props.alt
            termparam = lite_props.term
            numglossparam = lite_props.numgloss
            if numglossparam and t.has(numglossparam):
                gloss = getp(numglossparam)
                if not gloss:
                    rmparam(t, numglossparam)
                    note_and_msg("remove blank {{%s}} %s=" % (tn, numglossparam))
            if altparam and t.has(altparam):
                alt = getp(altparam)
                if not alt:
                    if not numglossparam or not t.has(numglossparam):
                        rmparam(t, altparam)
                        note_and_msg("remove blank {{%s}} %s=" % (tn, altparam))
                else:
                    term = getp(termparam)
                    stripped_alt = p.expand_text("{{strip diacritics|%s|%s}}" % (lang, alt))
                    if stripped_alt is not False:
                        # The strip() is to work around a nasty bug in MediaWiki where a newline is inserted before
                        # a Lua output that starts with a *. See https://phabricator.wikimedia.org/T14974.
                        stripped_alt = stripped_alt.strip()
                        if stripped_alt == term:
                            t.add(termparam, alt, preserve_spacing=False)
                            if not numglossparam or not t.has(numglossparam):
                                rmparam(t, altparam)
                            else:
                                t.add(altparam, "", preserve_spacing=False)
                            note_and_msg("move {{%s}} %s=%s onto redundant diacritic-stripped %s=%s" % (
                                tn, altparam, alt, termparam, term))
                        else:
                            p.msg("not moving {{%s}} %s=%s onto non-redundant diacritic-stripped %s=%s (stripped alt is %s): %s" % (
                                tn, altparam, alt, termparam, term, stripped_alt, str(t)))
            term = getp(altparam) or altparam and getp(termparam)
            if t.has("tr"):
                tr = getp("tr")
                if not tr:
                    rmparam(t, "tr")
                    note_and_msg("remove blank {{%s}} tr=" % tn)
                else:
                    auto_tr = p.expand_text("{{xlit|%s|%s}}" % (lang, term))
                    if auto_tr is not False and "&" in auto_tr:
                        # See above for the reason for the strip().
                        auto_tr = auto_tr.strip()
                        new_auto_tr = p.expand_text("{{#invoke:string/templates|decode_entities|%s}}" % auto_tr)
                        if new_auto_tr is not False:
                            # See above for the reason for the strip().
                            new_auto_tr = new_auto_tr.strip()
                            if new_auto_tr != auto_tr:
                                p.msg("replace raw auto-translit %s with entity-decoded %s" % (auto_tr, new_auto_tr))
                                auto_tr = new_auto_tr
                    if auto_tr == tr:
                        rmparam(t, "tr")
                        note_and_msg("remove redundant {{%s}} tr=%s" % (tn, tr))
                    else:
                        p.msg("not removing tr=%s from {{%s}}, not equal to auto-translit %s: %s" % (
                            tr, tn, auto_tr, str(t)))
            if t.has("sc"):
                sc = getparam(t, "sc")
                if not sc:
                    rmparam(t, "sc")
                    note_and_msg("remove blank {{%s}} sc=" % tn)
                else:
                    agrees = check_script_agrees(term, lang, sc, p.msg, p.expand_text, str(t), "removing sc=")
                    if agrees:
                        rmparam(t, "sc")
                        notes.append("remove redundant {{%s}} sc=%s" % (tn, sc))
            new_name = re.sub("-lite$", "", tn)
            blib.set_template_name(t, new_name)
            note_and_msg("rename {{%s}} to {{%s}}" % (tn, new_name))
        if str(t) != origt:
            p.msg("Replaced %s with %s" % (origt, str(t)))
    notes = blib.group_notes(notes)
    other_notes = []
    consolidated_notes = defaultdict(list)
    consolidated_note_prefixes = ["rename", "move", "remove redundant", "remove blank"]
    for note in notes:
        for prefix in consolidated_note_prefixes:
            m = re.search("^%s (.*)" % prefix, note)
            if m:
                consolidated_notes[prefix].append(m.group(1))
                break
        else: # no break
            other_notes.append(note)
    notes = []
    for prefix in consolidated_note_prefixes:
        if prefix in consolidated_notes:
            this_notes = consolidated_notes[prefix]
            notes.append(prefix + " " + ", ".join(this_notes))
    notes.extend(other_notes)
    return str(parsed), notes


if __name__ == "__main__":
    parser = blib.create_argparser("Convert {{*-lite}} templates to normal equivalent")
    args = parser.parse_args()
    start, end = blib.parse_start_end(args.start, args.end)

    blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
