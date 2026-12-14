local export = {}

local u = mw.ustring.char
local split = mw.text.split
local gsplit = mw.text.gsplit

local TEMP1 = u(0xFFF0)

-- Fancy version of ine() (if-not-empty). Converts empty string to nil, but also strips leading/trailing space.
local function ine(arg)
	if not arg then return nil end
	arg = mw.text.trim(arg)
	if arg == "" then return nil end
	return arg
end

function export.call(frame)
	local direct_args = frame.args
	local parent_args = frame:getParent().args
	local args = {}
	local template = ine(direct_args[1])
	-- Processing parent args must come first so that direct args override parent args. Note that if a direct arg is
	-- specified but is blank, it will still override the parent arg (with nil).
	for k, v in pairs(parent_args) do
		args[k] = ine(v)
	end

	-- Process externally-specified aliases. The value of `alias` is a list of semicolon-separated specs, each of which
	-- is of the form DEST:SOURCE,SOURCE,... where DEST is the canonical name of a parameter and SOURCE refers to an
	-- alias. Whitespace is allowed between all delimiters. The order of aliases may be important. For example, for
	-- {{quote-journal}}, title= contains the article name and is an alias of underlying chapter=, while journal= or
	-- work= contains the journal name and is an alias of underlying title=. As a result, the title -> chapter alias
	-- must be specified before the journal/work -> title alias.
	--
	-- Whenever we copy a value from argument SOURCE to argument DEST, we record an entry for the pair in alias_map, so
	-- that when we would display an error message about DEST, we display SOURCE instead.
	--
	-- Do alias processing (and ignore and error_if processing) before processing direct_args so that e.g. we can set up
	-- an alias of title -> chapter and then set title= to something else in the direct args ({{quote-hansard}} does
	-- this).
	--
	-- FIXME: Delete this once we've converted all alias processing to internal.
	local aliases = ine(direct_args["@alias"])
	if aliases then
		-- Allow and discard a trailing semicolon, to make managing multiple aliases easier.
		aliases = aliases:gsub("%s*;$", "")
		for alias_spec in gsplit(aliases, "%s*;%s*") do
			local alias_spec_parts = split(alias_spec, "%s*:%s*")
			if #alias_spec_parts ~= 2 then
				error(("Alias spec '%s' should have one colon in it"):format(alias_spec))
			end
			local dest, sources = unpack(alias_spec_parts)
			sources = split(sources, "%s*,%s*")
			local saw_source = nil
			for _, source in ipairs(sources) do
				if source:match("^%d+$") then
					source = tonumber(source)
				end
				if args[source] then
					if saw_source == nil then
						saw_source = source
					else
						error(("|%s= and |%s= are aliases; cannot specify a value for both"):format(saw_source, source))
					end
				end
			end
			if saw_source then
				if args[dest] then
					error(("|%s= is an alias of |%s=; cannot specify a value for both"):format(saw_source, dest))
				end
				args[dest] = args[saw_source]
				-- Wipe out the original after copying. This is important in case of transitive aliases (e.g.
				-- `foo:bar; bar:baz`) and to ensure that the original doesn't incorrectly get propagated to the
				-- called template.
				args[saw_source] = nil
			end
		end
	end

	local ignores = ine(direct_args["@ignore"])
	if ignores then
		ignores = ignores:gsub(", ", TEMP1 .. " ")
		for ignore in mw.text.gsplit(ignores, ",", true) do
			ignore = ignore:gsub(TEMP1, ",")
			if ignore:match("^[0-9]+$") then
				ignore = tonumber(ignore)
			end
			args[ignore] = nil
		end
	end 

	-- Process @error_if. The value of `@error_if` is a comma-separated list of parameter names to throw an error if seen
	-- in parent_args (they are params we overwrite in the direct args).
	local error_ifs = ine(direct_args["@error_if"])
	if error_ifs then
		-- FIXME: This loop duplicates the loop for @ignore. We should create an iterator to abstract the functionality.
		error_ifs = error_ifs:gsub(", ", TEMP1 .. " ")
		for error_if in mw.text.gsplit(error_ifs, ",", true) do
			error_if = error_if:gsub(TEMP1, ",")
			if error_if:match("^[0-9]+$") then
				error_if = tonumber(error_if)
			end
			if ine(parent_args[error_if]) then
				error(
					("Cannot specify a value |%s=%s as it would be overwritten or ignored"):format(
						error_if,
						ine(parent_args[error_if])
					)
				)
			end
		end
	end

	for k, v in pairs(direct_args) do
		if k == 1 or k == "@ignore" or k == "@error_if" or k == "@alias" then
		elseif type(k) == "number" then
			-- Since we pass the template in 1=, we need to move all numbered args down by one.
			-- An alternative is to pass the template in e.g. @template.
			args[k - 1] = ine(v)
		else
			args[k] = ine(v)
		end
	end
	return frame:expandTemplate{title = template, args = args}
end

return export
