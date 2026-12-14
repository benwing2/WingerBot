local export = {}
local pos_functions = {}

local lang = require("Module:languages").getByCode("ang")

local force_cat = false -- for testing; if true, categories appear in non-mainspace pages

local table_module = "Module:table"
local m_headword_utilities = require("Module:headword utilities")

local insert = table.insert
local dump = mw.dumpObject

local umatch = mw.ustring.match

local valid_genders = {
	"m", "f", "n", "m-p", "f-p", "n-p", "?",
}

--[==[
Main entry point. Takes these params:
; {{para|1}}
: The part of speech, pluralized; omit for {{tl|ang-head}}.
; {{para|def}}
: Optional default value for the template page.
]==]
function export.show(frame)
	return m_headword_utilities.process_headword {
		lang = lang,
		frame = frame,
		pos_functions = pos_functions,
		force_cat = force_cat,
		numbered_head = true,
	}
end

local function is_special_suffix_chop_shortcut(data, val)
	return not not val.term:find("^%-.")
end

local function handle_special_suffix_chop_shortcut(termobj)
	local suffix = termobj.infl.term:match("^%-(.+)$")
	if not suffix then
		error(("Internal error: Misformed special shortcut '%s' passed in: %s"):format(
			termobj.infl.term, dump(termobj)))
	end
	local pagename = termobj.headdata.pagename
	local chopped_pagename = umatch(pagename,
		"^(.-)[aeiouAEIOUáéíóúÁÉÍÓÚàèìòùÀÈÌÒÙ]+[bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ]*$")
	if not chopped_pagename then
		error(("Unable to use suffix-chop shortcut because the pagename '%s' doesn't end in a vowel cluster " ..
			"followed by optional consonant cluster"):format(pagename))
	end
	return chopped_pagename .. suffix
end

local function augment_infls_with_suffix_chop(infls)
	for _, infl in ipairs(infls) do
		if not infl.type and infl.label and not infl.is_special and not infl.resolve_special then
			infl.is_special = is_special_suffix_chop_shortcut
			infl.resolve_special = handle_special_suffix_chop_shortcut
		end
	end
	return infls
end

pos_functions["adjectives"] = {
	infls = augment_infls_with_suffix_chop {
        {"indecl", type = "boolean", fixed_label = "indeclinable", cat = "indeclinable adjectives"},
		{"comp", label = "comparative"},
		{"sup", label = "comparative"},
		{"adv", label = "adverb"},
	}
}

pos_functions["adverbs"] = {
	infls = augment_infls_with_suffix_chop {
		{"comp", label = "comparative"},
		{"sup", label = "superlative"},
	}
}

local function generate_noun_pos(is_proper)
    return {
        infls = augment_infls_with_suffix_chop {
            {2, type = "genders", valid_genders = valid_genders, default = "?"},
            {"indecl", type = "boolean", fixed_label = "indeclinable", cat = "indeclinable " .. (is_proper and "proper nouns" or "nouns")},
            {3, label = "nominative plural", label_for_cats_and_modes = "plural",
                request = not is_proper and
                    function(data)
						return not data.process_props.args.indecl and not m_headword_utilities.is_plurale_tantum(data.genders)
					end
                or nil,
            },
            {"f", label = "female equivalent"},
            {"m", label = "male equivalent"},
        },
    }
end

pos_functions["nouns"] = generate_noun_pos(false)
pos_functions["proper nouns"] = generate_noun_pos(true)

-- pos_functions["verbs"] -- currently no verb-specific info

local function generate_degree_adj_adv(pos, this_label, other_degree_arg, other_degree_label)
    return {
		pos_category = function(data)
			-- If comparative-only or superlative-only, treat as a regular adjective/adverb and have a category
			-- "Old English comparative-only adverbs" etc. in place of non-lemma "Old English comparative adverbs".
			if data.process_props.args.tantum then
				return pos
			end
		end,
        infls = augment_infls_with_suffix_chop {
			{"indecl", type = "boolean", fixed_label = "indeclinable", cat = "indeclinable " .. pos},
			{"tantum", type = "boolean", fixed_label = this_label .. "-only", cat = this_label .. "-only " .. pos},
			{"positive", label = "positive"},
			{other_degree_arg, label = other_degree_label},
		}
    }
end

pos_functions["comparative adjectives"] = generate_degree_adj_adv("adjectives", "comparative", "sup", "superlative")
pos_functions["comparative adverbs"] = generate_degree_adj_adv("adverbs", "comparative", "sup", "superlative")
pos_functions["superlative adjectives"] = generate_degree_adj_adv("adjectives", "superlative", "comp", "comparative")
pos_functions["superlative adverbs"] = generate_degree_adj_adv("adverbs", "superlative", "comp", "comparative")

return export