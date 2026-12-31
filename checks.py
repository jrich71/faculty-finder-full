"""Checks made by code, not by the AI: the evidence score and the status line."""

import csv
import glob
import json
import os
import re
import unicodedata
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field

from search_index import GROUPS, calls_named

HERE = os.path.dirname(os.path.abspath(__file__))
EVIDENCE = ("work", "stated", "keyword")
MIN_WEB, MAX_WEB = 2, 4        # web searches needed before "Not found", and the most allowed for one question


class Match(BaseModel):
    """One person meeting one requirement."""
    person: str = Field(description="Full name")
    requirement: str = Field(description="Copied exactly from the requirements list")
    evidence: Literal["work", "stated", "keyword"] = Field(
        description="work: a grant, publication, project or talk. stated: bio, interests or country. keyword: only a related word")
    quote: str = Field(description="4 to 30 words in a row, copied exactly from one passage")
    source: str = Field(description="The file name of that passage, the talk's link, or \"database\" (then quote a listed interest or the bio)")


def plain(text):
    """Lower case, no punctuation, and without "um", "uh" or a word said twice in a row."""
    text = unicodedata.normalize("NFKD", str(text).replace("’", "'")).encode("ascii", "ignore").decode()
    out = []
    for w in re.findall(r"[a-z0-9%$]+", text.lower()):
        if w not in ("um", "uh") and (not out or w != out[-1]):
            out.append(w)
    return " ".join(out)


@lru_cache(1)
def sources():
    """Every document and talk as plain text, by file name (talks also by video id)."""
    out = {}
    for path in glob.glob(os.path.join(HERE, "data", "docs", "*.txt")):
        out[os.path.basename(path)] = plain(open(path, encoding="utf-8").read())
    for path in glob.glob(os.path.join(HERE, "data", "videos", "*.json")):
        v = json.load(open(path, encoding="utf-8"))
        out[v["id"]] = plain(v["title"] + " " + v["works_at"] + " " + " ".join(s["text"] for s in v["segments"]))
    return out


@lru_cache(1)
def shown_in_work():
    """The parts of each profile that list real work: grants and publications."""
    from search_index import load_passages
    out = {}
    for p in load_passages():
        if p["file"].startswith("profile-") and p["section"].split()[0] in ("funding", "publications"):
            out[p["file"]] = out.get(p["file"], "") + " " + plain(p["text"])
    return out


# Words too general to show that a quote is about a requirement ("prevention" could be of anything).
GENERAL = set("""a an and or the of in on for to with at by from people person study studies research researcher health
    healthcare global care clinical prevention treatment services service delivery program programs experience expertise
    capacity work working based level low middle high income country countries international team training
    development management science sciences medicine medical public""".split())
SAME = [("tb", "tuberculosis"), ("hcv", "hepatitis"), ("ai", "artificial"), ("pregnancy", "maternal", "perinatal", "antenatal"),
        ("anesthesia", "anaesthesia"), ("surgery", "surgical"), ("economics", "economic", "cost", "financing"),
        ("digital", "informatics", "mhealth"), ("implementation", "implement"), ("evaluation", "evaluating", "trial")]


def on_topic(requirement, quote):
    """Does the quote mention what the requirement is about, or a close synonym?"""
    need = [w for w in plain(requirement).split() if w not in GENERAL] or plain(requirement).split()
    wanted = set(need) | {s for group in SAME for s in group if set(group) & set(need)}
    return any(q == w or (len(w) > 4 and q[:5] == w[:5]) for q in quote.split() for w in wanted)


def points_for(evidence, key, quote):
    """Where the quote comes from sets the points, not the AI. The AI can only lower them to 1 (keyword)."""
    if evidence == "keyword":
        return 1
    is_talk = not key.endswith(".txt") and key != "database"
    return 3 if is_talk or quote in shown_in_work().get(key, "") else 2


@lru_cache(1)
def captions():
    out = {}
    for path in glob.glob(os.path.join(HERE, "data", "videos", "*.json")):
        v = json.load(open(path, encoding="utf-8"))
        out[v["id"]] = v["segments"]
    return out


def said_near(video, start, quotes, before=5, after=25):
    """Does one of the quotes begin in the talk close to this second?"""
    near = plain(" ".join(s["text"] for s in captions().get(video, []) if start - before <= s["start"] <= start + after))
    return any(" ".join(q.split()[:6]) in near for q in quotes if len(q.split()) >= 3)


def overlooked(requirements, people):
    """Speakers whose talk title is about a requirement, but who were not suggested."""
    out = []
    for path in sorted(glob.glob(os.path.join(HERE, "data", "videos", "*.json"))):
        v = json.load(open(path, encoding="utf-8"))
        needs = [r for r in requirements if on_topic(r, plain(v["title"]))]
        if needs and not any(plain(s) in people for s in v["speaker"].split(" and ")):
            out.append(f"{v['works_at']}. Talk: {v['title']}, https://youtu.be/{v['id']} (for: {needs[0]})")
    return out


def overlooked_partners(requirements, people):
    """Global partners whose entry mentions every specific word of a requirement, but who were not suggested."""
    path = os.path.join(HERE, "data", "docs", "ighs-global-affiliates.txt")
    lines = [l for l in open(path, encoding="utf-8").read().partition("\n\n")[2].splitlines() if l.strip()]
    out = []
    for i in range(0, len(lines) - 3, 4):
        name, entry = lines[i].split(",")[0], plain(" ".join(lines[i:i + 4]))
        needs = [r for r in requirements if (words := [w for w in plain(r).split() if w not in GENERAL])
                 and all(on_topic(w, entry) for w in words)]
        if needs and plain(name) not in people:
            out.append((-len(needs), f"{name} (for: {', '.join(needs)}). Entry: {lines[i + 3]}"))
    return [text for _, text in sorted(out)[:5]]


def source_key(source):
    if re.match(r"\W*(?:database|people|interests|countries)\b", source, re.I):
        return "database"
    video = re.search(r"(?:youtu\.be/|v=)([\w-]{11})", source)
    if video:
        return video[1]
    name = os.path.basename(source.strip())
    return name if name in sources() else name + ".txt"


@lru_cache(1)
def database_people():
    """What the database says about each person (name -> role and text), read from the same CSV files it is built from."""
    folder, out, ids = os.path.join(HERE, "data", "tables"), {}, {}
    if not os.path.exists(os.path.join(folder, "people.csv")):
        return out
    read = lambda name: csv.DictReader(open(os.path.join(folder, name + ".csv"), encoding="utf-8", newline=""))
    for r in read("people"):
        ids[r["person_id"]] = key = plain(r["name"].split(",")[0])
        out[key] = {"role": r["role"], "text": [r["name"], r["organization"], r["bio"]]}
    for name, column in (("interests", "interest"), ("countries", "place")):
        for r in read(name):
            out[ids[r["person_id"]]]["text"].append(r[column])
    return out


def database_entry(person):
    words = plain(person.split(",")[0]).split()
    for name, entry in database_people().items():
        parts = name.split()
        if words and parts[-1] == words[-1] and parts[0] == words[0]:
            return entry
    return None


def surname(person):
    parts = plain(re.split(r",", person)[0]).split()
    return parts[-1] if parts else ""


@lru_cache(1)
def work_items():
    """Each grant and publication title on its own, by profile file."""
    from search_index import load_passages
    out = {}
    for p in load_passages():
        kind = p["section"].split()[0] if p["file"].startswith("profile-") else ""
        if kind in ("funding", "publications"):
            body = p["text"].partition("\n")[2]
            items = body.splitlines() if kind == "publications" else re.split(r"Role: ?", body)
            out.setdefault(p["file"], []).extend(plain(x) for x in items if x.strip())
    return out


def has_full_profile(person, requirements):
    """Full: we hold this person's UCSF profile, and it lists at least one relevant grant or publication.
    Relevant: one grant or title mentions every specific word of a requirement, or a close synonym."""
    first = plain(person).split()[:1]
    for name, items in work_items().items():
        parts = plain(name.removeprefix("profile-").removesuffix(".txt")).split()
        if first and parts[-1] == surname(person) and parts[0][0] == first[0][0]:
            for need in requirements:
                specific = [w for w in plain(need).split() if w not in GENERAL]
                if specific and any(all(on_topic(w, item) for w in specific) for item in items):
                    return True
    return False


def partner_entry(person):
    """The lines about one person in the partner list, so one partner's words can't be credited to another."""
    path = os.path.join(HERE, "data", "docs", "ighs-global-affiliates.txt")
    lines = [l for l in open(path, encoding="utf-8").read().partition("\n\n")[2].splitlines() if l.strip()]
    for i in range(0, len(lines) - 3, 4):
        if plain(lines[i].split(",")[0]) == plain(person.split(",")[0]):
            return plain(" ".join(lines[i:i + 4]))
    return ""


def score_team(requirements: list[str], matches: list[Match]) -> str:
    """Check and score suggested people for a funding call. Call this once, before you name a team.

    requirements: the same list you gave find_people.
    matches: one entry for each person and requirement they meet.
    Returns up to 10 people with scores, the matches that were rejected, and requirements nobody meets.
    """
    if not requirements or not matches:
        return "Error: give the requirements and at least one match."
    people, rejected = {}, []
    for m in matches:
        m = m if isinstance(m, dict) else m.model_dump()
        person, need, quote = str(m.get("person", "")), m.get("requirement"), plain(m.get("quote", ""))
        key = source_key(str(m.get("source", "")))
        if key == "database":
            entry = database_entry(person)
            body = plain(" ".join(entry["text"])) if entry else ""
        else:
            body = partner_entry(person) if key.startswith("ighs-global") else sources().get(key, "")
        why = ("unknown requirement" if need not in requirements else
               "unknown evidence type" if m.get("evidence") not in EVIDENCE else
               "source not found, or the person is not in it" if not body or not surname(person) or surname(person) not in body else
               "quote too short" if not quote or (len(quote.split()) < 3 and key != "database") else
               "quote is not in the source" if quote not in body else
               "the quote does not mention this requirement" if not on_topic(need, quote) else "")
        if why:
            rejected.append(f"{person or '?'} / {need}: {why}")
            continue
        entry = people.setdefault(plain(person.split(",")[0]), {"name": person, "needs": {}, "files": set()})
        entry["files"].add(key)
        points = points_for(m["evidence"], key, quote)
        if points > entry["needs"].get(need, (0,))[0]:
            entry["needs"][need] = (points, m["quote"], m["source"])
    def order(p):          # best score first; ties go to IGHS core faculty and global partners
        ours = partner_entry(p["name"]) or (database_entry(p["name"]) or {}).get("role") == "core faculty"
        return -sum(n[0] for n in p["needs"].values()), not ours
    ranked = sorted(people.values(), key=order)[:10]
    out = [f"Scores are out of {3 * len(requirements)}. They measure evidence found, not the quality of the researcher."]
    for n, p in enumerate(ranked, 1):
        in_work = any(x[0] == 3 and str(source_key(x[2])).startswith("profile-") for x in p["needs"].values())
        full = in_work or has_full_profile(p["name"], requirements)
        out.append(f"{n}. {p['name']}: {sum(x[0] for x in p['needs'].values())} of {3 * len(requirements)} "
                   f"({'full' if full else 'insufficient'} profile)")
        out += [f"   {need}: {x[0]} | \"{x[1]}\" | {x[2]}" for need, x in p["needs"].items()]
    gaps = [r for r in requirements if not any(r in p["needs"] for p in ranked)]
    out.append("Requirements nobody meets: " + ("; ".join(map(str, gaps)) or "none"))
    missed = overlooked(requirements, people)
    if missed:
        out.append("Overlooked, search their talk and consider them: " + "; ".join(missed))
    partners = overlooked_partners(requirements, people) if len(people) < 10 else []
    if partners:
        out.append("Overlooked partners, score them from ighs-global-affiliates.txt: " + "; ".join(partners))
    if rejected:
        out.append("Rejected, do not use: " + "; ".join(rejected))
    return "\n".join(out)


# What the agent says when it did not find something. The instruction asks for "Not found:".
MISSING = re.compile(r"\bnot (?:been )?found\b|(?:could not|couldn't|cannot|can't|can not|unable to|did not|didn't) "
                     r"(?:find|predict|confirm|determine|verify|say who|return|list)|no (?:published|stated|information|evidence|mention|record) ", re.I)


PREDICT = re.compile(r"most likely to|(?:who|which)\b.{0,60}\b(?:will|would|is going to) (?:win|get|be funded)|chances? of (?:winning|being funded)|\bpredict", re.I)
COULD_LEAD = re.compile(r"\b(?:can|could|may|eligible|allowed)\b.{0,80}\b(?:lead|led|apply|applied)\b", re.I)
RELATION = re.compile(r"\b(?:links?|linked|ties?|connections?|connected|relationship|partner(?:s|ed|ship)?)\b.{0,40}\b(?:to|with|between)\b", re.I)
COUNT_PEOPLE = re.compile(r"how many\b.{0,40}\b(?:people|researchers|faculty|affiliates|partners)\b", re.I)
LEAD = re.compile(r"\blead|eligib", re.I)
ASKS_NUMBER = re.compile(r"how (?:many|much|long|often)|what (?:share|percent|percentage|proportion|number|prevalence|rate)|(?:average|overall) (?:chance|rate|number)", re.I)


def counts_partners_too(question, queries):
    """True if the question is about UCSF people and the last count did not leave out the global partners.
    The interests table has no partners, so a query that uses it is fine."""
    counts = [str(s["args"].get("sql", "")) for s in queries if re.search(r"\bcount\s*\(", str(s["args"].get("sql", "")), re.I)]
    return bool(counts and re.search(r"\bUCSF\b", question) and COUNT_PEOPLE.search(question)
                and not re.search(r"\binterests\b|'%?UCSF%?'|'has worked in'|\brole\b", counts[-1], re.I))


def same_search(query):
    """Two searches count as one if they use the same words in any order."""
    return " ".join(sorted(set(plain(query).split())))


def web_searches(steps):
    """How many different web searches really ran and worked."""
    return len({same_search(s["args"].get("query", "")) for s in steps if s["tool"] == "search_web"
                and not re.search(r"Not searched:|Search error", s["result"])})


def check_status(answer: str, steps: list[dict], question: str = "") -> tuple[str, str]:
    """Decide done, partial or failed from what the agent did. Every problem found is reported."""
    if not answer.strip():
        return "failed", "no answer"
    answer = answer.replace("’", "'")
    results = "\n".join(s["result"] for s in steps)
    body = results.replace("\\n", "\n").replace("\\'", "'").replace("&amp;", "&")
    read = plain(re.sub(r"https://youtu\.be/\S+ \(\d+:\d\d\)", " ", body))      # a quote may run across caption lines
    in_quotes = [a or b for a, b in re.findall(r'"([^"]*)"|“([^”]*)”', answer)]
    if not steps:
        return "failed", "answered without looking anything up"
    errors = [s["tool"] for s in steps if re.search(r"(?:Search error|^Error|'result': [\"']Error|not built yet)", s["result"])]
    empty = [s["tool"] for s in steps if "No results found" in s["result"] or not s["result"]]
    if len(errors) + len(empty) >= len(steps):
        return "failed", "every search failed or came back empty"
    problems = []
    urls = {u.rstrip(".,;:)]}>*_\"'") for u in re.findall(r"https?://[^\s)\]>\"|`]+", answer)}
    problems += [f"link not in any result: {u}" for u in urls if u not in body]
    files = set(re.findall(r"\b((?:profile|evah|unitaid|ighs)-[\w.-]*?\w)(?:\.txt)?(?=[^\w.-]|\.?(?:\s|$)|\.txt)", answer))
    made_up = {f for f in re.findall(r"\b((?:profile|evah|unitaid|ighs)-[\w.-]*?\w\.txt)\b", answer) if f not in sources()}
    problems += [f"no such file: {f}" for f in sorted(made_up)]
    files = {f.removesuffix(".txt") for f in files if f.removesuffix(".txt") + ".txt" in sources() or f.endswith(".txt")}
    problems += [f"file not in any result: {f}" for f in files if f not in body]
    queries = [s for s in steps if s["tool"] == "run_query" and "SQL:" in s["result"]]
    used_database = bool(queries) or any(s["tool"] == "find_experts" and "people match" in s["result"] for s in steps)
    from_database = used_database and re.search(r"\bdatabase\b|\bSELECT\b", answer)
    if not urls and not files and not from_database:
        problems.append("no source is named")
    if queries and not re.search(r"\bSELECT\b", answer):
        problems.append("it used the database but does not show the query")
    if COUNT_PEOPLE.search(question) and not queries:
        problems.append("the question asks how many of our people, and no database query was run")
    if counts_partners_too(question, queries):
        problems.append("the count includes global partners: count only UCSF people, with people.organization = 'UCSF' or countries.link = 'has worked in'")
    for quote in (q for q in in_quotes if len(q) >= 25):
        pieces = [plain(p) for p in re.split(r"\.\.\.|…|\[[^\]]*\]", quote)]
        if any(p and p not in read for p in pieces):
            problems.append(f"quote not in any result: {quote[:60]}")
    quoted = [plain(q) for q in in_quotes]
    for video, start in sorted({(v, int(t)) for u in urls for v, t in re.findall(r"youtu\.be/([\w-]{11})\?t=(\d+)", u)}):
        if not said_near(video, start, quoted):
            problems.append(f"no quote matches the talk at {start // 60}:{start % 60:02d}")
    asked = " ".join(json.dumps(s["args"]) for s in steps if s["tool"] != "score_team")
    text = re.sub(r"https?://\S+|\b\d{1,2}:\d{2}(?::\d{2})?\b|(?m:^\s*\d+[.)])", " ", answer)
    text = re.sub(r"\b(?:%s)\S*" % "|".join(map(re.escape, files)), " ", text) if files else text
    have = set(re.findall(r"\d+(?:\.\d+)?", (results + " " + asked).replace(",", "")))
    for number in sorted(set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))):
        if len(number) > 1 and number not in have:
            problems.append(f"number not in any result: {number}")
    asked_about = calls_named(question)
    wrong_call = sorted(f for f in files if asked_about and f.startswith(GROUPS["calls"]) and not f.startswith(tuple(asked_about)))
    if wrong_call:
        problems.append("it used another call's document: " + ", ".join(wrong_call))
    if errors:
        problems.append("a tool failed: " + ", ".join(sorted(set(errors))))
    if any(s["tool"] == "find_people" for s in steps):
        scored = [s["result"] for s in steps if s["tool"] == "score_team" and "Scores are out of" in s["result"]]
        if not scored:
            problems.append("people were suggested without a score")
        elif "Requirements nobody meets: none" not in scored[-1]:
            problems.append("some requirements have nobody")
        if scored and "Overlooked, search their talk" in scored[-1]:
            problems.append("a speaker on this topic was not considered")
        if scored and "Overlooked partners" in scored[-1]:
            problems.append("a global partner on this topic was not considered: score the overlooked partners")
        if not any(s["tool"] == "search_docs" and LEAD.search(str(s["args"].get("query", ""))) for s in steps):
            problems.append("it never looked up who is allowed to lead: search the call for who can lead and eligibility")
    missing = bool(MISSING.search(answer))
    team = any(s["tool"] == "find_people" for s in steps)          # a gap in a team is about our own people, not the web
    if missing and not team and not PREDICT.search(question) and web_searches(steps) < MIN_WEB:
        problems.append(f"it says something is missing after {web_searches(steps)} web searches, and the rule is at least {MIN_WEB}: call search_web")
    pages = {u for s in steps if s["tool"] == "search_web" for u in re.findall(r"https?://[^\s)\]>\"\\]+", s["result"])}
    if missing and not team and RELATION.search(question) and pages and not urls & pages:
        problems.append("it says something is missing, but uses none of the web pages it found: read the web results again")
    if PREDICT.search(question) and not re.search(r"(?:cannot|can't|not possible to|unable to) (?:be )?(?:predict|say who)", answer, re.I):
        problems.append("the question asks for a prediction, and the answer does not say that is not possible")
    if COULD_LEAD.search(question) and calls_named(question) and not any(
            s["tool"] == "search_docs" and re.search(r"partner|\bsites?\b", str(s["args"].get("query", "")), re.I) for s in steps):
        problems.append("it never looked up the partners or sites the call requires: search the call for required partners and sites")
    if ASKS_NUMBER.search(question) and not missing and not re.search(r"\d", text):
        problems.append("the question asks for a number, and the answer gives none")
    if missing and not urls and not files and not from_database:
        rule = [p for p in problems if "call search_web" in p]
        return "failed", "; ".join(["it says it did not find the answer"] + rule)
    if missing:
        problems.insert(0, "it says part of the answer was not found")
    return ("partial", "; ".join(problems[:5])) if problems else ("done", "every link, file, quote and number was in a result it read")
