#!/usr/bin/env python3

import re

from wingerbot import blib, lang_utils
from wingerbot.blib import getparam, tname

lang_data = lang_utils.get_lang_data()
etym_lang_data = lang_utils.get_etym_lang_data()
family_data = lang_utils.get_family_data()

def process_text_on_page(p):
    notes = []

    text = p.text
    p.msg("Processing")

    default_langcode = None
    is_ref_template = False
    if p.title.startswith("Template:R:"):
        is_ref_template = True
        m = re.search("^Template:R:([a-z-]+?):", p.title)
        if m:
            default_langcode = m.group(1)

    def replace_raw_category(m):
        catname = m.group(1).replace("_", " ").strip()
        mm = re.search("^(.*) reference templates$", catname)
        if mm:
            langname = mm.group(1)
            langobj = lang_data.languages_by_canonical_name.get(langname, None)
            langcode = None
            if not langobj:
                langobj = etym_lang_data.etym_languages_by_canonical_name.get(langname, None)
            if langobj:
                langcode = langobj["code"]
            else:
                langobj = family_data.families_by_canonical_name.get(langname, None)
                if langobj:
                    langcode = "fam:" + langobj["code"]
            if langcode:
                if default_langcode == langcode:
                    retval = "{{tcat}}"
                elif is_ref_template:
                    retval = "{{tcat|lang=%s}}" % langcode
                else:
                    retval = "{{tcat|ref|lang=%s}}" % langcode
                notes.append("replace raw category with %s" % retval)
                return retval
            else:
                p.msg("WARNING: Unrecognized language or family name: %s" % langname)
                return m.group(0)
        else:
            return m.group(0)

    text = re.sub(r"\[\[\s*[Cc][Aa][Tt](?:[Ee][Gg][Oo][Rr][Yy])?\s*:([^|\[\]]*)\]\]", replace_raw_category, text)
    text = re.sub(
        r"\[\[\s*[Cc][Aa][Tt](?:[Ee][Gg][Oo][Rr][Yy])?\s*:([^|\[\]]*)\|[^|\[\]]*\]\]", replace_raw_category, text
    )
    parsed = blib.parse_text(text)
    all_langs = []
    first = None
    templates_to_blank_out = []

    def optimize_lang_codes_for_proto_languages(langs):
        new_langs = []
        for lang in langs:
            if lang.endswith("-pro"):
                bare_lang = lang[:-4]
                if (
                    bare_lang not in lang_data.languages_by_code and
                    bare_lang not in etym_lang_data.etym_languages_by_code
                ):
                    lang = bare_lang
            if lang not in new_langs:
                new_langs.append(lang)
        return new_langs

    for t in parsed.filter_templates():
        origt = str(t)
        tn = tname(t)
        langs = []
        if tn in ["refcat", "reference template cat"]:
            langs = blib.fetch_param_chain(t, "1")
            if default_langcode and default_langcode not in langs:
                langs = [default_langcode] + langs
            if not langs:
                p.msg("WARNING: {{refcat}} without lang code and no default lang code available: %s" % str(t))
                continue
            if not first:
                # Leave alone templates that will be erased. Otherwise e.g. in [[Template:R:mnc:Kawachi:2002]],
                # both occurrences of {{refcat}} in {{refcat|mnc}}{{refcat|ja}} get converted to {{tcat|lang=mnc,ja}}
                # and both then get blanked out.
                del t.params[:]
                blib.set_template_name(t, "tcat")
                if not is_ref_template:
                    t.add("1", "ref")
                langs = optimize_lang_codes_for_proto_languages(langs)
                if langs != [default_langcode]:
                    t.add("lang", ",".join(langs))
                notes.append("convert {{refcat}} to {{tcat}}")
                p.msg("Replaced %s with %s" % (origt, str(t)))
        elif tn == "tcat":
            tcat_type = getparam(t, "1")
            if not tcat_type and is_ref_template:
                tcat_type = "ref"
            if tcat_type == "ref":
                lang = getparam(t, "lang")
                if not lang:
                    if default_langcode:
                        lang = default_langcode
                    else:
                        p.msg("WARNING: {{tcat|ref}} without lang code and no default lang code available: %s" % str(t))
                if lang:
                    langs = lang.replace(" ", "").split(",")
            else:
                continue
        else:
            continue
        if first:
            templates_to_blank_out.append(t)
        else:
            first = t 
        for lang in langs:
            if lang not in all_langs:
                all_langs.append(lang)

    if first:
        origfirst = str(first)
        del first.params[:]
        if not is_ref_template:
            first.add("1", "ref")
        all_langs = optimize_lang_codes_for_proto_languages(all_langs)
        if all_langs != [default_langcode]:
            first.add("lang", ",".join(all_langs))
        if str(first) != origfirst:
            if templates_to_blank_out:
                notes.append("combine multiple {{tcat}} occurrences")
            else:
                notes.append("optimize {{tcat}}")
            p.msg("Replaced %s with %s" % (origfirst, str(first)))
        elif templates_to_blank_out:
            notes.append("combine multiple {{tcat}} occurrences")

    text = str(parsed)

    for t in templates_to_blank_out:
        # We need to not replace if we would replace more than one occurrence otherwise we may blank out all
        # occurrences of tcat (e.g. in [[Category:Hausa reference templates]][[Category:Hausa reference templates]]
        # where the same set of languages occurs more than once).
        text, _ = blib.replace_in_text(text, re.escape(str(t)) + "\n*", "", p.msg, is_re=True, abort_if_warning=True)

    if p.title.endswith("/documentation"):
        newtext = re.sub(r"<includeonly>\s*(\{\{tcat(\|[^{}]*)?\}\})\s*</includeonly>", r"\1", text)
        if newtext != text:
            notes.append("remove unnecessary <includeonly>...</includeonly> around {{tcat}}")
            text = newtext

    return text, notes    

parser = blib.create_argparser(
    "Convert {{refcat}} and raw categories to {{tcat}} in reference templates",
    supports_concurrent_edits="serial",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)
