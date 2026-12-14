#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import msg, tname, pname

seen_pages = set()


def process_text_on_page(p):
    respelling = pagetitle_to_respelling.get(p.title, None)
    if not respelling:
        p.msg("WARNING: No respelling found for pagetitle")
        return
    if p.title in seen_pages:
        p.msg("WARNING: Already saw page, skipping")
        return
    seen_pages.add(p.title)

    notes = []

    modsec = blib.find_modifiable_lang_section(p.text, "Icelandic", p.msg, force_final_nls=True)
    if modsec is None:
        return
    secbody = modsec.secbody

    subsecs = blib.split_text_into_subsections(secbody, p.msg)
    subsections = subsecs.subsections

    has_etym_sections = "==Etymology 1==" in secbody
    if has_etym_sections and "====Pronunciation====" in secbody:
        p.msg("WARNING: Saw ==Etymology 1== along with etym-section-specific Pronunciation sections, can't add respelling %s" % respelling)
        return

    def construct_new_pron_template():
        pron_arg = respelling
        if pron_arg == "+":
            pron_arg = ""
        else:
            pron_arg = "|" + pron_arg
        return "{{is-IPA%s}}" % pron_arg, "* "

    def insert_into_existing_pron_section(k):
        parsed = blib.parse_text(subsections[k])
        for t in parsed.filter_templates():
            tn = tname(t)
            if tn == "is-IPA":
                p.msg("WARNING: Already saw {{is-IPA}}, not overwriting: %s" % str(t))
                return False
        else:  # no break
            new_pron_template, new_prefix = construct_new_pron_template()
            subsections[k] = new_prefix + new_pron_template + "\n" + subsections[k]
            notes.append("insert %s into existing Pronunciation section%s (manually assisted)" % (
                new_pron_template, " above Etymology 1" if has_etym_sections else ""))
        return True

    def insert_new_l3_pron_section(k):
        new_pron_template, new_prefix = construct_new_pron_template()
        subsections[k:k] = ["===Pronunciation===\n", new_prefix + new_pron_template + "\n\n"]
        notes.append("add top-level Icelandic pron %s%s (manually assisted)" % (
            new_pron_template, " above Etymology 1" if has_etym_sections else ""))

    if not has_etym_sections:
        for k, header in subsecs.header_list:
            if header == "Pronunciation":
                if not insert_into_existing_pron_section(k):
                    return
                break
        else:  # no break
            k = 2
            while k < len(subsections) and subsecs.headers[k] in ["Alternative forms", "Etymology"]:
                k += 2
            if k - 1 >= len(subsections):
                p.msg("WARNING: No lemma or non-lemma section at top level")
                return
            insert_new_l3_pron_section(k - 1)
    else:
        for k, header in subsecs.header_list:
            if header == "Pronunciation":
                if not insert_into_existing_pron_section(k):
                    return
                break
        else:  # no break
            for k, header in subsecs.header_list:
                if header == "Etymology 1":
                    insert_new_l3_pron_section(k - 1)
                    break
            else:  # no break
                p.msg("WARNING: Something wrong, location == 'top' but can't find Etymology 1 section")
                return

    return modsec.rebuild(secbody="".join(subsections)), notes


parser = blib.create_argparser(
    "Add Icelandic pronunciations based on file of directives"
)
parser.add_argument(
    "--direcfile", required=True, help="File containing pronunciations, as output from is_propose_pron.py and modified"
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)


def get_items(line_iter):
    for lineno, line in line_iter:
        if re.search("^Page [0-9]+", line):
            pass # Ignore message output from is_propose_pronun.py
        else:
            m = re.search("^(.+?)    +(.+?)    +.*$", line)
            if not m:
                msg("WARNING: Line %s: Unrecognized line: %s" % (lineno, line))
            else:
                pagetitle, respelling = m.groups()
                if respelling in ["?", "+?"]:
                    msg("Page %s %s: Skipping respelling given as %s" % (lineno, pagetitle, respelling))
                else:
                    yield lineno, pagetitle, respelling


pagetitle_to_respelling = {}
for _, (index, pagetitle, respelling) in blib.iter_items(
    get_items(blib.iter_items_from_file(args.direcfile)), start, end, get_name=lambda x: x[1], get_index=lambda x: x[0]
):
    def process_line(p):
        pagetitle_to_respelling[pagetitle] = respelling
    blib.do_edit(args, index, pagetitle, process_line, no_fetch_text=True)

blib.do_pagefile_cats_refs(
    args, start, end, process_text_on_page, default_pages=list(pagetitle_to_respelling.keys())
)
