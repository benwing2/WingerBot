#!/usr/bin/env python3

import argparse, pywikibot
epilog="""
This allows you to upload one or more files to Wiktionary, especially Lua files, and optionally run an entry point.

Positional parameters specify the modules to upload; each can be a local file ending in `.lua`,
optionally followed by a semicolon and the name of the remote module. By default, the remote name
is formed by stripping the `.lua` suffix and prepending `--remote-module-prefix` (normally `Module:`, 
which you don't need to change) followed by `--remote-user-prefix` (which is used to isolate uploaded
files in userspace). Files not ending in `.lua` will have `--remote-user-prefix` prepended by will
otherwise be unchanged. To change the remote name, put it after a semicolon after the local file.
If the remote name contains a colon, it will be used directly; otherwise, it will be prefixed with
`--remote-user-prefix`, and further with `--remote-module-prefix` if the local name ends in `.lua`.
To override this and place a file in mainspace, precede the remote name with a colon.

To invoke an entry point in a given file, either directly specify the template to evaluate using
`--template`; or use `--module` to specify the module name (which will be prefixed with
`--remote-user-prefix` if it doesn't contain a colon), `--entry-point` to specify the function name
in the module, and `--arguments` (separated by a vertical bar) to specify any arguments. Note that the
specified function must be written to accept a `frame` parameter and extract the arguments from it
(e.g. `frame.args[1] for the first numbered parameter, `frame.args.text` for a parameter named `text`,
etc.). If neither `--entry-point` nor `--template` is given, no code will be evaluated; only uploading
will happen.

For example, consider the situation where you have a module that generates Icelandic IPA pronunciations
from respelling, locally named `is-IPA.lua`. You can upload the file, invoke an entry point `to_IPA_bot()`
(which is assumed to accept a `frame` argument) and pass it positional argument `rafmagn` (the spelling)
and named argument `dialect=eastern`, as follows:

python %(prog)s --module is-IPA --entry-point to_IPA_bot --arguments 'rafmagn|dialect=eastern' is-IPA.lua

This will upload local file `is-IPA.lua` into a Wiktionary file named `Module:REMOTE-USER-PREFIX:is-IPA`
and construct a template of the form `{{#invoke:REMOTE-USER-PREFIX:is-IPA|to_IPA_bot|rafmagn|dialect=eastern}}`,
invoking it and returning its output on stdout.

As another example, imagine you have a local module `is-IPA.lua` as above, and in addition you have
a module of testcases `is-IPA-testcases.lua` and a driver module `is-IPA-testcases-driver.lua` needed to
run the testcases.


{{#invoke:User:Benwing2/run-lua/is-IPA/testcases|run_tests|differs_at=1|comments=1}}


"""
parser = argparse.ArgumentParser(description="Upload a Lua file to Wiktionary and run an entry point.")
parser.add_argument("--remote-user-prefix", help="Remote prefix to use to isolate uploaded files.",
                    default="User:Benwing2/run-lua/")
parser.add_argument("--remote-module-prefix", help="Prefix added to the beginning of files ending in `.lua` to indicate that they are modules. The `.lua` will be removed by default.",
                    default="Module:")
parser.add_argument("--summary", help="Changelog summary.", default="Save uploaded file")
parser.add_argument("--module", help="Module to invoke, normally without any prefixes.")
parser.add_argument("--entry-point", help="Function to run. Use --arguments to specify the function's arguments. Alternative, specify a template to expand using --template.")
parser.add_argument("--arguments", help="Arguments of function to run, separated by a vertical bar.")
parser.add_argument("--template", help="Template to expand, e.g. `{{User:Benwing2/run-lua/is-IPA|allt}}`.")
parser.add_argument("--pagetitle", help="Default pagetitle when running entry point.")
parser.add_argument("files", nargs="*", help="Files to upload, optionally of the form LOCAL;REMOTE give the uploaded file a different remote name.")

remote_module = args.remote_prefix + args.remote_name
remote_pagename = "Module:" + remote_module
template = args.template
if not template:
    if not args.entry_point:
        raise ValueError("--template or --entry-point must be specified")
    arguments = "|" + args.arguments if args.arguments else ""
    template = "{{#invoke:%s|%s%s}}" % (remote_module, args.entry_point, arguments)
site = pywikibot.Site()
local_contents = open(args.local_file).read()
page = pywikibot.Page(site, remote_pagename)
page.text = local_contents
page.save(summary=args.summary)
pagetitle = args.pagetitle or remote_pagename
print(site.expand_text(template, title=pagetitle))