#!/usr/bin/env python3

from collections.abc import Callable
from typing import cast

import pywikibot, re

from wingerbot import blib
from wingerbot.blib import getparam, rmparam, msg, errandmsg, tname, pname, pvalue, site
from wingerbot.rename import rename_page

templates_to_rename = set()
templates_to_delete = set()
template_couldnt_be_renamed = set()
template_to_new_name_dict = {}
template_alias_to_canonical_for_rename = {}


def rename_template_and_subpage(p, old_name, new_name):
    if getattr(args, "jobs", None) is not None:
        raise RuntimeError("Template page moves are not supported in concurrent mode")
    template_page = pywikibot.Page(site, "Template:%s" % old_name)
    rename_comment = args.comment
    if not rename_comment:
        rename_comment = "rename template preparatory to renaming all uses"
    rename_comment = blib.changelog_to_string(rename_comment, args.comment_tag)
    templates_to_rename.remove(old_name)
    renp = blib.create_process_page_params(args, p.index, template_page, no_fetch_text=True)
    if not rename_page(renp, "Template:%s" % new_name, rename_comment):
        ignore_error = False
        if ignore_rename_errors is True:
            ignore_error = True  # ignore all rename errors
        elif ignore_rename_errors and old_name in ignore_rename_errors:
            ignore_error = True  # ignore rename error for this template
        else:
            template_couldnt_be_renamed.add(old_name)
        if ignore_error:
            p.msg("WARNING: Ignoring rename error for Template:%s -> Template:%s" % (old_name, new_name))
    else:
        # Attempt to rename documentation and talk pages, if they exist; but don't abort if they can't be renamed,
        # as long as the template itself can be renamed.
        docpagename = "Template:%s/documentation" % old_name
        docpage = pywikibot.Page(site, docpagename)
        new_docpagename = "Template:%s/documentation" % new_name
        if blib.safe_page_exists(docpage, p.errandmsg):
            renp = blib.create_process_page_params(args, p.index, docpage, no_fetch_text=True)
            if not rename_page(renp, new_docpagename, "%s (rename doc page)" % rename_comment):
                p.msg(
                    "WARNING: Ignoring rename error for doc page %s -> %s" % (old_name, docpagename, new_docpagename)
                )
        talkpagename = "Template talk:%s" % old_name
        talkpage = pywikibot.Page(site, talkpagename)
        new_talkpagename = "Template talk:%s" % new_name
        if blib.safe_page_exists(talkpage, p.errandmsg):
            renp = blib.create_process_page_params(args, p.index, talkpage, no_fetch_text=True)
            if not rename_page(renp, new_talkpagename, "%s (rename talk page)" % rename_comment):
                p.msg(
                    "WARNING: Ignoring rename error for talk page %s -> %s" % (old_name, talkpagename, new_talkpagename)
                )


def process_text_on_page(p):
    text = p.text
    if not any(template in text for template in templates):
        return
    if not re.search(r"\{\{\s*(%s)" % "|".join(re.escape(t) for t in templates), text):
        return

    p.msg("Processing")
    notes = []

    def append_note(note):
        notes.append(note)

    parsed = blib.parse_text(text)

    def substitute_in_value(value: str, is_regex=False) -> str:
        repl_pagetitle = p.title
        if is_regex:
            repl_pagetitle = re.escape(repl_pagetitle)
        value = value.replace("{{PAGENAME}}", repl_pagetitle)
        return value

    for t in parsed.filter_templates():
        origt = str(t)
        tn = tname(t)

        def getp(param):
            return getparam(t, param).strip()

        if tn in templates:
            must_continue = False
            for filt in filters:

                def filter_matches(paramspec, fn, negate_messages=False):
                    filt_for_message = filt
                    if negate_messages:
                        filt_for_message = re.sub("^!", "", filt_for_message)
                    if paramspec[0] == "~":  # regex spec for param
                        paramspec = paramspec[1:]
                        for param in t.params:
                            pn = pname(param)
                            pv = str(param.value).strip()
                            if re.search("^" + paramspec + "$", pn):
                                if fn(pv):
                                    if negate_messages:
                                        p.msg(
                                            "Skipping because param %s=%s matches filter %s: %s"
                                            % (pn, pv, filt_for_message, origt)
                                        )
                                    elif args.verbose:
                                        p.msg("Param %s=%s matches filter %s: %s" % (pn, pv, filt_for_message, origt))
                                    return True
                    else:
                        pn = paramspec
                        pv = getp(pn)
                        if fn(pv):
                            if negate_messages:
                                p.msg(
                                    "Skipping because param %s=%s matches filter %s: %s"
                                    % (pn, pv, filt_for_message, origt)
                                )
                            elif args.verbose:
                                p.msg("Param %s=%s matches filter %s: %s" % (pn, pv, filt_for_message, origt))
                            return True
                    if negate_messages:
                        if args.verbose:
                            p.msg("Processing because filter %s doesn't match: %s" % (filt_for_message, origt))
                    else:
                        p.msg("Skipping because filter %s doesn't match: %s" % (filt_for_message, origt))
                    return False

                m = re.search("^!(.+?)=(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if not filter_matches(
                        param, lambda pv: pv == substitute_in_value(value), negate_messages=True
                    ):
                        continue
                    must_continue = True
                    break
                m = re.search("^!(.+?)~(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if not filter_matches(
                        param,
                        lambda pv: re.search(substitute_in_value(value, is_regex=True), pv),
                        negate_messages=True,
                    ):
                        continue
                    must_continue = True
                    break
                m = re.search("^(.+?)!=(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if filter_matches(param, lambda pv: pv != substitute_in_value(value)):
                        continue
                    must_continue = True
                    break
                m = re.search("^(.+?)=(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if filter_matches(param, lambda pv: pv == substitute_in_value(value)):
                        continue
                    must_continue = True
                    break
                m = re.search("^(.+?)!~(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if filter_matches(
                        param, lambda pv: not re.search(substitute_in_value(value, is_regex=True), pv)
                    ):
                        continue
                    must_continue = True
                    break
                # This must precede the next one so that a filter of the form !~REGEX (with parameter regex) doesn't get
                # interpreted as having a parameter named `!`.
                m = re.search("^!(.+)$", filt)
                if m is not None:
                    if not filter_matches(m.group(1), lambda pv: pv, negate_messages=True):
                        continue
                    must_continue = True
                    break
                m = re.search("^(.+)~(.*)$", filt)
                if m is not None:
                    param, value = m.groups()
                    if filter_matches(
                        param, lambda pv: re.search(substitute_in_value(value, is_regex=True), pv)
                    ):
                        continue
                    must_continue = True
                    break
                if filter_matches(filt, lambda pv: pv):
                    continue
                must_continue = True
                break
            if must_continue:
                continue

            must_continue = False
            if recognized_params:
                for param in t.params:
                    pn = pname(param)
                    recognized = None
                    for recognized_param in recognized_params:
                        if recognized_param == "-":
                            recognized = False
                            break
                        elif re.search("^" + recognized_param + "$", pn):
                            recognized = True
                            break
                        # else try next recognized param
                    else:  # no break
                        recognized = False
                    if not recognized:
                        p.msg("Skipping %s because of unrecognized param %s=%s" % (origt, pn, str(param.value)))
                        must_continue = True
                        break
            if must_continue:
                continue

            old_name = template_alias_to_canonical_for_rename.get(tn, tn)
            if old_name in templates_to_rename:
                new_name = template_to_new_name_dict[old_name]
                rename_template_and_subpage(p, old_name, new_name)
            if old_name in template_couldnt_be_renamed:
                p.msg("Skipping %s because template couldn't be renamed" % old_name)
                continue

            if args.from_to_regex:
                for param in t.params:
                    pn = pname(param)
                    for old_param, new_param in params_to_rename:
                        newpn = re.sub("^" + old_param + "$", new_param, pn)
                        if newpn != pn:
                            param.name = newpn
                            append_note("rename %s= to %s= in {{%s}}" % (pn, newpn, tn))
                            break
            else:
                for old_param, new_param in params_to_rename:
                    can_overwrite = False
                    if new_param.startswith("!"):
                        can_overwrite = True
                        new_param = new_param[1:]
                    before = None
                    after = None
                    if "<<" in new_param:
                        new_param, before = new_param.split("<<", 1)
                    elif ">>" in new_param:
                        new_param, after = new_param.split(">>", 1)
                    if t.has(old_param):
                        will_store = True
                        is_overwriting = False
                        if t.has(new_param):
                            if can_overwrite:
                                p.msg(
                                    "When renaming %s=%s to %s=, already has %s=%s, overwriting"
                                    % (old_param, getp(old_param), new_param, new_param, getp(new_param))
                                )
                                is_overwriting = True
                            else:
                                p.msg(
                                    "WARNING: When renaming %s=%s to %s=, already has %s=%s"
                                    % (old_param, getp(old_param), new_param, new_param, getp(new_param))
                                )
                                will_store = False
                        if will_store:
                            if before and t.has(before):
                                t.add(new_param, getparam(t, old_param), before=before, preserve_spacing=False)
                                move_msg = ", moving before %s=" % before
                            elif after and t.has(after):
                                t.add(new_param, getparam(t, old_param), after=after, preserve_spacing=False)
                                move_msg = ", moving after %s=" % after
                            else:
                                t.add(new_param, getparam(t, old_param), before=old_param, preserve_spacing=False)
                                move_msg = ""
                            rmparam(t, old_param)
                            append_note("rename %s= to %s= in {{%s}}%s%s" % (
                                old_param, new_param, tn, move_msg, " (overwriting existing)" if is_overwriting else ""
                            ))
            for param in params_to_remove:
                if t.has(param):
                    rmparam(t, param)
                    append_note("remove %s= from {{%s}}" % (param, tn))
            for param in params_to_remove_if_empty:
                if param == "*":
                    filtered_params = []
                    for pram in t.params:
                        if pvalue(pram):
                            filtered_params.append(pram)
                        else:
                            append_note("remove empty %s= from {{%s}}" % (pname(pram), tn))
                    t.params[:] = filtered_params
                elif t.has(param) and not getp(param):
                    rmparam(t, param)
                    append_note("remove empty %s= from {{%s}}" % (param, tn))
            for param, value in params_to_add:
                value = substitute_in_value(value)
                if getparam(t, param) != value:
                    t.add(param, value)
                    append_note("add %s=%s to {{%s}}" % (param, value, tn))
            for param, value in reversed(params_to_prepend):
                value = substitute_in_value(value)
                if getparam(t, param) != value:
                    if t.has(param):
                        t.add(param, value)
                        append_note("add %s=%s to {{%s}}" % (param, value, tn))
                    else:
                        first_pn = None
                        for paramobj in t.params:
                            first_pn = pname(paramobj)
                            break
                        t.add(param, value, before=first_pn)
                        append_note("prepend %s=%s to {{%s}}" % (param, value, tn))
            if params_to_insert:
                new_params = []
                sorted_params_to_insert = sorted(params_to_insert, key=lambda x: x[0])
                last_param_inserted = 0
                param_offset = 0
                max_existing_numeric_param = 0
                for param in t.params:
                    pn = pname(param)
                    if re.search("^[0-9]+$", pn):
                        pnint = int(pn)
                        max_existing_numeric_param = max(max_existing_numeric_param, pnint)

                def insert_remaining_numeric_params():
                    local_last_param_inserted = last_param_inserted
                    local_param_offset = param_offset
                    # insert any new numeric params greater than those inserted so far
                    for param_to_insert, values_to_insert in sorted_params_to_insert:
                        if param_to_insert > local_last_param_inserted:
                            # add blank params to avoid leading a gap between last param so far and new params
                            for i in range(
                                max(max_existing_numeric_param, local_last_param_inserted) + 1, param_to_insert
                            ):
                                new_params.append((str(i + local_param_offset), ""))
                            values_to_insert = [substitute_in_value(v) for v in values_to_insert]
                            for i, value_to_insert in enumerate(values_to_insert):
                                new_params.append((str(param_to_insert + local_param_offset + i), value_to_insert))
                            append_note("insert %s=%s into {{%s}}" % (param_to_insert, "|".join(values_to_insert), tn))
                            local_last_param_inserted = param_to_insert
                            # subtract one because we're not inserting a param after the numeric params just inserted
                            local_param_offset += len(values_to_insert) - 1

                if max_existing_numeric_param == 0:
                    insert_remaining_numeric_params()
                for param in t.params:
                    pn = pname(param)
                    pv = str(param.value)
                    if re.search("^[0-9]+$", pn):
                        pnint = int(pn)
                        for param_to_insert, values_to_insert in sorted_params_to_insert:
                            values_to_insert = [substitute_in_value(v) for v in values_to_insert]
                            if param_to_insert > last_param_inserted and param_to_insert <= pnint:
                                for i, value_to_insert in enumerate(values_to_insert):
                                    new_params.append((str(param_to_insert + param_offset + i), value_to_insert))
                                append_note(
                                    "insert %s=%s into {{%s}}" % (param_to_insert, "|".join(values_to_insert), tn)
                                )
                                last_param_inserted = param_to_insert
                                param_offset += len(values_to_insert)
                        new_params.append((str(pnint + param_offset), pv))
                        if pnint == max_existing_numeric_param:
                            insert_remaining_numeric_params()
                    else:
                        new_params.append((pn, pv))
                del t.params[:]
                for pn, pv in new_params:
                    t.add(pn, pv, preserve_spacing=False)

            if new_names:
                new_name = template_to_new_name_dict[tn]
                if tn != new_name:
                    blib.set_template_name(t, new_name)
                    append_note("rename {{%s}} to {{%s}}" % (tn, new_name))

        if str(t) != origt:
            p.msg("Replaced <%s> with <%s>" % (origt, str(t)))

    comment = args.comment
    if not comment:
        comment = notes
    comment = blib.changelog_to_string(comment, args.comment_tag)
    return str(parsed), comment


parser = blib.create_argparser(
    """Rewrite template references, possibly renaming params or the template itself, or adding or removing params.

`-t` specifies the template(s) to operate on; separate multiple templates with a comma (with no space following).
By default, the pages operated on are those with references to the specified template(s). You can give rename the
references using `-n`, append parameters using `--add`, prepend parameters using `--prepend, insert numbered parameters
using `--insert`, rename parameters using `--from` and `--to`, etc.

When renaming template references, if there are multiple templates in `-t`, there should either be the same number in
`-n` (causing the two lists to be paired up) or only one template in `-n` (in which case all references to templates in
`-t` will be given the same name, specified in `-n`).

Alternatively, use `--direcfile` to specify pairs of templates to operate on and their new names, separated by ' ||| '.
A third field of 'rewrite' changes references only; 'delete-all' changes references and lists old templates for
possible deletion. The default 'rename' and 'delete-butfirst' directives perform actual page moves.

Concurrent --jobs mode supports reference/parameter rewrites only (including 'rewrite' and 'delete-all' directives).
Actual page moves via --rename-templates or moving directives require the legacy path without --jobs.

If you specify `--rename-templates`, templates whose references are given new names will themselves be renamed prior to
renaming their references (they are renamed first so that the template with the new name will already be in place when
the references are renamed and the page saved). If an error occurs during renaming the template itself, its references
will not be changed unless the template is among those given in `--ignore-rename-errors` (use the value 'all' to ignore
all rename errors).""",
    supports_concurrent_edits=True,
)
parser.add_argument("-t", "--template", help="Name of template; separate with a comma for multiple templates.")
parser.add_argument("-n", "--new-name", help="New name of template; separate with a comma for multiple templates.")
parser.add_argument("--direcfile", help="File containing OLD ||| NEW [||| rename|delete-butfirst|delete-all|rewrite]; rewrite and delete-all do not move pages.")
parser.add_argument(
    "--rename-templates", help="Rename the templates whose references are being changed.", action="store_true"
)
parser.add_argument(
    "--with-redirect",
    action="store_true",
    help="If specified, redirects are created from the old page to the new page when renaming.",
)
parser.add_argument(
    "--ignore-rename-errors",
    help="Comma-separated list of templates to ignore rename errors for, or 'all' for all templates.",
)
parser.add_argument("-r", "--remove", help="Param to remove, can be specified multiple times, or multiple comma-separated params can be given; operates after param renames", action="append")
parser.add_argument("--remove-if-empty", help="Param to remove if empty, can be specified multiple times, or multiple comma-separated params can be given; operates after param renames; if the value is *, remove all empty params", action="append")
parser.add_argument(
    "--from", help="Old name of param, can be specified multiple times, or multiple comma-separated params can be given", metavar="FROM", dest="from_", action="append"
)
parser.add_argument(
    "--to",
    help="New name of param, can be specified multiple times, or multiple comma-separated params can be given; if param preceded by an !, can overwrite existing param; a param of the form PARAM<<BEFORE inserts PARAM before param BEFORE, and a param of the form PARAM>>AFTER inserts after param AFTER",
    action="append",
)
parser.add_argument("--from-to-regex", help="Interpret values in --from and --to as regexes.", action="store_true")
parser.add_argument(
    "--prepend",
    help="PARAM=VALUE to add at the beginning, can be specified multiple times; VALUE can have {{PAGENAME}} in it to substitute the page title",
    action="append",
)
parser.add_argument(
    "--add",
    help="PARAM=VALUE to add at the end, can be specified multiple times; VALUE can have {{PAGENAME}} in it to substitute the page title",
    action="append",
)
parser.add_argument(
    "--insert",
    help="Insert numeric PARAM=VALUE|VALUE|..., moving greater numeric params to the right; can be specified multiple times, works from right to left; VALUE can have {{PAGENAME}} in it to substitute the page title",
    action="append",
)
parser.add_argument(
    "--filter",
    help="Only take action on templates matching the filter, which should be either PARAM meaning the parameter must exist and be non-empty; !PARAM meaning the parameter must not exist or must be empty; PARAM=VALUE meaning the parameter must have the given value; PARAM!=VALUE meaning the parameter must not have the given value; PARAM~REGEX meaning the parameter's value must match the given regular expression (unanchored); PARAM!~REGEX meaning the parameter's value must not match the given regular expression (unanchored). In addition, if !PARAM=VALUE is specified, we will not take action if the parameter has the given value, and if !PARAM~REGEX is specified, we will not take action if the parameter's value matches the given regular expression (unanchored). (PARAM!=VALUE and PARAM!~REGEX differ from !PARAM=VALUE and !PARAM~REGEX if PARAM is a regular expression; see below.) Note that all parameter values have whitespace stripped from both ends before comparison. If PARAM begins with a ~, it is interpreted as a regex, anchored on both sides (i.e. the regex applies to the parameter's name rather than its value). VALUE and REGEX can have {{PAGENAME}} in them to substitute the page title; when substituting into a regular expression, the page title is properly escaped. --filter can be specified multiple times; if so, all filters must match.",
    action="append",
)
parser.add_argument(
    "--recognized-params",
    help="Comma-separated list of regexps matching recognized params. Use - to indicate no recognized params. If the template contains any unrecognized params, a warning will be displayed and no action taken. Regexps are auto-anchored on both ends.",
)
parser.add_argument("-c", "--comment", help="Comment to use in place of auto-generated ones.")
parser.add_argument("--comment-tag", help="Comment tag to use along with auto-generated ones.")
parser.add_argument("--output-pages-to-delete", help="Output file containing templates to delete.")
args = parser.parse_args()
start, end = blib.parse_start_end(args.start, args.end)
concurrent = args.jobs is not None
if concurrent:
    # These operations mutate wiki page identities and shared rename state.
    # In particular, --serial-process still overlaps writes and cannot make
    # a page move in the callback safe.
    if args.rename_templates:
        parser.error("--rename-templates moves wiki pages; omit --jobs for that operation. "
                     "Use -t OLD -n NEW without --rename-templates to rewrite references only.")
    if args.with_redirect or args.ignore_rename_errors:
        parser.error("--with-redirect and --ignore-rename-errors apply to template page moves, "
                     "which require the legacy path without --jobs")
    if args.direcfile and (args.template or args.new_name):
        parser.error("--direcfile cannot be combined with -t/--template or -n/--new-name in concurrent mode")


def split_single_param(paramname: str) -> list[str] | None:
    argval = getattr(args, paramname)
    if argval:
        return blib.split_arg(argval)
    else:
        return None


def handle_list_param(paramname, split_on_comma=False):
    argval = getattr(args, paramname)
    rawvals = list(argval) if argval else []
    if split_on_comma:
        return [splitval for arg in rawvals for splitval in blib.split_arg(arg)]
    else:
        return rawvals


def handle_params_to_add[T](paramname: str, process_parts: Callable[[str, str], T] = lambda param, val: [param, val]) -> list[T]:
    argval = getattr(args, paramname)
    params_to_add: list[T] = []
    addspecs: list[str] = list(argval) if argval else []
    for spec in addspecs:
        specparts = spec.split("=")
        if len(specparts) != 2:
            raise ValueError("Value %s to --%s must have the form PARAM=VALUE" % (spec, paramname))
        if process_parts:
            parts_to_add = process_parts(*specparts)
        else:
            parts_to_add = specparts
        params_to_add.append(cast(T, parts_to_add))
    return params_to_add


output_pages_to_delete = []

if args.direcfile:
    templates: list[str] = []
    new_names: list[str] | None = []
    for index, line in blib.iter_items_from_file(args.direcfile):
        if " ||| " not in line:
            if concurrent:
                parser.error("Line %s: malformed --direcfile line; expected OLD ||| NEW [||| DIRECTIVE]" % index)
            msg("Line %s: WARNING: Saw bad line in --direcfile: %s" % (index, line))
            continue
        lineparts = line.split(" ||| ")
        if concurrent and len(lineparts) not in (2, 3):
            parser.error("Line %s: malformed --direcfile line; expected two or three fields" % index)
        if len(lineparts) == 3:
            frompages, topage, directive = lineparts
        else:
            frompages, topage = lineparts
            directive = "rename"
        if concurrent and directive not in ("rewrite", "delete-all"):
            if directive in ("rename", "delete-butfirst"):
                parser.error("Line %s: --direcfile directive %r moves wiki pages; omit --jobs, "
                             "or explicitly use 'rewrite' or 'delete-all' for reference-only changes "
                             "to an existing destination" % (index, directive))
            parser.error("Line %s: unrecognized --direcfile directive %r" % (index, directive))
        frompages = re.sub("(^|,)Template:", r"\1", frompages)
        frompages = blib.split_arg(frompages)
        topage = re.sub("^Template:", "", topage)
        if concurrent and (not frompages or any(not name.strip() for name in frompages) or not topage.strip()):
            parser.error("Line %s: empty template name in --direcfile" % index)
        first_from = None
        for frompage in frompages:
            templates.append(frompage)
            new_names.append(topage)
            if directive == "delete-all":
                templates_to_delete.add(frompage)
                output_pages_to_delete.append("Template:%s" % frompage)
            elif directive == "delete-butfirst":
                if first_from is None:
                    first_from = frompage
                    templates_to_rename.add(frompage)
                else:
                    templates_to_delete.add(frompage)
                    output_pages_to_delete.append("Template:%s" % frompage)
                    template_alias_to_canonical_for_rename[frompage] = first_from
            elif directive == "rename":
                templates_to_rename.add(frompage)
            elif directive == "rewrite":
                pass  # Rewrite references only; do not move or list for deletion.
            else:
                msg("Line %s: WARNING: Unrecognized directive in --direcfile: %s" % (index, line))
                break
else:
    templates_arg = split_single_param("template")
    if templates_arg is None:
        raise ValueError("No templates specified to process")
    templates = templates_arg
    new_names = split_single_param("new_name")
    if new_names is not None and len(new_names) != len(templates):
        if len(new_names) == 1:
            new_names = new_names * len(templates)
        else:
            raise ValueError(
                "Saw %s template(s) '%s' but %s new name(s) '%s'; both must agree in number or there must be only one new name"
                % (len(templates), ",".join(templates), len(new_names), ",".join(new_names))
            )
    if args.rename_templates:
        templates_to_rename = set(templates)

if concurrent and not templates:
    parser.error("No templates specified to process")
if new_names:
    if concurrent:
        # A conflicting mapping would silently use the last target and could
        # introduce unintended edits across a large live run.
        for old_name, new_name in zip(templates, new_names):
            if not old_name.strip() or not new_name.strip():
                parser.error("Empty old or new template name")
            if old_name in template_to_new_name_dict and template_to_new_name_dict[old_name] != new_name:
                parser.error("Conflicting new names for template %s" % old_name)
            template_to_new_name_dict[old_name] = new_name
    else:
        template_to_new_name_dict = dict(zip(templates, new_names))
if concurrent and templates_to_rename:
    parser.error("Concurrent mode cannot move template pages")
recognized_params = split_single_param("recognized_params")

ignore_rename_errors = split_single_param("ignore_rename_errors")
if ignore_rename_errors == ["all"]:
    ignore_rename_errors = True

from_ = handle_list_param("from_", split_on_comma=True)
to = handle_list_param("to", split_on_comma=True)

params_to_add = handle_params_to_add("add")
params_to_prepend = handle_params_to_add("prepend")


def process_insert_parts(param: str, value: str) -> tuple[int, list[str]]:
    if not re.search("^[0-9]+$", param):
        raise ValueError("Parameter %s to --insert must be numeric" % param)
    return (int(param), value.split("|"))


params_to_insert = handle_params_to_add("insert", process_insert_parts)
params_to_remove = handle_list_param("remove", split_on_comma=True)
params_to_remove_if_empty = handle_list_param("remove_if_empty", split_on_comma=True)
filters = handle_list_param("filter")

if len(from_) != len(to):
    raise ValueError("Same number of --from and --to arguments must be specified")

params_to_rename = list(zip(from_, to))


# We want to do template references first in case we rename a template that is included in other templates. For example,
# if we rename {{alt-decl-noun}} to {{alt-ndecl-base}} followed by {{alt-noun-c}} to {{alt-ndecl-c}}, and
# {{alt-ndecl-c}} is defined using {{alt-decl-noun}}, we want to rename the reference to {{alt-decl-noun}} in
# {{alt-ndecl-c}} before processing any other references to {{alt-decl-noun}} (which will include all pages that
# transclude {{alt-ndecl-c}}).
blib.do_pagefile_cats_refs(
    args,
    start,
    end,
    process_text_on_page,
    default_refs=["Template:%s" % template for template in templates],
    templates_first=True,
)

if templates_to_rename:
    msg("WARNING: The following templates were not renamed due to not having any uses; consider deleting them:")
    sorted_templates_to_rename = sorted(list(templates_to_rename))
    for tn in sorted_templates_to_rename:
        msg("Template:%s" % tn)
    msg("Renaming templates without any uses ...")
    for index, old_name in enumerate(sorted_templates_to_rename, start=1):
        renp = blib.create_process_page_params(args, index, "Template:" + old_name, no_fetch_text=True)
        new_name = template_to_new_name_dict[old_name]
        rename_template_and_subpage(renp, old_name, new_name)
    msg("Renaming templates without any uses ... Done.")

if output_pages_to_delete:
    if templates_to_rename:
        msg("")
    if concurrent:
        msg("WARNING: Deletion candidates only; check the edit summary and remaining live references "
            "before deleting any template. No pages have been deleted by this script.")
    msg("The following pages need to be deleted:")
    for page in output_pages_to_delete:
        msg(page)
    if args.output_pages_to_delete:
        with open(args.output_pages_to_delete, "w", encoding="utf-8") as fp:
            for page in output_pages_to_delete:
                print(page, file=fp)
