"""
Build data/business_ties.json from legislators' financial disclosure statements.

Each January, download the year's statements from the Secretary of State
(https://azsos.gov/elections/campaign-finance/officeholder-fds) into one folder,
keeping their file names, then run:

    pip install pdfplumber
    python scraper/fds_extract.py "C:\\path\\to\\statements folder"

The script keeps only statements filed for State Senator or State Representative
by a current legislator or a member-elect, takes each person's newest filing, and
reads these questions of the Secretary of State form (revision December 23, 2022):

    2  Sources of personal compensation   -> income_source (government employers skipped)
    3  Professional and business licenses -> business_license
    7  Offices or fiduciary roles         -> office_role (personal and family trusts skipped)
    8  Ownership interests                -> ownership (private businesses only; funds,
                                             retirement accounts and public stock skipped)
    12-14 Business names, controlled and dependent businesses -> ownership

Nothing else is kept: no home address, debts, gifts, bonds, real property, travel,
dollar values, or household members' names (household entries are marked
"household member"). The site loads the file automatically; statements staff
upload in the Advisor's Business ties tab override it when they are newer.
Results come from reading the form tables by machine, so check anything you plan
to rely on against the original statement.
"""
import datetime
import hashlib
import json
import pathlib
import re
import sys
import unicodedata

import pdfplumber

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "business_ties.json"
SOURCE_URL = "https://azsos.gov/elections/campaign-finance/officeholder-fds"

NA_TOK = r"(n\s*/?\s*a\.?|none|not applicable|does not apply|dna|\(dna\)|-+|\.|0)"
NA = re.compile(rf"^\s*({NA_TOK}[\s,;/-]*)+$", re.I)
TRAIL_NA = re.compile(rf"(\s+{NA_TOK})+\s*$", re.I)
GOV = re.compile(
    r"\b(state of arizona|arizona state (legislature|senate|house)|legislature|state senate|house of representatives|"
    r"city of|town of|county|school district|unified|elementary|high school district|community college|college district|"
    r"arizona state university|university of arizona|northern arizona university|\buniversity\b|"
    r"tribe|tribal|nation\b|federal|united states|u\.?\s?s\.? (army|navy|air force|marine|department|postal)|"
    r"department of|social security|veterans affairs|ahcccs|state retirement|asrs|psprs|elected officials|"
    r"^arizona state$|^state of az|^az state|house of rep|^arizona (house|senate)|national forest|national park|"
    r"supreme court|superior court|\bcourt\b|state government|\bpension|retirement|annuit|beneficiary|"
    r"tenants?\b|renters?\b|rental income|landlord|^(asu|nau|ua|mcc|cgcc|gcc|pcc|az senate|az house|va)$|"
    r"defense finance)", re.I)
GOV_NATURE = re.compile(r"^\s*(state\s+)?government\b|^\s*elected office|military retirement|disability|\bira\b|retired|retirement|pension|annuit|"
                        r"dividend|interest income|beneficiary|social security", re.I)
CAMPAIGN = re.compile(r"\bfor (az|arizona|senate|house|state|ld\s?\d+)\b|friends of|committee to elect|\belect\b", re.I)
PERSON = re.compile(r"^[A-Z][a-z'’.-]+(\s+[A-Z]\.?)?(\s+[A-Z][a-z'’.-]+){1,2}$")
FUND = re.compile(
    r"(fund|401|403|\bira\b|roth|retire|pension|annuit|brokerage|\bstocks?\b|shares|equities|index|\betf\b|mutual|"
    r"vanguard|fidelity|schwab|rowe|e\*?\s?trade|edward jones|merrill|morgan stanley|ameriprise|tiaa|"
    r"\b529\b|savings|\bbank\b|credit union|treasury|\bbonds?\b|insurance|life policy|robinhood|wells fargo|"
    r"jp ?morgan|blackrock|american funds|thrivent|nationwide|\bubs\b|raymond james|\blpl\b|coinbase|crypto|bitcoin|"
    r"publi(c)?ally traded|deferred comp|\bhsa\b|health savings|cash value|money market|\bcd\b|certificate of deposit)", re.I)
BIZ = re.compile(
    r"(\bl\.?l\.?c\b|\binc\b|incorporated|\bcorp|\bp\.?l\.?l\.?c\b|\bl\.?l\.?p\b|\bl\.?p\b|partners|company|\bco\b\.?|"
    r"enterprises|holdings|group|properties|ranch|farms?\b|consulting|services|solutions|ventures|associates|"
    r"family business|small business|sole propriet|partnership|owner)", re.I)
TRUST = re.compile(r"\btrust\b", re.I)
PERSONAL_TRUST = re.compile(r"\b(living|family|revocable|irrevocable|survivor|personal)\b", re.I)
HOUSEHOLD = re.compile(r"\b(spouse|husband|wife|child|children|son|daughter|household|dependent|partner)\b", re.I)
ADDRESS = re.compile(r"^\s*(\d|p\.?\s?o\.?\s?box|suite|ste\.?\s|#|unit\b)|,\s*[a-z]{2}\s*\d{5}|\b(az|arizona)\s*\d{5}|,\s*(az|arizona)\.?\s*$|^[a-z .]+,?\s+(az|arizona)\.?\s*$", re.I)
SUFFIX = re.compile(r"[,.]?\s*\b(l\.?l\.?c|inc|incorporated|corp(oration)?|co|company|p\.?l\.?l\.?c|l\.?l\.?p|l\.?p|ltd)\b\.?", re.I)


def plain(s):
    return unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().lower()


def squash(s):
    return re.sub(r"[^a-z]", "", plain(s))


def clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip(" ,;")


def name_of(cell):
    """First line(s) of a 'name and address' cell, before the address starts."""
    lines = [l.strip() for l in str(cell or "").split("\n") if l.strip()]
    out = []
    for l in lines:
        if out and ADDRESS.search(l):
            break
        out.append(l)
        if len(out) == 2:
            break
    name = clean(TRAIL_NA.sub("", " ".join(out)))
    name = re.sub(r"^(spouse|husband|wife)\s*[:-]?\s+", "", name, flags=re.I)
    name = re.sub(r",\s*[^,]*\b(road|rd|street|st|avenue|ave|drive|dr|works|lane|ln|blvd|suite|ste|po box|p\.o\.)\b.*$", "", name, flags=re.I)
    name = re.sub(r"\s+[A-Z][a-z]+,?\s+(AZ|Az|Arizona)\.?$", "", name)   # trailing "Yuma Az", "Mesa, AZ"
    return clean(name)


def bizkey(name):
    return squash(SUFFIX.sub(" ", plain(name)))


def personal(name):
    """Looks like a private person's name rather than a business."""
    return bool(PERSON.match(clean(name))) and not BIZ.search(name)


def is_na(v):
    return not clean(v) or bool(NA.match(clean(v)))


# --- page 1
def cover(pdf):
    t = pdf.pages[0].extract_text() or ""
    lines = [l.strip() for l in t.split("\n")]

    def after(label):
        for i, l in enumerate(lines):
            if l.lower().startswith(label.lower()):
                for nxt in lines[i + 1:i + 4]:
                    if nxt and not nxt.lower().startswith(("address", "public office", "district", "please")):
                        return nxt
        return ""
    office = after("Public Office Held or Sought")
    filer = after("Name of Public Officer or Candidate")
    dist = re.search(r"district\s*(?:no\.?)?\s*(\d{1,2})", office, re.I)
    year = re.search(r"calendar year (\d{4})", t)
    chamber = "S" if re.search(r"senat", office, re.I) else "H" if re.search(r"represent|house", office, re.I) else None
    return {"filer_name": clean(filer), "office": clean(office), "chamber": chamber,
            "district": int(dist.group(1)) if dist else None, "year": int(year.group(1)) if year else None}


# --- tables
KINDS = [
    ("q2", lambda h: "WHO PROVIDED COMPENSATION" in h),
    ("q2b", lambda h: "THIRD" in h and "PARTY" in h),
    ("q3", lambda h: "TYPE OF LICENSE" in h),
    ("q7", lambda h: "FIDUC" in h or "DESCRIPTION OF OFFICE" in h),
    ("q8", lambda h: "EQUITY VALUE" in h),
    ("q12", lambda h: '"CONTROLLED" BY OR' in h or "CONTROLLED\" BY OR" in h or ("NAME AND ADDRESS OF BUSINESS" in h and "DEPENDENT" in h)),
    ("q13", lambda h: "GOODS OR SERVICES" in h and "CONTROLLED" in h),
    ("q14", lambda h: "GOODS OR SERVICES" in h and ("DEPENDENT" in h or "DEPDENDENT" in h)),
]


def tables(pdf):
    """Yield (kind, row) for every data row, following tables that continue onto the next page."""
    last = None
    for page in pdf.pages:
        for t in page.extract_tables():
            if not t:
                continue
            head = " ".join(clean(c).upper() for c in t[0] if c)
            kind = next((k for k, test in KINDS if test(head)), None)
            if kind:
                last = (kind, len(t[0]))
                rows = t[1:]
            elif head and head == head.upper() and re.search(r"[A-Z]{4}", head) and any(w in head for w in ("NAME", "PUBLIC OFFICER", "APPROXIMATE", "LOCATION")):
                last = None          # a header for a question we don't read
                continue
            elif last and len(t[0]) == last[1]:
                kind, rows = last[0], t   # continuation without a header
            else:
                continue
            for r in rows:
                yield kind, [c if c is not None else "" for c in r]


def who(cell, filer):
    c = clean(cell)
    if not c:
        return "filer"
    if HOUSEHOLD.search(c):
        return "household member"
    f = plain(filer).split()
    first, last = (f[0], f[-1]) if f else ("", "")
    cp = plain(c)
    if (first and first in cp) or (last and last in cp and len(cp.split()) <= 3 and first[:3] in cp):
        return "filer"
    if re.search(r"\b(self|filer|public officer|me|myself)\b", cp):
        return "filer"
    return "household member"


def extract(path):
    with pdfplumber.open(path) as pdf:
        meta = cover(pdf)
        filer = meta["filer_name"]
        entries, biz_desc, biz_kind = [], {}, {}
        for kind, r in tables(pdf):
            if kind == "q2" and len(r) >= 4:
                src = name_of(r[1])
                if is_na(src) or GOV.search(src) or GOV_NATURE.search(clean(r[2])) or GOV_NATURE.search(clean(r[3])) or squash(src) == squash(filer) or personal(src):
                    continue
                desc = clean(r[2])
                role = clean(r[3])
                if role and not is_na(role) and plain(role) not in plain(desc):
                    desc = f"{desc}; {role}" if desc and not is_na(desc) else role
                entries.append({"type": "income_source", "business": src, "description": "" if is_na(desc) else desc, "who": who(r[0], filer)})
            elif kind == "q3" and len(r) >= 4:
                lic = clean(TRAIL_NA.sub("", clean(r[1])))
                if is_na(lic) or re.fullmatch(r"(llc|l\.l\.c\.?|inc\.?|corp\.?)", lic, re.I):
                    continue
                holder, issuer = clean(r[2]), clean(r[3])
                bits = []
                if holder and not is_na(holder) and BIZ.search(holder):
                    bits.append(f"held by {holder}")
                if issuer and not is_na(issuer):
                    bits.append(f"issued by {issuer}")
                entries.append({"type": "business_license", "business": lic, "description": ", ".join(bits), "who": who(r[0], filer)})
            elif kind == "q7" and len(r) >= 3:
                org = name_of(r[1])
                if is_na(org):
                    continue
                if TRUST.search(org) and (PERSONAL_TRUST.search(org) or any(p in plain(org) for p in plain(filer).split()[-1:])):
                    continue
                if CAMPAIGN.search(org):
                    continue        # the legislator's own campaign committee
                pos = clean(TRAIL_NA.sub("", clean(r[2])))
                entries.append({"type": "office_role", "business": org, "description": "" if is_na(pos) else pos, "who": who(r[0], filer)})
            elif kind == "q8" and len(r) >= 3:
                org = name_of(r[1])
                desc = clean(r[2])
                if is_na(org):
                    continue
                text = f"{org} {desc}"
                if FUND.search(text) or (TRUST.search(org) and not BIZ.search(org)):
                    continue
                if not BIZ.search(text):
                    continue
                entries.append({"type": "ownership", "business": org, "description": "" if is_na(desc) else desc, "who": who(r[0], filer)})
            elif kind == "q12" and len(r) >= 3:
                org = name_of(r[1])
                if is_na(org) or (TRUST.search(org) and PERSONAL_TRUST.search(org)) or re.search(r"\b401\s?k?\b|\bira\b|retirement", org, re.I):
                    continue
                status = clean(r[2]).lower()
                label = " and ".join(w for w in ("controlled", "dependent") if w in status)
                entries.append({"type": "ownership", "business": org, "description": f"{label} business" if label else "business name", "who": who(r[0], filer), "_q12": True})
            elif kind in ("q13", "q14") and len(r) >= 2:
                org, goods = name_of(r[0]), clean(TRAIL_NA.sub("", clean(r[1])))
                if is_na(org) or is_na(goods):
                    continue
                biz_desc[bizkey(org)] = goods
        # fold goods/services from 13-14 into the business entries; drop duplicates
        out, seen = [], {}
        for e in entries:
            if e["who"] == "household member" and personal(e["business"]) and e["type"] != "business_license":
                continue            # a household member's own name used as a business name
            e["description"] = clean(TRAIL_NA.sub("", e["description"]))
            k = (e["type"], bizkey(e["business"]))
            if e.get("_q12"):
                goods = biz_desc.get(bizkey(e["business"]))
                if goods:
                    e["description"] = f'{e["description"]}: {goods}'
            e.pop("_q12", None)
            if k in seen:
                prev = seen[k]
                if len(e["description"]) > len(prev["description"]):
                    prev["description"] = e["description"]
                continue
            seen[k] = e
            out.append(e)
        for e in out:
            e["description"] = clean(re.sub(r"\s*\b(at\s+)?\d{2,6}\s+([NSEW]\.?\s+)?[A-Za-z][\w .]*", "", e["description"]))   # no street addresses
            e["business"] = e["business"][:200]
            e["description"] = e["description"][:200]
        meta["entries"] = out
        meta["none_reported"] = not out
        return meta


# --- matching to the roster
def candidates():
    leg = json.loads((DATA / "legislators.json").read_text(encoding="utf-8"))
    out = [{"key": f"m:{m['id']}", "name": m["name"], "chamber": m["chamber"], "district": m["district"], "current": m.get("status") == "active"}
           for m in leg["members"]]
    try:
        el = json.loads((DATA / "members_elect.json").read_text(encoding="utf-8"))
        for e in el.get("members_elect", []):
            if e.get("status") != "returning":
                out.append({"key": f"e:{e['name']}|{e['chamber']}|{e['district']}", "name": e["name"], "chamber": e["chamber"], "district": e["district"], "current": False, "elect": True})
    except FileNotFoundError:
        pass
    return [c for c in out if c["current"] or c.get("elect")]


def match(meta, file_name, cands):
    stem = re.sub(r"-\d+-\d+(?: ?\(\d+\))?\.pdf$", "", re.sub(r"^[0-9a-f]{6,}-", "", file_name, flags=re.I), flags=re.I)
    fparts = [squash(p) for p in stem.split("-") if squash(p)]
    filer = squash(meta["filer_name"])

    def lastnames(name):
        toks = [squash(t) for t in re.sub(r'["“”].*?["“”]', " ", plain(name)).replace("-", " ").split() if squash(t) and squash(t) not in ("jr", "sr", "ii", "iii", "iv")]
        return {"".join(toks[i:]) for i in range(1, len(toks))} | ({toks[-1]} if toks else set())
    hits = []
    for c in cands:
        lasts = lastnames(c["name"])
        by_file = any(any(p.endswith(l) or l.endswith(p) for l in lasts if len(l) >= 3) for p in ["".join(fparts[:k]) for k in range(1, len(fparts))])
        by_filer = any(l in filer for l in lasts if len(l) >= 3)
        if by_file or by_filer:
            hits.append(c)
    if meta["district"]:
        narrowed = [c for c in hits if str(c["district"]) == str(meta["district"]) and (not meta["chamber"] or c["chamber"] == meta["chamber"])]
        hits = narrowed or [c for c in hits if str(c["district"]) == str(meta["district"])] or hits
    if len(hits) > 1:
        hits = [c for c in hits if c["current"]] or hits
    return hits[0] if len(hits) == 1 else None


def main(folder):
    folder = pathlib.Path(folder)
    files = sorted(folder.glob("*.pdf"))
    if not files:
        sys.exit(f"No PDF files in {folder}")
    cands = candidates()
    best, skipped, unmatched = {}, 0, []
    for f in files:
        try:
            meta = extract(f)
        except Exception as e:  # unreadable or not a statement
            print(f"  skip {f.name}: {e}")
            skipped += 1
            continue
        if meta["chamber"] is None:
            skipped += 1          # judges, statewide officers, other filers
            continue
        c = match(meta, f.name, cands)
        if not c:
            unmatched.append(f"{f.name} ({meta['filer_name']}, {meta['office']})")
            continue
        seq = int((re.search(r"-(\d+)(?: ?\(\d+\))?\.pdf$", f.name) or [0, 0])[1])
        rec = {"id": hashlib.sha256(f.read_bytes()).hexdigest(), "file": f.name, "member_key": c["key"], "name": c["name"],
               "chamber": c["chamber"], "district": c["district"], **{k: meta[k] for k in ("filer_name", "office", "year", "none_reported", "entries")}}
        prev = best.get(c["key"])
        if not prev or (rec["year"] or 0, seq) > (prev[0]["year"] or 0, prev[1]):
            best[c["key"]] = (rec, seq)
    records = sorted((r for r, _ in best.values()), key=lambda r: r["name"].split()[-1].lower())
    years = sorted({r["year"] for r in records if r["year"]})
    OUT.write_text(json.dumps({
        "built": datetime.date.today().isoformat(),
        "source": SOURCE_URL,
        "statement_years": years,
        "note": "Read by machine from legislators' own financial disclosure statements (A.R.S. 38-542). Staff background only; verify against the original statement before relying on it.",
        "records": records,
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    n_entries = sum(len(r["entries"]) for r in records)
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(records)} legislators, {n_entries} business ties, statement years {years}")
    print(f"  {skipped} statements skipped (not a legislative office or unreadable)")
    if unmatched:
        print(f"  {len(unmatched)} legislative statements not matched to a current member or member-elect (former members are expected):")
        for u in unmatched:
            print("   -", u)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
