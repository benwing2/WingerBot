local U = unicode.utf8
local data = dofile("/mnt/data/patch5/zh-usex-data.lua")
local registry = dofile("/mnt/data/uxquote-data(5).lua")
local scripts = setmetatable({}, {__index=function(t,k)
	local sc = {getCode=function() return k end, getDisplayForm=function() return k end}
	rawset(t,k,sc); return sc
end})
local tracks, generic_links, generic_tr = {}, 0, 0
local function track(s) tracks[s]=true end
local function lang(code, parent, family, script, mixed)
	local l = {
		getCode=function() return code end,
		getFullCode=function() return parent and parent:getFullCode() or code end,
		getFullName=function() return parent and parent:getFullName() or code end,
		getCanonicalName=function() return code end,
		getParent=function() return parent end,
		inFamily=function(_,f) return f=="zhx" and (family or mixed) end,
		getFamily=function() return {getCode=function() return family and "zhx-sub" or "other" end,
			inFamily=function(_, f) return f == "zhx" and family or false end} end,
		findBestScript=function(_, text) return scripts[script or (family and "Hant" or "Latn")] end,
		transliterate=function(_,s) generic_tr=generic_tr+1; return "generic:"..s end,
	}
	l.getFull=function() return parent and parent:getFull() or l end
	return l
end
local cmn, yue, en, ru, wuu, zh = lang("cmn",nil,true),lang("yue",nil,true),lang("en"),lang("ru"),lang("wuu",nil,true),lang("zh",nil,true)
local yue_HK = lang("yue-HK",yue,true)
local hbl = lang("nan-hbl",nil,true)
local hak = lang("hak",nil,true)
local lzh = lang("lzh",nil,true)
local dng = lang("dng",nil,true)
local cmnp = lang("cmn-pinyin",cmn,true)
local function translit(n)
	local t={["測"]="cè",["試"]="shì",["甲"]="jiǎ",["乙"]="yǐ",["詞"]="cí",["語"]="yǔ",["這"]="zhè",["個"]="ge"}
	local cantonese={["測"]="cak1",["試"]="si3"}
	return n=="yue" and cantonese or t
end
local mock_zh={
	ts=function(t) return (t:gsub("測","测"):gsub("試","试"):gsub("詞","词"):gsub("語","语"):gsub("這","这"):gsub("個","个")) end,
	st=function(t) return (t:gsub("测","測"):gsub("试","試"):gsub("词","詞"):gsub("语","語"):gsub("这","這"):gsub("个","個")) end,
	check_pron=function(word,n) return translit(n)[word] end,
}
package.loaded["Module:zh"]=mock_zh
package.loaded["Module:string utilities"]={find=U.find,gsub=U.gsub,match=U.match,upper=U.upper}
package.loaded["Module:scripts"]={getByCode=function(code) return scripts[code] end}
package.loaded["Module:debug"]={track=track}
package.loaded["Module:debug/track"]=track
package.loaded["Module:links"]={
	embedded_language_links=function(o) generic_links=generic_links+1; return o.term end,
	remove_links=function(s) return s end,
}
package.loaded["Module:script utilities"]={
	tag_text=function(s,l,sc,face,cls) return '<span class="'..cls..' '..sc:getCode()..'">'..s..'</span>' end,
	tag_translit=function(s) return '<i class="tr">'..s..'</i>' end,
	tag_transcription=function(s) return '<span class="ts">'..s..'</span>' end,
}
package.loaded["Module:decorations"]={
	format_decorations=function(d) return d.text..'{DECOR}' end,
	format_addl_text=function(t) return '{ADDL:'..t..'}' end,
}
package.loaded["Module:utilities"]={format_categories=function(c) return #c > 0 and "\nCATEGORIES:"..table.concat(c,"|") or "" end}
package.loaded["Module:wuu-pron"]={wugniu_format=function(x) return "WU:"..x end}
package.loaded["Module:cdo-pron"]={sentence=function(x) return "IPA:"..x end}
package.loaded["Module:headword/page"]={process_page=function(title) return {pagename=title,namespace=""} end}
mw={
	loadData=function(n)
		if n=="Module:zh-usex/data" then return data
		elseif n=="Module:User:Benwing2/uxquote/data" then return registry
		elseif n=="Module:uxquote/data" then return {capitalize_sentences={ii=true,jje=true,ko=true},processors={languages={},families={}}}
		elseif n=="Module:transliteration/data" then return {{}} 
		elseif n=="Module:headword/data" then return {page={pagename="測試",namespace=""}} 
		else error(n) end
	end,
	getCurrentFrame=function()return {expandTemplate=function(_,d) assert(d.title=="sic"); return "[sic:"..d.args[1].."]" end} end,
}
local proc=dofile("/mnt/data/uxquote-zh(2).lua")
package.loaded["Module:User:Benwing2/uxquote/zh"]=proc
local main=dofile("/mnt/data/patch6j/uxquote.lua")
local function has(h,n) assert(h:find(n,1,true), "missing "..n.." in "..h) end
local function lacks(h,n) assert(not h:find(n,1,true), "unexpected "..n.." in "..h) end
local function fmt(lang,text,extra)
	local d={lang=lang,text=text,t="translation",nocat=true,pagename="測試"}
	for k,v in pairs(extra or {}) do d[k]=v end
	return main.format_uxquote(d)
end
local function test(name, f) f(); print("PASS "..name) end


local logs = {}
mw.log = function(msg) logs[#logs+1] = msg end
local function example(translation, layout)
 tracks, logs = {}, {}
 return fmt(en, {{text="test", annotation="full", inline_annotation=false}}, {t=translation, inline=layout or "auto", tr="-"})
end
local function accepted(style)
 local markup = '<code style="'..style..'">test</code>'
 local result = example(markup)
 has(result,"usex-auto-measured")
 has(result,markup)
 assert(#logs == 0 and not tracks["uxquote/unsafe-wikitext"])
end
local function rejected(markup, reason)
 local result = example(markup)
 lacks(result,"usex-auto-measured")
 lacks(result,"data-usex-measure-rejected")
 has(result,markup)
 assert(tracks["uxquote/unsafe-wikitext"])
 assert(tracks["uxquote/unsafe-wikitext/"..reason])
 assert(#logs == 1)
 has(logs[1],reason)
 has(logs[1],markup)
end
test("allowed styles with whitespace and optional semicolon",function()
 for _,style in ipairs{"font-style:normal", "font-style: normal", " font-style : normal ; ", "white-space:pre-wrap", "white-space: pre-wrap;", " white-space : pre-wrap ; "} do accepted(style) end
end)
test("other declarations and extra declarations still rejected",function()
 for _,style in ipairs{"font-style:italic", "white-space:nowrap", "font-style:normal;color:red", "white-space:pre-wrap !important", "font-style:normal;;"} do rejected('<code style="'..style..'">test</code>',"unsupported-attribute-or-value") end
end)
test("both tracking levels and complete log on other rejections",function()
 rejected('<span id="test">test</span>',"unsupported-attribute-or-value")
 rejected('<ref>test</ref>',"unsupported-tag")
 rejected('{{test}}',"literal-double-braces")
 rejected('[[Category:Test]]',"unsupported-link-namespace")
 rejected('test\nline',"newline")
end)
test("explicit layout does not attempt measurement or track rejection",function()
 local result = example('<span id="test">test</span>',true)
 lacks(result,"usex-auto-measured")
 assert(#logs == 0 and not tracks["uxquote/unsafe-wikitext"])
end)
assert(loadfile("/mnt/data/patch6j/uxquote.lua"))
print("PASS Lua syntax")
local output = assert(io.open('/mnt/data/patch6j/fixtures.html','w'))
for _, layout in ipairs{false,true,'auto'} do
 local result = fmt(en, {{text='Primary text', annotation='[[:w:Traditional Chinese|Traditional]]'}, {text='Secondary text', annotation='Simplified'}}, {inline=layout, collapsed=true, tr='romanization', source='source', footer='footer', orig={lang=en,text={{text='original',annotation='original annotation'}}}})
 has(result,'vsHide vsReserveSpace')
 assert(select(2,result:gsub('vsHide vsReserveSpace',''))==1)
 has(result,'vsHide')
 lacks(result,'usex-auto-measured')
 output:write('<li id="case-'..tostring(layout)..'">'..result:gsub('%[%[:w:Traditional Chinese|Traditional%]%]','<a href="https://en.wikipedia.org/wiki/Traditional_Chinese_characters">Traditional</a>')..'</li>\n')
end
output:close()
local result=fmt(en,{{text='test',annotation='full'}},{collapsed=false,tr='-'})
lacks(result,'vsReserveSpace')
print('PASS collapsed multiline, inline, auto; only primary annotation reserves space; uncollapsed unchanged')
