#!/usr/bin/env python3
"""Extract embedded GraphQL query documents + ids from decoded smali.

Each generated query class constructor holds, in order:
    const-string vX, "<QueryName>"
    const-string vX, "Query <QueryName> {...}"
    const-string vX, "<32 hex persistence hash>"
    const-string vX, "<numeric query id>"

Writes fb36/re/queries.tsv with id, hash, name, document.
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "decoded")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "re", "queries.tsv")

CONST = re.compile(r'const-string(?:/jumbo)?\s+v\d+,\s+"((?:[^"\\]|\\.)*)"')
HEX32 = re.compile(r"^[0-9a-f]{32}$")
NUM = re.compile(r"^\d{10,20}$")


def unescape(s):
    try:
        return json.loads('"' + s + '"')
    except Exception:
        return s


def main():
    found = {}
    for dirpath, _, files in os.walk(ROOT):
        for fn in files:
            if not fn.endswith(".smali"):
                continue
            path = os.path.join(dirpath, fn)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            if '"Query ' not in text and '"mutation ' not in text and '"Mutation ' not in text:
                continue
            strings = [unescape(m.group(1)) for m in CONST.finditer(text)]
            for i, s in enumerate(strings):
                if not (s.startswith("Query ") or s.startswith("mutation ") or s.startswith("Mutation ")):
                    continue
                name = strings[i - 1] if i > 0 else ""
                m = re.match(r"(?:Query|mutation|Mutation)\s+(\w+)", s)
                qname = m.group(1) if m else name
                if not qname:
                    continue
                rest = strings[i + 1:i + 5]
                name_hash = next((r for r in rest if HEX32.match(r)), "")
                qid = next((r for r in rest if NUM.match(r)), "")
                rec = {
                    "id": qid,
                    "name": qname,
                    "hash": name_hash,
                    "doc": s,
                    "file": os.path.relpath(path, ROOT),
                }
                key = qid or (qname + "|" + s[:60])
                found.setdefault(key, rec)
    rows = sorted(found.values(), key=lambda r: (r["name"], r["id"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("query_id\tname\thash\tdoc\tfile\n")
        for r in rows:
            fh.write("\t".join([r["id"], r["name"], r["hash"], r["doc"].replace("\t", " "), r["file"]]) + "\n")
    print(f"queries: {len(rows)}  -> {OUT}")
    feed = [r for r in rows if re.search(r"NewsFeed|FeedQuery|FetchAppFeed", r["name"], re.I)]
    for r in feed[:10]:
        print(f"  {r['id']:>20}  {r['name']}")


if __name__ == "__main__":
    sys.exit(main())
