local export = {}

local en_utilities_module = "Module:en-utilities"
local m_string_utilities = require("Module:string utilities")
local m_table = require("Module:table")

local umatch = m_string_utilities.match
local uupper = m_string_utilities.upper
local ulower = m_string_utilities.lower
local pattern_escape = m_string_utilities.pattern_escape
local list_to_set = m_table.listToSet
local dump = mw.dumpObject

local insert = table.insert
local unpack = unpack or table.unpack -- Lua 5.2 compatibility

--[==[
Generate labels for inflection classes. `data` is a table with the following fields:
* `labels`: The table into which the labels are written.
* `pos`: The singular part of speech, e.g. "noun".
* `stem_classes`: Table of possible stem classes and associated properties. See below.
* `principal_parts`: List of the principal part fields and descriptions. Each list element is a two-element list
  consisting of {"FIELD", "DESCRIPTION"} where FIELD is the field in the element in `stem_classes` (e.g. "nom_sg",
  "gen_sg", "pl", "sup") containing the detailed description of what this principal part looks like, and DESCRIPTION
  is the corresponding English description of the principal part (e.g. "nominative singular").
* `mark_up_spec`: Optional function to add markup to a spec. Takes two arguments, the spec and a flag `nolink`; if the
  flag is true, links should not be present in the resulting markup. The default just converts literal text enclosed
  in <...> into italics.
* `make_spec_bare`: Optional function to make a spec (stem class or sortkey) free of markup. The default just converts
  literal text enclosed in <...> into bare text.
* `addl`: Optional additional text to be displayed in the footer of each category page.

`stem_classes` is a table describing the various stem classes and how to format the category description of each. It is
a table with keys specifying the stem classes and values consisting of an object containing properties of the stem
class. If the stem class contains the word 'GENDER' in it, it expands into labels both for a parent category that
subsumes several genders (obtained by removing the word 'GENDER' and following whitespace) as well as gender-specific
children categories (obtained by replacing the word 'GENDER' with the genders specified in the `possible_genders`
field). The stem class can contain literal text (e.g. suffixes), which will be marked up appropriately (e.g. italicized)
in breadcrumbs and titles. The fields of the property object for a given stem class are as follows:
* `gender`: The description of the gender(s) of the stem class. If preceded by ~, the description is preceded by
  "most commonly". This appears in the `additional` field of the label properties. It is not used in gender-specific
  children categories; instead the gender of that category is used.
* `possible_genders`: The possible genders this class occurs in. If this is specified, the word 'GENDER' must occur in
  the stem class, and gender-specific variants of the stem class (with GENDER replaced by the possible genders) are
  handled along with a parent category subsuming all genders. 
* `PRINCIPAL_PART`: The ending for the specified principal part. Use <...> to enclose literal Latin-script text (e.g.
  suffixes), which will be italicized. There will be one field for each principal part listed in the `principal_parts`
  table described above.
* `GENDER_PRINCIPAL_PART`: The ending for the GENDER variant of the specified principal part. If not specified, the
  value of `PRINCIPAL_PART` is used.
* `breadcrumb`: The breadcrumb for the category, appearing in the trail of breadcrumbs at the top of the page. If this
  stem has gender-specific variants, the breadcrumb specified here is used only for the parent category, while the
  gender-specific child categories use the gender as the breadcrumb. If not specified, it defaults to `sortkey`. If that
  is also not specified, or if the breadcrumb has the value "+", the stem class (without the word 'GENDER') is used.
  (Use "+" when a sortkey is specified but the stem class should be used as the breadcrumb.)
* `parent`: The parent category or categories. If specified, the actual category label is formed by appending the part
  of speech (e.g. "nouns"). Defaults to "POS by inflection type" where POS is the part of speech. Note that
  gender-specific child categories do not use this, but always have the gender-subsuming parent stem class category as
  their parent.
* `sortkey`: The sort key used for sorting this category among its parent's children. Defaults to the stem class
  (without the word 'GENDER'). Note that gender-specific child categories do nto use this, but always use the gender
  as the sort key.
* `addl`: Optional additional text to be displayed in the footer of the category page.
* `GENDER_addl`: Optional additional text to be displayed in the footer of a gender-specific category page, defaulting
  to `addl`. Use the value `false` to cancel out a non-gender-specific value.
]==]
function export.add_inflection_labels(data)
	for _, reqfield_spec in ipairs {
		{"labels", "table of labels"},
		{"pos", "singular part of speech"},
		{"stem_classes", "table of possible stem classes and associated properties"},
		{"principal_parts", "list of principal part fields and names"},
	} do
		local reqfield, gloss = unpack(reqfield_spec)
		if not data[reqfield] then
			error(("Internal error: Missing field '%s', which should containing the %s"):format(reqfield, gloss))
		end
	end

	local function default_mark_up_spec(spec, nolink)
		return (spec:gsub("<(.-)>", "''%1''"))
	end
	local function default_make_spec_bare(spec)
		return (spec:gsub("<(.-)>", "%1"))
	end
	local function mark_up_spec(spec, nolink)
		return (data.mark_up_spec or default_mark_up_spec)(spec, nolink)
	end
	local function make_spec_bare(spec)
		return (data.make_spec_bare or default_make_spec_bare)(spec)
	end
	local plpos = require(en_utilities_module).pluralize(data.pos)
	for full_infl, spec in pairs(data.stem_classes) do
		local subgenders = spec.possible_genders

		-- Get the stem type.
		local infl
		if subgenders then
			if not full_infl:find("GENDER") then
				error(("Internal error: Declension spec '%s' needs to have the word 'GENDER' in it, in all caps"):format(full_infl))
			end
			infl = full_infl:gsub("GENDER ", "")
		else
			infl = full_infl
		end

		-- Get the breadcrumb.
		local breadcrumb = spec.breadcrumb or spec.sortkey or "+"
		if breadcrumb == "+" then
			breadcrumb = infl
		end

		-- Generate the parents.
		local parents = {}
		local spec_parents = spec.parent
		if type(spec_parents) == "string" then
			spec_parents = {spec_parents}
		end
		local parent_sort = make_spec_bare(spec.sortkey or infl)
		if spec_parents then
			for _, parent in ipairs(spec_parents) do
				table.insert(parents, {name = make_spec_bare(parent) .. " " .. plpos, sort = parent_sort})
			end
		else
			table.insert(parents, {name = plpos .. " by inflection type", sort = parent_sort})
		end

		-- Generate the additional text, including principal part descriptions and footer.
		local function create_addl(gender_spec, subgender_prefix)
			local addl_parts = {}
			local function ins(txt)
				table.insert(addl_parts, txt)
			end
			local function insert_header(gender_spec)
				if gender_spec then
					local most_commonly, gender = gender_spec:match("^(~)(.*)$")
					most_commonly = most_commonly and "most commonly " or ""
					gender = gender or gender_spec
					ins(("These %s are %s%s, typically with the following endings:\n"):format(plpos, most_commonly,
						mark_up_spec(gender)))
				else
					ins(("These %s typically have the following endings:\n"):format(plpos))
				end
			end
			local function process_ending(field, desc, is_last)
				local ending_spec = spec[subgender_prefix .. field] or spec[field]
				if not ending_spec then
					error(("Internal error: for inflection '%s', field '%s' for principal part '%s' is missing"):format(
						full_infl, field, desc))
				end
				return ("* in the %s: %s%s"):format(desc, mark_up_spec(ending_spec), is_last and "." or ";\n")
			end
			local function insert_principal_part_info(subgender_prefix)
				for i, ppart_spec in ipairs(data.principal_parts) do
					local ppart_field, ppart_desc = unpack(ppart_spec)
					ins(process_ending(ppart_field, ppart_desc, i == #data.principal_parts))
				end
			end
			insert_header(gender_spec)
			insert_principal_part_info("")
			local spec_addl = spec[subgender_prefix .. "addl"]
			if spec_addl == nil then
				spec_addl = spec.addl
			end
			if data.addl or spec_addl then
				local footer_parts = {}
				if data.addl then
					table.insert(footer_parts, mark_up_spec(data.addl))
				end
				if spec_addl then
					table.insert(footer_parts, mark_up_spec(spec_addl))
				end
				ins("\n" .. table.concat(footer_parts, " "))
			end
			return table.concat(addl_parts)
		end

		data.labels[make_spec_bare(infl) .. " " .. plpos] = {
			description = "{{{langname}}} " .. mark_up_spec(infl) .. " " .. plpos .. ".",
			displaytitle = "{{{langname}}} " .. mark_up_spec(infl, "nolink") .. " " .. plpos,
			additional = create_addl(spec.gender, ""),
			breadcrumb = mark_up_spec(breadcrumb, "nolink"),
			parents = parents,
		}
		if subgenders then
			for _, subgender in ipairs(subgenders) do
				local gender_infl = full_infl:gsub("GENDER", subgender)
				data.labels[make_spec_bare(gender_infl) .. " " .. plpos] = {
					description = "{{{langname}}} " .. mark_up_spec(gender_infl) .. " " .. plpos .. ".",
					displaytitle = "{{{langname}}} " .. mark_up_spec(gender_infl, "nolink") .. " " .. plpos,
					additional = create_addl(subgender, subgender .. "_"),
					breadcrumb = subgender,
					parents = {{
						name = make_spec_bare(infl) .. " " .. plpos,
						sort = subgender,
					}},
				}
			end
		end
	end
end


local recognized_label_fields = list_to_set {
	"additional",
	"breadcrumb",
	"breadcrumb_base",
	"breadcrumb_key",
	"breadcrumb_and_first_sort_base",
	"breadcrumb_and_first_sort_key",
	"umbrella",
	"umbrella_parents",
}

--[==[
Add category labels to `labels` from the specs in `specs`. The intent is to allow easy specification of iteration over
part-of-speech and similar variables to construct multiple similar labels. `specs` is a list of labels specs, each of
which is a table with three positional fields and additional named fields. The positional fields are as follows:
* `[1]` = the label itself;
* `[2]` = the description, without any preceding `{{{langname}}}` or following period;
* `[3]` = the value of `parents`.
If the language name (i.e. `{{{langname}}}`) appears other than at the beginning of the description, include it in the
description and it will not be prepended. Note that in such a case, `{{{langname}}}` should be in an appositive
construction, e.g. `{{{langname}}} words`, because when constructing the umbrella description, a non-initial occurrence
of `{{{langname}}}` will be replaced with `specific-language`.

In addition, the table can contain named fields. There are three types of named fields:
# Fields referring to other properties of the label. These are such as `additional`, `breadcrumb`, `breadcrumb_base`,
  `breadcrumb_key`, `umbrella`, etc. These will be stored directly the label, but will be processed for variable
  references (see below).
# ''Iteration variables''. Any string anywhere in a positional or named field can contain ''variable references'', e.g.
  `{pos}`, which refer to variables that will be iterated over. The values to be iterated over are specified by
  ''variable-list'' fields, e.g. `pos = {"nouns", "verbs", "adjectives"}`. If there are multiple iteration variables,
  each will be iterated over, meaning that e.g. if there are three variables with respectively K, M and N values, there
  will be K*M*N labels. Each value of an iteration variable list is either a string (the actual value) or a table where
  the `[1]` (the first positional field) is the value and named fields specify values of ''ancillary'' variables, which
  are not iterated over but which are appropriately substituted when the variable being iterated over takes the
  specified value. For example, the field
  `sufpos = {{"prefixes", begin_end = "beginnings"}, {"suffixes", begin_end = "endings"}}` specifies that the iteration
  variable `sufpos` will be iterated over with the values `prefixes` and `suffixes`, and when this happens, the
  ancillary variable `begin_end` will have the value `beginnings` when `sufpos` has the value `prefixes`, and will have
  the value `endings` when `sufpos` has the value `suffixes`. Ancillary variables can be referred to in the same fashion
  as iteration variables, e.g. `{begin_end}` and `{sufpos}`.
# Ancillary default values. Fields beginning with `default_` supply the default value for ancillary variables whose
  value is not explicitly given for a specific value of an iteration variable. For example, if the iteration variable
  `pos` is specified using `pos = {"nouns", "proper nouns", {"suffixes", posdesc = "suffixes that form nouns"}}`, the
  ancillary variable `posdesc` will have the value `suffixes that form nouns` when `pos` has the value `suffixes`, but
  is otherwise unspecified. The value for the other iteration values is specified through a default, such as
  `default_posdesc = "{pos}"`, which says that the value should be `"{pos}"` (i.e. the same as the iteration value) for
  other iteration values. Defaults can also be specified at top level using the `defaults` field. If an ancillary
  variable is left unspecified, and there is no default value either in the label spec or at top level, an error will
  be thrown if/when a reference to the specified ancillary variable occurs.
]==]
function export.add_labels_from_specs(labels, specs)
	for _, spec in ipairs(specs.specs) do
		mw.log(("Processing spec: %s"):format(dump(spec)))
		local label_spec = spec[1]
		local description_spec = spec[2]
		if not description_spec:find("{{{langname}}}") then
			description_spec = "{{{langname}}} " .. description_spec
		end
		description_spec = description_spec .. "."
		local parents_spec = spec[3]
		local additional_label_properties = {}
		local ancillary_defaults = {}
		local iteration_vars = {}
		for k, v in pairs(spec) do
			if type(k) == "number" then
				if k >= 1 and k <= 3 then
					-- OK
				else
					error(("Internal error: Unrecognized positional field %s=%s in spec %s"):format(k, dump(v), dump(spec)))
				end
			elseif recognized_label_fields[k] then
				additional_label_properties[k] = v
			elseif k:find("^default_") then
				local ancvar = k:gsub("^default_", "")
				ancillary_defaults[ancvar] = v
			else
				if not v[1] then
					error(("Internal error: Iteration variable %s=%s is not in list form in spec %s"):format(k, dump(v), dump(spec)))
				end
				insert(iteration_vars, {k, v})
			end
		end
		local function expand_variables_in_string(str, iteration_values)
			if not str:find("{") then
				return str
			end
			str = str:gsub("{{{", "\1"):gsub("}}}", "\2"):gsub("{{", "\3"):gsub("}}", "\4")
			if str:find("{") then
				str = str:gsub("{([^{}]*)}", function(var)
					if iteration_values[var] then
						return expand_variables_in_string(iteration_values[var], iteration_values)
					else
						error(("Internal error: Unable to expand variable {%s} in %s in spec %s"
						):format(var, dump(str), dump(spec)))
					end
				end)
			end
			str = str:gsub("\1", "{{{"):gsub("\2", "}}}"):gsub("\3", "{{"):gsub("\4", "}}")
			return str
		end

		local function expand_variables(val, iteration_values)
			if type(val) == "string" then
				return expand_variables_in_string(val, iteration_values)
			elseif type(val) ~= "table" then
				return val
			else
				for k, v in pairs(val) do
					local newval = {}
					newval[k] = expand_variables(v, iteration_values)
					return newval
				end
			end
		end

		local function construct_iteration_values(explicit_values)
			local iteration_values = {}
			local ancillary_values = {}
			for k, v in pairs(explicit_values) do
				if type(v) == "string" then
					iteration_values[k] = v
				else
					iteration_values[k] = v[1]
					for kk, vv in pairs(v) do
						if type(kk) == "number" then
							if kk == 1 then
								-- OK
							else
								error(("Internal error: Unrecognized positional field %s=%s in iteration value %s=%s in spec %s"
								):format(kk, dump(vv), k, dump(v), dump(spec)))
							end
						elseif ancillary_values[kk] then
							error(("Trying to set ancillary variable %s=%s in iteration value %s=%s and encountered already-set variable; presumably set in different iteration variables; spec %s"
							):format(kk, dump(vv), k, dump(v), dump(spec)))
						elseif type(vv) ~= "string" then
							error(("Internal error: Ancillary value %s=%s not a string in iteration value %s=%s; spec %s"
							):format(kk, dump(vv), k, dump(v), dump(spec)))
						else
							ancillary_values[kk] = vv
						end
					end
				end
			end
			local merged_ancillary_values = {}
			-- First merge the overall defaults.
			if specs.defaults then
				for k, v in pairs(specs.defaults) do
					if type(v) ~= "string" then
						error(("Internal error: Top-level ancillary default %s=%s not a string"):format(k, dump(v)))
					end
					merged_ancillary_values[k] = v
				end
			end
			-- Now merge the per-spec defaults.
			for k, v in pairs(ancillary_defaults) do
				if type(v) ~= "string" then
					error(("Internal error: Ancillary default %s=%s not a string; spec %s"):format(k, dump(v), dump(spec)))
				end
				merged_ancillary_values[k] = v
			end
			-- Now merge the per-iteration-value values; we already checked above that they are strings.
			for k, v in pairs(ancillary_values) do
				merged_ancillary_values[k] = v
			end
			-- Now merge the ancillary values into the iteration values.
			for k, v in pairs(merged_ancillary_values) do
				if iteration_values[k] then
					error(("Trying to set ancillary variable %s=%s in iteration values structure and encountered already-set variable with value %s; naming clash between iteration and ancillary variablesu; spec %s"
					):format(k, dump(v), dump(iteration_values[k]), dump(spec)))
				end
				iteration_values[k] = v
			end
			return iteration_values
		end

		local function add_label(explicit_values)
			local iteration_values = construct_iteration_values(explicit_values)
			local label_obj = {
				description = expand_variables(description_spec, iteration_values),
				parents = expand_variables(parents_spec, iteration_values),
			}
			for k, v in pairs(additional_label_properties) do
				label_obj[k] = expand_variables(v, iteration_values)
			end
			local label = expand_variables(label_spec, iteration_values)
			mw.log(("%s = %s"):format(dump(label), dump(label_obj)))
			labels[label] = label_obj
		end

		local iteration_indices = {}
		local iteration_lengths = {}
		local num_vars = #iteration_vars
		if num_vars == 0 then
			add_label({})
		else
			for i = 1, num_vars do
				insert(iteration_indices, 1)
				insert(iteration_lengths, #iteration_vars[i])
			end
			-- Loop over the Cartesian product of all iteration variables. In each iteration through the loop, we
			-- process one set of indices.
			while true do
				local explicit_values = {}
				for i, iteration_var in ipairs(iteration_vars) do
					local var, values = unpack(iteration_var)
					explicit_values[var] = values[iteration_indices[i]]
				end
				add_label(explicit_values)
				-- Now increment the iteration indices using the odometer algorithm.
				local next_var_index = 1
				while true do
					iteration_indices[next_var_index] = iteration_indices[next_var_index] + 1
					if iteration_indices[next_var_index] > iteration_lengths[next_var_index] then
						iteration_indices[next_var_index] = 1
						next_var_index = next_var_index + 1
						if next_var_index > num_vars then
							break
						end
					else
						break
					end
				end
				if next_var_index > num_vars then
					break
				end
			end
		end
	end
end


--[==[
Set `breadcrumb_base` on the labels in `label` by chopping off the parent (or the parent's parent, etc.) from the
beginning or end of the label, if possible. This will not override existing breadcrumbs (using any of the breadcrumb or
breadcrumb-related settings). `addl_terms_to_remove_for_breadcrumb_base` is a list of additional terms that will be
chopped off of either end of the label to form the `breadcrumb_base`. (For example,
[[Module:category tree/affixes and compounds]] specifies { {"compounds"}} because the parent is {"compound terms"} but
many children end in {"compounds"}, and [[Module:category tree/entry maintenance]] specifies { {"entries", "terms"}},
which occurs at the beginning of many entry-maintenance categories.) `addl_terms_to_remove_for_sort` is a list of
additional terms to remove from the beginning of the computed `breadcrumb_base` to form the value of `sort` in the
first parent. If such a term is removed, `sort` will be set in the first parent if not already set, which will override
the sort base coming from `breadcrumb_base`. (For example, [[Module:category tree/entry maintenance]] specifies
{ {"with"}}. The effect of this combined with the above setting is that a label like
{"entries with incorrect language header"} with first parent {"entry maintenance"} will have a breadcrumb
{"with incorrect language header"} and a sort key {"incorrect language header"}.
]==]
function export.add_partial_breadcrumbs(labels_cats, addl_terms_to_remove_for_breadcrumb_base, addl_terms_to_remove_for_sort)
	for label, data in pairs(labels_cats) do
		if data.breadcrumb == nil and data.breadcrumb_key == nil and data.breadcrumb_base == nil and
			data.breadcrumb_and_first_sort_key == nil and data.breadcrumb_and_first_sort_base == nil then
			local pardata = data
			local function make_anycase_term_to_remove(term)
				local first, rest = umatch(term, "^(.)(.*)$")
				return ("[%s%s%s]%s"):format(first, uupper(first), ulower(first), pattern_escape(rest))
			end
			-- Check a term against the beginning and end of the label and if found, set the breadcrumb base
			-- accordingly. Return true if the breadcrumb_base was set, otherwise false. If additional terms to check
			-- for sortkey removal are given, we check those terms at the beginning of the chopped breadcrumb_base or
			-- the label (regardless of whether we were able to remove any terms from the breadcrumb), and if we were
			-- able to remove any terms, attempt to set the sortkey.
			local function check_breadcrumb_base_term(term_to_remove)
				local breadcrumb_base
				local term_to_remove_pattern = make_anycase_term_to_remove(term_to_remove)
				-- Check the end of the label for the term to remove.
				breadcrumb_base = umatch(label, ("^(.-) %s$"):format(term_to_remove_pattern))
				if not breadcrumb_base then
					-- If not found, check the beginning of the label for the term to remove.
					breadcrumb_base = umatch(label, ("^%s (.-)$"):format(term_to_remove_pattern))
				end
				local breadcrumb_base_set = not not breadcrumb_base
				breadcrumb_base = breadcrumb_base or label
				-- If additional terms to remove to form the sortkey, do it now.
				if addl_terms_to_remove_for_sort then
					for _, addl_term in ipairs(addl_terms_to_remove_for_sort) do
						local sort = umatch(breadcrumb_base, ("^(.-) %s$"):format(make_anycase_term_to_remove(addl_term)))
						if sort then
							-- Attempt to set the `sort` on the first parent, but don't override an existing value.
							local parents = data.parents
							if type(parents) == "string" or type(parents) == "table" and not parents[1] then
								parents = {parents}
							end
							if parents and parents[1] then
								local parent = parents[1]
								if type(parent) == "string" then
									parent = {name = parent}
								end
								if type(parent) == "table" and not parent.sort then
									parent.sort = sort
									parents[1] = parent
									data.parents = parents
								end
							end
							break
						end
					end
				end
				if breadcrumb_base_set then
					data.breadcrumb_base = breadcrumb_base
					return true
				end
				return false
			end
			while true do
				-- Loop over first parents and first parents of first parents until there are no more.
				local parents = pardata.parents
				if type(parents) == "string" or type(parents) == "table" and not parents[1] then
					parents = {parents}
				end
				if not parents or not parents[1] then
					break
				end
				local parent = parents[1]
				if type(parent) == "table" then
					parent = parent.name
				end
				if type(parent) == "string" then
					if check_breadcrumb_base_term(parent) then
						break
					end
					pardata = labels_cats[parent]
					if not pardata then
						break
					end
				else
					break
				end
			end
			-- Also check additional specified terms to remove from the label to form the breadcrumb.
			if addl_terms_to_remove_for_breadcrumb_base then
				for _, addl_term in ipairs(addl_terms_to_remove_for_breadcrumb_base) do
					if check_breadcrumb_base_term(addl_term) then
						break
					end
				end
			end
		end
	end
end

-- FIXME: Older entry point.
export.add_partial_breadcrumbs_to_labels = export.add_partial_breadcrumbs

--[==[
Finalize the labels in `labels` according to the specs in `data`. This does two things:
# Set `breadcrumb_base` on the labels in `label` by chopping off the parent (or the parent's parent, etc.) from the
  beginning or end of the label, if possible. This will not override existing breadcrumbs (using any of the breadcrumb
  or breadcrumb-related settings). `data.addl_terms_to_remove_for_breadcrumb_base` is a list of additional terms that
  will be chopped off of either end of the label to form the `breadcrumb_base`. (For example,
  [[Module:category tree/affixes and compounds]] specifies { {"compounds"}} because the parent is {"compound terms"} but
  many children end in {"compounds"}, and [[Module:category tree/entry maintenance]] specifies { {"entries", "terms"}},
  which occurs at the beginning of many entry-maintenance categories.) `data.addl_terms_to_remove_for_sort` is a list of
  additional terms to remove from the beginning of the computed `breadcrumb_base` to form the value of `sort` in the
  first parent. If such a term is removed, `sort` will be set in the first parent if not already set, which will
  override the sort base coming from `breadcrumb_base`. (For example, [[Module:category tree/entry maintenance]]
  specifies { {"with"}}. The effect of this combined with the above setting is that a label like
  {"entries with incorrect language header"} with first parent {"entry maintenance"} will have a breadcrumb
  {"with incorrect language header"} and a sort key {"incorrect language header"}.
# Add an `umbrella_parents` key if not already present and `data.default_umbrella_parents` is specified.
]==]
function export.finalize_labels(labels, data)
	data = data or {}
	export.add_partial_breadcrumbs(labels,
		data.addl_terms_to_remove_for_breadcrumb_base, data.addl_terms_to_remove_for_sort)
	if data.default_umbrella_parents then
		-- Add 'umbrella_parents' key if not already present.
		for label, labdat in pairs(labels) do
			if not labdat.umbrella_parents then
				labdat.umbrella_parents = data.default_umbrella_parents
			end
		end
	end
end

function export.finalize_raw_categories(raw_categories, data)
	data = data or {}
	export.add_partial_breadcrumbs(raw_categories,
		data.addl_terms_to_remove_for_breadcrumb_base, data.addl_terms_to_remove_for_sort)
end

return export
