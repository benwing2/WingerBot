#!/usr/bin/env python3

import re
from collections import defaultdict
from itertools import groupby
from dataclasses import dataclass

from wingerbot import blib
from wingerbot.blib import getparam, msg, tname, pname, pvalue

counted_templates = defaultdict(int)
counted_param_occurrences_by_template = defaultdict(lambda: defaultdict(int))
counted_param_values_by_template = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
pages_with_template_count = defaultdict(int)

def process_text_on_page(p):
    text_may_contain_template = False
    if text_may_contain_template_re:
        text_may_contain_template = re.search(text_may_contain_template_re, p.text)
    if not text_may_contain_template and args.template_regex:
        # The regex may contain ^ and/or $; try to make this match by adding newlines around template calls
        # and using re.M. Note that this won't work if the regex uses \A or \Z.
        hacked_text = re.sub(r"\{\{\s*(.*?)\s*[|}]", "\n" + r"\1" + "\n", p.text)
        text_may_contain_template = re.search(args.template_regex, hacked_text, flags=re.M)
    if not text_may_contain_template:
        return

    if args.verbose and not args.stdin:
        p.msg("Processing")

    parsed = blib.parse_text(p.text)

    paramset = True if paramspecs is True else set(paramspecs)

    lines_output = 0
    template_occurrences: list[tuple[str, str]] = []
    template_occurrence_dict: dict[str, list[str]] = defaultdict(list)
    for t in parsed.filter_templates():
        tn = tname(t)
        if tn in templates or args.template_regex and re.search(args.template_regex, tn):
            counted_templates[tn] += 1
            pages_with_template_count[p.title] += 1
            counted_param_values = counted_param_values_by_template[tn]
            def output_found(gloss, pn, pv):
                gloss = gloss.replace("\n", r"\n")
                temptext = str(t).replace("\n", r"\n")
                if args.output_from_to:
                    txt = "Found %s: <from> %s <to> %s <end>" % (gloss, temptext, temptext)
                elif args.output_begin_end:
                    txt = "Found %s: <begin> %s <end>" % (gloss, temptext)
                else:
                    txt = "Found %s: %s" % (gloss, temptext)
                nonlocal lines_output
                if args.find_regex_output:
                    if lines_output == 0:
                        p.msg("-------- begin text --------")
                    msg(txt)
                    lines_output += 1
                elif args.single_line:
                    template_occurrences.append((gloss, str(t)))
                elif args.single_line_grouped_tsv:
                    template_occurrence_dict[tn].append(txt)
                else:
                    p.msg(txt)
                    lines_output += 1
                if pn is not None:
                    if args.count:
                        counted_param_occurrences_by_template[tn][pn] += 1
                        counted_param_occurrences_by_template[None][pn] += 1
                    if args.count_values:
                        if type(pv) is tuple:
                            pv = pv[0]
                        counted_param_values[pn][pv] += 1
                        counted_param_values_by_template[None][pn][pv] += 1

            if paramspecs is True and not args.count and not args.count_values:
                output_found("%s template" % tn, None, None)
            else:
                seen_params = set()
                for tparam in t.params:
                    pn = pname(tparam)
                    pv = pvalue(tparam)
                    seen_params.add(pn)
                    if args.negate:
                        if ParamSpec(cond="present", param=pn) not in paramset:
                            output_found("%s template with unrecognized param %s=%s" % (tn, pn, pv), pn, pv)
                    else:
                        found = False
                        if paramspecs is True:
                            found = True
                        else:
                            for spec in paramspecs:
                                found = found or (
                                    spec.cond == "eq" and spec.param == pn and spec.value == pv
                                    or spec.cond == "neq" and spec.param == pn and spec.value != pv
                                    or spec.cond == "present" and spec.param == pn
                                )
                        if found:
                            output_found("%s template with %s=%s" % (tn, pn, pv), pn, pv)
                # Also output occurrences of missing params when !PARAM given
                if paramspecs is not True:
                    for spec in paramspecs:
                        if spec.cond == "notpresent":
                            if not getparam(t, spec.param):
                                output_found("%s template with param %s %s" % (
                                    tn, spec.param, "blank" if t.has(spec.param) else "missing"),
                                    pn, ("[blank]",) if t.has(spec.param) else ("[missing]",))
                # Also track occurrences of params of interest not occurring
                if args.count_values and paramspecs is not True:
                    for spec in paramspecs:
                        if spec.cond == "present" and spec.param not in seen_params:
                            #if None not in counted_param_values[spec.param]:
                            #    output_found("new value %s=[unseen] for %s template" % (spec.param, tn), spec.param,
                            #                 ("[unseen]",))
                            counted_param_values[spec.param][None] += 1
                if not seen_params and paramspecs is True:
                    output_found("%s template" % tn, None, None)
    if args.single_line:
        if template_occurrences:
            p.msg("Found %s" % "; ".join("%s (%s)" % (temptext, gloss) for gloss, temptext in template_occurrences))
            lines_output += 1
    elif args.single_line_grouped_tsv:
        if template_occurrence_dict:
            parts = []
            parts.append(str(p.index))
            parts.append(p.title)
            for tn in templates:
                # FIXME: Doesn't work with --template-regex
                parts.append(", ".join(template_occurrence_dict[tn]))
            msg("\t".join(parts))
            lines_output += 1
    if lines_output > 0:
        if args.find_regex_output:
            msg("-------- end text --------")
        if args.verbose:
            p.msg("Output %s lines" % lines_output)


parser = blib.create_argparser("Find templates with specified params")
parser.add_argument("--templates", help="""Comma-separated list of templates to check params of.""")
parser.add_argument("--template-regex", help="""Regex matching templates to check params of.""")
parser.add_argument(
    "--params",
    help="""Comma-separated list of params to check for.
Normally, will output a template if it has any of the specified parameters.
Can be of the form PARAM=VALUE to only find cases where the parameter has a
specific value, or PARAM!=VALUE to only find cases where the parameter doesn't
have a specific value. If '*', check for all params. If omitted, output all templates.""",
)
parser.add_argument("--count", action="store_true", help="""Output count of occurrences of params.""")
parser.add_argument("--count-values", action="store_true", help="""Output count of each value of each parameter occurrence.""")
parser.add_argument("--pages-with-template-count-maxlines", type=int, default=20,
    help="""Maximum number of lines to output when outputting pages with the most templates.""")
parser.add_argument("--negate", help="""Check if any params NOT in '--params' are present.""", action="store_true")
parser.add_argument(
    "--output-from-to",
    help="Output in from-to format (single file for original and changes), for ease in pushing changes.",
    action="store_true",
)
parser.add_argument(
    "--output-begin-end",
    help="Output in split begin-end format (separate files for original and changes), for ease in pushing changes.",
    action="store_true",
)
parser.add_argument(
    "--single-line",
    help="""Output in single-line format, with all found templates on the same line.""",
    action="store_true",
)
parser.add_argument(
    "--single-line-grouped-tsv",
    help="""Output in single-line format, with all found templates on the same line, grouped.
Templates with a specific name will be grouped together and separated by TAB for easy
processing in a spreadsheet.""",
    action="store_true",
)
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)

if args.templates:
    templates = re.split(",", args.templates)
    templates_with_aliases = []
    for tn in templates:
        templates_with_aliases.append(tn)
        for i, subpage in blib.references(
            "Template:" + tn, namespaces=[10], only_template_inclusion=False, filter_redirects=True
        ):
            templates_with_aliases.append(re.sub("^Template:", "", subpage.title()))
    orig_templates = templates
    templates = templates_with_aliases
    msg("Original templates: %s" % ",".join(orig_templates))
    msg("Templates with aliases: %s" % ",".join(templates))
    text_may_contain_template_re = r"\{\{\s*(%s)\s*[|}]" % "|".join(re.escape(tn) for tn in templates)
else:
    templates = []
    text_may_contain_template_re = None
num_templates = len(templates)
template_key_dict = {tn: (index, tn) for tn, index in zip(templates, range(num_templates))}
def template_key(tn):
    if tn is None:
        return (-1, "[overall]")
    return template_key_dict.get(tn, (num_templates, tn))

@dataclass(frozen=True)
class ParamSpec:
    cond: str
    param: str
    value: str | None = None


def process_param(param):
    if "!=" in param:
        parts = param.split("!=")
        if len(parts) != 2:
            raise ValueError("Too many parts in PARAM!=VALUE spec: %s" % param)
        return ParamSpec(cond="neq", param=parts[0], value=parts[1])
    if "=" in param:
        parts = param.split("=")
        if len(parts) != 2:
            raise ValueError("Too many parts in PARAM=VALUE spec: %s" % param)
        return ParamSpec(cond="eq", param=parts[0], value=parts[1])
    if param.startswith("!"):
        return ParamSpec(cond="notpresent", param=param[1:])
    return ParamSpec(cond="present", param=param)


if args.params == "*" or not args.params:
    paramspecs = True
elif args.params:
    paramspecs = [process_param(param) for param in re.split(",", args.params)]

if args.negate:
    if not paramspecs:
        raise ValueError("When --negate is given, --params must be given")
    for paramspec in paramspecs:
        if paramspec.cond != "present":
            raise ValueError("When --negate is given, PARAM=VALUE, PARAM!=VALUE, !PARAM specs not currently supported")

blib.do_pagefile_cats_refs(
    args,
    start,
    end,
    process_text_on_page,
    default_refs=["Template:%s" % template for template in templates],
)

msg("Templates seen:")
for template, count in sorted(counted_templates.items(), key=lambda x: -x[1]):
    msg("  %-40s = %s" % (template, count))
msg("")
msg("------------------------------------------------------------------------")
msg("Pages with most templates:")
countlines = 0
for count, pages_and_counts_with_count in groupby(
    sorted(pages_with_template_count.items(), key=lambda x:-x[1]), key=lambda x:x[1]
):
    pages_with_count = [page for page, _ in pages_and_counts_with_count]
    msg("%5s = %s" % (count, ",".join(pages_with_count)))
    countlines += 1
    if countlines >= args.pages_with_template_count_maxlines:
        break

def template_name(tn):
    if tn is None:
        return "all templates"
    else:
        return "template %s" % tn

if args.count:
    msg("")
    for tn, counted_param_occurrences in sorted(
            counted_param_occurrences_by_template.items(), key=lambda x: template_key(x[0])
        ):
        msg("------------------------------------------------------------------------")
        this_count_occurrence_params = sorted(list(counted_param_occurrences.keys()))
        occurrences = [
            (pn, counted_param_occurrences[pn]) for pn in this_count_occurrence_params
        ]
        if not occurrences:
            msg("*** For %s, saw no parameters %s" % (
                template_name(tn), "at all" if paramspecs is True else "of interest"
            ))
        else:
            msg("*** For %s, saw the following parameters%s:" % (
                template_name(tn), "" if paramspecs is True else " of interest"
            ))
            for pn, pv in occurrences:
                msg("%-20s = %s" % (pn, pv))

if args.count_values:
    msg("")
    for tn, counted_param_values in sorted(
            counted_param_values_by_template.items(), key=lambda x: template_key(x[0])
        ):
        msg("------------------------------------------------------------------------")
        this_count_value_params = sorted(list(counted_param_values.keys()))
        for countparam in this_count_value_params:
            if countparam in counted_param_values:
                msg("*** For %s, param %s, saw the following values:" % (template_name(tn), countparam))
                for pname, count in sorted(counted_param_values[countparam].items(), key=lambda x: -x[1]):
                    msg("%s = %s" % ("[unseen]" if pname is None else pname, count))
            else:
                msg("*** For %s, param %s never seen" % (template_name(tn), countparam))
