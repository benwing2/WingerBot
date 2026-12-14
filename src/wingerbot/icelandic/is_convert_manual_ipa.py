#!/usr/bin/env python3

import re, json

from wingerbot import blib
from wingerbot.blib import getparam, tname, pname
from dataclasses import dataclass

short_vowel = "aeiouyöAEIOUYÖ"
long_vowel = "áéíóúýæÁÉÍÓÚÝÆ"
vowel = short_vowel + long_vowel
ipa_vowel = "aeiouɛɪɔʏœ"
SECONDARY_STRESS = "ˌ"

# These should be ignored because the raw pronunciation is unstressed and using {{is-IPA}} will generate stress (I think).
deny_list = set()


def get_pronun(p, respelling):
    pronun_data = p.expand_text("{{#invoke:is-IPA|toIPA_bot|%s|||true}}" % respelling)
    if not pronun_data:
        return {}
    return json.loads(pronun_data)


def get_multiple_pronuns(p, respellings):
    pronun_data = p.expand_text("{{#invoke:is-IPA|toIPA_bot_multiple|%s|||true}}" % "!!".join(respellings))
    if not pronun_data:
        return {}
    return json.loads(pronun_data)


def canonicalize_generated_pronun(generated_pronun):
    generated_pronun = generated_pronun.replace(".", "ˌ")
    generated_pronun = re.sub(r"\(ː\)(.)", r"ː\1", generated_pronun)
    return generated_pronun


def canonicalize_expected_pronun(expected_pronun, generated_pronun):
    expected_pronun = expected_pronun.replace(".", "")
    expected_pronun = expected_pronun.replace("xs", "ks")
    expected_pronun = expected_pronun.replace("ŋc", "ɲc")
    expected_pronun = expected_pronun.replace("ŋ̊c", "ɲ̊c")
    expected_pronun = expected_pronun.replace("ɪːj", "ij")
    expected_pronun = expected_pronun.replace("ɐ", "a")
    expected_pronun = re.sub("ɪ([ŋɲ])", r"i\1", expected_pronun)
    expected_pronun = re.sub("([aɪʏ])r̥$", r"\1r", expected_pronun)
    expected_pronun = re.sub("([ptk])([ln])($|[.ˌ])", r"\1\2̥\3", expected_pronun)
    expected_pronun = re.sub(r"([" + ipa_vowel + r"])\(ː\)", r"\1", expected_pronun)
    expected_pronun = re.sub("[œø]y", "œi", expected_pronun)
    expected_pronun = re.sub("r(ˌ?)([sfθ]|[ckpt]ʰ)", r"r̥\1\2", expected_pronun)
    expected_pronun = re.sub("([snmfkpt])ː$", r"\1(ː)", expected_pronun)
    expected_pronun = re.sub(r"([" + ipa_vowel + "]i)ːj", r"\1j", expected_pronun)
    expected_pronun = re.sub(r"([aɛeɔouʏœø])ːj", r"\1ij", expected_pronun)
    expected_pronun = re.sub(r"([" + ipa_vowel + "])ʰ", r"\1h", expected_pronun)
    expected_pronun = re.sub(r"(uː)v([" + ipa_vowel + "])", r"\1(v)\2", expected_pronun)
    expected_pronun = re.sub(r"(r̥?)(st)", r"(\1)\2", expected_pronun)
    expected_pronun = re.sub(r"ŋ\(?k\)?s", "ŋs", expected_pronun)
    if not expected_pronun.startswith("ˈ"):
        expected_pronun = "ˈ" + expected_pronun
    return expected_pronun


def make_pronun(orig, canon):
    if orig == canon:
        return canon
    else:
        return "%s->%s" % (orig, canon)


@dataclass
class ComparePronunResult:
    respelling: str
    shortened_respelling: str
    is_IPA: str
    matches: bool
    orig_generated: str
    canon_generated: str
    orig_expected: str
    canon_expected: str
    match_reason: str
    begin_end: str


def remove_slashes_brackets(pronun):
    pronun = re.sub("^/(.*)/$", r"\1", pronun)
    pronun = re.sub(r"^\[(.*)\]$", r"\1", pronun)
    return pronun


def compare_pronun(p, pronun_data, orig_expected_pronun, expected_pronun, respelling):
    pronuns = pronun_data["pronuns"]
    if len(pronuns) > 1:
        p.msg("For respelling %s, expected pronun %s, saw multiple generated pronuns: %s" % (
            respelling, orig_expected_pronun,
            ", ".join("%s%s" % (pronun["pron"], " (%s)" % pronun["qq"] if "qq" in pronun else "")
                for pronun in pronuns)
        ))
    generated_pronun = pronuns[0]["pron"]
    orig_generated_pronun = generated_pronun
    generated_pronun = canonicalize_generated_pronun(generated_pronun)
    orig_expected_pronun = remove_slashes_brackets(orig_expected_pronun)
    expected_pronun = remove_slashes_brackets(expected_pronun)
    expected_pronun = canonicalize_expected_pronun(expected_pronun, generated_pronun)
    if respelling == "+":
        shortened_respelling = "+"
        is_IPA = "* {{is-IPA}}"
    else:
        shortened_respelling = shorten_hyphenated_respelling(p, respelling)
        is_IPA = "* {{is-IPA|%s}}" % shortened_respelling
    if expected_pronun == generated_pronun:
        if orig_generated_pronun == generated_pronun:
            explicit_generated = ""
        else:
            explicit_generated = " " + make_pronun(orig_generated_pronun, generated_pronun)
        return ComparePronunResult(respelling, shortened_respelling, is_IPA, True, orig_generated_pronun,
            generated_pronun, orig_expected_pronun, expected_pronun, (
            "Expected pronunciation %s same as generated pronun%s with respelling %s" % (
                make_pronun(orig_expected_pronun, expected_pronun), explicit_generated, respelling)
            ), "<begin> %s <end>" % is_IPA
        )
    else:
        i = 0
        minlen = min(len(expected_pronun), len(generated_pronun))
        match_reason = ""
        beginq_end = "<beginq> %s <end>" % is_IPA
        for i in range(minlen):
            if expected_pronun[i] != generated_pronun[i]:
                match_reason = (
                    "Expected pronunciation %s differs from generated pronun %s at position %s with respelling %s" % (
                        make_pronun(orig_expected_pronun, expected_pronun),
                        make_pronun(orig_generated_pronun, generated_pronun), i, respelling
                    )
                )
                break
        else: # no break
            match_reason = (
                "Expected pronunciation %s differs from generated pronun %s at position %s (end of %s) with respelling %s" % (
                    make_pronun(orig_expected_pronun, expected_pronun),
                    make_pronun(orig_generated_pronun, generated_pronun),
                    minlen, "expected" if len(expected_pronun) < len(generated_pronun) else "generated",
                    respelling
                )
            )
        return ComparePronunResult(
            respelling, shortened_respelling, is_IPA, False, orig_generated_pronun, generated_pronun,
            orig_expected_pronun, expected_pronun, match_reason, beginq_end
        )


def reject_part_too_short(part):
    if not re.search("[" + vowel + "]", part):
        return True
    if len(part) == 1 and part not in long_vowel:
        return True
    return False


def shorten_hyphenated_respelling(p, respelling):
    pagename = p.title
    if respelling.replace("-", "") != pagename:
        p.msg("WARNING: Respelling %s not same as pagetitle with extra hyphens, something wrong" %
            respelling)
        return respelling

    substs = []
    for subst in re.findall("-[^-][^-]?[^-]?", respelling):
        if len(re.findall(re.escape(subst[1:]), pagename)) > 1:
            p.msg("Full abbreviation %s in respelling %s found multiple times in pagename, not shortening hyphenation" % (
                subst, respelling
            ))
            return respelling
        elif len(subst) == 4:
            if len(re.findall(re.escape(subst[1:3]), pagename)) == 1:
                subst = subst[0:3]
            else:
                p.msg("Two-letter abbreviation %s in respelling %s found multiple times in pagename, using three-letter abbreviation %s" % (
                    subst[0:3], respelling, subst))
        substs.append(subst)
    
    return "[" + ",".join(substs) + "]"


def process_text_on_page(p):
    notes = []

    if p.title in deny_list:
        p.msg("WARNING: Skipping because in deny list")
        return

    modsec = blib.find_modifiable_lang_section(p.text, "Icelandic", p.msg, force_final_nls=True)
    if modsec is None:
        return
    secbody = modsec.secbody

    parsed = blib.parse_text(secbody)

    to_substitute = []

    pronun_data_map = {}

    pagename = p.title
    for t in parsed.filter_templates():
        tn = tname(t)
        respelling = "+"
        if tn == "IPA" and getparam(t, "1") == "is":
            if respelling not in pronun_data_map:
                pronun_data = get_pronun(p, respelling)
                if not pronun_data:
                    continue
                pronun_data_map[respelling] = pronun_data
            origt = str(t)
            ipas = blib.fetch_param_chain(t, "2")
            must_continue = False
            for param in t.params:
                pn = pname(param)
                pv = str(param.value)
                if not re.search("^[0-9]+$", pn):
                    p.msg("WARNING: Saw unrecognized param %s=%s in raw IPA, skipping: %s" % (pn, pv, origt))
                    must_continue = True
                    break
            if must_continue:
                continue
            must_continue = False
            this_notes = []
            all_match = True
            if len(ipas) > 1 and re.search("^/.*/$", ipas[0]) and all(not not re.search(r"^\[.*\]$", ipa) for ipa in ipas[1:]):
                p.msg("Ignoring all IPA except the first, assuming they are narrow phonetic equivalents of the pseudo-phonemic first one: %s" % origt)
                ipas = ipas[0:1]
            for ipa in ipas:
                orig_ipa = ipa
                if "." in ipa and len(re.findall(r"\.", ipa)) == 1:
                    ipa = ipa.replace(".", SECONDARY_STRESS)
                num_secondary_stresses = len(re.findall(SECONDARY_STRESS, ipa))
                all_divisions = []
                division_text = ""
                if num_secondary_stresses >= 3:
                    p.msg("For %s, more than two secondary stresses, can't find division for expected pronun %s" % (
                        origt, make_pronun(orig_ipa, ipa)))
                    continue
                elif num_secondary_stresses == 2:
                    division_text = "double-hyphen"
                    for i in range(1, len(pagename) - 1):
                        for j in range(i + 1, len(pagename) - 1):
                            part1 = pagename[0:i]
                            part2 = pagename[i:j]
                            part3 = pagename[j:]
                            if reject_part_too_short(part1) or reject_part_too_short(part2) or reject_part_too_short(part3):
                                continue
                            all_divisions.append("%s-%s-%s" % (part1, part2, part3))
                elif num_secondary_stresses == 1:
                    division_text = "single-hyphen"
                    for i in range(1, len(pagename) - 1):
                        part1 = pagename[0:i]
                        part2 = pagename[i:]
                        if reject_part_too_short(part1) or reject_part_too_short(part2):
                            continue
                        all_divisions.append("%s-%s" % (part1, part2))
                if all_divisions:
                    pronun_datas = get_multiple_pronuns(p, all_divisions)
                    fail_reasons = []
                    for pronun_data, this_division in zip(pronun_datas, all_divisions):
                        compare_result = compare_pronun(p, pronun_data, orig_ipa, ipa, this_division)
                        if compare_result.matches:
                            respelling = this_division
                            p.msg("%s: %s" % (compare_result.match_reason, compare_result.begin_end))
                            break
                        else:
                            fail_reasons.append((compare_result, "%s=%s" % (this_division, compare_result.match_reason)))
                    else: # no break
                        all_match = False
                        p.msg("For %s, no %s divisions match expected pronun %s: %s" % (
                            origt, division_text, make_pronun(orig_ipa, ipa), "; ".join(
                                fail_reason for compare_result, fail_reason in fail_reasons
                            )
                        ))
                        min_division = []
                        min_distance = 99999999
                        min_expected = []
                        min_generated = []
                        for compare_result, fail_reason in fail_reasons:
                            levenshtein_dist = blib.levenshtein(compare_result.canon_expected, compare_result.canon_generated)
                            expected = make_pronun(compare_result.orig_expected, compare_result.canon_expected)
                            generated = make_pronun(compare_result.orig_generated, compare_result.canon_generated)
                            if levenshtein_dist < min_distance:
                                min_distance = levenshtein_dist
                                min_division = [compare_result.respelling]
                                min_expected = [expected]
                                min_generated = [generated]
                            elif levenshtein_dist == min_distance:
                                min_division.append(compare_result.respelling)
                                min_expected.append(expected)
                                min_generated.append(generated)
                        minlev_pronuns = []
                        minlev_possible_changes = []
                        for division, expected, generated in zip(min_division, min_expected, min_generated):
                            shortened_division_respelling = shorten_hyphenated_respelling(p, division)
                            minlev_pronuns.append("division %s (expected = %s, generated = %s)" % (
                                division, expected, generated))
                            minlev_possible_changes.append("<beginn> * {{is-IPA|%s}} <end>" %
                                shortened_division_respelling)
                        p.msg("Minimum Levenshtein distance = %s for %s: %s" % (
                            min_distance, "; ".join(minlev_pronuns), " or ".join(minlev_possible_changes)))
                        break
                else:
                    compare_result = compare_pronun(p, pronun_data, orig_ipa, ipa, respelling)
                    p.msg("%s: %s" % (compare_result.match_reason, compare_result.begin_end))
                    if compare_result.matches is False:
                        all_match = False
                        break

    secbody = str(parsed)
    return modsec.rebuild(secbody=secbody), notes


parser = blib.create_argparser(
    "Convert manual Icelandic IPA pronunciations to is-IPA"
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

blib.do_pagefile_cats_refs(
    args,
    start,
    end,
    process_text_on_page,
    default_cats=["Icelandic terms with IPA pronunciation"],
)
