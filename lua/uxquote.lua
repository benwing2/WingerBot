local export = {}

--[==[ intro:
This module generates usage examples (''usexes''), quotations for senses and collocations. Collectively, all three are
referred to by the term ''uxquote'', which is the name of this module. The module is used by
{{tl|ux}}~{{tl|uxi}}~{{tl|uxa}}, {{tl|co}}~{{tl|coi}}~{{tl|coa}} and {{tl|quote}}~{{tl|quotei}} via
[[Module:uxquote/templates]]. It is also called directly by [[Module:quote]], which displays both a citation
(bibliographic line) and a quotation, and powers {{tl|quote-book}}, {{tl|quote-journal}}, {{tl|cite-book}},
{{tl|cite-journal}} and related quotation and citation templates, as well as thousands of {{tl|RQ:...}} and {{tl|R:...}}
templates, which invoke [[Module:quote#call_template]] using {{tl|#invoke:quote|call_template}}. (Note that
[[Module:quote]] calls into this module to display the quote itself, but handles the bibliographic line on its own,
meaning that citation and quotation templates that don't have a {{para|text}} or {{para|passage}} parameter won't invoke
this module.) [[Module:quote]] is also called by [[Module:RQ]] (which powers {{tl|RQ}}) to display the actual citation
and quote, and in turn calls this module to display the quote.
]==]
local debug_track_module = "Module:debug/track"
local decorations_module = "Module:decorations"
local links_module = "Module:links"
local scripts_module = "Module:scripts"
local script_utilities_module = "Module:script utilities"
local string_utilities_module = "Module:string utilities"
local utilities_module = "Module:utilities"
local uxquote_data_module = "Module:uxquote/data"

local m_str_utils = require(string_utilities_module)

local rsubn = m_str_utils.gsub
local rsplit = m_str_utils.split
local rfind = m_str_utils.find
local uupper = m_str_utils.upper
local ulen = m_str_utils.len
local u = m_str_utils.char

local translit_data = mw.loadData("Module:transliteration/data")
local needs_translit = translit_data[1]

local BRACKET_SUB = u(0xFFF0)
local original_text = "<small>''original:''</small> "

-- 100 more or less corresponds to the setting of 30 for the example text alone as formerly used in
-- {{hi-x}} and {{ur-x}}, taking into account transliteration, gloss and formatting characters.
-- FIXME: We should have different widths for desktop vs. mobile and generate the appropriate CSS so
-- both are handled correctly.
local MAX_INLINE_WIDTH = 100 -- In characters. HACK! FIXME! Do this a better way.
-- List of scripts whose characters are double-width/full-width.
local double_width_scripts = {"Hani", "Hrkt", "Hang"}

-- microformat classes, see https://phabricator.wikimedia.org/T138709
local css_classes = {
	container_ux = 'h-usage-example',
	container_quotation = 'h-quotation',
	example = 'e-example',
	quotation = 'e-quotation',
	quotation_with_citation = 'e-quotation cited-passage',
	translation = 'e-translation',
	-- The following are added by [[Module:script utilities]], using [[Module:script utilities/data]]
--	transliteration = 'e-transliteration',
--	transcription = 'e-transcription',
	normalization = 'e-normalization',
	literally = 'e-literally',
	-- FIXME: Currently we just use regular qualifier CSS. Maybe we should use e-qualifier.
--	qualifier = 'e-qualifier',
	source = 'e-source',
	footer = 'e-footer'
}


-- helper functions

local function track(page, code)
	local tracking_page = "uxquote/" .. page
	local debug_track = require(debug_track_module)
	debug_track(tracking_page)
	if code then
		debug_track(tracking_page .. "/" .. code)
	end
	return true
end


-- version of rsubn() that discards all but the first return value
local function rsub(term, foo, bar)
	local retval = rsubn(term, foo, bar)
	return retval
end


local function wrap(tag, class, text, lang)
	if lang then
		lang = ' lang="' .. lang .. '"'
	else
		lang = ""
	end

	if text and class then
		return table.concat{'<', tag, ' class="', class, '"', lang, '>', text, '</', tag, '>'}
	else
		return nil
	end
end

local function span(class, text) return wrap('span', class, text) end
local function div(class, text) return wrap('div', class, text) end

-- Remove any HTML from the formatted text and resolve links, since the extra characters don't contribute to the
-- displayed length.
local function convert_to_raw_text(text)
	text = rsub(text, "<.->", "")
	if text:find("%[%[") then
		text = require(links_module).remove_links(text)
	end
	return text
end

local function get_character_width(text)
	local charsets = {}
	for _, script in ipairs(double_width_scripts) do
		table.insert(charsets, require(scripts_module).getByCode(script):getCharacters())
	end
	local single_width_chars = ulen(rsub(text, "[" .. table.concat(charsets) .. "]", ""))
	local total_chars = ulen(text)
	local double_width_chars = total_chars - single_width_chars
	return single_width_chars + 2 * double_width_chars
end

--[==[
Apply the substitutions in `subst` (from the {{para|subst}} parameter or similar) to the usex or quotation in
`uxquote` after removing links, returning the resulting text.
]==]
function export.apply_subst(uxquote, subst)
	local subbed_uxquote = require(links_module).remove_links(uxquote)
	if subst then
		-- [[Special:WhatLinksHere/Wiktionary:Tracking/uxquote/subst]]
		track("subst")

		subst = rsplit(subst, ",")
		for _, subpair in ipairs(subst) do
			-- [[Special:WhatLinksHere/Wiktionary:Tracking/uxquote/subst-single-slash]]
			local subsplit = rsplit(subpair, rfind(subpair, "//") and "//" or track("subst-single-slash") and "/")
			subbed_uxquote = rsub(subbed_uxquote, subsplit[1], subsplit[2])
		end
	end

	return subbed_uxquote
end

--[=[
Format a URL for insertion. If `url` is {nil}, return an empty string. Otherwise, if the URL has brackets in it, it's
inserted directly a it's assumed to be a full URL reference (as can be used to insert multiple URLs or URLs with names
attached). Otherwise it's checked to make sure there are no spaces (`param` is the name of the parameter that the URL
came from, and if supplied, is used in the error message generated by this function), and if not, it's returned
surrounded by single brackets.
]=]
local function format_url(url, param)
	if not url then
		return ""
	end
	if url:find("%[") then
		-- The use of &lrm; and <sup>...</sup> is also what [[Module:quote]] does.
		return "&lrm;<sup>" .. url .. "</sup>"
	end
	if url:find(" ") then
		error("URL not allowed to contain a space, but saw " .. (param and ("|%s=%s"):format(param, url) or ("'%s'"):format(url)))
	end
	return "&lrm;<sup>[" .. url .. "]</sup>"
end

--[=[
Process parameters for uxquote text (either the primary text or the original text) and associated annotations. On input,
the following fields are recognized in `data` (all are optional except as marked):

* `lang`: Language object of text; may be an etymology language (REQUIRED).
* `termlang`: The language object of the term being illustrated, which may be different from the language of the main
	quotation text and should always be based off of the main text, not the original text. Used for
	categories. May be an etymology language (REQUIRED).
* `text`: Text of uxquote.
* `sc`: Script object of text.
* `tr`: Manual transliteration.
* `ts`: Transcription.
* `norm`: Normalized version of text.
* `normsc`: Script object of normalized version of text, or "auto".
* `normurl`: An optional URL indicating the source of the normalized version.
* `normurlparam`: Name of the parameter with which `normurl` was specified.
* `subst`: String of substitutions for transliteration purposes.
* `quote`: If non-nil, this is a quotation (using {{tl|quote}} or {{tl|quote-*}}) instead of a usage example (using
  {{tl|ux}}). If it has the specific value "quote-meta", this is a quotation with citation (invoked from {{tl|quote-*}}
  or {{tl|RQ}}). This controls the CSS class used to display the uxquote, as well as the face used to tag the uxquote
  (which in turn results in the uxquote being upright text if a quotation, and italic text if a usage example).
* `title`: Title object of the current page (REQUIRED).
* `q`: List of left qualifiers.
* `qq`: List of right qualifiers.
* `l`: List of left labels.
* `ll`: List of right labels.
* `refs`: List of references of the form accepted by [[Module:references]].
* `addl`: Additional text to append to the end, similar to the {{para|addl}} parameter of form-of templates.
  See [[Module:decorations]] for the exact formatting rules.
* `nocat`: Overall `data.nocat` value.
* `categories`: List to insert categories into (REQUIRED).
* `example_type`: Either "quotation" (if `quote` specified) or "usage example" (otherwise) (REQUIRED).

On output, return an object with four fields:
* `formatted`: Formatted uxquote, including attached decorations (qualifiers, labels and references). Always present.
* `tr`: Formatted transliteration; may be nil.
* `ts`: Formatted transcription; may be nil.
* `norm`: Formatted normalized version of uxquote; may be nil.
]=]
local function process_uxquote_text(data)
	local lang = data.lang
	local termlang = data.termlang
	local text = data.text
	local sc = data.sc
	local sc_explicit = sc
	local tr = data.tr
	local ts = data.ts
	local url = data.url
	local urlparam = data.urlparam
	local norm = data.norm
	local normsc = data.normsc
	local normurl = data.normurl
	local normurlparam = data.normurlparam
	local subst = data.subst
	local quote = data.quote
	local q = data.q
	local qq = data.qq
	local l = data.l
	local ll = data.ll
	local refs = data.refs
	local addl = data.addl
	local nocat = data.nocat
	local categories = data.categories
	local example_type = data.example_type
	local title = data.title

	if normsc == "auto" then
		normsc = nil
	elseif not normsc then
		normsc = sc
	end

	if not sc then
		sc = lang:findBestScript(text)
	end
	if not normsc and norm then
		normsc = lang:findBestScript(norm)
	end

	local langcode = lang:getFullCode()

	-- tr=- means omit transliteration altogether
	if tr == "-" then
		tr = nil
	else
		-- Try to auto-transliterate.
		if tr then
			-- [[Special:WhatLinksHere/Wiktionary:Tracking/uxquote/manual-tr]]
			-- [[Special:WhatLinksHere/Wiktionary:Tracking/uxquote/manual-tr/LANGCODE]]
			track("manual-tr", langcode)
		else
			-- First, try transliterating the normalization, if supplied.
			if norm and normsc then
				local normsc_code = normsc:getCode()
				if normsc_code ~= "None" and not normsc_code:find("Lat") then -- Latn, Latf, Latg, pjt-Latn
					local subbed_norm = export.apply_subst(norm, subst)
					tr = lang:transliterate(subbed_norm, normsc)
				end
			end
			-- If no normalization, or the normalization is in a Latin script, or the transliteration of the
			-- normalization failed, fall back to transliterating the uxquote.
			if not tr and text then
				local subbed_uxquote = export.apply_subst(text, subst)
				tr = lang:transliterate(subbed_uxquote, sc)
			end

			-- If the language doesn't have capitalization and is specified in [[Module:uxquote/data]], then capitalize
			-- any sentences. Exclamation marks and question marks need to be unescaped then re-escaped.
			if tr and mw.loadData(uxquote_data_module).capitalize_sentences[langcode] then
				tr = tr:gsub("&#x21;", "!")
					:gsub("&#x3F;", "?")
				tr = rsub(tr, "%f[^%z%p%s](.)(.-[%.%?!‽])", function(m1, m2)
					return uupper(m1) .. m2
				end)
				tr = tr:gsub("!", "&#x21;")
					:gsub("%?", "&#x3F;")
			end
		end

		-- If there is still no transliteration, then add a cleanup category.
		if not tr and needs_translit[langcode] then
			local sccode = sc:getCode()
			if sccode ~= "None" and not sccode:find("Lat") then
				table.insert(categories, ("Requests for transliteration of %s %ss"):format(lang:getCanonicalName(),
					example_type))
			end
		end
	end
	if tr and norm then
		track("tr-and-norm")
	end
	if tr then
		tr = require(script_utilities_module).tag_translit(tr, langcode, "uxquote")
	end
	if ts then
		ts = require(script_utilities_module).tag_transcription(ts, langcode, "uxquote")
		ts = "/" .. ts .. "/"
	end

	local function do_language_and_script_tagging(uxquote, uxquote_sc, css_class)
		uxquote = require(links_module).embedded_language_links{term = uxquote, lang = lang, sc = uxquote_sc}

		local face
		if quote then
			face = nil
		else
			face = "term"
		end

		uxquote = require(script_utilities_module).tag_text(uxquote, lang, uxquote_sc, face, css_class)

		return uxquote
	end

	if text then
		text = do_language_and_script_tagging(text, sc,
			quote == "quote-meta" and css_classes.quotation_with_citation or
			quote and css_classes.quotation or css_classes.example)

		if not nocat then
			-- Only add [[Citations:foo]] to [[:Category:LANG terms with quotations]] if [[foo]] exists.
			local ok_to_add_cat
			if title.nsText ~= "Citations" then
				ok_to_add_cat = true
			else
				-- Here we don't want to use the subpage text because we check [[Citations:foo]] against [[foo]] and
				-- if there's a slash in what follows 'Citations:', we want to check against the full page with the
				-- slash.
				local mainspace_title = mw.title.new(title.text)
				if mainspace_title and mainspace_title.exists then
					ok_to_add_cat = true
				end
			end
			if ok_to_add_cat then
				-- Categories beginning with the language name should use full languages as that's what the poscat
				-- system requires, but 'Requests for' categories can use etymology-only languages.
				table.insert(categories, ("%s terms with %ss"):format(termlang:getFullName(), example_type))
			end
		end
	else
		if tr then
			table.insert(categories, ("Requests for %s in %s %ss"):format(
				sc_explicit and sc_explicit:getDisplayForm() or "native script",
				lang:getCanonicalName(), example_type))
		end

		-- TODO: Trigger some kind of error here
		text = "<small>(please add the primary text of this " .. example_type .. ")</small>"
	end
	text = text .. format_url(url, urlparam)

	if norm then
		-- Use brackets in HTML entity format just to make sure we don't interfere with links; add brackets before
		-- script tagging so that if the script tagging increases the font size, the brackets get increased too.
		norm = "&#91;" .. norm .. "&#93;"
		norm = do_language_and_script_tagging(norm, normsc, css_classes.normalization)
		norm = norm .. format_url(normurl, normurlparam)
	end

	if q and q[1] or qq and qq[1] or l and l[1] or ll and ll[1] or refs and refs[1] then
		text = require(decorations_module).format_decorations {
			lang = lang,
			text = text,
			q = q,
			qq = qq,
			l = l,
			ll = ll,
			refs = refs,
		}
	end

	if addl then
		text = text .. require(decorations_module).format_addl_text(addl)
	end

	return {
		formatted = text,
		tr = tr,
		ts = ts,
		norm = norm
	}
end


local function format_audio(audio)
	if audio then
		return " [[File:" .. audio .. "|25px]]"
	else
		return ""
	end
end


--[==[
Format a uxquote (usex, quotation or collocation). Implementation of {{tl|ux}}~{{tl|uxi}}~{{tl|uxa}};
{{tl|quote}}~{{tl|quotei}}; {{tl|co}}~{{tl|coi}}~{{tl|coa}}; the quotation portion of {{tl|quote-*}} templates (e.g.
{{tl|quote-book}}, {{tl|quote-journal}}, {{tl|quote-web}}, etc.); and the quotation portion of {{tl|RQ}}.

Takes a single object `data`, containining the following fields:

* `text`: The text of the uxquote to format. Semi-mandatory (a maintenance line is displayed if missing).
* `lang`: The language object of the text. Mandatory. May be an etymology language.
* `termlang`: The language object of the term, which may be different from the language of the text. Defaults to `lang`.
	Used for categories. May be an etymology language.
* `sc`: The script object of the text. Autodetected if not given.
* `url`: An optional URL indicating the source of the text.
* `urlparam`: Name of the parameter with which `url` was specified. Defaults to {"url"}.
* `quote`: If specified, this is a quotation rather than a usex (uses a different CSS class that affects formatting).
	If the value is {"quote-meta"}, this is coming from {{tl|quote-*}} or {{tl|RQ}} (which affects the CSS classes).
* `inline`: If specified, format the uxquote inline (on one line).
* `translation`: Translation of the uxquote, if in a foreign language.
* `translationurl`: An optional URL indicating the source of the translation.
* `translationurlparam`: Name of the parameter with which `translationurl` was specified. Defaults to {"turl"}.
* `lit`: Literal translation (if the translation in `translation` is idiomatic and differs significantly from the
	literal translation).
* `liturl`: An optional URL indicating the source of the literal translation. Defaults to {"liturl"}.
* `liturlparam`: Name of the parameter with which `liturl` was specified.
* `normalization`: Normalized version of the uxquote (esp. for older languages where nonstandard spellings were common).
* `normsc`: Script object of the normalized text. If unspecified, use the script object given in `sc` if any, otherwise
	do script detection on the normalized text. If "auto", do script detection on the normalized text even if
	a script was specified in `sc`.
* `normurl`: An optional URL indicating the source of the normalized text.
* `normurlparam`: Name of the parameter with which `normurl` was specified. Defaults to {"normurl"}.
* `transliteration`: Transliteration of the uxquote. If unspecified, transliterate the normalization if specified and
	not in a Latin script and transliterable, otherwise fall back to transliterating the uxquote text.
* `transcription`: Transcription of the uxquote, for languages where the transliteration differs significantly from the
	pronunciation.
* `subst`: String indicating substitutions to perform on the uxquote and normalization prior to transliterating them.
	Multiple substs are comma-separated and individual substs are of the form ` ``from``//``to`` ` where ``from`` is a
	Lua pattern and ``to`` is a Lua replacement spec. (``` ``from``/``to`` ``` is also recognized if no `//` is present in
	the substitution.)
* `q`: If specified, a list of left qualifiers to display before the uxquote text.
* `qq`: If specified, a list of right qualifiers to display after the uxquote text.
* `l`: List of left labels.
* `ll`: List of right labels.
* `refs`: List of references of the form accepted by [[Module:references]].
* `addl`: Additional text to append to the end, similar to the {{para|addl}} parameter of form-of templates.
	See [[Module:decorations]] for the exact formatting rules.
* `audio`: Name of the audio file containing the uxquote in spoken form.
* `orig`: Original text, if the primary text of the uxquote is a translation.
* `origlang`: The language object of the original text. Mandatory if original text given. May be an etymology language.
* `origsc`: The script object of the original text. Autodetected if not given.
* `origurl`: An optional URL indicating the source of the original text.
* `origurlparam`: Name of the parameter with which `origurl` was specified. Defaults to {"origurl"}.
* `orignorm`: Normalized version of the original text (esp. for older languages where nonstandard spellings were
	common).
* `orignormsc`: Script object of the normalized original text. If unspecified, use the script object given in `origsc`
	if any, otherwise do script detection on the normalized original text. If {"auto"}, do script detection on the
	normalized text even if a script was specified in `origsc`.
* `orignormurl`: An optional URL indicating the source of the normalized original text.
* `orignormurlparam`: Name of the parameter with which `orignormurl` was specified. Defaults to {"orignormurl"}.
* `origtr`: Transliteration of the original text. If unspecified, transliterate the normalized original text if
	specified and not in a Latin script and transliterable, otherwise fall back to transliterating the original text.
* `origts`: Transcription of the original text, for languages where the transliteration differs significantly from the
	pronunciation.
* `origsubst`: String indicating substitutions to perform on the original text and normalization thereof prior to
	transliterating them. Multiple substs are comma-separated and individual substs are of the same form as the `subst`
	field above.
* `origq`: If specified, a list of left qualifiers to display before the original text.
* `origqq`: If specified, a list of right qualifiers to display after the original text.
* `origl`: If specified, a list of left labels to display before the original text.
* `origll`: If specified, a list of right labels to display after the original text.
* `origrefs`: If specified, a list of references of the form accepted by [[Module:references]] to display directly
	after the original text.
* `origaddl`: Additional text to append to the end of the original text, similar to the {{para|addl}} parameter of
	form-of templates. See [[Module:decorations]] for the exact formatting rules.
* `source`: Source of the quotation, displayed in parens after the quotation text.
* `footer`: Footer displaying miscellaneous information, shown after the quotation. (Typically this should be in a
	small font.)
* `nocat`: Suppress categorization.
* `noreq`: Suppress request for translation when no translation provided.
* `sortkey`: Sort key for categories.
* `brackets`: If specified, show a bracket at the end (used with {{para|brackets}} in {{tl|quote-*}} templates, which
	show the bracket at the beginning, to indicate a mention rather than a use).
* `class`: Additional CSS class surrounding the entire formatted text.
]==]
function export.format_uxquote(data)
	local lang = data.lang
	local termlang = data.termlang or lang
	local translation, translationurl, translationurlparam =
		data.translation, data.translationurl, data.translationurlparam
	local quote = data.quote
	local lit, liturl, liturlparam = data.lit, data.liturl, data.liturlparam
	local audio = data.audio
	local source = data.source
	local footer = data.footer
	local sortkey = data.sortkey
	local noreq = data.noreq

	local title
	if data.pagename then -- for testing, doc pages, etc.
		title = mw.title.new(data.pagename)
		if not title then
			error(("Bad value for `data.pagename`: '%s'"):format(data.pagename))
		end
	else
		title = mw.title.getCurrentTitle()
	end

	--[[
	if title.nsText == "Reconstruction" or lang:hasType("reconstructed") then
		error("Reconstructed languages and reconstructed terms cannot have usage examples, as we have no record of their use.")
	end
	]]

	if lit then
		lit = "(literally, “" .. span(css_classes.literally, lit) .. "”" .. format_url(liturl, liturlparam or "liturl") .. ")"
	end

	if source then
		source = "(" .. span(css_classes.source, source) .. ")"
	end

	if footer then
		footer = span(css_classes.footer, footer)
	end

	local example_type = quote and "quotation" or "usage example" -- used in error messages and categories
	local categories = {}

	local uxquote_obj = process_uxquote_text {
		lang = lang,
		termlang = termlang,
		text = data.text,
		sc = data.sc,
		tr = data.transliteration,
		ts = data.transcription,
		url = data.url,
		urlparam = data.urlparam or "url",
		norm = data.normalization,
		normsc = data.normsc,
		normurl = data.normurl,
		normurlparam = data.normurlparam or "normurl",
		subst = data.subst,
		quote = data.quote,
		title = title,
		q = data.q,
		qq = data.qq,
		l = data.l,
		ll = data.ll,
		refs = data.refs,
		addl = data.addl,
		nocat = data.nocat,
		categories = categories,
		example_type = example_type,
	}

	local orig_obj = data.orig and process_uxquote_text {
		lang = data.origlang,
		-- Any categories derived from the original text should use the language of the main text or the term inside it,
		-- not the language of the original text.
		termlang = termlang,
		text = data.orig,
		sc = data.origsc,
		tr = data.origtr,
		ts = data.origts,
		url = data.origurl,
		urlparam = data.origurlparam or "origurl",
		norm = data.orignorm,
		normsc = data.orignormsc,
		normurl = data.orignormurl,
		normurlparam = data.orignormurlparam or "orignormurl",
		subst = data.origsubst,
		quote = data.quote,
		title = title,
		q = data.origq,
		qq = data.origqq,
		l = data.origl,
		ll = data.origll,
		refs = data.origrefs,
		addl = data.origaddl,
		nocat = data.nocat,
		categories = categories,
		example_type = example_type,
	} or nil

	if translation == "-" then
		translation = nil
		table.insert(categories, ("%s %ss with omitted translation"):format(lang:getFullName(),
			example_type))
	elseif translation then
		translation = span(css_classes.translation, translation)
	elseif not noreq then
		local langcode = lang:getFullCode()
		local origlangcode = data.origlang and data.origlang:getFullCode()
		if langcode ~= "en" and langcode ~= "mul" and langcode ~= "und" and origlangcode ~= "en" then
			-- add trreq category if translation is unspecified and language is not english, translingual or
			-- undetermined
			table.insert(categories, ("Requests for translations of %s %ss"):format(lang:getCanonicalName(),
				example_type))
			if quote then
				translation = "<small>(please [[WT:Quotations#Adding translations to quotations|add an English translation]] of this "
					.. example_type .. ")</small>"
			else
				translation = "<small>(please add an English translation of this " .. example_type .. ")</small>"
			end
		end
	end

	local function generate_inline_uxquote()
		local result = {}
		local function ins(text)
			table.insert(result, text)
		end

		ins(uxquote_obj.formatted)

		ins(format_audio(audio))

		local function insert_annotations(obj)
			if obj.norm then
				ins(" " .. obj.norm)
			end
			if obj.tr or obj.ts then
				ins(" ―")
				if obj.tr then
					ins(" " .. obj.tr)
				end
				if obj.ts then
					ins(" " .. obj.ts)
				end
			end
		end

		insert_annotations(uxquote_obj)

		if orig_obj then
			ins(" (")
			ins("[" .. original_text .. orig_obj.formatted .. "]")
			insert_annotations(orig_obj)
			ins(")")
		end

		if translation then
			ins(" ― " .. translation)
		end

		if lit then
			ins(" " .. lit)
		end

		if source then
			ins(" " .. source)
		end

		if footer then
			ins(" " .. footer)
		end

		if data.brackets then
			ins("]")
		end

		return table.concat(result)
	end

	local function generate_multiline_uxquote()
		local result = {}
		local function ins(text)
			table.insert(result, text)
		end

		ins(uxquote_obj.formatted)

		ins(format_audio(audio))

		local any_uxquote_annotations = uxquote_obj.tr or uxquote_obj.ts or uxquote_obj.norm or translation or lit
		local any_orig_annotations = orig_obj and (orig_obj.tr or orig_obj.ts or orig_obj.norm)
		if any_uxquote_annotations or orig_obj or source or footer then
			ins("<dl>")

			local function insert_dd(text)
				if text then
					ins("<dd>")
					ins(text)
					if data.brackets then
						ins(BRACKET_SUB)
					end
					ins("</dd>")
				end
			end

			insert_dd(uxquote_obj.norm)
			insert_dd(uxquote_obj.tr)
			insert_dd(uxquote_obj.ts)

			if orig_obj then
				insert_dd("[" .. original_text .. orig_obj.formatted .. "]")
				if any_orig_annotations then
					ins("<dd><dl>")
					insert_dd(orig_obj.norm)
					insert_dd(orig_obj.tr)
					insert_dd(orig_obj.ts)
					ins("</dl></dd>")
				end
			end

			if translation then
				insert_dd(translation .. format_url(translationurl, translationurlparam or "translationurl"))
			end
			insert_dd(lit)

			if source or footer then
				if any_uxquote_annotations then
					ins("<dd><dl>")
				end
				insert_dd(source)
				insert_dd(footer)
				if any_uxquote_annotations then
					ins("</dl></dd>")
				end
			end

			ins("</dl>")
		elseif data.brackets then
			ins(BRACKET_SUB)
		end

		result = table.concat(result)
		if data.brackets then
			result = result:gsub("^(.*)" .. BRACKET_SUB, "%1]"):gsub(BRACKET_SUB, "")
		end

		return result
	end

	local is_inline
	local result
	if data.inline == "auto" then
		result = generate_inline_uxquote()
		if get_character_width(convert_to_raw_text(result)) > MAX_INLINE_WIDTH then
			result = generate_multiline_uxquote()
			is_inline = false
		else
			is_inline = true
		end
	elseif data.inline then
		result = generate_inline_uxquote()
		is_inline = true
	else
		result = generate_multiline_uxquote()
		is_inline = false
	end

	local class = quote and css_classes.container_quotation or css_classes.container_ux
	if data.class then
		class = class .. " " .. data.class
	end
	result = (is_inline and span or div)(class, result)
	return result .. require(utilities_module).format_categories(categories, lang, sortkey)
end

return export
