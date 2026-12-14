#!/usr/bin/env python3

import re

from wingerbot import blib
from wingerbot.blib import getparam, tname, pname, msg


short_vowel = "aeiouyöAEIOUYÖ"
long_vowel = "áéíóúýæÁÉÍÓÚÝÆ"
vowel = short_vowel + long_vowel
ipa_vowel = "aeiouɛɪɔʏœ"
SECONDARY_STRESS = "ˌ"


non_compounds = {"andi", "ar", "ara", "ari", "indi", "ing", "ingar", "ings", "ingur", "ir", "ismi", "isti", "ni", "sla", "slu", "un", "unar", "ur", "ða", "ði"}

def reject_part_too_short(part):
    if not re.search("[" + vowel + "]", part):
        return True
    if len(part) == 1 and part not in long_vowel:
        return True
    return False


def find_etymology_templates(sectext):
    parsed = blib.parse_text(sectext)
    etym_templates = []
    for t in parsed.filter_templates():
        tn = tname(t)
        if (tn in ["pre", "prefix", "suf", "suffix", "com", "compound", "af", "affix", "con", "confix",
                   "surf", "surface analysis"] and getparam(t, "1") == "is"):
            etym_templates.append(t)
    return etym_templates


def etym_template_to_parts(t):
    def getp(param):
        return getparam(t, param)
    def remove_inline_mods(part):
        return re.sub("<.*>$", "", part)
    def make_prefix(part):
        if not part.endswith("-"):
            part = part + "-"
        return part
    def make_suffix(part):
        if not part.startswith("-"):
            part = "-" + part
        return part

    tn = tname(t)
    parts = blib.fetch_param_chain(t, "2")
    parts = [remove_inline_mods(part) for part in parts]
    if tn in ["pre", "prefix"]:
        if not parts:
            return parts
        base = parts[-1]
        prefixes = [make_prefix(part) for part in parts[:-1]]
        return prefixes + [base]
    elif tn in ["suf", "suffix"]:
        if not parts:
            return parts
        base = parts[0]
        suffixes = [make_suffix(part) for part in parts[1:]]
        return [base] + suffixes
    elif tn in ["con", "confix"]:
        if len(parts) < 3:
            return parts
        return [make_prefix(parts[0])] + [parts[1]] + [make_suffix(parts[2])]
    else:
        return parts


def get_etym_divisions(p, pagetext):
    subsecs = blib.split_text_into_subsections(pagetext, p.msg)
    divisions = []
    for k, header in subsecs.header_list:
        if header.startswith("Etymology"):
            etymtext = subsecs.subsections[k]
            etym_templates = find_etymology_templates(etymtext)
            for t in etym_templates:
                etym_parts = etym_template_to_parts(t)
                if etym_parts not in [div for temp, div in divisions]:
                    divisions.append((t, etym_parts))
                if len(divisions) > 1:
                    p.msg("WARNING: Found multiple possible etymological divisions: %s" % (
                        "; ".join("+".join(division) for temp, division in divisions)
                    ))
    return divisions


def shorten_hyphenated_respelling(p, respelling):
    pagename = p.title
    if respelling.replace("-", "") != pagename:
        p.msg("WARNING: Respelling %s not same as pagetitle with extra hyphens, something wrong" %
            respelling)
        return respelling

    substs = []
    for subst in re.findall("-+[^-][^-]?[^-]?", respelling):
        subst_no_hyphens = subst.replace("-", "")
        if len(re.findall(re.escape(subst_no_hyphens), pagename)) > 1:
            p.msg("Full abbreviation %s in respelling %s found multiple times in pagename, not shortening hyphenation" % (
                subst, respelling
            ))
            return respelling
        elif len(subst_no_hyphens) == 3:
            m = re.search("^(-+)", subst)
            two_letter_subst = m.group(1) + subst_no_hyphens[0:2]
            if len(re.findall(re.escape(subst_no_hyphens[0:2]), pagename)) == 1:
                assert m
                subst = two_letter_subst
            else:
                p.msg("Two-letter abbreviation %s in respelling %s found multiple times in pagename, using three-letter abbreviation %s" % (
                    two_letter_subst, respelling, subst))
        substs.append(subst)
    
    return "[" + ",".join(substs) + "]"


def find_best_division(p, pagename, t, etym_division, level=0):
    if "-" in pagename:
        p.msg("WARNING: Hyphen in pagename, can't handle currently")
        return None
    if len(etym_division) == 1:
        p.msg("WARNING: Can't find hyphenation point, only one part: %s" % str(t))
        return None
    elif len(etym_division) >= 4:
        p.msg("WARNING: Can't find hyphenation point, more than three parts: %s" % str(t))
        return None
    all_pagename_divisions = []
    division_text = ""
    hyphenated_etym_division = re.sub("--+", "-", "-".join(etym_division))
    if len(etym_division) == 3:
        division_text = "double-hyphen"
        for i in range(1, len(pagename) - 1):
            for j in range(i + 1, len(pagename) - 1):
                part1 = pagename[0:i]
                part2 = pagename[i:j]
                part3 = pagename[j:]
                if reject_part_too_short(part1) or reject_part_too_short(part2) or reject_part_too_short(part3):
                    continue
                all_pagename_divisions.append("%s-%s-%s" % (part1, part2, part3))
    else:
        division_text = "single-hyphen"
        for i in range(1, len(pagename) - 1):
            part1 = pagename[0:i]
            part2 = pagename[i:]
            if reject_part_too_short(part1) or reject_part_too_short(part2):
                continue
            all_pagename_divisions.append("%s-%s" % (part1, part2))
    if not all_pagename_divisions:
        p.msg("WARNING: Can't find any possible hyphenations for etymology division %s: %s" % (
            hyphenated_etym_division, str(t)))
        return None
    min_pagename_divisions = []
    min_distance = 99999999
    for proposed_division in all_pagename_divisions:
        levenshtein_dist = blib.levenshtein(proposed_division, hyphenated_etym_division)
        if levenshtein_dist < min_distance:
            min_distance = levenshtein_dist
            min_pagename_divisions = [proposed_division]
        elif levenshtein_dist == min_distance:
            min_pagename_divisions.append(proposed_division)
    if len(min_pagename_divisions) > 1:
        p.msg("Minimum Levenshtein distance = %s for multiple divisions: %s: %s" % (
            min_distance, ", ".join(min_pagename_divisions), str(t)))
        new_min_pagename_divisions = []
        for pagename_division in min_pagename_divisions:
            pagename_division_splits = pagename_division.split("-")
            if len(pagename_division_splits) != len(etym_division):
                p.msg("WARNING: Something wrong, proposed division %s doesn't have the same number of parts as etym division %s" % (
                    pagename_division, "|".join(etym_division))
                )
                break
            else:
                for pagename_split, etym_part in zip(pagename_division_splits, etym_division):
                    etym_part = etym_part.replace("-", "")
                    if (len(etym_part) == 1 and not pagename_split.startswith(etym_part) or
                        len(etym_part) > 1 and not pagename_split.startswith(etym_part[0:2])):
                        break
                else: # no break
                    new_min_pagename_divisions.append(pagename_division)
        else: # no break
            if new_min_pagename_divisions:
                min_pagename_divisions = new_min_pagename_divisions
    proposed_divisions = []    
    for pagename_division in min_pagename_divisions:
        pagename_division_splits = pagename_division.split("-")
        if len(pagename_division_splits) != len(etym_division):
            p.msg("WARNING: Something wrong, proposed division %s doesn't have the same number of parts as etym division %s" % (
                pagename_division, "|".join(etym_division))
            )
            proposed_divisions.append(pagename_division)
        else:
            pagename_splits = [[]]
            subdivided = False
            for pagename_split, etym_part in zip(pagename_division_splits, etym_division):
                etym_part_divisions = noun_to_etym_divisions.get(etym_part, [])
                if etym_part_divisions:
                    subdivided = True
                    for part_t, part_div in etym_part_divisions:
                        best_part_divisions = find_best_division(p, pagename_split, part_t, part_div, level=level + 1)
                        if best_part_divisions:
                            new_pagename_splits = []
                            for pagename_split in pagename_splits:
                                for proposed_part_division in best_part_divisions:
                                    proposed_part_division = proposed_part_division.replace("--", "-")
                                    new_pagename_splits.append(pagename_split + [proposed_part_division])
                            pagename_splits = new_pagename_splits
                else:
                    pagename_splits = [split + [pagename_split] for split in pagename_splits]
            proposed_divisions.extend(("--" if level == 0 and subdivided else "-").join(split) for split in pagename_splits)
    return proposed_divisions


def remove_non_compounds(p, proposal):
    parts = re.split("(--?)", proposal)
    new_parts = []
    for i, part in enumerate(parts):
        if i > 0 and part in non_compounds:
            p.msg("Ignoring non-compound suffix %s in %s" % (part, proposal))
            del new_parts[-1]
            new_parts[-1] += part
        else:
            new_parts.append(part)
    new_proposal = "".join(new_parts)
    if "--" in new_parts and "-" not in new_parts:
        new_proposal = new_proposal.replace("--", "-")
    elif "-" not in new_proposal:
        new_proposal = "+?"
    return new_proposal


def process_text_on_page(p):
    notes = []

    modsec = blib.find_modifiable_lang_section(p.text, "Icelandic", p.msg, force_final_nls=True)
    if modsec is None:
        return
    secbody = modsec.secbody
    if "{{is-IPA" in secbody:
        parsed = blib.parse_text(secbody)
        saw_is_IPA = False
        for t in parsed.filter_templates():
            tn = tname(t)
            if tn == "is-IPA":
                p.msg("Skipping because saw pronun: %s" % str(t))
                saw_is_IPA = True
        if not saw_is_IPA:
            p.msg("WARNING: Skipping because saw pronun but couldn't find template")
        return

    def output_proposal(subst, full_proposal, strt):
        defn = ";".join(blib.find_defns(secbody, "is")).replace(" ", "_")
        msg("%-30s    %-15s    %-30s    %s    %s" % (
            p.title, subst, full_proposal, strt.replace(" ", "_"), defn
        ))
    proposals = []
    divisions = noun_to_etym_divisions.get(p.title, [])
    if divisions:
        for t, div in divisions:
            this_proposals = find_best_division(p, p.title, t, div)
            if this_proposals:
                proposals.extend((t, remove_non_compounds(p, proposal)) for proposal in this_proposals)
            else:
                proposals.append((t, "?"))
    if proposals:
        substs = []
        ts = []
        full_proposals = []
        for t, proposal in proposals:
            if proposal in ["?", "+?"]:
                shortened_division_respelling = proposal
            else:
                shortened_division_respelling = shorten_hyphenated_respelling(p, proposal)
            substs.append(shortened_division_respelling)
            full_proposals.append(proposal)
            strt = str(t)
            if strt not in ts:
                ts.append(strt)
        output_proposal(",".join(substs), ",".join(full_proposals), ",".join(ts))
    else:
        output_proposal("?", "?", "?")


parser = blib.create_argparser(
    "Generate proposals for is-IPA pronunciations based on etymology"
)
parser.add_argument("--lemma-file", help="File containing lemmas and text of Icelandic section", required=True)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

noun_to_etym_divisions = {}
for index, pagetitle, pagetext, comment in blib.yield_text_from_find_regex(
    open(args.lemma_file, "r", encoding="utf-8"), args.verbose
):
    p = blib.create_process_page_params(args, index, pagetitle, no_fetch_text=True)
    noun_to_etym_divisions[pagetitle] = get_etym_divisions(p, pagetext)

blib.do_pagefile_cats_refs(
    args,
    start,
    end,
    process_text_on_page,
    default_cats=["Icelandic nouns"],
)
