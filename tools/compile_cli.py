import json, sys
sys.path.insert(0, ".")
from app.rules.compiler import compile_text, compiled_to_json
for text in sys.argv[1:]:
    c = compile_text(text)
    if c is None:
        print("NO OUTCOME"); continue
    out = dict(c); out["when"] = compiled_to_json(c["when"])
    print(json.dumps(out, indent=1))
