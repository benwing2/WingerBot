local data = {}

local han_scripts = {Hani = true, Hant = true, Hans = true}

-- Capitalize the first letter of automatically transliterated sentences.
-- The script-qualified family default is used by the Chinese processor;
-- generic transliteration (including ! bypasses) retains its old policy.
-- Chinese reading-specific exceptions are handled in uxquote/zh, as the
-- normalized reading code is not necessarily the language's parent.
data.capitalize_sentences = {
	languages = {ii = true, jje = true, ko = true},
	families = {{"zhx", true, han_scripts}},
}

-- Language-specific uxquote preprocessors (module names).
-- Language entries override inherited entries and family defaults; false disables processing.
-- Family entries are ordered {family code, value, optional script set} tuples, most specific first.
data.processors = {
	languages = {
		-- Dungan also lists Han, and the romanization varieties inherit scripts.
		dng = false,
		["cmn-pinyin"] = false,
		["cmn-tongyong"] = false,
		["cmn-wadegiles"] = false,
		["zh-postal"] = false,
		["cmn-palladius"] = false,
	},
	families = {{"zhx", "Module:User:Benwing2/uxquote/zh", han_scripts}},
}

return data
