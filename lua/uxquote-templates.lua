local export = {}

local uxquote_module = "Module:uxquote"
local yesno_module = "Module:yesno"

local insert = table.insert
local rfind = mw.ustring.find

local function track(page)
	require("Module:debug/track")("uxquote/templates/" .. page)
	return true
end

function export.uxquote_t(frame)
	local boolean = {type = "boolean"}
	local list = {list = true}
	local language = {type = "language"}
	local script = {type = "script"}

	-- Invocation arguments (passed in the template #invoke call).
	local iargs = require("Module:parameters").process(frame.args, {
		["quote"] = true,
		["inline"] = true,
		["nocat"] = boolean,
		["class"] = true,
	})

	local parent_args = frame:getParent().args
	if parent_args.qualifier then
		track("qualifier")
	end

	-- Template (parent) arguments.
	local args = require("Module:parameters").process(parent_args, {
		-- Uxquote text parameters
		[1] = {required = true, type = "language"},
		[2] = true,
		["termlang"] = language,
		["tr"] = true,
		["transliteration"] = {alias_of = "tr", deprecated = true},
		["ts"] = true,
		["transcription"] = {alias_of = "ts", deprecated = true},
		["sc"] = script,
		["url"] = true,
		["norm"] = true,
		["normalization"] = {alias_of = "norm", deprecated = true},
		["normsc"] = script,
		["normurl"] = true,
		["subst"] = true,
		["q"] = list,
		["qualifier"] = {alias_of = "q", list = false, deprecated = true},
		["qq"] = list,
		["oldref"] = true,
		["ref"] = {alias_of = "oldref", deprecated = true}, -- FIXME, switch to normal ref= handling

		-- Uxquote audio parameters
		["audio"] = true,

		-- Translation of uxquote text
		[3] = true,
		["t"] = {alias_of = 3},
		["turl"] = true,
		["translation"] = {alias_of = 3, deprecated = true},
		["lit"] = true,
		["liturl"] = true,

		-- Original text, if the uxquote is a translation
		["orig"] = true,
		["origlang"] = language,
		["origtr"] = true,
		["origts"] = true,
		["origsc"] = script,
		["origurl"] = true,
		["orignorm"] = true,
		["orignormsc"] = script,
		["orignormurl"] = true,
		["origsubst"] = true,
		["origq"] = list,
		["origqq"] = list,
		["origoldref"] = true,
		["origref"] = {alias_of = "origoldref", deprecated = true},

		-- Citation-related parameters; for anything more complex, use {{quote-*}}
		["source"] = true,
		["footer"] = true,

		-- Formatting parameters
		["inline"] = true,
		["brackets"] = boolean,

		-- Categorization parameters
		["nocat"] = boolean,
		["sort"] = true,
	})

	local lang = args[1]
	local sc = args.sc
	local normsc = args.normsc
	if normsc and not args.norm then
		error("Cannot specify normsc= without norm=")
	end

	if #args.qq > 0 then
		track("qq")
	end
	if #args.q > 0 then
		track("q")
	end

	local termlang = args.termlang
	if termlang then
		insert(args.qq, 1, "in " .. lang:getCanonicalName())
	end

	local origlang, origsc, orignormsc
	if args.orig then
		origlang = args.origlang
		insert(args.origqq, 1, "in " .. origlang:getCanonicalName())
		origsc = args.origsc
		orignormsc = args.orignormsc
		if orignormsc and not args.orignorm then
			error("Cannot specify orignormsc= without orignorm=")
		end
	else
		for _, noparam in ipairs { "origlang", "origtr", "origts", "origsc", "orignorm", "orignormsc", "origsubst",
			"origref" } do
			if args[noparam] then
				error(("Cannot specify %s= without orig="):format(noparam))
			end
		end
		if #args.origq > 0 then
			error("Cannot specify origq= without orig=")
		end
		if #args.origqq > 0 then
			error("Cannot specify origqq= without orig=")
		end
	end

	local inline = args.inline or iargs.inline
	if inline ~= "auto" then
		inline = require(yesno_module)(inline)
	end

	local data = {
		lang = lang,
		termlang = termlang,
		sc = sc,
		normsc = normsc,
		text = args[2],
		url = args.url,
		translation = args[3],
		translationurl = args.turl,
		translationurlparam = "turl",
		transliteration = args.tr,
		transcription = args.ts,
		normalization = args.norm,
		inline = inline,
		oldref = args.oldref,
		quote = iargs.quote,
		lit = args.lit,
		liturl = args.liturl,
		subst = args.subst,
		-- FIXME, change to left and right qualifiers
		qq = #args.qq > 0 and args.qq or args.q,
		audio = args.audio,
		source = args.source,
		footer = args.footer,
		nocat = args.nocat or iargs.nocat,
		brackets = args.brackets,
		sortkey = args.sort,
		class = iargs.class,

		-- Original text, if the uxquote is a translation
		orig = args.orig,
		origlang = origlang,
		origtr = args.origtr,
		origts = args.origts,
		origsc = origsc,
		origurl = args.origurl,
		orignorm = args.orignorm,
		orignormsc = orignormsc,
		orignormurl = args.orignormurl,
		origsubst = args.origsubst,
		origq = args.origq,
		origqq = args.origqq,
		origoldref = args.origoldref,
	}

	return require(uxquote_module).format_uxquote(data)
end

local ignore_prefixes = {"User:", "Talk:",
	"Wiktionary:Beer parlour", "Wiktionary:Translation requests",
	"Wiktionary:Grease pit", "Wiktionary:Etymology scriptorium",
	"Wiktionary:Information desk", "Wiktionary:Tea room",
	"Wiktionary:Requests for", "Wiktionary:Votes"
}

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

function export.page_should_be_ignored_t(frame)
	return export.page_should_be_ignored(frame.args[1]) and "true" or ""
end

return export
