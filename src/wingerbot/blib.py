#!/usr/bin/env python3

# Author: Benwing; bits and pieces taken from code written by CodeCat/Rua for MewBot

from collections.abc import Generator, Iterable, Callable

import pywikibot, mwparserfromhell, argparse, re, sys, urllib, datetime, time, itertools
from pywikibot import Page, Category
from mwparserfromhell.nodes import Template
from mwparserfromhell.nodes.extras import Parameter
from mwparserfromhell.wikicode import Wikicode
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal, cast
import xml.sax
import difflib
import traceback
import unicodedata
import multiprocessing as mp
import urllib.error

from . import concurrent_edit

site = pywikibot.Site()

type Index = int | str
type ChangelogComment = str | list[str]
type ProcessPageRetval = tuple[str | None, ChangelogComment | None] | None
type PagemsgCallback = Callable[[str], None]
type ExpandTextCallback = Callable[[str], str | Literal[False]]
type Langparam = str | tuple[Literal["direct"], str]
type ProcessParamValues = tuple[str, *tuple[Any, ...]]
type ProcessTemplateLinkCallback = Callable[[ProcessTemplateLinkParams], ChangelogComment | None]
type SimpleProcessTemplateLinkCallback = Callable[[SimpleProcessTemplateLinkParams], None]
type ParamOrParamList = str | list[str]
type PagePrefix = int | str | None

class ProcessPageParams:
    def __init__(self, args: argparse.Namespace, index: Index, pagetitle: str, pagetext: str, page: Page | None = None, prev_comment: ChangelogComment | None = None,
                 msg_index: str | None = None, msg_title: str | None = None):
        self.args = args
        self.index = index
        self.title = pagetitle
        self.text = pagetext
        self.page = page
        # True/False when the concurrent path has fetched or checked the page.
        # None for legacy callbacks (which can inspect their live Page if needed).
        self.concurrent_page_exists: bool | None = None
        self.prev_comment = prev_comment
        self.msg_index = msg_index
        self.index_suffix = ""
        self.msg_title = msg_title
        self.title_suffix = ""
        self.text_prefix = ""
        self.text_suffix = ""

    def _msg_contents(self, txt: str, index: Index | None = None, title: str | None = None) -> str:
        idx = index if index is not None else self.msg_index if self.msg_index is not None else self.index
        ttl = title if title is not None else self.msg_title if self.msg_title is not None else self.title
        return "Page %s%s %s%s: %s%s%s" % (idx, self.index_suffix, ttl, self.title_suffix, self.text_prefix, txt, self.text_suffix)

    def msg(self, txt: str, index: Index | None = None, title: str | None = None) -> None:
        msg(self._msg_contents(txt, index, title))

    def errmsg(self, txt: str, index: Index | None = None, title: str | None = None) -> None:
        errmsg(self._msg_contents(txt, index, title))

    def errandmsg(self, txt: str, index: Index | None = None, title: str | None = None) -> None:
        errandmsg(self._msg_contents(txt, index, title))

    def expand_text(self, tempcall: str):
        return expand_text(tempcall, self.title, self.msg, self.args.verbose)


type ProcessTextOnPageCallback = Callable[[ProcessPageParams], ProcessPageRetval]


# Don't include t-simple here because it also has a langname= param that may need changing. (In any case, t-simple
# has been deleted.)
translation_templates = ["t", "t+", "tt", "tt+", "t-", "t+check", "tt+check", "t-check", "tt-check", "t-needed"]
label_templates = ["lb", "lbl", "label", "tlb", "term-label"]
qualifier_templates = ["q", "qual", "qualifier", "i", "qf", "q-lite"]
quote_templates = [
    "quote-av",
    "quote-book",
    "quote-hansard",
    "quote-journal",
    "quote-newsgroup",
    "quote-song",
    "quote-us-patent",
    "quote-video",
    "quote-web",
    "quote-wikipedia",
    # aliases
    "quote-news",
    "quote-magazine",
    # misc garbage
    "quote-poem",
    "quote-text",
]


def remove_links(text: str) -> str:
    # eliminate [[FOO| in [[FOO|BAR]], and then remaining [[ and ]]
    text = re.sub(r"\[\[[^\[\]|]*\|", "", text)
    text = re.sub(r"\[\[|\]\]", "", text)
    return text


def remove_right_side_links(text: str) -> str:
    # eliminate |BAR]] in [[FOO|BAR]], and then remaining [[ and ]]
    text = re.sub(r"\|[^\[\]|]*\]\]", "", text)
    text = re.sub(r"\[\[|\]\]", "", text)
    return text


def remove_redundant_links(text: str) -> str:
    # remove redundant link surrounding entire text
    return re.sub(r"^\[\[([^\[\]|]*)\]\]$", r"\1", text)


def escape_newline(text: str) -> str:
    text = re.sub(r"\\([\\n])", lambda m: r"\\\\" if m.group(1) == "\\" else r"\\n", text)
    return text.replace("\n", r"\n")


def undo_escape_newline(text: str) -> str:
    return re.sub(r"\\([\\n])", lambda m: "\\" if m.group(1) == "\\" else "\n", text)


def msg(text: str) -> None:
    print(text, file=concurrent_edit.output(sys.stdout))


def msgn(text: str) -> None:
    print(text, end="", flush=True, file=concurrent_edit.output(sys.stdout))


def errmsg(text: str) -> None:
    print(text, file=concurrent_edit.output(sys.stderr, True))


def errmsgn(text: str) -> None:
    print(text, end="", file=concurrent_edit.output(sys.stderr, True), flush=True)


def errandmsg(text: str) -> None:
    msg(text)
    errmsg(text)


def errandmsgn(text: str) -> None:
    msgn(text)
    errmsgn(text)


def rsub_repeatedly(fr: str | re.Pattern[str], to: str | Callable[[re.Match[str]], str], text: str, count: int = 0, flags: int = 0) -> str:
    while True:
        newtext = re.sub(fr, to, text, count, flags)
        if newtext == text:
            return text
        text = newtext


def ucfirst(txt: str) -> str:
    if not txt:
        return txt
    return txt[0].upper() + txt[1:]


def lcfirst(txt: str) -> str:
    if not txt:
        return txt
    return txt[0].lower() + txt[1:]


def parse_text(text: str) -> Wikicode:
    return mwparserfromhell.parser.Parser().parse(text, skip_style_tags=True)


def getparam(template: Template, param: str) -> str:
    if template.has(param):
        return str(template.get(param).value)
    else:
        return ""


def addparam(template: Template, param: str, value: str, showkey: bool | None = None, before: str | None = None) -> None:
    template.add(param, value, preserve_spacing=False, showkey=showkey, before=before)


def rmparam(template: Template, param: str) -> None:
    if template.has(param):
        template.remove(param)


def getrmparam(template: Template, param: str) -> str:
    val = getparam(template, param)
    rmparam(template, param)
    return val


def bool_param_is_true(param: str) -> bool:
    return param.lower().strip() not in ["", "0", "no", "n", "false"]


def parse_template_name(name: str) -> tuple[str, str, str]:
    """Parse a template name into three parts: any whitespace and/or comments before the name, the name itself, and
    any whitespace and/or comments after the name."""
    m = re.search(r"\A(\s*)(.*?)(\s*(?:<!--.*?-->)?\s*)\Z", name, re.S)
    assert m is not None  # Regex should always match
    before, name, after = m.groups()
    return before, name, after


def tname(template: Template) -> str:
    before, name, after = parse_template_name(str(template.name))
    # If we are renaming uses of e.g. {{Chinese pinyin TOC}}, we should match {{Chinese_pinyin_TOC}} as well because
    # MediaWiki will.
    return name.replace("_", " ")


def pname(param: Parameter) -> str:
    before, name, after = parse_template_name(str(param.name))
    return name


def pvalue(param: Parameter, nostrip: bool = False) -> str:
    val = str(param.value)
    if not nostrip:
        val = val.strip()
    return val


def set_template_name(template: Template, name: str, origname: str | None = None) -> None:
    if origname is None:
        origname = str(template.name)
    before, namepart, after = parse_template_name(origname)
    template.name = before + name + after


def do_assert(cond: Any, msg: str | None = None) -> Literal[True]:
    if msg:
        assert cond, msg
    else:
        assert cond
    return True


# Return the name of the first parameter in template T.
def find_first_named_param(t: Template) -> str | None:
    for param in t.params:
        pn = pname(param)
        if not re.search("^[0-9]+$", pn):
            return pn
    return None


# Return the name of the parameter following PARAM in template T.
def find_following_param(t: Template, param: str) -> str | None:
    for i, par in enumerate(t.params):
        if pname(par) == param:
            if i < len(t.params) - 1:
                return pname(t.params[i + 1])
            else:
                return None
    return None


# Find maximum term index in templates that can take multiple terms. This is intended for templates such as {{affix}}
# and {{head}} that can take multiple terms possibly with gaps in them. This checks a subset of parameters and returns
# the maximum term index found among them. Numeric parameters are only checked if `first_numeric` is not None, in which
# case it should be either an integer or stringified integer (in which case only numeric parameters >= `first_numeric`
# are checked and the term index of the param is the param number minus an offset calculated as one less than
# `first_numeric`, so that e.g. if `first_numeric` is "3", numeric parameter "6" corresponds to term index 4); or a
# function of one argument to convert the param number to a term index (or None to skip the param). Named parameters
# are only checked if `named_params` is not None, in which case it should be:
# * True, meaning all named params are checked, and the term index of a named param is found by decomposing the param
#   name into NAME### i.e. a non-numeric part followed by numbers, and returning ###;
# * a list of prefixes, corresponding to the NAME part of a NAME### param, in which case only params whose non-numeric
#   prefix is NAME are checked and the term index is ###;
# * a function of one argument to convert the param name to a term index (or None to skip the param).
# If no matching params are found, 0 is returned.
def find_max_term_index(
    t: Template,
    first_numeric: int | str | Callable[[int], int | None] | None = None,
    named_params: Literal[True] | list[str] | Callable[[str], int | None] | None = None,
) -> int:
    if isinstance(first_numeric, str):
        first_numeric = int(first_numeric)

    def find_index(pn: str) -> int | None:
        if re.search("^[0-9]+$", pn):
            pn_num = int(pn)
            if callable(first_numeric):
                return first_numeric(pn_num)
            elif first_numeric is None or pn_num < first_numeric:
                return None
            else:
                # See comment above why we are adding 1 (equivalently, subtracting one from `first_numeric`).
                return pn_num - first_numeric + 1
        if callable(named_params):
            return named_params(pn)
        if named_params is None:
            return None
        m = re.search("^(.*?)([0-9]*)$", pn)
        assert m is not None  # Regex should always match
        name, index = m.groups()
        if named_params is not True and name not in named_params:
            return None
        return int(index) if index else 1

    retval = 0
    for param in t.params:
        index = find_index(pname(param))
        if index is not None:
            retval = max(retval, index)
    return retval


class ParameterError(Exception):
    pass


# Retrieve a chain of parameters from template `t`, where the first parameter is named `first`, and the remainder are
# named `pref`2, `pref`3, etc. If `pref` is omitted (the default), the remainder are named `first`2, `first`3, etc. if
# `pref` is non-numeric, and sequentially higher numbers if `pref` is numeric. If `pref` is given, `first` can be a list
# of parameters, any of which can be specified. (If `pref` is not given and `first` is a list, an assertion error is
# thrown.) The code also checks for a parameter named `pref`1 (or `first`1 if `pref` is omitted), and uses it as the
# first value if `first` is missing or empty (or, if `first` is a list, all specified parameters are missing or empty).
# Note that if `first` and `pref` are specified, it is an error (see below) if a parameter named `pref` exists (even if
# empty), unless the value of `pref` is contained in the `first` list. If `first` is a list, all members are treated as
# aliases, and it is an error (see below) if more than one parameter in a `first` list has a value (see below). It is
# likewise an error if `pref`1 and any member of `first` both exist, since they are aliases.
#
# Treatment of gaps depends on the value of `holes`. If "close" (the default), holes are closed in the returned list by
# moving all parameters after the gap down by one. If "allow", holes are left with a value of None in the returned list.
# If "disallow", it is an error (see below) if any holes are found.
def _fetch_param_chain(
    t: Template,
    first: ParamOrParamList,
    pref: str | None = None,
    firstdefault: str = "",
    holes: str = "close",
    strip: bool = False,
) -> list[str | None]:
    is_number = pref is None and type(first) is str and re.search("^[0-9]+$", first)
    assert first != "", "first= may not be an empty string"
    if type(first) is list:
        assert "" not in first, "first= may not contain an empty string"
    assert pref != "", "pref= may not be an empty string"
    assert holes in ["close", "allow", "disallow"], "holes=%s must be one of 'close', 'allow' or 'disallow'" % holes
    if pref is None:
        assert type(first) is str, "If pref= is omitted, first= must be a string not a list"
        pref = "" if is_number else first
    ret = []
    if type(first) is str:
        first = [first]
    saw_first = None

    for f in first:
        val = getparam(t, f)
        if val:
            if saw_first is not None:
                raise ParameterError("Saw both %s= and %s=, which are aliases: %s" % (saw_first, f, str(t)))
            saw_first = f
            ret.append(val)
    if pref:
        if pref not in first and t.has(pref):
            raise ParameterError("Parameter error: Saw unrecognized param %s=: %s" % (pref, str(t)))
        param = pref + "1"
        val = getparam(t, param)
        if val:
            if saw_first is not None:
                raise ParameterError("Saw both %s= and %s=, which are aliases: %s" % (saw_first, param, str(t)))
            saw_first = param
            ret.append(val)
    if saw_first is None:
        ret.append(None)
    assert pref or is_number
    first_num = 2 if pref else int(first[0]) + 1
    maxind = find_max_term_index(t, first_numeric=1) if is_number else find_max_term_index(t, named_params=[pref])
    for i in range(first_num, maxind + 1):
        param = pref + str(i)
        val = getparam(t, param) or None
        if val is None:
            if holes == "allow":
                ret.append(val)
            elif holes == "disallow":
                raise ParameterError("Saw hole in %s%s= and holes='disallow': %s" % (pref, i, str(t)))
        else:
            ret.append(val)
    if ret[0] is None:
        if len(ret) > 1:
            if holes == "close":
                del ret[0]
            elif holes == "disallow":
                raise ParameterError("Saw hole at beginning and holes='disallow': %s" % str(t))
        else:
            return [firstdefault] if firstdefault else []
    return ret


def fetch_param_chain(
    t: Template,
    first: ParamOrParamList,
    pref: str | None = None,
    firstdefault: str = "",
    holes: str = "close",
) -> list[str]:
    if holes == "allow":
        raise RuntimeError("Internal error: fetch_param_chain() cannot be called with holes=allow")
    retval = _fetch_param_chain(t, first, pref, firstdefault, holes=holes)
    return cast(list[str], retval)


def fetch_param_chain_allow_holes(
    t: Template,
    first: ParamOrParamList,
    pref: str | None = None,
    firstdefault: str = "",
) -> list[str | None]:
    return _fetch_param_chain(t, first, pref, firstdefault, holes="allow")


def append_param_to_chain(
    t: Template, val: str, firstparam: str, parampref: str | None = None, before: str | None = None
) -> str:
    is_number = re.search("^[0-9]+$", firstparam)
    if parampref is None:
        parampref = "" if is_number else firstparam
    paramno = int(firstparam) - 1 if is_number else 0
    if is_number:
        insert_before_param = find_first_named_param(t)
    else:
        insert_before_param = None
    changed = False
    while True:
        paramno += 1
        next_param = firstparam if paramno == 1 and not is_number else "%s%s" % (parampref, paramno)
        # When adding a param, we want to add directly after the last-existing param.
        if getparam(t, next_param):
            insert_before_param = find_following_param(t, next_param)
        else:
            t.add(next_param, val, before=before or insert_before_param)
            return next_param


def remove_param_chain(t: Template, firstparam: str, parampref: str | None = None) -> bool:
    is_number = re.search("^[0-9]+$", firstparam)
    if parampref is None:
        parampref = "" if is_number else firstparam
    paramno = int(firstparam) - 1 if is_number else 0
    changed = False
    while True:
        paramno += 1
        next_param = firstparam if paramno == 1 and not is_number else "%s%s" % (parampref, paramno)
        if getparam(t, next_param):
            rmparam(t, next_param)
            changed = True
        else:
            return changed


def set_param_chain(t, values, firstparam, parampref=None, before=None, preserve_spacing=True):
    is_number = re.search("^[0-9]+$", firstparam) and not parampref
    if parampref is None:
        parampref = "" if is_number else firstparam
    paramno = int(firstparam) - 1 if is_number else 0
    if is_number:
        insert_before_param = find_first_named_param(t)
    else:
        insert_before_param = None
    first = True
    for val in values:
        paramno += 1
        next_param = firstparam if first else "%s%s" % (parampref, paramno)
        # When adding a param, if the param already exists, we want to just replace the param.
        # Otherwise, we want to add directly after the last-added param.
        if t.has(next_param):
            t.add(next_param, val, before=before, preserve_spacing=preserve_spacing)
        else:
            t.add(next_param, val, before=before or insert_before_param, preserve_spacing=preserve_spacing)
        insert_before_param = find_following_param(t, next_param)
        first = False
    for i in range(paramno + 1, 30):
        next_param = firstparam if first else "%s%s" % (parampref, i)
        first = False
        rmparam(t, next_param)


def sort_params(t):
    numbered_params = []
    named_params = []
    for param in t.params:
        if re.search(r"^[0-9]+$", str(param.name)):
            numbered_params.append((param.name, param.value))
        else:
            named_params.append((param.name, param.value))
    numbered_params.sort(key=lambda nameval: int(str(nameval[0])))
    del t.params[:]
    for name, value in numbered_params:
        t.add(name, value)
    for name, value in named_params:
        t.add(name, value)


max_truncate_len = 80


# Truncate a string so its length is <= max_truncate_len including a ... added at the end. If the string is already
# <= max_truncate_len, return it unchanged.
def truncate_string(text, truncate_len=max_truncate_len):
    text = text.replace("\n", r"\n")  # escape newlines
    if len(text) <= truncate_len:
        return text
    return text[0 : truncate_len - 3] + "..."


# Truncate a string so its UTF-8 length is <= max_truncate_len including a ... added at the end. If the string's UTF-8
# length is already <= max_truncate_len, return it unchanged.
def truncate_bytes_of_string(text, truncate_len=max_truncate_len):
    text = text.replace("\n", r"\n")  # escape newlines
    textbytes = text.encode("utf-8")
    if len(textbytes) <= truncate_len:
        return text
    return textbytes[0 : truncate_len - 3].decode("utf-8", "ignore") + "..."


# Convert a changelog message (either a string or a list of notes) to a string. If `comment_tag` supplied, add it as
# a parenthetical note, first truncating the changelog message as necessary so the overall result fits in 500 bytes
# when encoded in UTF-8 (the maximum allowed for Wiktionary comments; longer comments will automatically get truncated
# from the end).
def changelog_to_string(comment, comment_tag=None):
    if not comment:
        if comment_tag:
            return comment_tag
        else:
            return comment
    if type(comment) is list:
        comment = "; ".join(group_notes(comment))
    if comment_tag:
        comment_suffix = " (%s)" % comment_tag
        comment_suffix_len = len(comment_suffix.encode("utf-8"))
        comment = truncate_bytes_of_string(comment, 500 - comment_suffix_len)
        return comment + comment_suffix
    return comment


def show_diff(existing_text, newtext):
    oldlines = existing_text.splitlines(True)
    newlines = newtext.splitlines(True)
    diff = difflib.unified_diff(oldlines, newlines)
    dangling_newline = False
    for line in diff:
        dangling_newline = not line.endswith("\n")
        concurrent_edit.output(sys.stdout).write(line)
        if dangling_newline:
            concurrent_edit.output(sys.stdout).write("\n")
    if dangling_newline:
        concurrent_edit.output(sys.stdout).write("\\ No newline at end of file\n")
    # pywikibot.showDiff(existing_text, new, context=3)


def normalize_text_for_save(text):
    # MediaWiki strips newlines from the end of the page and converts to NFC; we convert to NFC for comparison but we
    # can't strip newlines because we might be dealing with a partial page when using --find-regex.
    return unicodedata.normalize("NFC", text)


def handle_process_page_retval(retval, existing_text: str, pagemsg: PagemsgCallback, verbose: bool, do_diff: bool):
    has_changed = False

    if retval is None:
        new = None
        comment = None
    else:
        new, comment = retval

    if new:
        new = str(new)

        existing_text = normalize_text_for_save(existing_text)
        new = normalize_text_for_save(new)
        has_changed = existing_text != new
        if has_changed:
            if do_diff:
                pagemsg("Diff:")
                show_diff(existing_text, new)
            elif verbose:
                pagemsg("Replacing <%s> with <%s>" % (existing_text, new))
            assert comment, "Text has changed without a comment specified"

    comment = changelog_to_string(comment)
    return new, comment, has_changed


def expand_text(
    tempcall: str, pagetitle: str, pagemsg: PagemsgCallback, verbose: bool, suppress_errors: bool = False
) -> str | Literal[False]:
    if verbose:
        pagemsg("Expanding text: %s" % tempcall)
    result = try_repeatedly(lambda: site.expand_text(tempcall, title=pagetitle), pagemsg, "expand text: %s" % tempcall)
    if result is None:
        result = '<strong class="error">Invalid title</strong>'
    assert type(result) is str, "Expected string result from expand_text, got %s" % type(result)
    if verbose:
        pagemsg("Raw result is %s" % result)
    if result.startswith('<strong class="error">'):
        result = re.sub("<.*?>", "", result)
        if not verbose:
            pagemsg("Expanding text: %s" % tempcall)
        if not suppress_errors:
            pagemsg("WARNING: Got error: %s" % result)
        return False
    return result


def create_process_page_params(
    args: argparse.Namespace, index: Index, page: Page | str, no_fetch_text: bool = False, must_exist: bool | str = False,
    msg_index: str | None = None, msg_title: str | None = None
) -> ProcessPageParams | None:
    """Create a ProcessPageParams object in the same way that do_edit() does it. `page` can be a string (a page title)
    or a Pywikibot Page object. This validates the page title, returning None if the page title is invalid. If
    `must_exist` is specified, the page must exist or None is returned. If `must_exist` is a string, that string is
    displayed (using p.msg) if the page doesn't exist; otherwise a generic message is displayed. The text in the
    returned ProcessPageParams object will be correctly initialized unless `no_fetch_text` is set, in which case it
    will be set to an empty string. If a ProcessPageParams object is returned, the `.page` property will never be None,
    but since Pylance doesn't know that, you may have to assert this."""
    if type(page) is str:
        pagetitle = page
        pwpage = Page(site, page)
    else:
        assert isinstance(page, Page)
        pwpage = page
        # FUCKME, you can pass in an illegal page title when creating the Page without error, but all attempts
        # to retrieve the title fail with an InvalidTitleError. This seems a design flaw. The only way I can
        # see to avoid the error is through a private field.
        pagetitle = pwpage._link._text  # type: ignore
    p = ProcessPageParams(args, index, pagetitle, "", page=pwpage, prev_comment=None)
    p.msg_index = msg_index
    p.msg_title = msg_title
    validated_pagetitle = safe_page_title(pwpage, p.errandmsg)
    if validated_pagetitle is None:
        return
    p.title = validated_pagetitle
    if must_exist and not safe_page_exists(pwpage, p.errandmsg):
        p.msg(must_exist if type(must_exist) is str else "Skipping; page doesn't exist")
        return
    if not no_fetch_text:
        p.text = safe_page_text(pwpage, p.errandmsg)
    return p


def concurrent_do_edit(args, index, title, process, preloaded=None):
    prepared = prepare_concurrent_edit(args, index, title, process, preloaded)
    return prepared() if callable(prepared) else prepared


def submit_concurrent_edit(pool, args, index, title, process, preloaded=None):
    if args.serial_process:
        pool.submit_serial(title, lambda: prepare_concurrent_edit(args, index, title, process, preloaded))
    else:
        pool.submit(title, lambda: concurrent_do_edit(args, index, title, process, preloaded))


def prepare_concurrent_edit(args, index, title, process, preloaded=None):
    """Return a terminal status or an exclusively owned, revision-protected save."""
    # Fresh page, never reuse a generator's cached revision.
    page = preloaded if preloaded is not None else Page(site, title)
    try:
        with concurrent_edit.timed("read"):
            text = page.get(get_redirect=True)
        exists = True
    except pywikibot.exceptions.NoPageError:
        text = ""
        exists = False
    p = ProcessPageParams(args, index, page.title(), text, page=page)
    p.concurrent_page_exists = exists
    if exists:
        revision = page.latest_revision_id
        timestamp = page.latest_revision.timestamp
        if not revision:
            raise RuntimeError("Missing base revision")
    elif not args.allow_page_creation:
        p.msg("Skipping missing page")
        return "skipped"
    with concurrent_edit.timed("process"), concurrent_edit.processing_callback():
        new, comment, changed = handle_process_page_retval(process(p), p.text, p.msg, args.verbose, args.diff)
    if not changed:
        p.msg("Skipped, no changes")
        return "unchanged-or-skipped"
    if not args.save:
        p.msg("Would save with comment = %s" % comment)
        return "would-save"
    with concurrent_edit.timed("prepare-save"):
        if not page.botMayEdit():
            p.errandmsg("Skipping: bot-exclusion template")
            return "bot-excluded"
        page.text = new
    protection = dict(baserevid=revision, basetimestamp=timestamp, nocreate=True) if exists else dict(createonly=True)
    def save():
        return save_concurrent_edit(page, title, p, new, comment, protection, revision if exists else None, text)
    return save


def save_concurrent_edit(page, title, p, new, comment, protection, revision, text):
    try:
        with concurrent_edit.timed("save"):
            page.save(summary=comment, asynchronous=False, apply_cosmetic_changes=False, assertuser=site.username(), **{"assert": "user"}, **protection)
    except concurrent_edit.AmbiguousEdit as exc:
        p.errandmsg(f"WARNING: Ambiguous save: {exc}; checking live state without replay")
        def fetch_live():
            fresh = Page(site, title)
            try:
                live_text = fresh.get(get_redirect=True)
            except pywikibot.exceptions.NoPageError:
                return None, ""
            return fresh.latest_revision_id, live_text
        with concurrent_edit.timed("reconcile"):
            status = concurrent_edit.reconcile_edit(fetch_live, new, revision, text)
        p.errandmsg(f"Save reconciliation: {status}")
        return concurrent_edit.PageOutcome(status, str(exc))
    except pywikibot.exceptions.EditConflictError as exc:
        p.errandmsg("WARNING: Edit conflict, not retrying: %s" % exc)
        return concurrent_edit.PageOutcome("conflict", "editconflict")
    p.msg("Saved with comment = %s" % comment)
    return "saved"


def do_edit(args: argparse.Namespace, index: Index, page: Page | str, process: ProcessTextOnPageCallback,
            no_fetch_text: bool = False, must_exist: bool = False, msg_index: str | None = None,
            msg_title: str | None = None, *, assign_dry_run_text: bool = True) -> None:
    with concurrent_edit.timed("read"):
        p = create_process_page_params(args, index, page, no_fetch_text=no_fetch_text, must_exist=must_exist,
                                       msg_index=msg_index, msg_title=msg_title)
    if p is None:
        return
    pwpage = p.page
    assert pwpage is not None  # never None in return value of create_process_page_params()
    try:
        if args.verbose:
            p.msg("Begin processing")
        with concurrent_edit.timed("process"):
            retval = process(p)
            new, comment, has_changed = handle_process_page_retval(retval, p.text, p.msg, args.verbose, args.diff)
        if has_changed:
            # Pywikibot's text setter calls botMayEdit(), which can enumerate
            # every transcluded template and parse the page again. A read-only
            # preloaded preview doesn't need to mutate the Page object.
            # Preserve historical in-memory mutation for direct/legacy callers.
            if args.save or assign_dry_run_text:
                def assign_changed_page():
                    pwpage.text = new

                try_repeatedly(assign_changed_page, p.errandmsg, "assign changed page to 'page.text'")
            if args.save:
                p.msg("Saving with comment = %s" % comment)
                safe_page_save(pwpage, comment, p.errandmsg)
            else:
                p.msg("Would save with comment = %s" % comment)
        elif comment:
            p.msg("Skipped: %s" % comment)
        else:
            p.msg("Skipped, no changes")
    except Exception as e:
        p.errandmsg("WARNING: Error: %s" % e)
        raise


# we special-case anything with " talk:" in the title
talk_prefixes = [
    "Talk:",
    "Thread:",
    "Wiktionary:Beer parlour",
    "Wiktionary:Translation requests",
    "Wiktionary:Grease pit",
    "Wiktionary:Etymology scriptorium",
    "Wiktionary:Information desk",
    "Wiktionary:Tea room",
    "Wiktionary:Requests",
    "Wiktionary:Requested",
    "Wiktionary:Wikimedia Tech News",
    "Wiktionary:Feedback",
    "Wiktionary:Word of the day",
    "Wiktionary:Foreign Word of the Day",
    "Wiktionary:Sandbox",
    "Wiktionary:Votes",
    "Wiktionary:Wanted entries",
]

non_talk_ignore_regexps = ["^Module:", "^MediaWiki:", r"\.js$", r"\.css$"]


def is_talk_page(pagetitle):
    for tp in talk_prefixes:
        if pagetitle.startswith(tp):
            return True
    if " talk:" in pagetitle:
        return True
    return False


def page_should_be_ignored(pagetitle, allow_user_pages=False):
    # Ignore discussion pages and certain other pages, e.g. user pages
    if is_talk_page(pagetitle):
        return True
    for ignore_re in non_talk_ignore_regexps:
        if re.search(ignore_re, pagetitle):
            return True
    if not allow_user_pages and pagetitle.startswith("User:"):
        return True
    return False


def references_without_templates(page, namespaces=None, only_template_inclusion=False, filter_redirects=False):
    for refpage in page.getReferences(
        only_template_inclusion=only_template_inclusion, namespaces=namespaces, filter_redirects=filter_redirects
    ):
        if not refpage.title().startswith("Template:"):
            yield refpage


def references(
    page,
    start: PagePrefix = None,
    end: PagePrefix = None,
    namespaces=None,
    only_template_inclusion=False,
    filter_redirects=False,
    include_page=False,
    templates_first=False,
    after_template_refs=None,
):
    if isinstance(page, str):
        page = Page(site, page)
    initial_items = []
    if templates_first:
        initial_items.extend(
            list(
                page.getReferences(
                    only_template_inclusion=only_template_inclusion,
                    namespaces=["Template"],
                    filter_redirects=filter_redirects,
                )
            )
        )
        rest_pageiter = references_without_templates(
            page,
            namespaces=namespaces,
            only_template_inclusion=only_template_inclusion,
            filter_redirects=filter_redirects,
        )
    else:
        rest_pageiter = page.getReferences(
            namespaces=namespaces, only_template_inclusion=only_template_inclusion, filter_redirects=filter_redirects
        )
    if include_page:
        initial_items.append(page)
    def ordered_items():
        yield from initial_items
        # Wait before even enumerating ordinary backlinks: rewriting a
        # template's own text can change which pages are its indirect users.
        if templates_first and after_template_refs is not None:
            after_template_refs()
        yield from rest_pageiter

    for i, current in iter_items(ordered_items(), start, end):
        yield i, current


def get_contributions(user, start: PagePrefix = None, end: PagePrefix = None, max=None, namespaces=None):
    """Get contributions for a given user."""
    itemiter = site.usercontribs(user=user, namespaces=namespaces, total=max)
    for i, current in iter_items(itemiter, start, end, get_name=lambda item: item["title"]):
        yield i, current


def check_cat_filters(page, filter_cats_regex, prune_cats_regex, verbose=False):
    if filter_cats_regex:
        this_cat = re.sub("^Category:", "", page.title())
        if not re.search(filter_cats_regex, this_cat):
            if verbose:
                msg(
                    "Skipping category '%s' as it doesn't match --filter-cats regex '%s'"
                    % (this_cat, filter_cats_regex)
                )
            return False
    if prune_cats_regex:
        this_cat = re.sub("^Category:", "", page.title())
        if re.search(prune_cats_regex, this_cat):
            if verbose:
                msg("Skipping category '%s' as it matches --prune-cats regex '%s'" % (this_cat, prune_cats_regex))
            return False
    return True


def yield_articles(
    page: Category, seen: set[str] | None, start: PagePrefix = None, filter_cats_regex=None, prune_cats_regex=None, recurse=False, verbose=False
):
    if not check_cat_filters(page, filter_cats_regex, prune_cats_regex, verbose):
        return
    if not recurse:
        # Only use when non-recursive. Has a recurse= flag but doesn't allow for prune_cats_regex, doesn't correctly
        # ignore subcats and pages that may be seen multiple times.
        for article in page.members(startprefix=start):
            if seen is None:
                yield article
            else:
                pagetitle = article.title()
                if pagetitle not in seen:
                    seen.add(pagetitle)
                    yield article
    else:
        for subcat in yield_subcats(
            page,
            seen,
            filter_cats_regex=filter_cats_regex,
            prune_cats_regex=prune_cats_regex,
            do_this_page=True,
            recurse=True,
            verbose=verbose,
        ):
            for article in subcat.articles(startprefix=start):
                if seen is None:
                    yield article
                else:
                    pagetitle = article.title()
                    if pagetitle not in seen:
                        seen.add(pagetitle)
                        yield article


def raw_cat_articles(
    page: str | Category, seen, start: PagePrefix = None, filter_cats_regex=None, prune_cats_regex=None, recurse=False, verbose=False
):
    if isinstance(page, str):
        if not page.startswith("Category:"):
            page = "Category:" + page
        page = pywikibot.Category(site, page)
    yield from yield_articles(
        page,
        seen,
        start=start,
        filter_cats_regex=filter_cats_regex,
        prune_cats_regex=prune_cats_regex,
        recurse=recurse,
        verbose=verbose,
    )


def cat_articles(
    page: str | Category,
    start: PagePrefix = None,
    end: PagePrefix = None,
    seen: set[str] | None = None,
    filter_cats_regex=None,
    prune_cats_regex=None,
    recurse=False,
    track_seen=False,
    verbose=False,
) -> Generator[tuple[Index, Page], None, None]:
    if seen is None and track_seen:
        seen = set()
    yield from iter_items(
        raw_cat_articles(
            page,
            seen,
            start=start if not isinstance(start, int) else None,
            filter_cats_regex=filter_cats_regex,
            prune_cats_regex=prune_cats_regex,
            recurse=recurse,
            verbose=verbose,
        ),
        start,
        end,
    )


def yield_subcats(
    page, seen, filter_cats_regex=None, prune_cats_regex=None, do_this_page=False, recurse=False, verbose=False
):
    if seen is not None:
        pagetitle = page.title()
        if pagetitle in seen:
            return
        seen.add(pagetitle)
    if not check_cat_filters(page, filter_cats_regex, prune_cats_regex, verbose):
        return
    subcats = page.subcategories()
    if recurse:
        for subcat in subcats:
            for cat in yield_subcats(
                subcat,
                seen,
                filter_cats_regex=filter_cats_regex,
                prune_cats_regex=prune_cats_regex,
                do_this_page=True,
                recurse=True,
                verbose=verbose,
            ):
                yield cat
    else:
        for subcat in subcats:
            if seen is None:
                yield subcat
            else:
                pagetitle = subcat.title()
                if pagetitle not in seen:
                    seen.add(pagetitle)
                    yield subcat
    if do_this_page:
        yield page


def cat_subcats(
    page,
    start: PagePrefix = None,
    end: PagePrefix = None,
    seen=None,
    filter_cats_regex=None,
    prune_cats_regex=None,
    do_this_page=False,
    recurse=False,
    verbose=False,
):
    if seen is None:
        seen = set()
    if isinstance(page, str):
        if not page.startswith("Category:"):
            page = "Category:" + page
        page = pywikibot.Category(site, page)
    pageiter = yield_subcats(
        page,
        seen,
        filter_cats_regex=filter_cats_regex,
        prune_cats_regex=prune_cats_regex,
        do_this_page=do_this_page,
        recurse=recurse,
        verbose=verbose,
    )
    # Recursive support is built into page.subcategories() but it isn't smart enough to skip pages
    # already seen, which can lead to infinite loops, e.g. ku:All topics -> ku:List of topics -> ku:All topics.
    # pageiter = page.subcategories(recurse=recurse) #no start; start = start if not isinstance(start, int) else None)
    for i, current in iter_items(pageiter, start, end):
        yield i, current


def prefix_pages(prefix, start: PagePrefix = None, end: PagePrefix = None, namespace=None, filter_redirects=None):
    pageiter = site.allpages(
        prefix=None if prefix == "-" else prefix,
        namespace=namespace,
        start=start if isinstance(start, str) else None,
        filterredir=filter_redirects,
    )
    for i, current in iter_items(pageiter, start, end):
        yield i, current


def query_special_pages(
    specialpage, start: PagePrefix = None, end: PagePrefix = None, filter_cats_regex=None, prune_cats_regex=None, verbose=False
):
    for i, current in iter_items(site.querypage(specialpage, total=None), start, end):
        if check_cat_filters(current, filter_cats_regex, prune_cats_regex, verbose):
            yield i, current


def query_usercontribs(username, start: PagePrefix = None, end: PagePrefix = None, starttime=None, endtime=None):
    for i, current in iter_items(
        site.usercontribs(user=username, start=starttime, end=endtime),
        start,
        end,
        get_name=lambda item: item["title"],
    ):
        yield i, current


def split_arg(arg: str, canonicalize: Callable[[str], str] | None = None) -> list[str]:
    def process(pagename):
        if canonicalize:
            pagename = canonicalize(pagename)
        return pagename

    return [process(x) for x in re.split(r",(?=[^ ])", arg)]


def _yield_items_from_file(filename, canonicalize=None, preserve_blank_lines=False, no_strip=False) -> Generator[tuple[int, str], None, None]:
    lineno = 0
    for line in open(filename, "r", encoding="utf-8"):
        lineno += 1
        if no_strip:
            line = line.rstrip("\n")
        else:
            line = line.strip()
        if line.startswith("#"):
            continue
        if not line and not preserve_blank_lines:
            continue
        if canonicalize:
            line = canonicalize(line)
        yield lineno, line


def fetch_items_from_file(filename, canonicalize=None, preserve_blank_lines=False, no_strip=False) -> Generator[str, None, None]:
    for _, line in _yield_items_from_file(filename, canonicalize=canonicalize, preserve_blank_lines=preserve_blank_lines, no_strip=no_strip):
        yield line


def iter_items_from_file(
    filename,
    start: PagePrefix = None,
    end: PagePrefix = None,
    canonicalize=None,
    preserve_blank_lines=False,
    no_strip=False,
    skip_ignorable_pages=False,
) -> Generator[tuple[int, str], None, None]:
    file_items = _yield_items_from_file(
        filename,
        canonicalize=canonicalize,
        preserve_blank_lines=preserve_blank_lines,
        no_strip=no_strip,
    )
    for _, (index, line) in iter_items(
        file_items,
        start=start,
        end=end,
        get_name=lambda x: x[1],
        get_index=lambda x: x[0],
        skip_ignorable_pages=skip_ignorable_pages,
    ):
        yield index, line


def get_page_name(page):
    if isinstance(page, str):
        return page
    # FIXME: withNamespace=False was used previously by cat_articles, in a
    # line like this:
    #    elif current.title(withNamespace=False) >= end:
    # Should we add this flag or support an option to add it?
    # return str(page.title(withNamespace=False))
    return page.title()


class ProcessItems:
    def __init__(self, start: PagePrefix = None, end: PagePrefix = None, get_name=get_page_name, skip_ignorable_pages=False):
        self.start = start
        self.end = end
        self.get_name = get_name
        self.skip_ignorable_pages = skip_ignorable_pages
        self.i = 0
        self.t = None
        self.steps = 50
        self.skipsteps = 1000
        self.no_time_output = True

    def should_process(self, item):
        self.i += 1

        if self.start is not None:
            should_skip = False
            if isinstance(self.start, int):
                if self.i < self.start:
                    should_skip = True
            elif self.get_name(item) < self.start:
                should_skip = True
            if should_skip:
                if self.i % self.skipsteps == 0:
                    pywikibot.output("skipping %s" % str(self.i))
                return False

        if self.end is not None:
            if isinstance(self.end, int):
                if self.i > self.end:
                    return None
            elif self.get_name(item) > self.end:
                return None

        if isinstance(self.end, int) and not self.t:
            self.t = datetime.datetime.now()

        if self.skip_ignorable_pages and page_should_be_ignored(self.get_name(item)):
            pywikibot.output(
                "Page %s %s: page has a prefix or suffix indicating it should not be touched, skipping"
                % (self.i, self.get_name(item))
            )
            retval = False
        else:
            retval = self.i

        if self.i % self.steps == 0:
            tdisp = ""

            if isinstance(self.end, int):
                told = self.t
                assert told is not None, "Expected self.t to be set when end is an int"
                self.t = datetime.datetime.now()
                pagesleft = (self.end - self.i) / self.steps
                tfuture = self.t + (self.t - told) * pagesleft
                tdisp = ", est. " + tfuture.strftime("%X")

            pywikibot.output(str(self.i) + "/" + str(self.end) + tdisp)

        return retval


def iter_items[T](
    items: Iterable[T],
    start: PagePrefix = None,
    end: PagePrefix = None,
    get_name=get_page_name,
    get_index=None,
    skip_ignorable_pages=False,
    first_index=1,
) -> Generator[tuple[Index, T], None, None]:
    i = first_index - 1
    t = None
    steps = 50
    skipsteps = 1000
    actual_start = None
    tstart = datetime.datetime.now()

    for current in items:
        i += 1
        if get_index:
            index = get_index(current)
        else:
            index = i

        if start is not None:
            should_skip = False
            if isinstance(start, int):
                if index < start:
                    should_skip = True
            elif get_name(current) < start:
                should_skip = True
            if should_skip:
                if i % skipsteps == 0:
                    pywikibot.output("skipping %s" % str(i))
                continue

        if actual_start is None:
            actual_start = i
        actual_end = None

        if end is not None:
            if isinstance(end, int):
                if index > end:
                    break
            elif get_name(current) > end:
                break

        if isinstance(end, int) and not t:
            t = datetime.datetime.now()

        if skip_ignorable_pages and page_should_be_ignored(get_name(current)):
            pywikibot.output(
                "Page %s %s: page has a prefix or suffix indicating it should not be touched, skipping"
                % (index, get_name(current))
            )
        else:
            yield index, current

        if i % steps == 0:
            tdisp = ""

            if isinstance(end, int):
                t = datetime.datetime.now()
                start_as_int = start if isinstance(start, int) else 1
                actual_end = end - (start_as_int - actual_start)
                # Logically:
                #
                # time_so_far = t - tstart
                # pages_so_far = i - start + 1
                # time_per_page = time_so_far / pages_so_far
                # remaining_pages = end - i
                # remaining_time = time_per_page * remaining_pages
                #
                # We do the same but multiply before dividing, for increased precision and due to the inability
                # to multiply or divide timedeltas by floats. We also use the actual `start` (i.e. the actual
                # index of the first page relative to the pages seen in the input stream, in case get_index() is
                # supplied and e.g. the indices supplied by get_index() are offset significantly compared with
                # the ordering in the input stream), and adjust the supplied `end` value by the difference
                # between the supplied `start` and observed actual first page. This way, for example, if the
                # get_index() indices start at 80000 and `start` = 82000 and `end` = 85000, we will
                # correctly account for there being 3000 pages to do. NOTE: If the indices supplied by get_index()
                # have gaps in them or are completely out of order, our calculations will be incorrect.
                remaining_pages = actual_end - i
                pages_so_far = i - actual_start + 1
                remaining_time = (t - tstart) * remaining_pages / pages_so_far
                seconds_left = remaining_time.seconds
                hours_left_in_day = seconds_left // 3600
                hours_left = remaining_time.days * 24 + hours_left_in_day
                seconds_left_in_hour = seconds_left - 3600 * hours_left_in_day
                minutes_left_in_hour = seconds_left_in_hour // 60
                seconds_left_in_minute = seconds_left_in_hour - 60 * minutes_left_in_hour
                seconds_left_str = "1 second" if seconds_left_in_minute == 1 else "%s seconds" % seconds_left_in_minute
                minutes_left_str = (
                    ""
                    if minutes_left_in_hour == 0
                    else "1 minute" if minutes_left_in_hour == 1 else "%s minutes" % minutes_left_in_hour
                )
                hours_left_str = "" if hours_left == 0 else "1 hour" if hours_left == 1 else "%s hours" % hours_left
                time_left_str = ", ".join(x for x in [hours_left_str, minutes_left_str, seconds_left_str] if x)
                tdisp = ", est. %s left" % time_left_str

            pywikibot.output(str(i) + "/" + str(actual_end) + tdisp)


# Parse the output of group_notes() back into individual notes. If a note is repeated, include that many copies
# in the result.
def parse_grouped_notes(comment):
    # FIXME: We should probably check for balanced parens/brackets/braces and not split semicolons inside them
    comment_parts = comment.split("; ")
    notes = []
    for comment_part in comment_parts:
        m = re.search(r"^(.*) \(([0-9]+)\)$", comment_part)
        if m:
            note, repfactor = m.groups()
            notes.extend([note] * int(repfactor))
        else:
            notes.append(comment_part)
    return notes


def group_notes(notes):
    if isinstance(notes, str):
        return [notes]
    notes_count = {}
    uniq_notes = []
    # Preserve ordering of notes but combine duplicate notes with previous notes,
    # maintaining a count.
    for note in notes:
        if note in notes_count:
            notes_count[note] += 1
        else:
            notes_count[note] = 1
            uniq_notes.append(note)

    def fmt_note(note):
        count = notes_count[note]
        if count == 1:
            return "%s" % note
        else:
            return "%s (%s)" % (note, count)

    notes = [fmt_note(note) for note in uniq_notes]
    return notes


starttime = time.time()


def create_argparser(
    desc, no_beginning_line=False, suppress_start_end=False, no_include_pagefile=False, no_include_stdin=False,
    *, supports_concurrent_edits=False,
):
    if not no_beginning_line:
        msg("Beginning at %s" % time.ctime(starttime))
    parser = argparse.ArgumentParser(description=desc, formatter_class=argparse.RawDescriptionHelpFormatter)
    if not suppress_start_end:
        parser.add_argument("start", help="Starting page index", nargs="?")
        parser.add_argument("end", help="Ending page index", nargs="?")
    parser.add_argument("-s", "--save", action="store_true", help="Save results")
    parser.add_argument("-v", "--verbose", action="store_true", help="More verbose output")
    parser.add_argument("-d", "--diff", action="store_true", help="Show diff of changes")
    if not no_include_pagefile:
        parser.add_argument("--pagefile", help="File listing pages to process.")
        parser.add_argument("--pages", help="List of pages to process, comma-separated.")
        parser.add_argument(
            "--pages-from-find-regex",
            help="Read pages to process (and their indices) from previous find_regex.py output.",
        )
        parser.add_argument(
            "--pages-from-previous-output",
            help="Read pages to process (and their indices) from previous output of the form 'Page ### PAGENAME: '.",
        )
        parser.add_argument("--category-file", help="File listing categories to process.")
        parser.add_argument("--cats", help="List of categories to process, comma-separated.")
        parser.add_argument(
            "--skip-cats", help="List of categories whose pages will not be processed, comma-separated."
        )
        parser.add_argument(
            "--do-subcats",
            action="store_true",
            help="When processing categories, do subcategories instead of pages belong to the category.",
        )
        parser.add_argument(
            "--do-cat-and-subcats",
            action="store_true",
            help="When processing categories, do the category and subcategories instead of pages belong to the category.",
        )
        parser.add_argument(
            "--do-pages-and-subcats",
            action="store_true",
            help="When processing categories, do pages belonging to the category as well as subcategories.",
        )
        parser.add_argument(
            "--do-pages-cat-and-subcats",
            action="store_true",
            help="When processing categories, do pages belonging to the category, the category itself and subcategories.",
        )
        parser.add_argument(
            "--recursive",
            action="store_true",
            help="In conjunction with --cats, recursively process pages in subcategories.",
        )
        parser.add_argument(
            "--no-track-seen",
            action="store_true",
            help="Don't track previously seen articles in order to not visit them again. Use to avoid running out of memory on very large categories.",
        )
        parser.add_argument(
            "--prune-cats",
            help="Regex to use to prune categories when processing subcategories recursively; any categories matching the regex will be skipped along with any of their subcategories (unless reachable in some other manner).",
        )
        parser.add_argument(
            "--filter-cats",
            help="Regex to use to filter categories when processing subcategories recursively; any categories not matching the regex will be skipped along with any of their subcategories (unless reachable in some other manner).",
        )
        parser.add_argument("--refs", help="List of references to process, comma-separated.")
        parser.add_argument(
            "--pages-and-refs", help="List of pages to process, comma-separated, along with references to those pages."
        )
        parser.add_argument(
            "--templates-first",
            help="When processing references, do templates before other pages.",
            action="store_true",
        )
        parser.add_argument("--specials", help="Special pages to do, comma-separated.")
        parser.add_argument(
            "--do-specials-cat-pages",
            action="store_true",
            help="When processing specials pages that are categories, do pages of those categories.",
        )
        parser.add_argument(
            "--do-specials-refs",
            action="store_true",
            help="When processing specials pages, do references to those pages.",
        )
        parser.add_argument("--contribs", help="Names of users whose contributions to iterate over, comma-separated.")
        parser.add_argument("--contribs-start", help="Timestamp to start doing contributions at.")
        parser.add_argument("--contribs-end", help="Timestamp to end doing contributions at.")
        parser.add_argument("--prefix-pages", help="Do pages with these prefixes, comma-separated.", default="-")
        parser.add_argument("--prefix-namespace", help="Namespace of pages to do using --prefix-pages.")
        parser.add_argument(
            "--prefix-redirects-only", help="Restrict --prefix-pages to redirects only.", action="store_true"
        )
        parser.add_argument("--namespaces", help="List of namespace(s) to restrict pages to.")
        parser.add_argument("--ref-namespaces", help="List of namespace(s) to restrict --refs to.")
        parser.add_argument("--filter-pages", help="Regex to use to filter page names.")
        parser.add_argument(
            "--filter-pages-not", help="Regex to use to filter page names; only includes pages not matching this regex."
        )
        parser.add_argument("--skip-pages", help="List of pages to skip, comma-separated.")
        parser.add_argument("--skip-page-file", help="File containing pages to skip.")
        parser.add_argument("--find-regex-output", help="Output as by find_regex.py.", action="store_true")
        parser.add_argument(
            "--no-output", help="In conjunction with --find-regex, don't output processed text.", action="store_true"
        )
        parser.add_argument(
            "--skip-ignorable-pages", help="Skip 'ignorable' pages (talk pages, user pages, etc.).", action="store_true"
        )
        parser.add_argument(
            "--suppress-skipped-messages", help="Suppress 'Skipped, no changes' messages.", action="store_true"
        )
        # Not implemented yet.
        # parser.add_argument("--parallel", help="Do in parallel.", action="store_true")
        # parser.add_argument("--num-workers", help="Number of workers for use with --parallel.", type=int, default=5)
    if not no_include_stdin:
        parser.add_argument("--find-regex", help="Read find_regex.py output from stdin.", action="store_true")
        parser.add_argument(
            "--begin-end", help="Read per-line <begin> ... <end> output from stdin.", action="store_true"
        )
        parser.add_argument("--stdin", help="Read XML dump from stdin.", action="store_true")
        parser.add_argument(
            "--only-lang", help="Only process the section of a page for this language (a canonical language name)."
        )
    if not (no_include_pagefile and no_include_stdin):
        parser.add_argument(
            "--ignore-embedded-page-indices",
            help="When processing output from find_regex.py, begin-end output or other similar output from stdin or '--pages-from-find-regex', ignore associated page indices and increment sequentially.",
            action="store_true",
        )
    parser.add_argument("--preload", type=int, choices=range(1, 501), metavar="N",
                        help="Batch reads from live page sources (read-only, no --jobs)")
    # Some scripts omit the stdin or page-source options; the shared
    # driver's validation still needs their defaults. Page creation remains
    # disabled unless a script explicitly exposes and enables that option.
    parser.set_defaults(
        stdin=False,
        find_regex=False,
        begin_end=False,
        only_lang=None,
        find_regex_output=False,
        prefix_pages="-",
        prefix_namespace=None,
        no_track_seen=False,
        allow_page_creation=False,
    )
    concurrent_edit.add_arguments(
        parser, enabled=bool(supports_concurrent_edits),
        serial_only=supports_concurrent_edits == "serial",
    )
    return parser


def parse_args(args=sys.argv[1:]):
    start = None
    end = None

    if len(args) >= 1:
        start = args[0]
    if len(args) >= 2:
        end = args[1]
    return parse_start_end(start, end)


def parse_start_end(start: PagePrefix, end: PagePrefix):
    if start is not None:
        try:
            start = int(start)
        except ValueError:
            pass
    if end is not None:
        try:
            end = int(end)
        except ValueError:
            pass

    return (start, end)


def args_has_non_default_pages(args):
    return not not (
        args.pages
        or args.pagefile
        or args.pages_from_find_regex
        or args.pages_from_previous_output
        or args.cats
        or args.category_file
        or args.refs
        or args.specials
        or args.contribs
        or args.prefix_namespace
        or args.pages_and_refs
    )


def do_handle_stdin_retval(args, retval, text, prev_comment, pagemsg, output_format):
    new, this_comment, has_changed = handle_process_page_retval(retval, text, pagemsg, args.verbose, args.diff)
    new = new or text
    if has_changed:
        # Join previous and this comment. Either may be None, a list of individual notes, an empty string (equivalent to
        # None), or a non-empty string specifying a single comment.
        if not prev_comment and not this_comment:
            comment = None
        elif not prev_comment:
            comment = this_comment
        elif not this_comment:
            comment = prev_comment
        else:
            if type(prev_comment) is not list:
                prev_comment = [prev_comment]
            if type(this_comment) is not list:
                this_comment = [this_comment]
            comment = prev_comment + this_comment
        if type(comment) is list:
            comment = "; ".join(group_notes(comment))
        pagemsg("Would save with comment = %s" % comment)
    elif prev_comment:
        if type(prev_comment) is list:
            prev_comment = "; ".join(group_notes(prev_comment))
        pagemsg("Skipped, no changes; previous comment = %s" % prev_comment)
    elif output_format in ["find-regex", "begin-end"] and not args.suppress_skipped_messages:
        pagemsg("Skipped, no changes")
    if output_format == "find-regex" and not args.no_output:
        final_newline = ""
        if not new.endswith("\n"):
            final_newline = "\n"
        pagemsg("-------- begin text --------\n%s%s-------- end text --------" % (new, final_newline))
    if output_format == "begin-end" and not args.no_output:
        pagemsg("<begin> %s <end>" % escape_newline(new))


# Process a run of pages, with the set of pages specified in various possible ways, e.g. from --pagefile, --cats,
# --refs, or (if --stdin is given) from a Wiktionary dump or find_regex.py output read from stdin. A typical workflow is
# like this:
#
# parser = blib.create_argparser("DESCRIPTION OF WHAT SCRIPT DOES")
# parser.add_argument("--argument", help="DESCRIPTION OF ARGUMENT.")
# parser.add_argument("--flag", action="store_true", help="DESCRIPTION OF BOOLEAN FLAG.")
# args = parser.parse_args()
# start, end = blib.parse_start_end(args.start, args.end)
#
# blib.do_pagefile_cats_refs(args, start, end, process_text_on_page)


# As shown, `args`, `start` and `end` come from the user. `process` is called to process the page, and is called with
# a single argument of type `ProcessPageParams`, which contains information on the page title, text, etc., and may be
# defined as follows:
#
# def process_text_on_page(p: ProcessPageParams) -> ProcessPageRetval:
#   ...
#
# or often simply as:
#
# def process_text_on_page(p):
#   ...
#
# The return value of `process` should be NEWTEXT, NOTES where NEWTEXT is the new text of the page, and NOTES is either
# a string (the comment to use when saving the page) or a list of strings (which are grouped together using
# blib.group_notes() to form the comment to use when saving the page). To make no change, return None or just use
# `return`.
#
# The pages iterated over will be:
#
# 1. Those from find_regex.py output on stdin if --find-regex is given.
# 2. Those from per-line <begin> ... <end> formatted output on stdin if --begin-end is given.
# 3. Else, those from a Wiktionary dump on stdin if --stdin is given.
# 4. Else, the pages in --pages, --pagefile, --cats, --refs, --specials, --contribs and/or --prefix-pages if any of
#    those arguments are given.
# 5. Else, pages in the category/categories in default_cats[] and/or pages referring to the page(s) specified in
#    default_refs[], if either argument is given.
# 6. Else, an error is thrown.
#
# If `no_fetch_text` is given, and the callback is being called on an actual Wiktionary page (rather than stdin text
# from a Wiktionary dump, --find-regex or --begin-end), this suppresses fetching the page text. This hugely speeds up
# processing if the page text is not needed (e.g. in list_pages.py). In such a case, `p.text` will return an empty
# string.
#
# If `filter_pages` is given, it should be a function of one argument (a page title) that returns True to accept a page.
#
# If `canonicalize_pagename` is given, it should be a function of one argument, which is called on pagenames specified
# on the command line using --pages or read from a file using --pagefile.
#
# If `skip_ignorable_pages` is specified, 'ignorable' pages such as talk pages and user pages will be skipped. This is
# the same as the --skip-ignorable-pages parameter.
#
# If `seen` is specified, it is a set that holds already-seen pages, to track pages across calls to
# `do_pagefile_cats_refs`.
#
# If `process_index` is given, it should be a function of one argument that will process the page index prior to
# displaying messages with that index. The passed-in index will be an integer or string and the return value should be
# the same. This can be used e.g. to create multi-level indices.
def iter_preloaded_pages(items, batch_size, get_title, *, edit_pool=None, templates=False, get_page=None):
    """Yield (original item, fully preloaded Page) in input order.

    Items can carry indices, per-page callbacks or replacement text; the
    producer owns them until the corresponding page is dispatched. Consume
    all API continuation before handing any Page to a worker.
    """
    def pending_items():
        for item in items:
            # Read-only traversal preserves the source Page (including
            # subclasses such as Category); editing still uses a fresh Page.
            page = get_page(item) if get_page is not None else Page(site, get_title(item))
            # Normalize with Page.title(), exactly as the submission path does.
            # In particular, an underscore spelling in a directive file must
            # match the canonical title recorded in the journal.
            if edit_pool is not None and edit_pool.skip_confirmed(page.title()):
                continue
            yield item, page

    pending = pending_items()
    while batch := list(itertools.islice(pending, batch_size)):
        with (edit_pool.preloading(len(batch)) if edit_pool is not None
              else concurrent_edit.timed("preload batch")):
            pages = [page for _, page in batch]
            loaded = {page.title(): page for page in site.preloadpages(
                pages, groupsize=batch_size, templates=templates)}
            for page in pages:
                if page.title() not in loaded:
                    raise RuntimeError("Preload omitted page: %s" % page.title())
        for item, page in batch:
            yield item, loaded[page.title()]
        # Do not retain the previous batch while retrieving the next one.
        del pages, loaded, batch


def do_pagefile_cats_refs(args, *pos, **kwargs):
    concurrent_edit.validate_arguments(args)
    # no_fetch_text is the seventh positional argument after args.
    no_fetch_text = kwargs.get("no_fetch_text") or (len(pos) > 6 and pos[6])
    if args.preload:
        if args.save or args.jobs is not None or args.stdin or args.find_regex or args.begin_end:
            raise ValueError("--preload requires read-only live page sources without --save or --jobs")
        if no_fetch_text:
            raise ValueError("--preload requires fetching page text; omit it for title-only enumeration")
        if args.prefix_pages != "-" and not args.prefix_namespace:
            raise ValueError("--prefix-pages requires --prefix-namespace (e.g. 0 for mainspace)")
    if args.jobs is None:
        if args.preload:
            from pywikibot.comms import http
            with concurrent_edit.serial_preload_timings(http, errmsg):
                return _do_pagefile_cats_refs(args, *pos, **kwargs)
        return _do_pagefile_cats_refs(args, *pos, **kwargs)
    if args.stdin or args.find_regex or args.begin_end or args.find_regex_output:
        raise ValueError("Concurrent mode supports live page sources only")
    if args.no_track_seen:
        raise ValueError("Concurrent editing requires tracking seen pages")
    if no_fetch_text:
        raise ValueError("Concurrent editing requires fetching the full base revision")
    with concurrent_edit.editing(args, site, errmsg) as pool:
        _do_pagefile_cats_refs(args, *pos, **kwargs, edit_pool=pool)
    elapsed_time()


def _do_pagefile_cats_refs(
    args,
    start,
    end,
    process: ProcessTextOnPageCallback,
    default_pages=[],
    default_cats=[],
    default_refs=[],
    no_fetch_text=False,
    filter_pages=None,
    ref_namespaces=None,
    templates_first=False,
    canonicalize_pagename=None,
    skip_ignorable_pages=False,
    seen=None,
    process_index=lambda x: x,
    edit_pool=None,
):
    args_namespaces = args.namespaces and args.namespaces.split(",") or []
    args_namespaces = [0 if x == "-" else int(x) if re.search("^[0-9]+$", x) else x for x in args_namespaces]
    args_ref_namespaces = args.ref_namespaces and args.ref_namespaces.split(",")
    args_filter_pages = args.filter_pages
    args_filter_pages_not = args.filter_pages_not
    templates_first = templates_first or args.templates_first
    # FIXME: Is it correct to use canonicalize_pagename here?
    pages_to_skip = set(split_arg(args.skip_pages, canonicalize=canonicalize_pagename)) if args.skip_pages else set()
    if args.skip_page_file:
        pages_to_skip |= set(fetch_items_from_file(args.skip_page_file, canonicalize=canonicalize_pagename))
    cat_pages_to_skip = set()
    if args.skip_cats:
        skip_cats = split_arg(args.skip_cats)
        for cat in skip_cats:
            errmsgn("Fetching pages in category '%s'..." % cat)
            cat_pages_to_skip |= set(page.title() for page in raw_cat_articles(cat, seen=None))
            errmsg(" done.")
    if seen is None:
        seen = set() if not args.no_track_seen else None

    def page_should_be_filtered_out(pagetitle, errandpagemsg):
        if pagetitle in pages_to_skip or pagetitle in cat_pages_to_skip:
            return True
        if filter_pages or args_filter_pages or args_filter_pages_not:
            if filter_pages and not filter_pages(pagetitle):
                return True
            if args_filter_pages and not re.search(args_filter_pages, pagetitle):
                return True
            if args_filter_pages_not and re.search(args_filter_pages_not, pagetitle):
                return True
        if (skip_ignorable_pages or args.skip_ignorable_pages) and page_should_be_ignored(pagetitle):
            return True
        if args_namespaces:
            namespace = try_repeatedly(
                lambda: Page(site, pagetitle).namespace(), errandpagemsg, "find namespace of page"
            )
            if namespace is None:
                return True
            for allowed_namespace in args_namespaces:
                if type(allowed_namespace) is int:
                    if namespace.id == allowed_namespace:
                        return False
                else:
                    # Pylance isn't smart enough to infer this from the earlier parsing of args_namespaces
                    assert type(allowed_namespace) is str
                    coloned_allowed_namespace = [allowed_namespace + ":", ":" + allowed_namespace + ":"]
                    if (
                        namespace.canonical_prefix() in coloned_allowed_namespace
                        or namespace.custom_prefix() in coloned_allowed_namespace
                    ):
                        return False
            return True
        return False

    def find_lang_section_for_only_lang(text, lang, pagemsg):
        secs = split_text_into_sections(text, pagemsg)
        sections = secs.sections
        sections_by_lang = secs.sections_by_lang

        if lang not in sections_by_lang:
            # Too noisy.
            # pagemsg("WARNING: Can't find %s section, skipping" % lang)
            return None
        else:
            j = sections_by_lang[lang]

        secbody, sectail = split_trailing_separator(sections[j])

        return sections, j, secbody, sectail

    def do_process_text_on_page(
        index: Index, pagetitle: str, text: str, page: Page | None, prev_comment: ChangelogComment | None,
        pagemsg: PagemsgCallback, concurrent_page_exists: bool | None = None, *, already_filtered=False,
    ) -> ProcessPageRetval:
        def errandpagemsg(txt: str) -> None:
            errandmsg("Page %s %s: %s" % (index, pagetitle, txt))

        def call_process(text_to_call: str) -> ProcessPageRetval:
            p = ProcessPageParams(args, index, pagetitle, text_to_call, page=page, prev_comment=prev_comment)
            p.concurrent_page_exists = concurrent_page_exists
            return process(p)

        if not already_filtered and page_should_be_filtered_out(pagetitle, errandpagemsg):
            return None
        if args.only_lang:
            retval = find_lang_section_for_only_lang(text, args.only_lang, pagemsg)
            if retval is None:
                return None
            sections, j, secbody, sectail = retval
            retval = call_process(secbody)
            if retval is None:
                return None
            newsecbody, comment = retval
            if newsecbody is None:
                return None
            sections[j] = newsecbody + sectail
            return "".join(sections), comment
        else:
            return call_process(text)

    # Process a page read from Wiktionary using Pywikibot (as opposed to a page read from stdin, either from find_regex
    # output, begin-end output or from a dump file). `no_check_seen` means to not check the `seen` set to see whether a
    # page has already been seen. This is set when iterating over categories because the code to do this adds to the
    # `seen` set itself (necessary because it can recursively process subcategories) so if we check the `seen` set we'll
    # never process any pages.
    def process_pywikibot_page(index, page, no_check_seen=False):
        index = process_index(index)
        pagetitle = page.title()
        if not no_check_seen and seen is not None:
            if pagetitle in seen:
                return
            seen.add(pagetitle)

        def errandpagemsg(txt):
            errandmsg("Page %s %s: %s" % (index, pagetitle, txt))

        if page_should_be_filtered_out(pagetitle, errandpagemsg):
            return

        if preload_size:
            # Skip confirmed saves before filling the local batch, so even
            # sparse unfinished pages are packed into full preload requests.
            if edit_pool is not None and edit_pool.skip_confirmed(pagetitle):
                return
            # With --no-track-seen, repeated read-only pages must not share
            # one mutable Page object from preloadpages' title deduplication.
            if read_preload and pagetitle in pending_titles:
                flush_preload()
            pending_preload.append((index, page if read_preload else pagetitle))
            if read_preload:
                pending_titles.add(pagetitle)
            if len(pending_preload) >= preload_size:
                flush_preload()
        else:
            dispatch_page(index, page)

    edit_preload = args.edit_preload
    read_preload = args.preload
    preload_size = edit_preload or read_preload
    pending_preload = []
    pending_titles = set()

    def flush_preload():
        if not pending_preload:
            return
        batch = pending_preload[:]
        pending_preload.clear()
        pending_titles.clear()
        for (index, _), page in iter_preloaded_pages(
            batch, preload_size, lambda item: item[1].title() if read_preload else item[1],
            edit_pool=edit_pool, templates=bool(edit_preload and args.save),
            get_page=(lambda item: item[1]) if read_preload else None,
        ):
            dispatch_page(index, page, preloaded=True)

    def ordered_references(*pos, **kwargs):
        if edit_pool is None or not kwargs.get("templates_first"):
            yield from references(*pos, **kwargs)
            return

        def barrier():
            flush_preload()
            edit_pool.drain()

        # A previous source may have left pending edits. Finish them before
        # enumerating a new template-first reference source.
        barrier()
        yield from references(*pos, **kwargs, after_template_refs=barrier)
        # Preserve the sequential ordering between separate reference sources.
        barrier()

    def dispatch_page(index, page, preloaded=False):
        pagetitle = page.title()

        def pagemsg(txt):
            msg("Page %s %s: %s" % (index, pagetitle, txt))

        def errandpagemsg(txt):
            errandmsg("Page %s %s: %s" % (index, pagetitle, txt))

        def do_process_page(p: ProcessPageParams) -> ProcessPageRetval:
            pagetext = p.text if edit_pool is not None or preloaded else (safe_page_text(p.page, p.errandmsg) if not no_fetch_text else "")
            return do_process_text_on_page(p.index, p.title, pagetext, p.page, None, p.msg,
                                           concurrent_page_exists=p.concurrent_page_exists,
                                           already_filtered=edit_pool is not None or preloaded)

        if args.find_regex_output:
            # We are reading from Wiktionary but asked to output in find_regex format.
            with concurrent_edit.timed("read"):
                pagetext = safe_page_text(page, errandpagemsg) if not no_fetch_text else ""
            with concurrent_edit.timed("process"):
                retval = do_process_page(ProcessPageParams(args, index, pagetitle, pagetext, page=page))
                do_handle_stdin_retval(args, retval, pagetext, None, pagemsg, output_format="find-regex")
        else:
            if edit_pool is not None:
                submit_concurrent_edit(edit_pool, args, index, pagetitle, do_process_page,
                                       preloaded=page if preloaded else None)
            else:
                do_edit(args, index, page, do_process_page, no_fetch_text=no_fetch_text,
                        assign_dry_run_text=not preloaded)

    if args.stdin or args.find_regex or args.begin_end:
        pages_to_filter = None
        if args.pages:
            pages_to_filter = set(split_arg(args.pages, canonicalize=canonicalize_pagename))
        if args.pagefile:
            new_pages_to_filter = set(fetch_items_from_file(args.pagefile, canonicalize=canonicalize_pagename))
            if pages_to_filter is None:
                pages_to_filter = new_pages_to_filter
            else:
                pages_to_filter |= new_pages_to_filter

        def do_process_stdin_text_on_page(index, pagetitle, text, prev_comment):
            index = process_index(index)
            if pages_to_filter is not None and pagetitle not in pages_to_filter:
                return None

            def errandpagemsg(txt):
                errandmsg("Page %s %s: %s" % (index, pagetitle, txt))

            if page_should_be_filtered_out(pagetitle, errandpagemsg):
                return None
            else:

                def pagemsg(txt):
                    msg("Page %s %s: %s" % (index, pagetitle, txt))

                return do_process_text_on_page(index, pagetitle, text, None, prev_comment, pagemsg)

        if args.find_regex:
            index_pagetitle_text_comment = yield_text_from_find_regex(sys.stdin, args.verbose)
            for index, (_, pagetitle, text, prev_comment) in iter_items(
                index_pagetitle_text_comment,
                start,
                end,
                get_name=lambda x: x[1],
                get_index=None if args.ignore_embedded_page_indices else lambda x: x[0],
            ):
                retval = do_process_stdin_text_on_page(index, pagetitle, text, prev_comment)

                def pagemsg(txt):
                    msg("Page %s %s: %s" % (process_index(index), pagetitle, txt))

                if prev_comment:
                    prev_comment = parse_grouped_notes(prev_comment)
                do_handle_stdin_retval(args, retval, text, prev_comment, pagemsg, output_format="find-regex")
        elif args.begin_end:
            index_pagetitle_text = yield_text_from_begin_end(sys.stdin, args.verbose)
            for index, (_, pagetitle, text) in iter_items(
                index_pagetitle_text,
                start,
                end,
                get_name=lambda x: x[1],
                get_index=None if args.ignore_embedded_page_indices else lambda x: x[0],
            ):
                retval = do_process_stdin_text_on_page(index, pagetitle, text, None)

                def pagemsg(txt):
                    msg("Page %s %s: %s" % (process_index(index), pagetitle, txt))

                do_handle_stdin_retval(args, retval, text, None, pagemsg, output_format="begin-end")
        else:
            def do_process_stdin_dump_text_on_page(index, pagetitle, text):
                retval = do_process_stdin_text_on_page(index, pagetitle, text, None)

                def pagemsg(txt):
                    msg("Page %s %s: %s" % (process_index(index), pagetitle, txt))

                do_handle_stdin_retval(args, retval, text, None, pagemsg, output_format=None)

            parse_dump(sys.stdin, do_process_stdin_dump_text_on_page, start, end)

    elif args_has_non_default_pages(args):
        args_filter_cats = args.filter_cats
        args_prune_cats = args.prune_cats
        if args.pages:
            pages = split_arg(args.pages, canonicalize=canonicalize_pagename)
            for index, pagetitle in iter_items(pages, start, end):
                process_pywikibot_page(index, Page(site, pagetitle))
        if args.pagefile:
            for index, pagetitle in iter_items_from_file(args.pagefile, start, end, canonicalize=canonicalize_pagename):
                process_pywikibot_page(index, Page(site, pagetitle))
        if args.pages_from_find_regex:
            index_pagetitle_text_comment = yield_text_from_find_regex(
                open(args.pages_from_find_regex, "r", encoding="utf-8"), args.verbose
            )
            for index, (_, pagetitle, _, _) in iter_items(
                index_pagetitle_text_comment,
                start,
                end,
                get_name=lambda x: x[1],
                get_index=None if args.ignore_embedded_page_indices else lambda x: x[0],
            ):
                process_pywikibot_page(index, Page(site, pagetitle))
        if args.pages_from_previous_output:
            index_pagetitle = yield_pages_from_previous_output(
                open(args.pages_from_previous_output, "r", encoding="utf-8"), args.verbose
            )
            for index, (_, pagetitle) in iter_items(
                index_pagetitle,
                start,
                end,
                get_name=lambda x: x[1],
                get_index=None if args.ignore_embedded_page_indices else lambda x: x[0],
            ):
                process_pywikibot_page(index, Page(site, pagetitle))
        if args.cats or args.category_file:

            def do_cat(cat):
                def do_subcats(this_page):
                    for index, subcat in cat_subcats(
                        cat,
                        start,
                        end,
                        seen=seen,
                        filter_cats_regex=args_filter_cats,
                        prune_cats_regex=args_prune_cats,
                        do_this_page=this_page,
                        recurse=args.recursive,
                        verbose=args.verbose,
                    ):
                        process_pywikibot_page(index, subcat, no_check_seen=True)
                def do_pages():
                    for index, page in cat_articles(
                        cat,
                        start,
                        end,
                        seen=seen,
                        filter_cats_regex=args_filter_cats,
                        prune_cats_regex=args_prune_cats,
                        recurse=args.recursive,
                        track_seen=not args.no_track_seen,
                        verbose=args.verbose,
                    ):
                        process_pywikibot_page(index, page, no_check_seen=True)
                if args.do_pages_cat_and_subcats:
                    do_pages()
                    do_subcats(True)
                elif args.do_pages_and_subcats:
                    do_pages()
                    do_subcats(False)
                elif args.do_cat_and_subcats:
                    do_subcats(True)
                elif args.do_subcats:
                    do_subcats(False)
                else:
                    do_pages()

            if args.cats:
                for cat in split_arg(args.cats):
                    do_cat(cat)
            if args.category_file:
                for cat_file in split_arg(args.category_file):
                    for _, cat in iter_items_from_file(cat_file):
                        do_cat(cat)
        if args.refs:
            for ref in split_arg(args.refs):
                # We don't use ref_namespaces here because the user might not want it.
                for index, page in ordered_references(
                    ref, start, end, namespaces=args_ref_namespaces, templates_first=templates_first
                ):
                    process_pywikibot_page(index, page)
        if args.pages_and_refs:
            for page_and_ref in split_arg(args.pages_and_refs):
                # We don't use ref_namespaces here because the user might not want it.
                for index, page in ordered_references(
                    page_and_ref,
                    start,
                    end,
                    namespaces=args_ref_namespaces,
                    templates_first=templates_first,
                    include_page=True,
                ):
                    process_pywikibot_page(index, page)
        if args.specials:
            for special in split_arg(args.specials):
                for index, page in query_special_pages(
                    special,
                    start,
                    end,
                    filter_cats_regex=args_filter_cats,
                    prune_cats_regex=args_prune_cats,
                    verbose=args.verbose,
                ):
                    title = page.title()
                    if args.do_specials_cat_pages and title.startswith("Category:"):
                        for index2, subcat in cat_articles(
                            re.sub("^Category:", "", title),
                            seen=seen,
                            filter_cats_regex=args_filter_cats,
                            prune_cats_regex=args_prune_cats,
                            recurse=args.recursive,
                            verbose=args.verbose,
                        ):
                            process_pywikibot_page(index2, subcat, no_check_seen=True)
                    if args.do_specials_refs:
                        # We don't use ref_namespaces here because the user might not want it.
                        for index2, page2 in ordered_references(
                            title, namespaces=args_ref_namespaces, templates_first=templates_first
                        ):
                            process_pywikibot_page(index2, page2)
                    if not args.do_specials_cat_pages and not args.do_specials_refs:
                        process_pywikibot_page(index, page)
        if args.contribs:
            for contrib in split_arg(args.contribs):
                for index, page in query_usercontribs(
                    contrib, start, end, starttime=args.contribs_start, endtime=args.contribs_end
                ):
                    process_pywikibot_page(index, Page(site, page["title"]))
        if args.prefix_namespace:
            for prefix in split_arg(args.prefix_pages):
                namespace = args.prefix_namespace
                for index, page in prefix_pages(
                    prefix, start, end, namespace, filter_redirects=True if args.prefix_redirects_only else None
                ):
                    process_pywikibot_page(index, page)

    elif args_namespaces:
        for namespace in args_namespaces:
            for index, page in prefix_pages(
                None, start, end, namespace, filter_redirects=True if args.prefix_redirects_only else None
            ):
                process_pywikibot_page(index, page)

    else:
        if not default_pages and not default_cats and not default_refs:
            raise ValueError(
                "One of --pages, --pagefile, --cats, --refs, --specials, --contribs or --prefix-pages should be specified"
            )
        for index, pagetitle in iter_items(default_pages, start, end):
            process_pywikibot_page(index, Page(site, pagetitle))
        for cat in default_cats:
            for index, page in cat_articles(
                cat,
                start,
                end,
                seen=seen,
                filter_cats_regex=args.filter_cats,
                prune_cats_regex=args.prune_cats,
                recurse=args.recursive,
                track_seen=not args.no_track_seen,
                verbose=args.verbose,
            ):
                process_pywikibot_page(index, page, no_check_seen=True)
        for ref in default_refs:
            for index, page in ordered_references(ref, start, end, namespaces=ref_namespaces, templates_first=templates_first):
                process_pywikibot_page(index, page)

    flush_preload()
    if edit_pool is None:
        elapsed_time()


def elapsed_time():
    endtime = time.time()
    elapsed = endtime - starttime
    hours = int(elapsed // 3600)
    hoursecs = elapsed % 3600
    mins = int(hoursecs / 60)
    secs = hoursecs % 60
    if hours:
        msg("Elapsed time: %s hours %s mins %0.2f secs" % (hours, mins, secs))
    else:
        msg("Elapsed time: %s mins %0.2f secs" % (mins, secs))
    msg("Ending at %s" % time.ctime(endtime))


retryable_http_error_codes = {
    # Core retryable errors per Google AI
    408, # request timeout
    429, # too many requests
    502, # bad gateway
    503, # service unavailable
    504, # gateway timeout
    # "Nonstandard or conditional retryable errors" per Google AI
    500, # internal server error
    401, # unauthorized (??? Google says: Typically, you should never retry a 4xx error because they imply client
         #   errors. However, modern client interceptors frequently treat a 401 as retryable only after fetching a
         #   fresh OAuth access token.)
    449, # retry with
}

def try_repeatedly[T](
    fun: Callable[[], T],
    errandpagemsg: PagemsgCallback,
    operation: str = "save",
    max_tries: int = 2,
    sleep_time: int = 5,
) -> T | None:
    num_tries = 0

    def log_exception(txt, e, skipping=False):
        txt = "WARNING: %s when trying to %s%s: %s" % (txt, operation, ", skipping" if skipping else "", str(e))
        errandpagemsg(txt)
        traceback.print_exc(file=concurrent_edit.output(sys.stdout))

    while True:
        try:
            return fun()
        except KeyboardInterrupt as e:
            raise
        except pywikibot.exceptions.InvalidTitleError as e:
            log_exception("Invalid title", e, skipping=True)
            return None
        except pywikibot.exceptions.TitleblacklistError as e:
            log_exception("Title is blacklisted", e, skipping=True)
            return None
        except (
            pywikibot.exceptions.LockedPageError,
            pywikibot.exceptions.NoUsernameError,
            pywikibot.exceptions.UnsupportedPageError,
        ) as e:
            log_exception("Page is protected", e, skipping=True)
            return None
        except pywikibot.exceptions.AbuseFilterDisallowedError as e:
            log_exception("Abuse filter: Disallowed", e, skipping=True)
            return None
        except urllib.error.HTTPError as e:
            if e.code not in retryable_http_error_codes:
                log_exception("Non-retryable HTTP error", e, skipping=False)
                raise
        # Instead, retry, which will save the page.
        # except pywikibot.exceptions.PageSaveRelatedError as e:
        #  log_exception("Unable to save (abuse filter?)", e, skipping=True)
        except Exception as e:
            if "invalidtitle" in str(e):
                log_exception("Invalid title", e, skipping=True)
                return None
            if "title-blacklist-forbidden" in str(e):
                log_exception("Title is blacklisted", e, skipping=True)
                return None
            if "abusefilter-disallowed" in str(e):
                log_exception("Abuse filter: Disallowed", e, skipping=True)
                return None
            if "abusefilter-warning" in str(e):
                log_exception("Abuse filter warning: Disallowed", e, skipping=True)
                return None
            if "customjsprotected" in str(e):
                log_exception("Protected JavaScript page: Disallowed", e, skipping=True)
                return None
            if "protectednamespace-interface" in str(e):
                log_exception("Protected namespace interface: Disallowed", e, skipping=True)
                return None
            if "no-direct-editing" in str(e):
                log_exception("Direct editing via API is not supported for this content model", e, skipping=True)
                return None
            # except (pywikibot.exceptions.Error, Exception) as e:
            log_exception("Error", e)
            num_tries += 1
            if num_tries >= max_tries:
                errandpagemsg("WARNING: Can't %s!!!!!!!" % operation)
                raise
            errandpagemsg("Sleeping for %s seconds" % sleep_time)
            time.sleep(sleep_time)
            # if sleep_time >= 40:
            #  sleep_time += 40
            # else:
            #  sleep_time *= 2


def safe_page_text_or_none(page, errandpagemsg) -> str | None:
    return try_repeatedly(lambda: page.text, errandpagemsg, "fetch page text")


def safe_page_text(page, errandpagemsg) -> str:
    return safe_page_text_or_none(page, errandpagemsg) or ""


def safe_page_exists(page, errandpagemsg) -> bool:
    return try_repeatedly(lambda: page.exists(), errandpagemsg, "determine if page exists") or False


def safe_page_save(page, comment, errandpagemsg) -> bool:
    def do_save():
        page.save(summary=comment)
        return True

    return try_repeatedly(do_save, errandpagemsg, "save page") or False


def safe_page_purge(page, errandpagemsg) -> bool:
    def do_purge():
        page.purge(forcelinkupdate=True)
        return True

    return try_repeatedly(do_purge, errandpagemsg, "purge page") or False


def safe_page_title(page, errandpagemsg) -> str | None:
    try:
        return page.title()
    except Exception as e:
        errandpagemsg("Unable to fetch title: %s: %s" % (type(e).__name__, e))
        return None


class ParseException(Exception):
    pass


# Parse a string containing matched instances of parens, brackets or the like. Return a list of strings, alternating
# between textual runs not containing the open/close characters and runs beginning and ending with the open/close
# characters. For example,
#
# parse_balanced_segment_run("foo(x(1)), bar(2)", "(", ")") = ["foo", "(x(1))", ", bar", "(2)", ""]
def parse_balanced_segment_run(segment_run, op, cl):
    break_on_op_cl = re.split("([\\" + op + "\\" + cl + "])", segment_run)
    text_and_specs = []
    level = 0
    seg_group = []
    for i, seg in enumerate(break_on_op_cl):
        if i % 2 == 1:
            if seg == op:
                seg_group.append(seg)
                level += 1
            else:
                assert seg == cl
                seg_group.append(seg)
                level -= 1
                if level < 0:
                    raise ParseException("Unmatched " + cl + " sign: '" + segment_run + "'")
                elif level == 0:
                    text_and_specs.append("".join(seg_group))
                    seg_group = []
        elif level > 0:
            seg_group.append(seg)
        else:
            text_and_specs.append(seg)
    if level > 0:
        raise ParseException("Unmatched " + op + " sign: '" + segment_run + "'")
    return text_and_specs


# Like parse_balanced_segment_run() but accepts multiple sets of delimiters, and individual delimiters are specified
# via regexes. For example,
#
# parse_multi_delimiter_balanced_segment_run("foo[bar(baz[bat])], quux<glorp>", [(r"\[", r"\]"), (r"\(", r"\)"), ("<", ">")]) =
#   ["foo", "[bar(baz[bat])]", ", quux", "<glorp>", ""]
def parse_multi_delimiter_balanced_segment_run(segment_run: str, delimiter_pairs: list[tuple[str, str]]) -> list[str]:
    open_to_close_map = {}
    open_close_items = []
    open_items = []
    for open, close in delimiter_pairs:
        open_to_close_map[open] = close
        open_close_items.append(open)
        open_close_items.append(close)
        open_items.append(open)
    open_close_pattern = "(" + "|".join(open_close_items) + ")"
    open_pattern = "(" + "|".join(open_items) + ")"
    break_on_open_close = re.split(open_close_pattern, segment_run)
    text_and_specs = []
    level = 0
    seg_group = []
    open_at_level_zero = None
    for i, seg in enumerate(break_on_open_close):
        if i % 2 == 1:
            seg_group.append(seg)
            if level == 0:
                if not re.search(open_pattern, seg):
                    raise ParseException("Unmatched close sign " + seg + ": '" + segment_run + "'")
                assert open_at_level_zero is None
                for open, close in delimiter_pairs:
                    if re.search(open, seg):
                        open_at_level_zero = open
                        break
                else:  # no break
                    raise RuntimeError("Internal error: Segment %s didn't match any open regex" % seg)
                level += 1
                continue
            # open_at_level_zero is not None at this point (level > 0) because we must have set it to an open
            # delimiter regex when we were at level 0, and only set it back to None at level == 0 again.
            assert open_at_level_zero is not None
            if re.search(open_at_level_zero, seg):
                level += 1
            elif re.search(open_to_close_map[open_at_level_zero], seg):
                level -= 1
                assert level >= 0
                if level == 0:
                    text_and_specs.append("".join(seg_group))
                    seg_group = []
                    open_at_level_zero = None
        elif level > 0:
            seg_group.append(seg)
        else:
            text_and_specs.append(seg)
    if level > 0:
        # See comment above about this assert.
        assert open_at_level_zero is not None
        raise ParseException("Unmatched open sign " + open_at_level_zero + ": '" + segment_run + "'")
    return text_and_specs


# Split a list of alternating textual runs of the format returned by `parse_balanced_segment_run` on `splitchar`. This
# only splits the odd-numbered textual runs (the portions between the balanced open/close characters).  The return value
# is a list of lists, where each list contains an odd number of elements, where the even-numbered elements of the sublists
# are the original balanced textual run portions. For example, if we do
#
# parse_balanced_segment_run("foo<M.proper noun> bar<F>", "<", ">") =
#  ["foo", "<M.proper noun>", " bar", "<F>", ""]
#
# then
#
# split_alternating_runs(["foo", "<M.proper noun>", " bar", "<F>", ""], " ") =
#  [["foo", "<M.proper noun>", ""], ["bar", "<F>", ""]]
#
# Note that we did not touch the text "<M.proper noun>" even though it contains a space in it, because it is an
# even-numbered element of the input list. This is intentional and allows for embedded separators inside of
# brackets/parens/etc. Note also that the inner lists in the return value are of the same form as the input list (i.e.
# they consist of alternating textual runs where the even-numbered segments are balanced runs), and can in turn be passed
# to split_alternating_runs().
#
# If `preserve_splitchar` is passed in, the split character is included in the output, as follows:
#
# split_alternating_runs(["foo", "<M.proper noun>", " bar", "<F>", ""], " ", true) =
#  [["foo", "<M.proper noun>", ""], [" "], ["bar", "<F>", ""]]
#
# Consider what happens if the original string has multiple spaces between brackets, and multiple sets of brackets
# without spaces between them.
#
# parse_balanced_segment_run("foo[dated][low colloquial] baz-bat quux xyzzy[archaic]", "[", "]") =
#  ["foo", "[dated]", "", "[low colloquial]", " baz-bat quux xyzzy", "[archaic]", ""]
#
# then
#
# split_alternating_runs(["foo", "[dated]", "", "[low colloquial]", " baz-bat quux xyzzy", "[archaic]", ""], "[ %-]") =
#  [["foo", "[dated]", "", "[low colloquial]", ""], ["baz"], ["bat"], ["quux"], ["xyzzy", "[archaic]", ""]]
#
# If `preserve_splitchar` is passed in, the split character is included in the output,
# as follows:
#
# split_alternating_runs(["foo", "[dated]", "", "[low colloquial]", " baz bat quux xyzzy", "[archaic]", ""], "[ %-]", true) =
#  [["foo", "[dated]", "", "[low colloquial]", ""], [" "], ["baz"], ["-"], ["bat"], [" "], ["quux"], [" "], ["xyzzy", "[archaic]", ""]]
#
# As can be seen, the even-numbered elements in the outer list are one-element lists consisting of the separator text.
def split_alternating_runs(segment_runs, splitchar, preserve_splitchar=False):
    grouped_runs = []
    run = []
    for i, seg in enumerate(segment_runs):
        if i % 2 == 1:
            run.append(seg)
        else:
            parts = preserve_splitchar and re.split("(" + splitchar + ")", seg) or re.split(splitchar, seg)
            run.append(parts[0])
            for j in range(1, len(parts)):
                grouped_runs.append(run)
                run = [parts[j]]
    if run:
        grouped_runs.append(run)
    return grouped_runs


# Apply an arbitrary function `frob` to the "raw-text" segments in a split run set (the output of
# split_alternating_runs()). We leave alone stuff within balanced delimiters (footnotes, inflection specs and the
# like), as well as splitchars themselves if present. `preserve_splitchar` indicates whether splitchars are present
# in the split run set. `frob` is a function of one argument (the string to frob) and should return one argument (the
# frobbed string). We operate by only frobbing even-numbered segments, and only in even-numbered runs if
# preserve_splitchar is given.
def frob_raw_text_alternating_runs(split_run_set, frob, preserve_splitchar=False):
    for i, run in enumerate(split_run_set):
        if not preserve_splitchar or i % 2 == 0:
            for j, segment in enumerate(run):
                if j % 2 == 0:
                    run[j] = frob(segment)


# Like split_alternating_runs() but applies an arbitrary function `frob` to "raw-text" segments in the result (i.e.
# not stuff within balanced delimiters such as footnotes and inflection specs, and not splitchars if present). `frob`
# is a function of one argument (the string to frob) and should return one argument (the frobbed string).
def split_alternating_runs_and_frob_raw_text(run, splitchar, frob, preserve_splitchar=False):
    split_runs = split_alternating_runs(run, splitchar, preserve_splitchar)
    frob_raw_text_alternating_runs(split_runs, frob, preserve_splitchar)
    return split_runs


def strip_spaces(text):
    return re.sub(r"^\s*(.*?)\s*$", r"\1", text)


# Like `split_alternating_runs()` but strips spaces from both ends of the even-numbered elements (only in even-numbered
# runs if `preserve_splitchar` is given). Effectively we leave alone the footnotes and splitchars themselves, but
# otherwise strip extraneous spaces. Spaces in the middle of an element are also left alone.
def split_alternating_runs_and_strip_spaces(segment_runs, splitchar, preserve_splitchar=False):
    return split_alternating_runs_and_frob_raw_text(segment_runs, splitchar, strip_spaces, preserve_splitchar)


@dataclass
class ProcessTemplateLinkParams:
    # A structure describing the index, title and raw text of the page of hte page containing the template being
    # processed, along with functions like msg() and errandmsg().
    p: ProcessPageParams
    # The result of calling `parse_text()` on the text of the page containing the template being processed (an
    # mwparserfromhell structure).
    parsed: Wikicode
    # The template being processed (an mwparserfromhell structure).
    t: Template
    # The Unicode string of the original form of the template (before any mods were made to it).
    origt: str
    # The language of the value being considered.
    tlang: str
    # The parameters of the value being processed (its foreign-script value and corresponding Latin translit). This is
    # a tuple where the first element of the tuple is a string specifying the type of parameter combination being
    # processed, and the remaining elements specify the parameters being processed and depend on the value of the first
    # element. The exact format is documented below in the comment above the doparam() function inside of the
    # do_process_one_page_links() function inside of process_one_page_links().
    param: ProcessParamValues
    # The parameter holding the language of the value being considered, or None for a language-specific template.
    langparam: str | None
    # Any additional parameters that the caller wants to pass to the processing function. This is not used by the
    # processing code itself, but can be used to pass additional information from the caller to the processing code.
    addl_params: dict[str, Any] = field(default_factory=dict)


@dataclass
class SimpleProcessTemplateLinkParams:
    # The full ProcessTemplateLinkParams structure describing the page, template and param on the template being
    # processed.
    full: ProcessTemplateLinkParams
    # The original version of the foreign parameter value.
    orig_foreign: str
    # The new version of the foreign parameter value. If changed upon return from the process() callback, the
    # parameter will be changed appropriately.
    foreign: str
    # The original version of the Latin parameter value.
    orig_latin: str
    # The new version of the Latin parameter value. If changed upon return from the process() callback, the
    # parameter will be changed appropriately.
    latin: str
    # The changelog comment (string or list of strings) for the change. If left unchanged, and either `foreign` or
    # `latin` have been changed from their original values, a changelog summary will be auto-generated.
    changelog: ChangelogComment | None = None


type InlineModifierValue = str | ParamWithInlineModifier

class ParamWithInlineModifier:
    """Represents a parameter with inline modifiers, such as "foo<mod1:val1><mod2:val2>". Modifiers are allowed to
    occur multiple times in some circumstances (specifically, when `allow_multiple` is True in `get_modifier` or
    when a list is passed to `set_modifier`). `mainval` is the value before the modifiers (e.g. "foo" in the example
    just given). `modifiers` is a list of (modifier, value) pairs representing the modifiers (e.g.
    [("mod1", "val1"), ("mod2", "val2")] in the example just given). `preceding_whitespace` and `following_whitespace`
    are any whitespace before or after the main value and modifiers, which we preserve when reconstructing the
    parameter with `reconstruct_param()`.

    Use parse_inline_modifier() to parse a string into a ParamWithInlineModifier.
    """

    def __init__(
        self,
        mainval: str,
        modifiers: list[tuple[str, InlineModifierValue]],
        preceding_whitespace: str = "",
        following_whitespace: str = "",
        build_modifier: Callable[[str, str], str] | None = None,
    ):
        self.mainval = mainval
        self.modifiers = modifiers
        self.preceding_whitespace = preceding_whitespace
        self.following_whitespace = following_whitespace
        self.build_modifier = build_modifier

    def rebuild(self):
        """Rebuild the parameter with inline modifiers into a string, including preceding and following whitespace."""
        parts = [self.mainval]
        for mod, val in self.modifiers:
            if self.build_modifier:
                modifier = self.build_modifier(mod, val)
            else:
                modifier = "<%s:%s>" % (mod, val)
            parts.append(modifier)
        return self.preceding_whitespace + "".join(parts) + self.following_whitespace

    def get_modifier(self, mod: str, allow_multiple: bool = False) -> str | list[str] | None:
        """Return the value of a modifier, or None if no such modifier is present. If the modifier is present, the
        return value is a string if `allow_multiple` is False, otherwise a list of all modifier values. Raises an
        exception if the modifier is present multiple times and `allow_multiple` is False."""
        retval = [] if allow_multiple else None
        for thismod, thisval in self.modifiers:
            if thismod == mod:
                if allow_multiple:
                    # We set it to an empty list at the start if allow_multiple is True.
                    assert type(retval) is list
                    retval.append(thisval)
                elif retval is None:
                    retval = thisval
                else:
                    raise ParseException("Modifier %s occurs twice, with values '%s' and '%s'" % (mod, retval, thisval))
        return retval

    def set_modifier(self, mod: str, val: str | list[str]) -> None:
        """Set the value of a modifier. If `val` is a string, replace the value of an existing modifier (raising an
        exception if the modifier is already present multiple times), or add the new modifier-value pair to the end.
        If `val` is a list of strings, then the modifier must occur at least as many times as there are values in `val`
        or an error occurs. All existing values are replaced and any remaining values appended to the end."""
        if isinstance(val, list):
            existing_pos = []
            for thispos, (thismod, thisval) in enumerate(self.modifiers):
                if thismod == mod:
                    existing_pos.append(thispos)
            if len(existing_pos) > len(val):
                # Maybe we should optionally allow this, with a flag, and delete the excess values.
                raise ParseException(
                    "For modifier %s, saw %s existing value(s) and trying to set only %s value(s)"
                    % (mod, len(existing_pos), len(val))
                )
            else:
                for valpos, pos in enumerate(existing_pos):
                    self.modifiers[pos] = (mod, val[valpos])
                for val_to_add in val[len(existing_pos) :]:
                    self.modifiers.append((mod, val_to_add))
        else:
            pos = None
            for thispos, (thismod, thisval) in enumerate(self.modifiers):
                if thismod == mod:
                    if pos is None:
                        pos = thispos
                    else:
                        raise ParseException(
                            "Modifier %s occurs twice when trying to set modifier, in positions '%s' and '%s'"
                            % (mod, pos, thispos)
                        )
            if pos is None:
                self.modifiers.append((mod, val))
            else:
                self.modifiers[pos] = (mod, val)

    def remove_modifier(self, mod: str) -> None:
        """Remove a modifier. If the modifier occurs multiple times, all instances are removed.
        Raises an exception if the modifier is not present."""
        removed = False
        new_modifiers = []
        for thispos, (thismod, thisval) in enumerate(self.modifiers):
            if thismod != mod:
                new_modifiers.append((thismod, thisval))
            else:
                removed = True
        if not removed:
            raise ParseException("Modifier %s not found when trying to remove modifier" % mod)
        self.modifiers = new_modifiers


def parse_inline_modifier(
    value: str, pre_normalize_modifier: Callable[[str], str] | None = None,
    build_modifier: Callable[[str, str], str] | None = None,
) -> ParamWithInlineModifier:
    """Parse a parameter value with inline modifiers (e.g. "foo<mod:val>") into a ParamWithInlineModifier object.
    Allows for and preserves whitespace before and after the main value and modifiers."""
    m = re.search(r"^(\s*)(.*?)(\s*)$", value)
    assert m is not None  # the regex should always match here
    preceding_whitespace, value, following_whitespace = m.groups()
    segments = parse_balanced_segment_run(value, "<", ">")
    mainval = segments[0]
    modifiers = []
    for k in range(1, len(segments), 2):
        if segments[k + 1] != "":
            raise ParseException("Extraneous text '" + segments[k + 1] + "' after modifier")
        modifier = segments[k]
        if pre_normalize_modifier:
            modifier = pre_normalize_modifier(modifier)
        m = re.search("^<(.*)>$", modifier)
        if not m:
            raise ValueError("Internal error: Modifier '" + modifier + "' isn't surrounded by angle brackets")
        modtext = m.group(1)
        m = re.search("^([a-zA-Z0-9+_-]+):(.*)$", modtext)
        if not m:
            raise ParseException("Modifier " + modifier + " lacks a recognized prefix")
        prefix, val = m.groups()
        modifiers.append((prefix, val))
    return ParamWithInlineModifier(mainval, modifiers, preceding_whitespace, following_whitespace,
                                   build_modifier)


# Process link-like templates containing foreign text in specified language(s). `process` is the function called, which
# is called with a single argument, an object of type ProcessTemplateLinkParams holding information on the page; its
# index (normally an integer); the page text; the template on the page; the language code of the template; the
# combination of parameters in the template containing the foreign text and Latin transliteration; and the parameter
# holding the language code of the template. If the function makes any in-place modifications to the template, it
# should return a changelog string or a list of changelog strings; otherwise it should return None.
#
# Returns two values: the changed text along with a list of changelog messages (created by collecting all the changelog
# strings returned by `process`).
#
# `index` is the index of the page to process; `pagetitle` is its title; and `text` is its text.
#
# `langs` is a list of the language code(s) of the languages to do; only templates referencing the specified language(s)
# will be processed.
#
# `templates_seen` and `templates_changed` on entry should be empty dictionaries. On exit, the keys will record the
# names respectively of templates "seen" (where `process` was called at least once on the template) and templates
# "changed" (where at least one change was made to the template by `process`). Note the `process` may be called multiple
# times on certain templates (e.g. {{affix}}, {{alt}} and other templates containing multiple values).
#
# If `split_templates` is given, then if the transliteration of a given parameter contains multiple entries, the
# template is split into multiple copies, each with one of the entries, and the templates are comma-separated.
# `split_templates` is either True (which splits on commas) or a string specifying a regex used for splitting; optional
# whitespace is automatically added to both sides of the regex. (FIXME: This is currently disabled because it needs
# rethinking and expansion to make it more robust.)
#
# If `include_notforeign` is given, then `process` will be called on templates referencing one of the languages in
# `langs` but not containing any foreign-script values. In that case, the first element of the tuple passed in `param`
# to `process` will be "notforeign". See below.
def process_one_page_links(
    p: ProcessPageParams,
    langs: list[str],
    process: ProcessTemplateLinkCallback,
    templates_seen: dict[str, int],
    templates_changed: dict[str, int],
    split_templates=None,
    include_notforeign=False,
):
    def lang_prefix_template(tn):
        return ":" in tn or re.search("^[a-z][a-z][a-z]?-", tn)

    # Process the link-like templates on the page with the given title and text, calling `processfn` for each pair of
    # foreign/Latin. Return a list of changelog actions.
    def do_process_one_page_links(p: ProcessPageParams, parsed, processfn):
        actions = []
        for t in parsed.filter_templates():
            tn = tname(t)
            origt = str(t)
            saw_template = [False]
            changed_template = [False]

            # Return the value of a parameter in template `t`.
            def getp(param):
                return getparam(t, param)

            # Return the value of a parameter (possibly with multiple names) in template `t`. `params` is either a string
            # naming a single param or a list of such strings, which are checked in turn for a present and non-empty param.
            # Returns a tuple of two values, the value of the first found param and its name. If no param found, returns
            # an empty string along with the first specified param name.
            def getpm(params):
                if isinstance(params, str):
                    return getp(params), params
                assert isinstance(params, list)
                assert len(params) > 0
                for param in params:
                    val = getp(param)
                    if val:
                        return val, param
                return "", params[0]

            # Parse a `langparam` value into the actual lang code and the name of the param.
            def get_lang_and_langparam(langparam: Langparam) -> tuple[str, str | None]:
                if isinstance(langparam, tuple):
                    assert langparam[0] == "direct"
                    tlang = langparam[1]
                    retval = None
                else:
                    tlang = getp(langparam).strip()
                    # In some cases, a comma-separated list of languages is allowed. For now, just chop off all but the first.
                    # FIXME: This needs more sophisticated handling.
                    tlang = re.sub(",.*", "", tlang)
                    retval = langparam
                return tlang, retval

            # Create an indexed param suitable for passing to getpm(). If `ind` == 1, a list is returned, without and with the
            # index (so that e.g. both tr= and tr1= are recognized); otherwise an indexed string is returned.
            def index_param(param, ind):
                if ind == 1:
                    return [param, param + "1"]
                else:
                    return "%s%s" % (param, ind)

            # Call `processfn` on a given foreign-script/Latin combination:
            # * `langparam` is the parameter holding the language of the foreign script param. If the language is not found in
            #   a param (e.g. with a lang-specific template), the value should be a two-element tuple ("direct", LANG) where
            #   LANG is the actual language code.
            # * `param` specifies the parameters involved and is a tuple, where the first element specifies the type of
            #   parameter combination and the remaining elements specify the parameters involved. Specifically:
            #   * ("separate", FOREIGN, LATIN) specifies the case where the foreign-script value is found in parameter
            #     FOREIGN and the corresponding Latin translit is in LATIN (possibly None).
            #   * ("separate-pagetitle", FOREIGN_DEST, LATIN) specifies the case where the foreign-script value comes
            #     directly from the page title. If it needs to be canonicalized (e.g. accents added), the canonicalized
            #     value should be written to FOREIGN_DEST. The corresponding Latin translit is in LATIN (possibly None).
            #   * ("inline", FOREIGN_PARAM, FOREIGN_MOD, LATIN_MOD[, PARSED_INLINE_MOD]) specifies the case where inline
            #     modifiers are involved. FOREIGN_PARAM is the parameter holding everything. FOREIGN_MOD is the inline
            #     modifier holding the foreign-script value, or None if the main value (the part outside the <...>) is the
            #     foreign-script value. LATIN_MOD specifies the inline modifier holding the Latin translit. PARSED_INLINE_MOD
            #     is the parsed version of the contents of FOREIGN_PARAM (a ParamWithInlineModifier object). If omitted, an
            #     additional value will be appended to the tuple before calling `processfn`, containing the results of calling
            #     parse_inline_modifier() on the value in FOREIGN_PARAM.
            #   * ("notforeign") specifies the case where a template references a given language but doesn't contain a
            #     foreign/Latin combination to process. These cases won't be included at all unless `include_notforeign`
            #     is given in `process_one_page_links`.
            #
            # Before calling `processfn`, checks are made to ensure that the language is one of those in `langs` and the
            # requested parameter actually has a value. The return value is True if any changes were made, otherwise False.
            def doparam(langparam: Langparam, param: ProcessParamValues) -> bool:
                tlang, tlangparam = get_lang_and_langparam(langparam)
                if tlang not in langs:
                    return False
                try:
                    if param[0] == "separate":
                        _, foreign, latin = param
                        assert foreign is not None
                        if not getp(foreign):
                            return False
                    elif param[0] == "inline":
                        if len(param) == 4:
                            _, foreign_param, foreign_mod, latin_mod = param
                            assert foreign_param is not None
                            paramval = getp(foreign_param)
                            if not paramval:
                                return False
                            inline_mod = parse_inline_modifier(paramval)
                            if foreign_mod is not None and inline_mod.get_modifier(foreign_mod) is None:
                                return False
                            param = ("inline", foreign_param, foreign_mod, latin_mod, inline_mod)

                    saw_template[0] = True
                    obj = ProcessTemplateLinkParams(p, parsed, t, origt, tlang, param, tlangparam)
                    result = processfn(obj)
                    if result:
                        if isinstance(result, list):
                            actions.extend(result)
                        else:
                            assert isinstance(result, str)
                            actions.append(result)
                        changed_template[0] = True
                        return True
                    return False
                except ParseException as e:
                    p.msg("Exception processing lang %s, param %s in template %s: %s" % (tlang, param, str(t), e))
                    return False

            # Call doparam() and hence `processfn` on a given foreign-script/Latin-translit combination with an optional
            # display-text (alt) param and possibly inline modifiers.
            # * `langparam` is as in doparam();
            # * `param` is the name of the foreign-script param, or a list of such params, checked in turn for a non-empty
            #   value;
            # * `altparam` is the display-text param (or None if there is no corresponding display-text param), or a list of
            #   such params, as in `param`;
            # * `trparam` is the corresponding Latin-translit param (or None if there is no corresponding translit param), or
            #   a list of such params, as in `param`;
            # * If `other_lang_param` is specified and is a string or list, it is the name of the parameter (or parameters, as
            #   in `param`) holding the term-specific language of the term. If this parameter exists, `param` is ignored as
            #   presumably not being in the right language. (FIXME: We should consider checking the term's language against
            #   the languages given in `langs` to process_one_page_links(), and take appropriate action if it matches.) If
            #   `other_lang_param` is specified (either as a string or the value True), we also check for a language code
            #   prefixed to the value of `param` (e.g. 'LL.:minūtia' or 'grc:[[σκῶρ|σκατός]]'), and ignore `param` if so.
            # * If `check_inline_modifiers` is specified, check the value of `param` for a less-than sign and if so, try to
            #   parse as an inline modifier, checking for a display-text param in 'alt:' and translit in 'tr:'. In this case,
            #   if `other_lang_param` is specified, check for a 'lang:' inline modifier and ignore `param` if so.
            def doparam_checking_alt(
                langparam: Langparam,
                param: ParamOrParamList,
                altparam: ParamOrParamList | None,
                trparam: ParamOrParamList | None,
                other_lang_param: ParamOrParamList | None = None,
                check_inline_modifiers: bool = False,
            ) -> bool:
                # Here we repeat the check at the beginning of `doparam`; but this short-circuits all the templates for
                # different languages.
                tlang, tlangparam = get_lang_and_langparam(langparam)
                if tlang not in langs:
                    return False
                if altparam:
                    altval, altparam = getpm(altparam)
                else:
                    altval = ""
                paramval, param = getpm(param)
                if trparam:
                    _, trparam = getpm(trparam)
                if isinstance(other_lang_param, (str, list)):
                    other_lang_val, other_lang_param = getpm(other_lang_param)
                    if other_lang_val:
                        p.msg(
                            "Skipping param %s=%s with alt param %s=%s because it is in a different lang %s=%s: %s"
                            % (param, paramval, altparam, altval, other_lang_param, other_lang_val, str(t))
                        )
                        return False
                if other_lang_param:
                    m = re.search("^([A-Za-z0-9._-]+):(.*)$", paramval)
                    if m:
                        other_lang_val, actual_paramval = m.groups()
                        p.msg(
                            "Skipping param %s=%s because of it begins with other-language prefix '%s:': %s"
                            % (param, paramval, other_lang_val, str(t))
                        )
                        return False
                if check_inline_modifiers and "<" in paramval:
                    try:
                        inline_mod = parse_inline_modifier(paramval)
                        if altval:
                            p.msg(
                                "WARNING: Found inline modifier in param %s=%s along with alt param %s=%s, can't process: %s"
                                % (param, paramval, altparam, altval, str(t))
                            )
                            return False
                        if other_lang_param and inline_mod.get_modifier("lang") is not None:
                            p.msg(
                                "Skipping param %s=%s because of inline 'lang' modifier: %s" % (param, paramval, str(t))
                            )
                            return False
                        if inline_mod.get_modifier("alt") is not None:
                            return doparam(langparam, ("inline", param, "alt", "tr", inline_mod))
                        else:
                            return doparam(langparam, ("inline", param, None, "tr", inline_mod))
                    except ParseException as e:
                        p.msg(
                            "WARNING: Exception processing lang %s, param %s=%s in template %s: %s"
                            % (tlang, param, paramval, str(t), e)
                        )
                        # fall through to the code below
                if altval:
                    return doparam(langparam, ("separate", altparam, trparam))
                elif paramval:
                    return doparam(langparam, ("separate", param, trparam))
                else:
                    return False

            did_template = False
            if "grc" in langs:
                # Special-casing for Ancient Greek
                did_template = True

                def dogrcparam(trparam):
                    if getp("head"):
                        doparam(("direct", "grc"), ("separate", "head", trparam))
                    else:
                        doparam(("direct", "grc"), ("separate-pagetitle", "head", trparam))

                if tn in ["grc-noun-con"]:
                    dogrcparam("5")
                elif tn in ["grc-proper noun", "grc-noun"]:
                    dogrcparam("4")
                elif tn in ["grc-adj-1&2", "grc-adj-1&3", "grc-part-1&3"]:
                    dogrcparam("3")
                elif tn in ["grc-adj-2nd", "grc-adj-3rd", "grc-adj-2&3"]:
                    dogrcparam("2")
                elif tn in ["grc-num"]:
                    dogrcparam("1")
                elif tn in ["grc-verb"]:
                    dogrcparam("tr")
                else:
                    did_template = False
            if "ru" in langs:
                # Special-casing for Russian
                if tn in [
                    "ru-participle of",
                    "ru-abbrev of",
                    "ru-etym abbrev of",
                    "ru-acronym of",
                    "ru-etym acronym of",
                    "ru-initialism of",
                    "ru-etym initialism of",
                    "ru-clipping of",
                    "ru-etym clipping of",
                    "ru-pre-reform",
                ]:
                    if getp("2"):
                        doparam(("direct", "ru"), ("separate", "2", "tr"))
                    else:
                        doparam(("direct", "ru"), ("separate", "1", "tr"))
                    did_template = True
            if "fa" in langs:
                # Special-casing for Persian
                did_template = True

                def dofaparam(trparam):
                    if getp("head"):
                        doparam(("direct", "fa"), ("separate", "head", trparam))
                    else:
                        doparam(("direct", "fa"), ("separate-pagetitle", "head", trparam))

                if tn in ["fa-noun"]:
                    dofaparam("tr")
                    if getp("tr2"):
                        doparam(("direct", "fa"), ("separate-pagetitle", None, "tr2"))
                    if getp("tr3"):
                        doparam(("direct", "fa"), ("separate-pagetitle", None, "tr3"))
                    doparam(("direct", "fa"), ("separate", "pl", "pltr"))
                    doparam(("direct", "fa"), ("separate", "pl2", "pl2tr"))
                    doparam(("direct", "fa"), ("separate", "pl3", "pl3tr"))
                elif tn in ["fa-proper noun"]:
                    dofaparam("tr")
                    if getp("tr2"):
                        doparam(("direct", "fa"), ("separate-pagetitle", None, "tr2"))
                    if getp("tr3"):
                        doparam(("direct", "fa"), ("separate-pagetitle", None, "tr3"))
                    if getp("tr4"):
                        doparam(("direct", "fa"), ("separate-pagetitle", None, "tr4"))
                    doparam(("direct", "fa"), ("separate", "pl", None))
                    doparam(("direct", "fa"), ("separate", "pl2", None))
                elif tn in ["fa-adj", "fa-verb/new"]:
                    dofaparam("tr")
                    i = 2
                    while getp("head" + str(i)):
                        doparam(("direct", "fa"), ("separate", "head" + str(i), "tr" + str(i)))
                        i += 1
                    if tn == "fa-verb/new":
                        i = 1
                        while True:
                            suf = "" if i == 1 else str(i)
                            prstem = "prstem%s" % suf
                            prstemtr = "prstem%str" % suf
                            if not getp(prstem):
                                break
                            doparam(("direct", "fa"), ("separate", prstem, prstemtr))
                            i += 1
                elif tn in ["fa-verb", "fa-colloq-verb"]:
                    dofaparam("tr")
                    doparam(("direct", "fa"), ("separate", "prstem", "tr2"))
                    doparam(("direct", "fa"), ("separate", "prstem2", "tr3"))
                elif (tn.startswith("fa-conj") or tn.startswith("prs-conj")) and "head" not in tn:
                    doparam(("direct", "fa"), ("separate", "1", "2"))
                    doparam(("direct", "fa"), ("separate", "3", "4"))
                    # FIXME! Some fa-conj-* templates use 5= as an alternative translit for 2= in the past,
                    # and 6= as an alternative translit for 4= in the aorist. We don't currently have a way
                    # of saying "read the Persian from param X= and translit from param Y= but don't save
                    # the canonicalized Persian". The following two depend on us running in non-vocalizing mode.
                    doparam(("direct", "fa"), ("separate", "1", "5"))
                    doparam(("direct", "fa"), ("separate", "3", "6"))
                    doparam(("direct", "fa"), ("separate", "7", "8"))
                    doparam(("direct", "fa"), ("separate", "pre", "pretr"))
                    doparam(("direct", "fa"), ("separate", "pr-part", "pr-part-tr"))
                elif (tn.startswith("fa-basic") or tn.startswith("fa-poss")) and "head" not in tn:
                    doparam(("direct", "fa"), ("separate-pagetitle", None, "1"))
                elif tn in [
                    "fa-numeral",
                    "fa-number",
                    "fa-interjection",
                    "fa-adv",
                    "fa-conjunction",
                    "fa-preposition",
                    "fa-pronoun",
                ]:
                    dofaparam("tr")
                elif tn in ["fa-phrase"]:
                    if getp("head"):
                        doparam(("direct", "fa"), ("separate", "head", "tr"))
                    elif getp("1"):
                        doparam(("direct", "fa"), ("separate", "1", "tr"))
                    else:
                        doparam(("direct", "fa"), ("separate-pagetitle", "head", "tr"))
                elif tn in ["fa-pred-c", "fa-adj-pred-c"]:
                    doparam(("direct", "fa"), ("separate-pagetitle", None, "1"))
                elif tn in ["fa-decl-e-unc"]:
                    doparam(("direct", "fa"), ("separate", "1", "2"))
                elif tn in ["fa-decl-c", "fa-decl-c-unc"]:
                    doparam(("direct", "fa"), ("separate-pagetitle", None, "1"))
                    # 4= when it exists often has a stress mark, which this will remove.
                    doparam(("direct", "fa"), ("separate-pagetitle", None, "4"))
                elif tn in ["fa-IPA"]:
                    for respelling in ["1", "cls", "prs", "kbl", "fa", "teh", "tg", "ir", "dari", "haz", "kabul"]:
                        if getp(respelling):
                            doparam(("direct", "fa"), ("separate-pagetitle", None, respelling))
                else:
                    did_template = False
            if "ar" in langs:
                pass
                # Special-casing for Arabic
                # FIXME, implement this
            # if "bg" in langs:
            # Special-casing for Bulgarian
            # FIXME, implement this

            if did_template:
                pass
            # Skip {{cattoc|...}}, {{i|...}}, etc. where the param isn't a language code,
            # as well as {{w|FOO|lang=LANG}} or {{wikipedia|FOO|lang=LANG}} or {{pedia|FOO|lang=LANG}} etc.,
            # where LANG is a Wikipedia language code, not a Wiktionary language code.
            elif (
                tn
                in [
                    "cattoc",
                    "commonscat",
                    "gloss",
                    "gl",
                    "non-gloss definition",
                    "non-gloss",
                    "non gloss",
                    "n-g",
                    "ng",
                    "ngd",
                    "qualifier",
                    "qual",
                    "q",
                    "i",
                    "qf",
                    "q-lite",
                    # skip Wikipedia templates
                    "pedialite",
                    "pedia",
                    "sense",
                    "italbrac-colon",
                    "w",
                    "wikipedia",
                    "wp",
                    "lw",
                    "slim-wikipedia",
                    "swp",
                    "pedlink",
                ]
                # More Wiki-etc. templates
                or tn.startswith("projectlink")
                or tn.startswith("PL:")
                # Babel/User templates indicating language proficiency
                or re.search("([Bb]abel|User)", tn)
            ):
                pass
            # Skip {{attention|LANG|FOO}} or {{etyl|LANG|FOO}} or {{audio|LANG|FOO}}
            # or {{lb|LANG|FOO}} or {{context|LANG|FOO}} or {{Babel-2|LANG|FOO}}
            # or various others, where FOO is not text in LANG, and {{w|FOO|lang=LANG}}
            # or {{wikipedia|FOO|lang=LANG}} or {{pedia|FOO|lang=LANG}} etc., where
            # FOO is text in LANG but diacritics aren't stripped so shouldn't be added.
            elif tn in [
                "attention",
                "attn",
                "audio",
                "audio-IPA",
                "categorize",
                "cat",
                "catlangname",
                "cln",
                "topics",
                "top",
                "topic",
                "catlangcode",
                "C",
                "c",
                "dercat",
                "etyl",
                "etymid",
                "given name",
                "hyphenation",
                "hyph",
                "IPA",
                "IPAchar",
                "ic",
                "label",
                "lb",
                "lbl",
                "context",
                "cx",
                "term-label",
                "tlb",
                "+preo",
                "+posto",
                "+obj",
                "phrasebook",
                "place",
                "PIE word",
                "refcat",
                "rfe",
                "rfinfl",
                "rfc",
                "rfc-pron-n",
                "rhymes",
                "rhyme",
                "senseid",
                "senseno",
                "surname",
                "unknown",
                "unk",
                "uncertain",
                "unc",
                "was fwotd",
            ]:
                if include_notforeign:
                    doparam("1", ("notforeign",))
            # Look for {{head|LANG|...|head=<FOREIGNTEXT>}}
            elif tn == "head":
                # There may be holes in heads or inflections.
                maxhead = find_max_term_index(t, named_params=["head", "tr"])
                if getp("head"):
                    doparam("1", ("separate", "head", "tr"))
                else:
                    doparam("1", ("separate-pagetitle", "head", "tr"))
                for i in range(2, maxhead + 1):
                    doparam("1", ("separate", "head%s" % i, "tr%s" % i))
                maxinfl = find_max_term_index(
                    t,
                    first_numeric=lambda pn: (pn - 1) // 2 if pn >= 3 else None,
                    named_params=lambda pn: (
                        int(re.sub("^f([0-9]+)(alt|tr)$", r"\1", pn)) if re.search("^f([0-9]+)(alt|tr)$", pn) else None
                    ),
                )
                for i in range(1, maxinfl + 1):
                    if getp("f%salt" % i):
                        doparam("1", ("separate", "f%salt" % i, "f%str" % i))
                    else:
                        doparam("1", ("separate", str(i * 2 + 2), "f%str" % i))
            # Look for {{t|LANG|<PAGENAME>|alt=<FOREIGNTEXT>}}
            elif tn in translation_templates:
                doparam_checking_alt("1", "2", "alt", "tr")
            # Look for {{suffix|LANG|<PAGENAME>|alt1=<FOREIGNTEXT>|<PAGENAME>|alt2=...}}
            # or  {{suffix|LANG|<FOREIGNTEXT>|<FOREIGNTEXT>|...}}
            elif tn in [
                "suffix",
                "suf",
                "prefix",
                "pre",
                "affix",
                "af",
                "confix",
                "con",
                "circumfix",
                "infix",
                "compound",
                "com",
                "com+",
                "prefixusex",
                "prefex",
                "suffixusex",
                "sufex",
                "affixusex",
                "afex",
                "surf",
                "surface analysis",
                "blend",
                "univerbation",
                "univ",  # remove 'blend of'
                "doublet",
                "dbt",
            ]:
                if tn in ["circumfix", "confix", "con"]:
                    maxind = 3
                elif tn in ["infix"]:
                    maxind = 2
                else:
                    # Don't just do cases up through where there's a numbered param because there may be holes.
                    maxind = find_max_term_index(t, first_numeric="2", named_params=True)
                offset = 1
                for i in range(1, maxind + 1):
                    # require_index specified in [[Module:compound/templates]] and [[Module:etymology/templates/doublet]]
                    doparam_checking_alt(
                        "1",
                        str(i + offset),
                        "alt" + str(i),
                        "tr" + str(i),
                        other_lang_param="lang" + str(i),
                        check_inline_modifiers=True,
                    )
            elif tn in ["pseudo-loan", "pl"]:
                maxind = find_max_term_index(t, first_numeric="3", named_params=True)
                offset = 2
                for i in range(1, maxind + 1):
                    # require_index specified in [[Module:compound/templates]]
                    doparam_checking_alt(
                        "2",
                        str(i + offset),
                        "alt" + str(i),
                        "tr" + str(i),
                        other_lang_param="lang" + str(i),
                        check_inline_modifiers=True,
                    )
                if include_notforeign:
                    doparam("1", ("notforeign",))
            elif tn in [
                "synonyms",
                "syn",
                "antonyms",
                "ant",
                "antonym",
                "hypernyms",
                "hyper",
                "hyponyms",
                "hypo",
                "meronyms",
                "mer",
                "mero",
                "holonyms",
                "hol",
                "holo",
                "troponyms",
                "coordinate terms",
                "cot",
                "coord",
                "coo",
                "perfectives",
                "pf",
                "imperfectives",
                "impf",
                "homophones",
                "homophone",
                "hmp",
                "inline alt forms",
                "alti",
                "altform-inline",
            ]:
                maxind = find_max_term_index(t, first_numeric="2", named_params=["alt", "tr"])
                termind = 0
                for i in range(1, maxind + 1):
                    term = getp(str(i + 1))
                    if term.startswith("Thesaurus:"):
                        break
                    if term != ";":  # semicolons are ignored for indexed params
                        termind += 1
                        # require_index not specified in [[Module:nyms]]
                        doparam_checking_alt(
                            "1",
                            str(i + 1),
                            index_param("alt", termind),
                            index_param("tr", termind),
                            check_inline_modifiers=True,
                        )
            elif tn == "form of":
                doparam_checking_alt("1", "3", "4", "tr")
            elif tn == "FWOTD":
                doparam_checking_alt("1", "2", "3", "4")
                doparam_checking_alt("1", "head2", "head2alt", "tr2")
            # Templates where we don't check for alternative text because
            # the following parameter is used for the translation.
            elif tn in ["ux", "usex", "uxi", "uxa", "quote", "co", "collocation", "coi", "coa"]:
                doparam("1", ("separate", "2", "tr"))
            elif tn == "Q":
                doparam("1", ("separate", "quote", "tr"))
            elif tn == "lang":
                doparam("1", ("separate", "2", None))
            # elif tn in ["w", "wikipedia", "wp"]:
            #  if getp("2"):
            #    # Can't replace param 1 (page linked to), but it's OK to frob the
            #    # display text
            #    doparam("lang", ("separate", "2", None))
            elif tn in ["w2"]:  # FIXME: review this
                if getp("3"):
                    # Can't replace param 2 (page linked to), but it's OK to frob the
                    # display text
                    doparam("1", ("separate", "3", "tr"))
            elif tn in ["cardinalbox", "ordinalbox"]:
                # FUCKME: This is a complicated template, might be doing it wrong
                doparam("1", ("separate", "5", None))
                doparam("1", ("separate", "6", None))
                for pn in ["card", "ord", "adv", "mult", "dis", "coll", "frac", "optx", "opt2x"]:
                    if getp(pn + "alt"):
                        doparam("1", ("separate", pn + "alt", pn + "tr"))
                    else:
                        doparam("1", ("separate", pn, pn + "tr"))
                if getp("alt"):
                    doparam("1", ("separate", "alt", "tr"))
                else:
                    doparam("1", ("separate", "wplink", None))
            elif tn in [
                "quote-av",
                "quote-book",
                "quote-hansard",
                "quote-journal",
                "quote-mailing list",
                "quote-newsgroup",
                "quote-song",
                "quote-us-patent",
                "quote-video game",
                "quote-web",
                "quote-wikipedia",
                "quote-text",
            ]:
                if getp("passage") or getp("text"):
                    doparam(
                        "1",
                        (
                            "separate",
                            "passage" if getp("passage") else "text",
                            "transliteration" if getp("transliteration") else "tr",
                        ),
                    )
                # FIXME: We need to be able to handle things like {{quote-book|fa|title=fa:غرب‌زدگی<tr:ğarbzadegi>|...}}.
            elif tn in ["alter", "alt"]:
                i = 1
                # Dialect specifiers follow a blank param.
                while True:
                    if not getp(str(i + 1)):
                        break
                    # require_index not specified in [[Module:alternative forms]]
                    doparam_checking_alt(
                        "1", str(i + 1), index_param("alt", i), index_param("tr", i), check_inline_modifiers=True
                    )
                    i += 1
            elif tn in ["desc", "descendant", "desctree", "descendants tree"]:
                # Don't just do cases up through where there's a numbered param because there may be holes.
                maxind = find_max_term_index(t, first_numeric="2", named_params=True)
                for i in range(1, maxind + 1):
                    # require_index not specified in [[Module:etymology/templates/descendant]]
                    doparam_checking_alt(
                        "1", str(i + 1), index_param("alt", i), index_param("tr", i), check_inline_modifiers=True
                    )
            elif tn in ["&lit"]:
                # Don't just do cases up through where there's a numbered param because there may be holes.
                maxind = find_max_term_index(t, first_numeric="2", named_params=True)
                for i in range(1, maxind + 1):
                    # require_index specified in [[Module:definition/templates]]; no translit param currently
                    doparam_checking_alt("1", str(i + 1), "alt" + str(i), None)
            elif tn in [
                "col",
                "col-u",
                "col1",
                "col2",
                "col3",
                "col4",
                "col5",
                "col1-u",
                "col2-u",
                "col3-u",
                "col4-u",
                "col5-u",
                "der2",
                "der3",
                "der4",
                "rel2",
                "rel3",
                "rel4",
            ]:
                i = 2
                while getp(str(i)):
                    doparam_checking_alt("1", str(i), None, None, check_inline_modifiers=True)
                    i += 1
            elif tn == "elements":
                doparam("1", ("separate", "3", None))
                doparam("1", ("separate", "5", None))
                doparam("1", ("separate", "next2", None))
                doparam("1", ("separate", "prev2", None))
            elif tn in [
                "der",
                "derived",
                "uder",
                "der+",
                "inh",
                "inherited",
                "inh+",
                "bor",
                "borrowed",
                "bor+",
                "lbor",
                "learned borrowing",
                "slbor",
                "semi-learned borrowing",
                "obor",
                "orthographic borrowing",
                "ubor",
                "unadapted borrowing",
                "sl",
                "semantic loan" "psm",
                "phono-semantic matching",
                "calque",
                "cal",
                "clq",
                "partial calque",
                "pcal",
                "partial translation",
                "semi-calque",
            ]:
                doparam_checking_alt("2", "3", ["alt", "4"], "tr", check_inline_modifiers=True)
                if include_notforeign:
                    doparam("1", ("notforeign",))
            elif tn in ["name translit", "foreign name", "name respelling", "name obor"]:
                i = 1
                while getp(str(i + 2)):
                    doparam_checking_alt(
                        "2", str(i + 2), index_param("alt", i), index_param("tr", i), check_inline_modifiers=True
                    )
                    i += 1
                if include_notforeign:
                    doparam("1", ("notforeign",))
            elif tn == "root":
                i = 3
                while getp(str(i)):
                    doparam("2", ("separate", str(i), None))
                    i += 1
                if include_notforeign:
                    doparam("1", ("notforeign",))
            elif tn == "etyl":
                if include_notforeign:
                    doparam("1", ("notforeign",))
                    doparam("2", ("notforeign",))
            # Look for any other template with lang as first argument, but skip templates
            # that have what looks like a language prefix in their name, e.g. 'eo-form of',
            # 'cs-conj-pros-it', 'vep-decl-stems', 'sw-adj form of'. Also skip templates with
            # a colon in their name, e.g. 'U:tr:first-person singular'.
            elif not lang_prefix_template(tn) and getp("1") in langs:
                # Look for:
                #   {{m|LANG|<PAGENAME>|<FOREIGNTEXT>}}
                #   {{m|LANG|<PAGENAME>|alt=<FOREIGNTEXT>}}
                #   {{m|LANG|<FOREIGNTEXT>}}
                if getp("alt"):
                    doparam("1", ("separate", "alt", "tr"))
                elif getp("3"):
                    doparam("1", ("separate", "3", "tr"))
                elif tn != "transliteration":
                    doparam("1", ("separate", "2", "tr"))
            if saw_template[0]:
                templates_seen[tn] = templates_seen.get(tn, 0) + 1
            if changed_template[0]:
                templates_changed[tn] = templates_changed.get(tn, 0) + 1
        return actions

    actions = []
    parsed = parse_text(p.text)

    # First split up any templates with commas in the Latin.
    if split_templates:
        assert False, "split_templates not currently supported"
        #def process_param_for_splitting(obj):
        #    if isinstance(obj.param, list):
        #        fromparam, toparam = obj.param
        #    else:
        #        fromparam = obj.param
        #    if fromparam == "page title":
        #        foreign = obj.pagetitle
        #    else:
        #        foreign = getparam(obj.t, fromparam)
        #    latin = getparam(obj.t, obj.paramtr)
        #    if (re.search(split_templates, latin) and not
        #            re.search(split_templates, foreign)):
        #        trs = re.split(r"\s*" + split_templates + r"\s*", latin)
        #        oldtemp = str(obj.t)
        #        newtemps = []
        #        for tr in trs:
        #            addparam(obj.t, obj.paramtr, tr)
        #            newtemps.append(str(obj.t))
        #        newtemp = ", ".join(newtemps)
        #        old_newtext = newtext[0]
        #        p.msg("Splitting template %s into %s" % (oldtemp, newtemp))
        #        new_newtext = old_newtext.replace(oldtemp, newtemp)
        #        if old_newtext == new_newtext:
        #            p.msg("WARNING: Unable to locate old template when splitting trs on commas: %s"
        #                    % oldtemp)
        #        elif len(new_newtext) - len(old_newtext) != len(newtemp) - len(oldtemp):
        #            p.msg("WARNING: Length mismatch when splitting template on tr commas, may have matched multiple templates: old=%s, new=%s" % (
        #                oldtemp, newtemp))
        #        newtext[0] = new_newtext
        #        return ["split %s=%s" % (obj.paramtr, latin)]
        #    return []
        #
        #actions += do_process_one_page_links(p, parsed, process_param_for_splitting)
        #parsed = parse_text(newtext[0])

    actions += do_process_one_page_links(p, parsed, process)
    return str(parsed), actions


#def process_one_page_links_wrapper(p):
#    return process_one_page_links(p)
#
#if "," in cattype:
#    cattypes = cattype.split(",")
#else:
#    cattypes = [cattype]
#for cattype in cattypes:
#    if cattype in ["translation", "links"]:
#        if cattype == "translation":
#            templates = translation_templates
#        else:
#            templates = ["l", "m", "term", "link", "mention"]
#        for template in templates:
#            msg("Processing template %s" % template)
#            errmsg("Processing template %s" % template)
#            for index, page in references("Template:%s" % template, start, end):
#                do_edit(args, index, page, process_one_page_links_wrapper)
#    elif cattype == "pages":
#        for index, pagename in iter_items(pages_to_do, start, end):
#            page = Page(site, pagename)
#            do_edit(args, index, page, process_one_page_links_wrapper)
#    elif cattype == "pagetext":
#        for index, current in iter_items(pages_to_do, start, end,
#                get_name=lambda x:x[0]):
#            pagetitle, pagetext = current
#            do_process_text(index, pagetitle, pagetext, process_one_page_links,
#                    verbose=verbose)
#    else:
#        if cattype == "vocab":
#            cats = ["%s lemmas" % longlang, "%s non-lemma forms" % longlang]
#        elif cattype == "borrowed":
#            cats = [subcat for subcat, index in
#                    cat_subcats("Terms derived from %s" % longlang)]
#        else:
#            cats = [cattype]
#            #raise ValueError("Category type '%s' should be 'vocab', 'borrowed', 'translation', 'links', 'pages' or 'pagetext'")
#        for index, page in cat_articles(cats, start, end):
#            do_edit(args, index, page, process_one_page_links_wrapper)


def simple_process_one_page_links(
    p: ProcessPageParams,
    langs: list[str],
    process: SimpleProcessTemplateLinkCallback,
    templates_seen: dict[str, int] | None = None,
    templates_changed: dict[str, int] | None = None,
    split_templates: Literal[True] | str | None = None,
    include_notforeign: bool = False,
):
    def process_one_param(obj):
        notes = []

        def getp(param):
            return getparam(obj.t, param)

        foreign = None
        latin = None
        match obj.param:
            case ("separate", foreign, latin):
                foreign = getp(foreign)
                latin = getp(latin)
            case ("separate-title", foreign_dest, latin):
                foreign = p.title
                latin = getp(latin)
            case ("inline", foreign_param, foreign_mod, latin_mod, inline_mod):
                foreign = inline_mod.mainval if foreign_mod is None else inline_mod.get_modifier(foreign_mod)
                latin = inline_mod.get_modifier(latin_mod)
            case ("notforeign"):
                pass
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

        newtext, actions = blib.process_one_page_links(
            p, ["fa", "fa-cls", "fa-ira", "prs"], process_param, templates_seen, templates_changed
        )
        if args.overall_comment:
            overall_comment = "%s: %s" % (args.overall_comment, "; ".join(blib.group_notes(actions)))
            return newtext, overall_comment
        else:
            return newtext, actions
        

def output_process_links_template_counts(templates_seen, templates_changed):
    msg("Templates seen:")
    for template, count in sorted(templates_seen.items(), key=lambda x: -x[1]):
        msg("  %s = %s" % (template, count))
    msg("Templates processed:")
    for template, count in sorted(templates_changed.items(), key=lambda x: -x[1]):
        msg("  %s = %s" % (template, count))


def find_page_text(pagename: str, pagemsg: PagemsgCallback, errandpagemsg: PagemsgCallback) -> str | None:
    page = Page(site, pagename)
    if not safe_page_exists(page, errandpagemsg):
        pagemsg("Page %s doesn't exist" % pagename)
        return None
    text = safe_page_text_or_none(page, errandpagemsg)
    if text is None:
        return None
    return text


def split_trailing_separator(sectext):
    mm = re.match(r"^(.*?\n)(\n*--+\n*)$", sectext, re.S)
    if mm:
        secbody, sectail = mm.group(1), mm.group(2)
    else:
        secbody = sectext
        sectail = ""
    return secbody, sectail


def split_trailing_categories(secbody, sectail):
    mm = re.match(
        r"^(.*?\n)(\n*(?:(?:\[\[(?:[Cc][Aa][Tt][Ee][Gg][Oo][Rr][Yy]|[Cc][Aa][Tt]):[^\[\]\n]+\]\]|\{\{(?:c|C|cat|cln|top|topic|topics|categorize|catlangname|catlangcode)\|[^{}\n]*\}\})\n*)*)$",
        secbody,
        re.S,
    )
    if mm:
        secbody, secbodytail = mm.group(1), mm.group(2)
        sectail = secbodytail + sectail
    return secbody, sectail


def split_trailing_separator_and_categories(sectext):
    # Extract off trailing separator
    secbody, sectail = split_trailing_separator(sectext)

    # Split off categories at end
    secbody, sectail = split_trailing_categories(secbody, sectail)

    return secbody, sectail


def force_two_newlines_in_secbody(secbody, sectail=""):
    m = re.search(r"\A(.*?)(\n*)\Z", secbody, re.S)
    assert m is not None  # Should always match
    secbody, secbody_finalnl = m.groups()
    secbody += "\n\n"
    sectail = secbody_finalnl + sectail
    return secbody, sectail


@dataclass
class SplitTextIntoSectionsResult:
    sections: list[str]
    sections_by_lang: dict[str, int]
    lang_list: list[tuple[int, str]]

    @property
    def langs(self):
        return dict(self.lang_list)


def split_text_into_sections(pagetext: str, pagemsg: PagemsgCallback | None) -> SplitTextIntoSectionsResult:
    """Split text into sections.
    Return a `SplitTextIntoSubsectionsResult` object, with fields as follows:
    * `sections` is a list of the text of the sections, where odd-numbered elements contain headers and even-numbered
      elements contain text between headers.
    * `sections_by_lang` is a dictionary from language name to the index of the section with that language.
    * `lang_list` is a list of tuples (index, language) for each section with a language header; the index is the
      index of the text of the section in the `sections` list.
    * `langs` is a dictionary mapping section indices to their language headers (without the equal signs). It
       is simply dict() called on `lang_list`.
    The original text can be reconstructed by concatenating the values of `sections` with a blank string between
    them."""
    header_equals = "=="
    sections = re.split(r"(^%s[^=\n]+%s[ \t]*\n)" % (header_equals, header_equals), pagetext, 0, re.M)
    sections_by_lang = {}
    lang_list = []
    for j in range(2, len(sections), 2):
        m = re.search(r"\A%s[ \t]*(.*?)[ \t]*%s[ \t]*\n\Z" % (header_equals, header_equals), sections[j - 1])
        if not m:
            if pagemsg:
                pagemsg("WARNING: Internal error: Can't match section header: %s" % (sections[j - 1].rstrip("\n")))
        else:
            seclang = m.group(1)
            lang_list.append((j, seclang))
            if seclang in sections_by_lang:
                if pagemsg:
                    pagemsg("WARNING: Found two %s sections, skipping second one" % seclang)
            else:
                sections_by_lang[seclang] = j
    return SplitTextIntoSectionsResult(sections, sections_by_lang, lang_list)


@dataclass
class SplitTextIntoSubsectionsResult:
    subsections: list[str]
    subsections_by_header: dict[str, list[int]]
    header_list: list[tuple[int, str]]
    levels: dict[int, int]

    @property
    def headers(self):
        return dict(self.header_list)


def make_section_header(header: str, level: int) -> str:
    """Make a section header named `header` with `level` equal signs. Ends in a newline."""
    equal_signs = "=" * level
    return "%s%s%s\n" % (equal_signs, header, equal_signs)


def split_text_into_subsections(
    secbody: str, pagemsg: PagemsgCallback | None, only_level: int | None = None, header_re: str | None = None
) -> SplitTextIntoSubsectionsResult:
    """Split `secbody` (the body of a language section, as returned by find_modifiable_lang_section()) into subsections.
    Return a `SplitTextIntoSubsectionsResult` object, with fields as follows:
    * `subsections` is a list of the text of the sections, where odd-numbered elements contain headers and even-numbered
      elements contain text between headers.
    * `subsections_by_header` is a dictionary from header name to a list of the indices (to the section text, not header
       text) of the sections with that header.
    * `header_list` is a list of tuples (index, header) for each section with a header; the index is the index of
      the text of the section in the `subsections` list.
    * `headers` is a dictionary mapping section indices to their headers (without the equal signs). It
       is simply dict() called on `header_list`.
    * `levels` is a dictionary mapping section indices to their header levels (as determined by the number of
      equal signs of the section header).
    The original language section body can be reconstructed by concatenating the values of `subsections` with a blank
    string between them.

    If `only_level` is given, only split on headers of that level; otherwise, split on headers of all levels.
    If `header_re` is given, it should be a regex to match headers to split on (anchored on both ends); otherwise, split
    on all headers."""
    header_equals = "=" * only_level if only_level is not None else "==+"
    if header_re is None:
        header_re = r"[^=\n]+"
    subsections = re.split(r"(^%s[ \t]*%s[ \t]*%s[ \t]*\n)" % (header_equals, header_re, header_equals), secbody, 0, re.M)
    header_list = []
    subsections_by_header = defaultdict(list)
    levels = {}
    for j in range(2, len(subsections), 2):
        m = re.search(r"\A(%s)[ \t]*(.*?)[ \t]*(%s)[ \t]*\n\Z" % (header_equals, header_equals), subsections[j - 1])
        if not m:
            if pagemsg:
                pagemsg(
                    "WARNING: Internal error: Can't match subsection header: %s" % (subsections[j - 1].rstrip("\n"))
                )
        else:
            left_equals, header, right_equals = m.groups()
            left_equals = len(left_equals)
            right_equals = len(right_equals)
            if left_equals != right_equals:
                if pagemsg:
                    pagemsg(
                        "WARNING: Found %s equalsigns on the left but %s equal signs on the right, assuming smaller one: %s"
                        % (left_equals, right_equals, subsections[j - 1].rstrip("\n"))
                    )
                num_equals = min(left_equals, right_equals)
            else:
                num_equals = left_equals
            levels[j] = num_equals
            header_list.append((j, header))
            subsections_by_header[header].append(j)
    return SplitTextIntoSubsectionsResult(subsections, subsections_by_header, header_list, levels)


@dataclass
class ModifiableLangSection:
    secs: SplitTextIntoSectionsResult
    j: int
    secbody: str
    sectail: str
    has_non_lang: bool
    force_final_nls: bool = False

    @property
    def sections(self):
        return self.secs.sections

    def props(self):
        return self.sections, self.j, self.secbody, self.sectail

    def rebuild(self, secbody: str | None = None, sectail: str | None = None) -> str:
        """Rebuild the page text from the current state of the language section."""
        if secbody is not None:
            self.secbody = secbody
        if sectail is not None:
            self.sectail = sectail
        stripped_secbody = self.secbody.rstrip("\n") if self.force_final_nls else self.secbody
        self.sections[self.j] = stripped_secbody + self.sectail
        return "".join(self.sections)


def find_modifiable_lang_section(
    text: str, langname: str | None, pagemsg: PagemsgCallback | None, force_final_nls: bool = False,
    auto_partial_page: bool = True, allow_missing: bool = False,
) -> ModifiableLangSection | None:
    """Find the section for the language `lang` in `text` (the text of the page), returning values so that the
    language-specific text can be modified and then the page as a whole put back together in preparation for saving.
    Return None if the language can't be found; otherwise, return a `ModifiableLangSection` class containing properties
    of the page as a whole and the section containing the language in `langname`, so that changes can be made to the
    language's section and the page rebuilt. The following are the most relevant properties:
    * `sections` contains the per-language sections, split by `split_text_into_sections()`. This means that
      odd-numbered sections contain language headers (ending in a newline) and even-numbered sections contain
      per-language content, except for section 0, which contains content at the top of the page before all languages.
      Concatenating the text of `sections` together produces the original page.
    * `j` points to the section containing the content of the language in question.
    * The text of this section has been split into `secbody` and `sectail`, where `sectail` contains any trailing
      categories and separator, and `secbody` contains the remainder of the section text. Normally concatenating
      `secbody` and sectail` produces the same as `sections[j]`, i.e. the content of the language in question. If this
      content ends in one or more newlines, `secbody` will normally end in exactly one newline, with the remaining
      newlines in `sectail`; otherwise `secbody` will not end in a newline. If you want to replace `secbody` in its
      entirety, rearrange language sections or subsections, or generally work with `secbody` while not having to worry
      about tracking or messing up final newlines, you should use `force_final_nls=True`; see below.
    * `has_non_lang` is True if any sections for other languages are encountered.

    If `langname` is None, the passed-in `text` is assumed to already contain only the text of the appropriate language
    (as, for example, if find_regex.py is run with the '--lang LANGNAME' option set). The function won't look for
    a language-specific section but will still separate off trailing categories and separators.

    If `force_final_nls` is given, any newlines in `secbody` will be moved to `sectail`, and then exactly two newlines
    will be appended to `secbody`. Since non-final sections and subsections normally end in two newlines, this makes
    final and non-final sections and subsections have consistent whitespace so they can be freely rearranged. In such a
    case, to reconstruct `sections[j]` (the content of the language), you have to do `secbody.rstrip("\n") + sectail`;
    although rather than doing this yourself, it is recommended to use `rebuild`, which lets you pass in a modified
    `secbody` and correctly reconstructs the entire page, stripping newline padding if needed.

    The code to call this function should normallly look like this:

    # use force_final_nls=True if you are going to be rearranging or replacing `secbody`
    modsec = blib.find_modifiable_lang_section(text, langname, pagemsg)
    if modsec is None:
        return
    [do changes to `modsec.secbody` as appropriate]
    text = modsec.rebuild(secbody=<change secbody>)

    A possible workflow for using this function in combination with split_text_into_subsections() to modify a particular
    subsection would be:

    modsec = blib.find_modifiable_lang_section(text, langname, pagemsg, force_final_nls=True)
    if modsec is None:
        return

    subsecs = blib.split_text_into_subsections(modsec.secbody, pagemsg)
    for k, header in subsecs.header_list:  # Loop over content subsections
        if header == "Declension":
            parsed = blib.parse_text(subsecs.subsections[k])
            for t in parsed.filter_templates():
                [etc.]
            subsecs.subsections[k] = str(parsed)

    text = modsec.rebuild(secbody="".join(subsecs.subsections))

    This first finds the appropriate language section, then splits it into subsections, then modifies the "Declension"
    subsection, then puts everything back together. Note that `force_final_nls=True` is used to ensure that we can
    reliably swap two sections or subsections even if one of them occurs at the very end of the page (final newlines
    are automatically stripped by MediaWiki).

    If `auto_partial_page` is given (which by default it is), and a language name is specified in `langname`, the
    function will automatically behave as if None is specified for the language name if no level-2 sections are found
    on the page. This makes it possible to run a language-specific script on the output of `find_regex.py --lang LANG`,
    which contains only the text of the language without any L2 language header.

    Normally, if the language is not found on the page, `None` is returned. If `allow_missing` is given, however,
    the same structure is returned as if the language were found, but `j` is negative; specifically, it is the negative
    of the insertion point in `sections` where the a new language section for this language should be inserted. This
    works because the insertion point is always an odd number."""

    if auto_partial_page and langname is not None and not re.search(r"^==[^=\n].*==[ \t]*\n", text, re.M):
        langname = None
    if langname is None:
        sections = [text]
        secs = SplitTextIntoSectionsResult(sections, {}, [])
        j = 0
        has_non_lang = False
        secbody, sectail = split_trailing_separator_and_categories(sections[j])
    else:
        secs = split_text_into_sections(text, pagemsg)
        sections = secs.sections
        if langname not in secs.sections_by_lang:
            if allow_missing:
                # Only import lang_utils now to avoid a circular import error
                from .lang_utils import langname_key
                normalized_langname = langname_key(langname)
                for j, seclangname in secs.lang_list:
                    normalized_seclangname = langname_key(seclangname)
                    if normalized_seclangname > normalized_langname:
                        # The j we iterate over is always >= 2, -(j - 1) is always negative.
                        j = -(j - 1) # j - 1 is the insertion point
                        secbody = ""
                        sectail = ""
                        has_non_lang = len(secs.sections_by_lang) > 0
            else:
                if pagemsg:
                    pagemsg("WARNING: Can't find %s section, skipping" % langname)
                return None
        else:
            j = secs.sections_by_lang[langname]
            has_non_lang = len(secs.sections_by_lang) > 1
            secbody, sectail = split_trailing_separator_and_categories(sections[j])

    if force_final_nls:
        secbody, sectail = force_two_newlines_in_secbody(secbody, sectail)

    return ModifiableLangSection(secs, j, secbody, sectail, has_non_lang, force_final_nls)


def map_etym_sections(secbody: str, pagemsg: PagemsgCallback, fn: Callable[[str | None, str], str | None]) -> str:
    """Map a function over 'Etymology N' sections on a page.
    The function is called with two arguments, the etymology section number (as a string) and the text of the etymology
    section, and should return the new text (or None for no change). The resulting return values will be pasted together
    and returned as the overall return value. If there are no separate 'Etymology N' sections, the function will be
    called only once with None as the section number, along with the entire value of `secbody`."""
    etym_secs = split_text_into_subsections(secbody, pagemsg, only_level=3, header_re="Etymology [0-9.]+")
    etym_sections = etym_secs.subsections
    if len(etym_sections) > 1:
        if len(etym_sections) < 5:
            pagemsg("WARNING: Malformed 'Etymology N' sections on page; saw only one such section")
        for k, header in etym_secs.header_list:
            m = re.search("^Etymology ([0-9.]+)$", header)
            assert m is not None  # should always match due to header_re above
            fnret = fn(m.group(1), etym_sections[k])
            if fnret is not None:
                etym_sections[k] = fnret
        return "".join(etym_sections)
    else:
        fnret = fn(None, secbody)
        if fnret is not None:
            return fnret
        return secbody


def add_new_l2_section(text: str, pagemsg: PagemsgCallback, langname: str, l2sec: str) -> tuple[str, list[str]]:
    """Add a new L2 section to a page not containing the language in question.

    `langname` is the language of the L2 section in `l2sec`, which should begin with the appropriate language header.
    An internal error will be thrown if the language in `langname` is already found in `text` (the text of the page).

    Return a tuple of `(newtext, changelog_notes)` where `newtext` is the changed text of the page and `notes` is a
    list of changelog notes to be used to construct the page's changelog.

    A typical workflow looks like this:

    header_pos = <appropriate capitalized part of speech header>
    newposbody = <construct body of new entry>
    newpos = "===%s===\n" % header_pos + newposbody
    # This will be needed below when adding a new etym section to an existing entry in the language
    newposl4 = "====%s====\n" % header_pos + newposbody
    newl2sec = "==%s==\n\n" % langname + newpos

    # Pass None for pagemsg to suppress warning on lang section not found.
    modsec = blib.find_modifiable_lang_section(text, langname, None, force_final_nls=True)
    if modsec is None:
        return blib.add_new_l2_section(text, pagemsg, langname, newl2sec)

    <handle an existing entry in the language; depending on what's present, you may need to do nothing; add a new
     POS entry in an existing Etymology section; wrap the existing entry in Etymology 1 and add an Etymology 2 entry;
     add an Etymology 3, 4, etc. entry when 2 or more Etymology N entries already exist; etc.>"""
    notes = []

    l2sec = l2sec.rstrip("\n")

    if not text:
        pagemsg("Creating new %s page" % langname)
        notes.append("create new %s page" % langname)
        return l2sec, notes

    # Pass None for pagemsg to suppress warning on lang section not found.
    modsec = find_modifiable_lang_section(text, langname, None, allow_missing=True)
    assert modsec is not None  # should never return None when allow_missing is True
    if modsec.j >= 0:
        raise RuntimeError(
            "Internal error: add_new_l2_section called for langname '%s' that exists on page" % langname
        )

    if not modsec.has_non_lang:
        if text.lower().startswith("#redirect"):
            pagemsg("WARNING: Overwriting hard redirect with new %s language section; converting redirect to {{also}}" %
                    langname)
            notes.append("overwrite hard redirect with new %s language section, converting redirect to {{also}}" %
                         langname)
            text = re.sub(
                r"#redirect *\[\[(.*?)\]\] *(<!--.*?--> *)*\n*", r"{{also|\1}}\n", text, 0, re.I
            )
        else:
            pagemsg("WARNING: Adding %s language section to non-empty page without existing language sections; page contents is <<%s>>" %
                    (langname, text.replace("\n", r"\n")))
            notes.append("add %s language section to non-empty page without existing language sections" % langname)
            text += "\n"
        return text + l2sec, notes

    j = -modsec.j
    modsec_langs = modsec.secs.langs
    if j + 1 in modsec_langs:
        pagemsg("Inserting %s lang section before %s entry" % (langname, modsec_langs[j + 1]))
        notes.append("insert %s lang section before %s entry" % (langname, modsec_langs[j + 1]))
        modsec.sections[j : j] = [l2sec + "\n\n"]
        return "".join(modsec.sections), notes
    else:
        pagemsg("Appending %s lang section at end of page" % langname)
        notes.append("append %s lang section at end of page" % langname)
        return text + "\n\n" + l2sec, notes


def replace_in_text(
    text, curr, repl, pagemsg, count=-1, no_found_repl_check=False, abort_if_warning=False, is_re=False
):
    if is_re:
        m = re.search(curr, text, re.M)
        if not m:
            pagemsg("WARNING: Unable to locate regexp: %s" % curr)
            return text, False
        curr = m.group(0)
    else:
        found_curr = curr in text
        if not found_curr:
            pagemsg("WARNING: Unable to locate current text: %s" % curr)
            return text, False
    if not no_found_repl_check and repl:
        found_repl = repl in text
        if found_repl:
            pagemsg("WARNING: Already found replacement text: %s" % repl)
            return text, False
    newtext = text.replace(curr, repl, count)
    newtext_text_diff = len(newtext) - len(text)
    repl_curr_diff = len(repl) - len(curr)
    if repl_curr_diff == 0:
        if newtext_text_diff != 0:
            pagemsg(
                "WARNING: Something wrong, no change in text length during replacement but expected change: Expected length change=%s, actual=%s, curr=%s, repl=%s"
                % (repl_curr_diff, newtext_text_diff, curr, repl)
            )
            if abort_if_warning:
                return text, False
    else:
        ratio = float(newtext_text_diff) / repl_curr_diff
        if ratio == int(ratio):
            if int(ratio) > 1:
                pagemsg("WARNING: Replaced %s occurrences of curr=%s with repl=%s" % (int(ratio), curr, repl))
                if abort_if_warning:
                    return text, False
        else:
            pagemsg(
                "WARNING: Something wrong, length mismatch during replacement: Expected length change=%s, actual=%s, ratio=%.2f, curr=%s, repl=%s"
                % (repl_curr_diff, newtext_text_diff, ratio, curr, repl)
            )
            if abort_if_warning:
                return text, False
    text = newtext
    return text, True


def split_generate_args(tempresult: str) -> dict[str, str]:
    splitargs = {}
    for arg in re.split(r"\|", tempresult):
        values = arg.split("=")
        if len(values) != 2:
            errandmsg("WARNING: Bad value '%s' during split_generate_args" % values)
        else:
            name, value = values
            value = value.replace("<!>", "|").replace("<->", "=")
            # With manually specified declensions, we get back "-" for unspecified
            # forms, which need to be omitted; otherwise they're automatically omitted.
            if value != "-":
                splitargs[name] = value
    return splitargs


def compare_new_and_old_template_forms(
    origt,
    newt,
    generate_old_forms,
    generate_new_forms,
    pagemsg,
    errandpagemsg,
    already_split=False,
    show_all=False,
    no_warn_on_mismatch=False,
):
    bad = False
    old_result = generate_old_forms()
    if old_result is None:
        errandpagemsg("WARNING: Error generating old forms, can't compare")
        return False
    old_forms = old_result if already_split else split_generate_args(old_result)
    new_result = generate_new_forms()
    if new_result is None:
        errandpagemsg("WARNING: Error generating new forms, can't compare")
        return False

    def warn(txt):
        if no_warn_on_mismatch:
            pagemsg(txt)
        else:
            pagemsg("WARNING: " + txt)

    new_forms = new_result if already_split else split_generate_args(new_result)
    for form in set(old_forms.keys()) | set(new_forms.keys()):
        if form not in new_forms:
            warn(
                "for original %s and new %s, form %s=%s in old forms but missing in new forms"
                % (origt, newt, form, old_forms[form])
            )
            bad = True
            if not show_all:
                return False
            continue
        if form not in old_forms:
            warn(
                "for original %s and new %s, form %s=%s in new forms but missing in old forms"
                % (origt, newt, form, new_forms[form])
            )
            bad = True
            if not show_all:
                return False
            continue
        nforms = new_forms[form]
        if type(nforms) is list:
            nforms = set(nforms)
        oforms = old_forms[form]
        if type(oforms) is list:
            oforms = set(oforms)
        if nforms != oforms:
            warn(
                "for original %s and new %s, form %s=%s in old forms but =%s in new forms"
                % (origt, newt, form, old_forms[form], new_forms[form])
            )
            bad = True
            if not show_all:
                return False
            continue
    if not bad:
        pagemsg("%s and %s have same forms" % (origt, newt))
    return not bad


def find_defns(text, langcode):
    lines = text.split("\n")
    defns = []
    for line in lines:
        if not line.startswith("#"):
            continue
        if line.startswith("#:") or line.startswith("#*"):
            line = re.sub("^#[*:]+ *", "", line)
            line = re.sub(r"\{\{uxi?\|%s\|((?:[^{}]|\{\{.*?\}\})+)\}\}" % langcode, r"ux:\1", line)
        else:
            line = re.sub("^# *", "", line)

        def convert_to_parens(m):
            labels = m.group(1).split("|")
            return "".join("(%s)" % label for label in labels)

        line = re.sub(r"\{\{lb\|%s\|(.*?)\}\} *" % langcode, convert_to_parens, line)
        line = line.replace(";", r"\;")
        defns.append(line)
    return defns


class WikiDumpHandler(xml.sax.ContentHandler):
    def __init__(self, pagecallback):
        self.pagecallback = pagecallback
        self.title = ""
        self.text = []
        self.cur = None

    def startElement(self, name, attrs):
        if name == "title":
            self.cur = "title"
            self.title = ""
        elif name == "text":
            self.cur = "text"
            self.text = []

    def endElement(self, name):
        if name == "text":
            self.pagecallback(self.title, "".join(self.text))
        self.cur = None

    def characters(self, content):
        if self.cur == "title":
            self.title += content
        elif self.cur == "text":
            self.text.append(content)


class DumpExitException(Exception):
    pass


def parse_dump(fp, pagecallback, start: PagePrefix = None, end: PagePrefix = None, skip_ignorable_pages=False):
    item_handler = ProcessItems(start=start, end=end, skip_ignorable_pages=skip_ignorable_pages)

    def mycallback(title, text):
        retval = item_handler.should_process(title)
        if retval is None:
            raise DumpExitException
        if retval != False:
            pagecallback(retval, title, text)

    handler = WikiDumpHandler(mycallback)
    try:
        xml.sax.parse(fp, handler)
    except DumpExitException as e:
        return


def yield_text_from_find_regex(lines, verbose):
    in_multiline = False
    comment = None
    while True:
        try:
            line = next(lines)
        except StopIteration:
            break
        if in_multiline and re.search("^-+ end text -+$", line):
            in_multiline = False
            yield pagenum, pagename, "".join(templines), comment
            comment = None
        elif in_multiline:
            if line.rstrip("\n").endswith(":"):
                if verbose:
                    errmsg("WARNING: Possible missing ----- end text -----: %s" % line.rstrip("\n"))
            templines.append(line)
        else:
            line = line.rstrip("\n")
            # if line.endswith(':'):
            #  pagename = "Template:%s" % line[:-1]
            #  in_multiline = True
            #  templines = []
            # else:
            m = re.search(
                "^Page ([0-9]+) (.*): (?:Would save with comment|Skipped, no changes; previous comment) = (.*)$", line
            )
            if m:
                comment_pagenum, comment_pagename, comment = m.groups()
                comment_pagenum = int(comment_pagenum)
            else:
                m = re.search("^Page ([0-9]+) (.*): -+ begin text -+$", line)
                if m:
                    pagenum, pagename = m.groups()
                    pagenum = int(pagenum)
                    if comment is not None and (pagenum != comment_pagenum or pagename != comment_pagename):
                        errmsg(
                            "WARNING: Processing text for index %s, page '%s' but saw comment '%s' for different index %s, page '%s'; ignoring"
                            % (pagenum, pagename, comment, comment_pagenum, comment_pagename)
                        )
                        comment = None
                    in_multiline = True
                    templines = []
                elif verbose:
                    msg("Skipping: %s" % line)


def yield_text_from_begin_end(lines, verbose):
    for lineno, line in enumerate(lines):
        line = line.rstrip("\n")
        m = re.match(r"^Page ([^ ]+) (.*?): .*?<begin> (.*?) <end>.*$", line)
        if not m:
            msg("Line %s: WARNING: Unable to parse line: [%s]" % (lineno + 1, line))
            continue
        pagenum, pagename, text = m.groups()
        if re.search("^[0-9]+$", pagenum):
            pagenum = int(pagenum)
        yield pagenum, pagename, undo_escape_newline(text)


def yield_text_from_diff(lines, verbose):
    in_multiline = False
    while True:
        try:
            line = next(lines)
        except StopIteration:
            break
        if in_multiline and re.search("^Page [0-9]+", line):
            in_multiline = False
            yield pagenum, pagename, "".join(templines)
        elif in_multiline:
            templines.append(line)
        else:
            line = line.rstrip("\n")
            m = re.search("^Page ([0-9]+) (.*): Diff:$", line)
            if m:
                pagenum = m.group(1)
                pagename = m.group(2)
                in_multiline = True
                templines = []
            elif verbose:
                msg("Skipping: %s" % line)


def yield_pages_from_previous_output(lines, verbose):
    prev_pagenum = None
    prev_pagename = None
    while True:
        try:
            line = next(lines)
        except StopIteration:
            break
        line = line.rstrip("\n")
        m = re.search("^Page ([0-9]+) (.*?): ", line)
        if m:
            pagenum = int(m.group(1))
            pagename = m.group(2)
            if pagenum != prev_pagenum or pagename != prev_pagename:
                yield pagenum, pagename
            prev_pagenum = pagenum
            prev_pagename = pagename


def do_process(q, iolock, process):
    while True:
        item = q.get()
        if item is None:
            break
        process(item, iolock)


def process_in_parallel(generator, process, num_workers=5):
    q = mp.Queue(maxsize=num_workers)
    iolock = mp.Lock()
    pool = mp.Pool(num_workers, initializer=do_process, initargs=(q, iolock, process))
    for index, item in enumerate(generator):
        q.put(item)  # blocks until q below its max size
        with iolock:
            msg("Queued item #%s" % (index + 1))
    for _ in range(num_workers):  # tell workers we're done
        q.put(None)
    pool.close()
    pool.join()


# From wikibooks
def levenshtein(s1, s2):
    if len(s1) < len(s2):
        return levenshtein(s2, s1)

    # len(s1) >= len(s2)
    if len(s2) == 0:
        return len(s1)

    previous_row = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1):
        current_row = [i + 1]
        for j, c2 in enumerate(s2):
            insertions = (
                previous_row[j + 1] + 1
            )  # j+1 instead of j since previous_row and current_row are one character longer
            deletions = current_row[j] + 1  # than s2
            substitutions = previous_row[j] + (c1 != c2)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row

    return previous_row[-1]
