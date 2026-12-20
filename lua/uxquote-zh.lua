local export = {}

local m_zh = require("Module:zh")
local m_scripts = require("Module:scripts")
local m_string_utils = require("Module:string utilities")

local find = m_string_utils.find
local gsub = m_string_utils.gsub
local match = m_string_utils.match
local upper = m_string_utils.upper

local data = mw.loadData("Module:zh-usex/data")
local punctuation = data.punctuation
local pron_correction = data.pron_correction
local polysyllable_pron_correction = data.polysyllable_pron_correction

--local Han_pattern = "[" .. require("Module:scripts").getByCode("Hani"):getCharacters() .. "]"
local Han_pattern = "[一-鿿㐀-䶿﨎﨏﨑﨓﨔﨟﨡﨣﨤﨧-﨩𠀀-𪛟𪜀-𮹟𰀀-𲎯]"
local UTF8_char = '[^\128-\191][\128-\191]*'
local UTF8_char2 = '[^[%]\128-\191][\128-\191]*' -- not "[" or "]"

local tr_data = {
	cmn = {
		segment_c = " %-",
		separator_conv = {[""]="",[" "]=" ",["-"]="",["--"]="-"},
		link_ignore = "\1.^",
		tr_cap = true,
		combine = function(t)
			return t:gsub("^%f[aoe\195-\199]","\3") -- temporary substitute of the apostrophe
		end,
	},
	yue = {
		segment_c = " ",
		separator_conv = {[""]="",[" "]=" "},
		link_ignore = "\1",
		tr_cap = false,
		combine = function(t) return t:gsub(",.+","") end,
	},
	["nan-hbl"] = {
		segment_c = " ~",
		separator_conv = {[""]="",[" "]=" ",["~"]="-"},
		link_ignore = "\1%%.^",
		tr_cap = true,
		combine = function(t) return "-"..t:gsub("/.+","") end,
	},
	hak = {
		segment_c = " ~",
		separator_conv = {[""]="",[" "]=" ",["~"]="-"},
		link_ignore = "\1.^",
		tr_cap = true,
		combine = function(t) return "-"..t:gsub("/.+","") end,
	},
	default = {
		segment_c = " ",
		separator_conv = {[""]="",[" "]=" "},
		link_ignore = "\1",
		tr_cap = false,
	},
}

local function get_tr(display, norm_code)
	local given, given_pos = {}, 1 -- record the characters with given transcription
	local punc, punc_pos = {}, 1 -- record the punctuations with given transcription
	local tr_datapoint = tr_data[norm_code]
	local word_regex = "[^"..tr_datapoint.link_ignore.." \2{}".."]+" -- regex that matches words
	local tr_word = display:gsub("\1", " ")
		:gsub("%["..UTF8_char2.."%]", "")
		:gsub("("..UTF8_char.."){([^{}]*)}", function(a,b) -- record given tr and replace with "{"
			given[given_pos] = a:find("^%w$") and b or tr_datapoint.combine(b)
			given_pos = given_pos + 1
			return "{"
		end)
		:gsub("%f[^ ][^ ]+%f[ ]", function(a) -- record punctuation and replace with "}"
			if punctuation[a] then
				punc[punc_pos] = punctuation[a]
				punc_pos = punc_pos + 1
				return "}"
			end
			return a
		end)
		:gsub("<b>","\1"):gsub("</b>","\2") -- substitute bold tags for further processing
		:gsub(word_regex,function(word)
			-- first attempt to get the pronunciation of the whole word
			local res = polysyllable_pron_correction[norm_code][word]
				or pron_correction[norm_code][word]
			if res then return res end
			local length = 0 -- for check_pron (a bit hacky because check_pron only checks if length == 1)
			if word:find("^"..UTF8_char.."$") then length = 1 end
			res = m_zh.check_pron(word, norm_code, length, true)
			if res then return tr_datapoint.combine(res) end
			-- if it fails, get pronunciation of each character
			return word:gsub(UTF8_char, function(ch)
				local ch_res = pron_correction[norm_code][ch]
				if ch_res then return ch_res end
				ch_res = m_zh.check_pron(ch, norm_code, 1, true)
				return ch_res and tr_datapoint.combine(ch_res) or ch
			end)
		end)
	if norm_code == "cmn" then
		tr_word = tr_word:gsub("%.%.","-")
	end
	if norm_code ~= "yue" then
		tr_word = tr_word:gsub("%."," ")
	end
	given_pos, punc_pos = 0,0
	tr_word = tr_word:gsub("{",function() -- substitute back the stored results
			given_pos = given_pos + 1
			return given[given_pos]
		end)
		:gsub("}",function() -- substitute back the punctuations
			punc_pos = punc_pos + 1
			return punc[punc_pos]
		end)
	if norm_code == "yue" then
		tr_word = tr_word:gsub("[a-z][1-9]%-?[1-9]?", "%0 ")
	end
	return tr_word
end

local function make_link(target, display)
	target = target == "" and display or target
	-- Remove bold tags from target
	target = target:gsub("</?b>","")
	-- Generate link to Chinese section
	return "[[" .. target .. "#Chinese|" .. display .. "]]"
end

local function convert(conv_fun, text)
	return (text .. "A[A]")
		:gsub("([^%[%]]*)"..UTF8_char2.."%[("..UTF8_char2..")%]",
			function(a,b) return conv_fun(a)..b end)
		:sub(1,-2)
end

-- Resolve a variety for pronunciation purposes. Keep the actual language object
-- of the input for script tagging, decorations and categorization. Unknown lects
-- can still use the Chinese segmentation/conversion syntax with manual readings.
local function get_variety(lang)
	local ancestor = lang
	while ancestor do
		local code = ancestor:getCode()
		local spec = data.varieties_by_code[code]
		if spec then
			return spec[3] or spec[2], ancestor == lang and spec[4] or lang:getCanonicalName(), spec[5]
		elseif code == "zh" then
			spec = data.varieties_by_code.cmn
			return "cmn", ancestor == lang and spec[4] or lang:getCanonicalName(), spec[5]
		elseif code == "hak" then
			-- The old "hak" alias for Malaysian Hakka applies only in zh-usex.
			return "hak", lang:getCanonicalName(), "[[w:Pha̍k-fa-sṳ|Pha̍k-fa-sṳ]]"
		elseif code == "csp" then
			-- Likewise, do not label general Southern Pinghua as Nanning Pinghua.
			return "csp", lang:getCanonicalName(), data.varieties_by_code["csp-nan"][5]
		end
		ancestor = ancestor:getParent()
	end
	return lang:getCode(), lang:getCanonicalName()
end

-- Parse one piece of Chinese text. Return linked Traditional and (if different)
-- Simplified forms and the undecorated romanization. The generic module handles
-- language/script tagging, annotations, translations, layout and categories.
local function parse_text(example, manual_tr, lang, page, simplified_input, capitalize_sentences)
	local pagename = page.pagename
	local variety = lang:getCode()
	local norm_code, desc, tr_desc = get_variety(lang)
	-- An empty pagename should never trigger automatic bolding.
	local pagename_pattern = pagename:gsub("([%^%$%(%)%%%.%[%]%*%+%-%?])", "%%%1")

	if example:find("[%(%)]") then
		require("Module:debug").track("zh-usex/parentheses")
	end

	if example:find("&#") then
		require("Module:debug").track("zh-usex/html")
	end

	-- future escape character?
	if example:find("`") then
		require("Module:debug").track("zh-usex/backtick")
	end
	if example:find("  ") then
		require("Module:debug").track("zh-usex/double-space")
	end

	if (norm_code == "nan-hbl" or norm_code:find("^hak")) and example:find("%-") then
		require("Module:debug").track("zh-usex/hyphen")
	end

	if example:find("%w%{") then
		require("Module:debug").track("zh-usex/rom-text")
	end

	-- The inherited trad/simp local names denote the input and converted
	-- representations respectively; for Hans input their roles are reversed.
	local do_conv = norm_code ~= "vi" and norm_code ~= "ko"
	if simplified_input and not do_conv then
		error("Simplified input is not supported for this Chinese reading variety")
	end
	local conv_fun = simplified_input and m_zh.st or m_zh.ts

	-- should we generate the transcription
	local generate_tr = false
	if tr_data[norm_code] then
		if manual_tr then
			require("Module:debug").track("zh-usex/manual-tr")
		else
			generate_tr = true
		end
	end

	local boldify = false
	-- automatically boldify pagetitle if nothing is in bold
	if pagename ~= "" and not example:find("'''") and not punctuation[pagename] then
		boldify = true
	end

	-- tidying up the example, making it ready for transcription
	example = gsub(example, "[？！，。、“”…；：‘’|（）「」『』—《》〈〉【】·　．～／]", " %0 ")
	example = example:gsub("—  —", "——") -- double em-dash (to be converted to single em-dash later)
		:gsub("<br */?>"," <br> ") -- process linebreaks
		:gsub("^ *",""):gsub(" *$",""):gsub("  +"," ") -- process spaces
		:gsub("%[%[(.-)%]%]%f[^%]]", function(a) -- process [[]]
			return a:gsub(" ","\1")
		end)
		:gsub("'''([^']+)'''", function(a)
			a = a:gsub("[ -]", "</b>%1<b>")
				:gsub("%{([^}]*)</b>%-<b>([^}]*)%}", "{%1-%2}")
			return "<b>" .. a .. "</b>"
		end) -- normalise bold syntax
		:gsub("%^<b>","<b>^")
		:gsub("</b>(%["..UTF8_char2.."%])","%1</b>")
		:gsub("</b>({[^{}]*})","%1</b>")

	-- parsing: convert "-", "--", "---" to "-", "..", "--" respectively
	-- so that "-" is the character that delimits links
	-- further explanation will use the replacement result to refer to the commands
	if norm_code == "cmn" then
		example = example:gsub("%-+",{["--"]="..",["---"]="--"})
		if example:find("%-[^%-%s]+\\") then
			require("Module:debug").track("zh-usex/extra-pinyin")
		end
	end

	local regex_data = tr_data[norm_code] or tr_data.default
	local segment_c = regex_data.segment_c -- the characters that delimit links
	local separator_conv = regex_data.separator_conv -- the table for separator mapping
	local link_ignore = regex_data.link_ignore -- the characters that do not affect links
	local tr_cap = regex_data.tr_cap -- transliteration can be capitalised
	local segment_regex = "(["..segment_c.."]*)([^"..segment_c.."]+)" -- the regex that matches each segment and the separator before it

	local cache = {} -- store the result of each segment
	local trad_text = ""
	local simp_text = ""
	-- generate the transliteration
	-- but store the results in the cache
	-- and also build up trad_text and simp_text
	local tr_text = example:gsub(segment_regex, function(separator,seg)
		local cache_key = seg
		separator = separator_conv[separator] or error('Invalid separator: "'..separator..'"')
		if cache[cache_key] then
			trad_text = trad_text .. cache[cache_key].trad
			simp_text = simp_text .. cache[cache_key].simp
			return separator..cache[cache_key].tr
		end

		local sic, _ , sic_intended = seg:find("^<sic(:?.*)>$")
		if sic then
			local sic_output = mw.getCurrentFrame():expandTemplate{
		        title = 'sic',
		        args = {
		            [1] = sic_intended:gsub("^:","")
		        }
		    }
			cache[cache_key] = {
				trad = sic_output,
				simp = sic_output,
				tr = ''
			}
			trad_text = trad_text .. sic_output
			simp_text = simp_text .. sic_output
			return separator
		end

		if punctuation[seg] then
			cache[cache_key] = {
				trad = seg,
				simp = seg,
				tr = punctuation[seg]
			}
			trad_text = trad_text .. seg
			simp_text = simp_text .. seg
			return separator..punctuation[seg]
		end

		local generate_link
		seg, generate_link = seg:gsub("@","")
		generate_link = (generate_link == 0)

		local target, display = "", seg
		local pos = seg:find("\\",1,true)
		if generate_link and pos then
			-- move formatting from start of target to display
			-- e.g. <b>^甲\乙 --> 甲\<b>^乙
			local bold = ""
			local caret = ""
			local start = 1
			if seg:sub(1,3) == "<b>" then
				bold,start = "<b>",4
			end
			if tr_cap and seg:sub(start) == "^" then
				caret,start = "^",start+1
			end
			target, display = seg:sub(start,pos-1), bold..caret..seg:sub(pos+1,-1)
			if target:find("</?b>") then -- Check for bold tags in target.
				require("Module:debug").track("zh-usex/bold-target")
			end
		end

		-- FIXME!!! What the fuck is this shit treating UTF8 bytes individually?!
		target = target:gsub("\1", "")
		local target_trad = target:gsub("%[" .. UTF8_char2 .. "%]","")
		local target_simp = do_conv and convert(conv_fun, target)

		local occurrences = 0
		if boldify then
			display, occurrences = display:gsub(pagename_pattern, function() return "<b>" .. pagename .. "</b>" end)
		end
		if occurrences > 0 then
			display = display:gsub("%[<b>" .. pagename_pattern .. "</b>%]", function() return "[" .. pagename .. "]" end)
				:gsub("%^<b>","<b>^")
				:gsub("</b>(%["..UTF8_char2.."%])","%1</b>")
				:gsub("</b>({[^{}]*})","%1</b>")
		end

		local display_derom = display:gsub("{[^{}]*}","")
			:gsub("["..link_ignore.."]+","")
		local display_trad = display_derom:gsub("%["..UTF8_char2.."%]","")
		local display_simp = do_conv and convert(conv_fun, display_derom) or ""
		local seg_tr = generate_tr and get_tr(display, norm_code) or ""

		if display_trad:gsub("</?b>", "") == pagename or target_trad == pagename or
				simplified_input and (display_simp:gsub("</?b>", "") == pagename or target_simp == pagename) then
			generate_link = false
			if boldify and occurrences == 0 then
				display_trad = "<b>" .. display_trad .. "</b>"
				display_simp = "<b>" .. display_simp .. "</b>"
				seg_tr = "\1" .. seg_tr .. "\2"
			end
		end

		local seg_trad = generate_link and make_link(target_trad, display_trad) or display_trad
		local seg_simp = generate_link and do_conv and make_link(target_simp, display_simp) or display_simp
		cache[cache_key] = {
			trad = seg_trad,
			simp = seg_simp,
			tr = seg_tr
		}
		trad_text = trad_text .. seg_trad
		simp_text = simp_text .. seg_simp
		return separator..seg_tr
	end)

	if trad_text == simp_text then
		do_conv = false
		simp_text = nil
	end

	if not trad_text:find("</?b>") then
		require("Module:debug").track("zh-usex/no-bold")
	end

	-- format generated tr
	-- at this point we have three temporary substitutions:
	-- <b>:\1, </b>:\2, ':\3
	if generate_tr then
		if norm_code == "cmn" then -- format apostrophe
			tr_text = tr_text
				:gsub("%f[^%z -]([\1\2^]*)\3", "%1")
				:gsub("\1\3","\3\1") -- <b>' → '<b>
				:gsub("^\3","\3^")   -- ^'   → '^ (shouldn't occur)
		elseif norm_code == "nan-hbl" or norm_code == "hak" then -- format hyphens
			tr_text = tr_text
				:gsub("%^%-","-^")
				:gsub("\1%-","-\1") -- <b>-  → -<b>
				:gsub("%-\2","\2-") -- -</b> → </b>-
				:gsub("%f[^%z ]%-%f[^%z %-]","") -- "-chhek" at beginning -> "chhek"
				:gsub("%f[%z %-]%-%f[%z ]","") -- "shi-" at the end -> "shi"
				:gsub("%-+","-")
				:gsub("%-?%%%-?", "--")
		end
		tr_text = tr_text:gsub("[\1\2\3]",{["\1"]="<b>",["\2"]="</b>",["\3"]="&#39;"})

		if find(tr_text, Han_pattern) then
			require("Module:debug").track("zh-usex/character without transliteration")
		end
	end

	-- spaces for Latin text
	local alpha = "a-zA-ZāēīōūáéíóúǎěǐǒǔàèìòùâêîôûĀĒĪŌŪÁÉÍÓÚÀÈÌÒÙǍĚǏǑǓÂÊÎÔÛⁿ"
	-- mw.log(trad_text:match("(["..alpha.."]%]%])(%[%[["..alpha.."])"))
	local auto_spaces
	trad_text, auto_spaces = gsub(trad_text, "(["..alpha.."]%]%])(%[%[["..alpha.."])", "%1 %2")
	-- mw.log(trad_text)
	simp_text = do_conv and gsub(simp_text, "(["..alpha.."]%]%])(%[%[["..alpha.."])", "%1 %2") or false
	-- tr=- for suppressing auto-transliteration
	local phonetic = (generate_tr and tr_text) or ((manual_tr ~= "-") and manual_tr or false)

	if auto_spaces > 0 then
		require("Module:debug").track("zh-usex/auto-spaces")
	end

	-- overall transcription formatting
	if phonetic then
		phonetic = gsub(phonetic, " </b>", "</b> ")
		if norm_code ~= "wuu" then
			phonetic = gsub(phonetic, "  ", " ")
		end
		if norm_code == "yue" or norm_code == "zhx-tai" or norm_code == "csp" or norm_code == "nan-tws" or norm_code == "hnm" or
			norm_code == "zhx-sic" or norm_code == "cjy" or norm_code == "hsn" or norm_code == "gan" or
			norm_code == "yue-don" or norm_code == "yue-yan" or norm_code == "yue-yul" or
			variety == "hak-mei" or norm_code == "luh" then
			phonetic = gsub(phonetic, "([a-zê]+)([1-9%-]+)", "%1<sup>%2</sup>") -- superscript tones
		end
		phonetic = gsub(phonetic, " ([,%.?!;:’”)])", "%1") -- remove excess spaces from punctiation
		phonetic = gsub(phonetic, "([‘“(]) ", "%1")
		phonetic = phonetic:gsub(" <br> ", "<br>")
		if not manual_tr then
			if norm_code == "nan-hbl" then
				phonetic = gsub(phonetic, " +%-%-", "--")
			end
		end

		-- capitalisation
		local tr_nocap = not capitalize_sentences
		if not manual_tr then
			if norm_code == "yue" or norm_code == "zhx-tai" or norm_code == "cjy" or norm_code == "hsn" or
				norm_code == "cmn-wuh" or norm_code == "nan-tws" or norm_code == "wxa" or norm_code == "wuu" or
				variety == "hak-mei" then
				tr_nocap = true
			end
			if not tr_nocap and match(example, "[。？！]") then
				phonetic = "^" .. gsub(phonetic, "([%.?!]) ", "%1 ^")
			end
			if not tr_nocap then
				phonetic = gsub(phonetic, "([%.%?%!][”’]) (.)", "%1 ^%2")
				phonetic = gsub(phonetic, "<br>(.)", "<br>^%1")
				phonetic = gsub(phonetic, ": ([“‘])(.)", ": %1^%2")
			end
			phonetic = gsub(phonetic, "%^<b>", "<b>^")
			phonetic = gsub(phonetic, "%^+.", upper)
			phonetic = gsub(phonetic, "%^", "")
		end

		if norm_code == "wuu" then
			local wuu_pron = require("Module:wuu-pron")
			if phonetic:find(":") then
				phonetic = phonetic:sub(4)
			end
			phonetic = wuu_pron.wugniu_format(phonetic)
		elseif norm_code == "cmn-wuh" or norm_code == "wxa" then
			phonetic = "<span class=\"IPA\" style=\"font-style:normal\">[" .. phonetic .. "]</span>"

		elseif norm_code == "cdo" then
			local cdo_pron = require("Module:cdo-pron")
			phonetic = phonetic ..
				(not match(phonetic, "-[^ ]+-[^ ]+-[^ ]+-")
					and " / <span class=\"IPA\" style=\"font-style:normal\"><small>[" .. cdo_pron.sentence(phonetic) .. "]</small></span>"
					or "")
		end
	end

	local trad_label = "<i>[[w:Traditional Chinese|trad.]]</i>"
	local simp_label = "<i>[[w:Simplified Chinese|simp.]]</i>"
	if simplified_input then
		trad_label, simp_label = simp_label, trad_label
	end
	local trad_annotation = desc .. ", " .. trad_label
	if not do_conv and norm_code ~= "vi" and norm_code ~= "ko" then
		trad_annotation = trad_annotation .. " and " .. simp_label
	end
	return {
		trad = trad_text,
		simp = do_conv and simp_text or nil,
		trad_annotation = trad_annotation,
		simp_annotation = desc .. ", " .. simp_label,
		variety_annotation = desc,
		tr = phonetic or nil,
		tr_annotation = tr_desc,
		generated_tr = generate_tr,
	}
end

local function shallow_copy(obj)
	local copy = {}
	for k, v in pairs(obj) do copy[k] = v end
	return copy
end

-- A caller's common annotation takes precedence over both generated defaults;
-- a layout-specific annotation (including false) takes precedence in that layout.
local function default_annotations(item, multiline, inline)
	if item.annotation == nil then
		item.annotation = multiline
		if item.inline_annotation == nil then
			item.inline_annotation = inline
		end
	end
end

-- Called by [[Module:uxquote]]; must not mutate the input group or its text objects.
-- Automatically create an orthographic alternate only when the caller has not
-- supplied explicit alternates. In that case the first item carries the caller's
-- decorations and the automatic alternate only the language/script annotation.
function export.preprocess(group, context)
	local result = shallow_copy(group)
	local texts = type(group.text) == "string" and {{text = group.text}} or group.text
	local first = texts[1]
	local tr_item = type(group.tr) == "string" and {text = group.tr} or group.tr and group.tr[1]
	if type(group.tr) == "table" and #group.tr > 1 then
		error("Multiple transliterations are not yet supported")
	end
	local manual_tr = tr_item and tr_item.text
	if first.subst and not manual_tr then
		error("subst= is not supported with Chinese example syntax; use pronunciation overrides or prefix the text with !")
	end

	local lang = first.lang or group.lang
	local sc_code = first.sc and first.sc:getCode()
	if sc_code and sc_code ~= "Hant" and sc_code ~= "Hani" and sc_code ~= "Hans" then
		error("Chinese example syntax expects Han input, not sc=" .. sc_code)
	end
	local simplified_input = sc_code == "Hans"
	local parsed = parse_text(first.text, manual_tr, lang, context.page, simplified_input,
		context.capitalize_sentences and not first.tr_nocap)
	local primary = shallow_copy(first)
	primary.text = parsed.trad
	primary.sc = first.sc or m_scripts.getByCode("Hant")
	-- As in zh-usex, the standard Mandarin inline form has no identity
	-- annotations. Other varieties show the variety once, after the last
	-- automatically generated orthographic form, and keep the reading label.
	local variety = lang:getCode()
	local standard_mandarin = variety == "cmn" or variety == "zh"
	local generate_simp = #texts == 1 and parsed.simp
	local inline_variety = parsed.variety_annotation
	if standard_mandarin then inline_variety = false end
	local primary_inline = inline_variety
	if generate_simp then primary_inline = false end
	default_annotations(primary, parsed.trad_annotation, primary_inline)
	primary.links_processed = true

	result.text = {primary}
	if not first.sc and group.norm then
		if type(group.norm) == "string" then
			result.norm = {{text = group.norm, sc = "auto"}}
		elseif #group.norm == 1 and not group.norm[1].sc then
			local norm = shallow_copy(group.norm[1])
			norm.sc = "auto"
			result.norm = {norm}
		end
	end
	if #texts > 1 then
		-- Explicit variants take precedence over generated ones. They can be
		-- in other scripts/languages and use the normal generic text syntax.
		for i = 2, #texts do
			result.text[i] = texts[i]
		end
	elseif generate_simp then
		table.insert(result.text, {
			text = parsed.simp,
			sc = m_scripts.getByCode(simplified_input and "Hant" or "Hans"),
			lang = lang,
			annotation = parsed.simp_annotation,
			inline_annotation = inline_variety,
			links_processed = true,
		})
	end

	if parsed.tr then
		local tr = tr_item and shallow_copy(tr_item) or {}
		tr.text = parsed.tr
		local inline_tr = parsed.tr_annotation
		if standard_mandarin then inline_tr = false end
		default_annotations(tr, parsed.tr_annotation, inline_tr)
		tr.generated = parsed.generated_tr
		result.tr = {tr}
	else
		-- Suppress generic auto-transliteration here: the Chinese parser has
		-- no support for this variety, or the caller specified tr=-.
		result.tr = "-"
	end
	return result
end

return export
