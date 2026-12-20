local export = {}

local uxquote_module = "Module:User:Benwing2/uxquote"

local insert = table.insert
local rfind = mw.ustring.find

--[==[
Implementation of {{tl|ux}}, {{tl|quote}}, {{tl|collocation}}~{{tl|co}} and variants.

Invocation arguments:
* {{para|quote}}: Use {{para|quote|1}} to specify that this is a quotation.
* {{para|inline}}: Use {{para|inline|1}} to specify that this should be displayed inline, and {{para|inline|auto}} to
  indicate that inline or multiline display should automatically be chosen.
* {{para|nocat}}: Use {{para|nocat|1}} to disable categorization.
* {{para|class}}: Use {{para|class|collocation}} for collocations.
]==]
function export.uxquote_t(frame)
	local boolean = {type = "boolean"}
	local language = {type = "language"}
	local script = {type = "script"}
	local inline_param = {type = "boolean or string", set = {"auto"}}

	-- Invocation arguments (passed in the template #invoke call).
	local iargs = require("Module:parameters").process(frame.args, {
		quote = true,
		inline = inline_param,
		nocat = boolean,
		class = true,
	})

	local parent_args = frame:getParent().args

	-- Template (parent) arguments.
	local args = require("Module:parameters").process(parent_args, {
		-- Uxquote text parameters
		[1] = {required = true, type = "language"},
		[2] = true,
		termlang = language,
		tr = true,
		tr_nocap = boolean,
		transliteration = {alias_of = "tr", deprecated = true},
		ts = true,
		transcription = {alias_of = "ts", deprecated = true},
		sc = script,
		url = true,
		norm = true,
		normalization = {alias_of = "norm", deprecated = true},
		normsc = script,
		normurl = true,
		subst = true,
		q = {replaced_by = false, instead = "use |qq= or |ll= for right qualifiers/labels, or |l= for left labels; |q= will be restored for left qualifiers in a month or so (from 2026-12-12)"},
		qq = {type = "qualifier"},
		l = {type = "labels"},
		ll = {type = "labels"},
		ref = {type = "references"},
		addl = true,

		-- Uxquote audio parameters
		audio = true,

		-- Translation of uxquote text
		[3] = true,
		t = {alias_of = 3},
		turl = true,
		translation = {alias_of = 3, deprecated = true},
		lit = true,
		liturl = true,

		-- Original text, if the uxquote is a translation
		orig = true,
		origlang = language,
		origtr = true,
		origtr_nocap = boolean,
		origts = true,
		origsc = script,
		origurl = true,
		orignorm = true,
		orignormsc = script,
		orignormurl = true,
		origsubst = true,
		origq = {type = "qualifier"},
		origqq = {type = "qualifier"},
		origl = {type = "labels"},
		origll = {type = "labels"},
		origref = {type = "references"},
		origaddl = true,

		-- Citation-related parameters; for anything more complex, use {{quote-*}}
		source = true,
		footer = true,

		-- Formatting parameters
		inline = inline_param,
		brackets = boolean,
		pagename = true, -- override the pagename for sandbox/documentation purposes
		collapsed = boolean,

		-- Categorization parameters
		nocat = not iargs.nocat and boolean or nil,
		sort = true,
	})

	local lang = args[1]
	local sc = args.sc
	local normsc = args.normsc
	if normsc and not args.norm then
		error("Cannot specify normsc= without norm=")
	end

	local termlang = args.termlang
	if termlang then
		if not args.qq then
			args.qq = {}
		end
		insert(args.qq, 1, "in " .. lang:getCanonicalName())
	end

	local origlang, origsc, orignormsc
	if args.orig then
		origlang = args.origlang
		if not args.origqq then
			args.origqq = {}
		end
		insert(args.origqq, 1, "in " .. origlang:getCanonicalName())
		origsc = args.origsc
		orignormsc = args.orignormsc
		if orignormsc and not args.orignorm then
			error("Cannot specify orignormsc= without orignorm=")
		end
	else
		for _, noparam in ipairs { "origlang", "origtr", "origtr_nocap", "origts", "origsc", "orignorm", "orignormsc", "origsubst",
			"origref" } do
			if args[noparam] then
				error(("Cannot specify %s= without orig="):format(noparam))
			end
		end
		if args.origq and args.origq[1] then
			error("Cannot specify origq= without orig=")
		end
		if args.origqq and args.origqq[1] then
			error("Cannot specify origqq= without orig=")
		end
	end

	local inline = args.inline
	if args.inline == nil then
		inline = iargs.inline
	end

	local data = {
		lang = lang,
		termlang = termlang,
		inline = inline,
		collapsed = args.collapsed,
		quote = iargs.quote,
		audio = args.audio,
		source = args.source,
		footer = args.footer,
		nocat = args.nocat or iargs.nocat,
		brackets = args.brackets,
		pagename = args.pagename,
		sortkey = args.sort,
		class = iargs.class,
		text = {{text = args[2], sc = sc, url = args.url,
				 subst = args.subst, tr_nocap = args.tr_nocap, qq = args.qq, l = args.l, ll = args.ll,
				 refs = args.ref, addl = args.addl}},
		norm = args.norm and {{text = args.norm, sc = normsc}} or nil,
		t = args[3] and {{text = args[3], url = args.turl, urlparam = "turl"}} or nil,
		lit = args.lit and {{text = args.lit, url = args.liturl}} or nil,
		tr = args.tr,
		ts = args.ts,
		orig = args.orig and {
			lang = origlang,
			text = {{text = args.orig, sc = origsc, url = args.origurl,
				 subst = args.origsubst, tr_nocap = args.origtr_nocap, q = args.origq, qq = args.origqq, l = args.origl, ll = args.origll,
				 refs = args.origref, addl = args.origaddl}},
			norm = args.orignorm and {{text = args.orignorm, sc = orignormsc, url = args.orignormurl}} or nil,
			tr = args.origtr,
			ts = args.origts,
		} or nil,
	}

	return require(uxquote_module).format_uxquote(data)
end

local ignore_prefixes = {"User:", "Talk:",
	"Wiktionary:Beer parlour", "Wiktionary:Translation requests",
	"Wiktionary:Grease pit", "Wiktionary:Etymology scriptorium",
	"Wiktionary:Information desk", "Wiktionary:Tea room",
	"Wiktionary:Requests for", "Wiktionary:Votes"
}

--[==[
Return true if a page should be ignored when making bot changes. This includes user pages, talk pages in all namespaces,
and Wiktionary discussion pages.
]==]
function export.page_should_be_ignored(page)
	-- Ignore user pages, talk pages and certain Wiktionary pages
	for _, ip in ipairs(ignore_prefixes) do
		if rfind(page, "^" .. ip) then
			return true
		end
	end
	if rfind(page, " talk:") then
		return true
	end
	return false
end

--[==[
Template implementation to return whether a page should be ignored when making bot changes. This includes user pages,
talk pages in all namespaces, and Wiktionary discussion pages. Returns the string {"true"} if so, or an empty string
otherwise.
]==]
function export.page_should_be_ignored_t(frame)
	return export.page_should_be_ignored(frame.args[1]) and "true" or ""
end

return export
