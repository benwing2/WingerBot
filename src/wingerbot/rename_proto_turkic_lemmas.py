#!/usr/bin/env python3

import re, json

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, tname, pname, msg

def already_moved_terms = {
	"-mäk",
	"-mä",
	"-lä",
	"kēŋ",
	"keš",
	"keyik",
	"kertü",
	"kentü",
	"kelin",
	"keli",
	"kȫlᶴäk",
	"kǖrᶻ",
	"kǖsä-",
	"kūturᶻ",
	"kōnʸ",
	"kīlᶴ",
	"kǟčä",
	"kǟt-",
	"kǟtmän",
	"kǟpi",
	"kǟp",
	"kǟnč",
	"kǟkir-",
	"kārᶻ",
	"kārïlᶴč-",
	"kürᶻän",
	"küyä",
	"küräš-",
	"kürä-",
	"küntürᶻ",
	"kümülᶴ",
	"künäš",
	"küdäč",
	"küdägü",
	"körᶻ",
	"köŋläk",
	"könʸ-",
	"közäl",
	"köpäk",
	"kömürgän",
	"kömbä",
	"kökürᶻ",
	"kökräk",
	"kökrä-",
	"köbürᶻ",
	"kï̄rᶻ",
	"kïrᶻïl",
	"kïrᶻkan-",
	"kï̄rᶻ-",
	"kïrᶻ",
	"kïlᶴ",
	"kunʸālᶴ",
	"kundurᶻ",
	"korᶻï",
	"korgulᶴčïn",
	"kopurᶻ",
	"kogulᶴ",
	"kibäntä",
	"kärᶻ-",
	"kärᶻ",
	"käŋä-",
	"käč-",
	"kärü",
	"kälärᶻ",
	"kärtmä",
	"käräkü",
	"käpäläk",
	"käm",
	"kälä-",
	"kägräk",
	"kägrä-",
	"käd",
	"käbrüč",
	"karᶻgan",
	"karᶻ-",
	"kanʸak",
	"kalᶴčï-",
	"kamïlᶴ",
	"-iŋirᶻ",
	"-ilᶴč",
	"-ilᶴ",
	"ičägü",
	"-imirᶻ",
	"imän",
	"ilmä",
	"ilän-",
	"ignä",
	"gȫpäk",
	"-gäy",
	"-gärü",
	"-gäk",
	"-gä",
	"äŋsä",
	"äŋ",
	"älᶴčgäk",
	"älᶴ-",
	"äčkü",
	"-äyin",
	"äyägü",
	"ätäk",
	"ät",
	"äs",
	"ärmärᶻ",
	"ärk",
	"ärin",
	"är-",
	"-är",
	"änä",
	"ämüŕ-",
	"ämgäklä-",
	"ämgäk",
	"ämä",
	"äm-",
	"äm",
	"ällig",
	"-älim",
	"älig",
	"älgäk",
	"äkši-",
	"äkä",
	"äk-",
	"-ägüt",
	"-ägü",
	"ägin",
	"äg-",
	"ädgü",
	"-dän",
	"-däm",
	"äb",
	"-dä",
	"bēlᶴčik",
	"bēlᶴ",
	"bēčär-",
	"bēl",
	"benʸi",
	"be",
	"bōnʸurï",
	"bīrlä",
	"bǟrü",
	"bǟgän-",
	"bǟgen-",
	"bǟg",
	"bütägü",
	"bürgä",
	"böŋrä-",
	"bilägü",
	"bälgü",
	"bäl-",
	"bäk",
	"bädük",
	"bädü-",
	"bāldïrᶻ",
	"bünʸürᶻ",
	"bïlᶴč-",
	"burᶻagu",
	"borᶻ",
	"bolᶴ",
	"bogurᶻ",
	"birᶻ",
	"barᶻ",
	"banʸak",
	"balᶴč",
	"arᶻïg",
	"ayak",
	"anʸ-",
	"ayarᶻ",
	"altmïlᶴ",
	"agïrᶻ",
	"urᶻak",
	"te",
	"tepi-",
	"teri",
	"tȫrᶻ-",
	"tǖlᶴ",
	"tūrᶻ",
	"tirsgäk",
	"tīrᶻ",
	"tīlᶴ",
	"tīräk",
	"tīrä-",
	"tǟtä",
	"tǟlbä",
	"tǟk",
	"tē-",
	"tālᶴ",
	"tārᶻ",
	"türᶻ",
	"tülᶴ-",
	"tülᶴ",
	"tüt(ä)-",
	"tümän",
	"tükäl",
	"tügä",
	"törᶻ",
	"tölä-",
	"tïgïrᶻ",
	"tunʸak",
	"turnʸa",
	"tögäräk",
	"tokurᶻ",
	"tokurᶻ",
	"tärᶻ-",
	"täŋri",
	"täŋirᶻ",
	"täriŋ",
	"täŋ",
	"täpä",
	"täp-",
	"tämürči",
	"tämür",
	"täkirᶻ",
	"täkär",
	"täkä",
	"tägrä",
	"täyiŋ",
	"tägiŋ",
	"täbä",
	"tabïlᶴgān",
	"tabïlᶴ-",
	"ǟlᶴük",
	"ǟtük",
	"ǟr",
	"ǟpä",
	"ǟl",
	"ǟdär",
	"ǟd",
	"-rᶻ",
	"-rär",
	"se",
	"sǟk-",
	"sārᶻï-",
	"sārᶻgan",
	"sārᶻ",
	"sörᶻ",
	"sirᶻ",
	"-sirᶻ",
	"säč-",
	"säs",
	"sämri-",
	"sämirᶻ",
	"säkü",
	"säkirᶻ",
	"säkirᶻ",
	"sakïrᶻ",
	"omurᶻ",
	"-märᶻ",
	"säbin-",
	"säb-",
	"nǟčä",
	"nǟtäg",
	"nǟčük",
	"nǟŋ",
	"nǟ-",
	"-mälig",
	"kelä-",
}

def old_to_new_term(term):
    term = (
        term
        .replace("ē", "ǟ")
        .replace("e", "ä")
        .replace("ẹ̄", "ē")
        .replace("ẹ", "e")
        .replace("ŕ", "rᶻ")
        .replace("ĺ", "lᶴ")
        .replace("ń", "nʸ")
    )
    return term

def new_to_old_term(term):
    term = (
        term
        .replace("nʸ", "ń")
        .replace("lᶴ", "ĺ")
        .replace("rᶻ", "ŕ")
        .replace("ē", "ẹ̄")
        .replace("e", "ẹ")
        .replace("ǟ", "ē")
        .replace("ä", "e")
    )
    return term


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
