import fileinput, re, unicodedata

BREVE = "\u0306"

in_testcases = False

for line in fileinput.input():
    line = line.rstrip("\n")
    if not in_testcases:
        if line.startswith("export.testcases ="):
            in_testcases = True
    elif line.startswith("]==]"):
        in_testcases = False
    elif line.startswith("#") or not line.strip():
        pass
    else:
        parts = re.split("(  +)", line)
        if len(parts) >= 3:
            respelling = parts[0]
            spelling = parts[2]
            if spelling == "+":
                spelling = re.sub(r"[-._():\[\]+]", "", respelling).replace("‿", " ").replace("ŋ", "n")
                spelling = unicodedata.normalize("NFC", unicodedata.normalize("NFD", spelling).replace(BREVE, ""))
                if spelling != respelling:
                    if respelling.replace("-", "") == spelling:
                        substs = []
                        for subst in re.findall("-[^-][^-][^-]?", respelling):
                            if len(re.findall(re.escape(subst), respelling)) > 1:
                                break
                            elif len(subst) == 4 and len(re.findall(re.escape(subst[0:3]), respelling)) == 1:
                                subst = subst[0:3]
                            substs.append(subst)
                        else: # no break
                            respelling = "[" + ",".join(substs) + "]"
                    elif respelling.replace(":", "") == spelling:
                        substs = []
                        for subst in re.findall("..:", respelling):
                            substs.append(subst)
                        respelling = "[" + ",".join(substs) + "]"
                else:
                    respelling = "+"
            parts[0] = spelling
            parts[2] = respelling
        line = "".join(parts)
    print(line)
