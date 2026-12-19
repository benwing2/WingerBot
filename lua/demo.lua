local export = {}

local string_remove_comments_module = "Module:string/removeComments"
local string_utilities_module = "Module:string utilities"

local require = require
local tonumber = tonumber
local unstrip_nowiki = mw.text.unstripNoWiki

local function remove_comments(...)
	remove_comments = require(string_remove_comments_module)
	return remove_comments(...)
end

-- Ported from [[w:Module:Demo]] by Benwing2 on Sep 1st 2023 around 6am UTC.
-- Significantly reworked since then; quite divergent by now.

local nowiki_strip_marker_pattern = "\127'\"`UNIQ%-%-nowiki%-" .. ("[%dA-F]"):rep(8) .. "%-QINU`\"'\127"

local nowiki_replacements = {
	["gt"] = ">",
	["lt"] = "<",
	["#123"] = "{",
	["#125"] = "}",
}

function export.main(frame)
	local boolean = {type = "boolean"}
	local parent_args = frame:getParent().args
	local args = require("Module:parameters").process(parent_args, {
		[1] = true,
		["fmt"] = {
			set = {
				["compact"] = true, ["c"] = "compact",
				["inline"] = true, ["i"] = "inline", ["1"] = "inline",
				["multiline"] = true, ["m"] = "multiline",
				["raw"] = true,
				["twoline"] = true, ["2"] = "twoline",
				["twocol"] = true, ["2c"] = "twocol", ["2col"] = "twocol",
				["nooutput"] = true, ["0"] = "nooutput",
			},
			default = frame.args.fmt or "compact"
		},
		["br"] = true,
		["fullsep"] = true,
		["sep"] = true,
		["reverse"] = boolean,
		["nocat"] = boolean,
		["style"] = true,
		["omit"] = {sublist = true, default = "pagename"},
		["compare_sandbox"] = true,
		["indent"] = true,
		["wiki_indent"] = true,
		-- Hack to allow for &gt; to appear in the output, if &amp;gt; is supplied in the input.
		-- Otherwise this isn't possible because > and &gt; both end up as &gt; when placed inside of <nowiki>...</nowiki>
		-- and passed through unstrip_nowiki(), and can't be distinguished. As a result, the code below converts &gt; back
		-- to >, and there's no way to get a literal &gt; in the output since &amp;gt; normally ends up unchanged.
		 ["replace_amp"] = boolean,
	})

	local raw_source = args[1]
	local fullsep, sep, fmt, rev, indent, wiki_indent =
		args.fullsep, args.sep, args.fmt, args.reverse, args.indent, args.wiki_indent
	wiki_indent = wiki_indent or indent or (fmt == "twoline" and ":" or "")
	local sep_indent = indent or ""
	if wiki_indent == "-" then
		wiki_indent = ""
	end
	if sep_indent == "-" then
		sep_indent = ""
	end

	local function get_source_and_output(stage)
		local source = raw_source
		if source:match(nowiki_strip_marker_pattern) then
			-- Unescape the four patterns that automatically get escaped by nowiki
			-- (taken from CoreTagHooks.php).
			source = unstrip_nowiki(source)
			source = source:gsub("()&([#gl][1t]2?[35]?);", function(pos, code)
				local ch = nowiki_replacements[code]
				if ch == "{" then -- -{
					return source:byte(pos - 1) == 0x2D and ch or nil
				elseif ch == "}" then -- }-
					return source:byte(pos + 6) == 0x2D and ch or nil
				end
				return ch
			end)
			if args.replace_amp then
				source = source:gsub("&amp;", "&")
			end
		end

		if stage == "sandbox" then
			local sandbox_source =
				source:gsub("^(.-{{)[^{}|]+([|}])", "%1" ..
					require(string_utilities_module).replacement_escape(args.compare_sandbox) .. "%2")
			if sandbox_source == source then
				error(require(string_utilities_module).escape_wikicode(
						"Internal error: Unable to create sandbox-template ({{" .. args.compare_sandbox ..
						"|...}}) version of source: " .. source))
			end
			source = sandbox_source
		end

		local output = fmt == "nooutput" and "" or remove_comments(frame:preprocess(source), "POST")
		-- FIXME: this will miss some categories.
		if args.nocat then
			output = output:gsub("%[%[Category.-%]%]", "")
		end
		for _, param in ipairs(args.omit) do
			if param ~= "-" then
				-- FIXME, this doesn't correctly handle nested template calls or HTML comments in the param value
				source = source:gsub(("| *%s *=[^{}|]*"):format(require(string_utilities_module).pattern_escape(param)), "")
			end
		end
		source = frame:extensionTag("syntaxhighlight", source, {
			lang = "wikitext",
			inline = fmt ~= "multiline" and fmt ~= "raw" and true or nil,
			style = args.style
		})
		return source, output
	end

	local prod_source, prod_output = get_source_and_output("production")
	local sandbox_source, sandbox_output
	if args.compare_sandbox then
		sandbox_source, sandbox_output = get_source_and_output("sandbox")
	end
	local function format_output(source, output, prefix)
		if not fullsep then
			local br = args.br
			if br then
				fullsep = tonumber(br) and ("<br />"):rep(tonumber(br)) or br
			elseif fmt == "inline" or fmt == "twoline" then
				fullsep = (sep or (rev and "⇐" or "⇒"))
				if fmt == "twoline" then
					fullsep = fullsep .. (wiki_indent == "" and "<br />" or "") .. "\n" .. wiki_indent
				end
			elseif fmt == "raw" or fmt == "nooutput" then
				fullsep = sep or ""
			elseif fmt == "twocol" then
				fullsep = sep or "||"
			else
				fullsep = sep_indent .. (sep or (rev and "generated from" or "which produces"))
				if fmt == "compact" then
					fullsep = (sep_indent == "" and "<p>" or "\n") .. fullsep .. (sep_indent == "" and "</p>" or "")
				end
				fullsep = "\n" .. fullsep .. "\n" .. wiki_indent
			end
		end

		if #fullsep > 0 and not (fullsep:find("\n", nil, true) or fullsep:match("<br%f[%W].->") or fullsep:match("<p%f[%W].->")) then
			fullsep = " " .. fullsep .. " "
		end

		local retval = wiki_indent .. prefix .. (rev and output .. fullsep .. source or source .. fullsep .. output)
		-- error(mw.dumpObject(retval:gsub("\n", "\\n")))
		return retval
	end

	if sandbox_output then
		return format_output(prod_source, prod_output, "'''production:''' ") .. "\n" ..
			format_output(sandbox_source, sandbox_output, "'''sandbox:''' ")
	else
		return format_output(prod_source, prod_output, "")
	end
end

return export
