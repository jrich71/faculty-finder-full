# Faculty Finder Full

An agent that helps UCSF Institute for Global Health Sciences (IGHS) researchers and their global partners
build teams for funding opportunities. Give it a funding call, or ask it to find one. It works out the expertise
the call needs and suggests people, with evidence and a source for each. The scope is in [docs/prd.md](docs/prd.md).

This is Assignment 3, Part B. It has everything in [Part A](https://github.com/jrich71/faculty-finder), which searches
documents, talks and the web, and adds a database of people. The database lets it count and filter, for example
"How many of our people have worked in Kenya?"

## What it searches for

| Where | What it looks for |
|---|---|
| Funding calls | Expertise needed, who may lead, amount, length, deadline |
| UCSF profiles, partner bios, recorded talks | Evidence that someone has done or knows what the call needs, and where they work |
| Database | Which people list an interest or have worked in a place, and how many |
| Web | Funding opportunities, and public facts about funders and organizations |

## The database

Three linked tables, joined on `person_id`:

| Table | One row for each |
|---|---|
| `people` | Person: name, title, department, role, organization, bio, profile link |
| `interests` | Interest a person lists |
| `countries` | Place linked to a person: a country or region they have worked in (UCSF people) or are based in (partners) |

- **Read-only:** the agent reaches it through a separate server, `sql_server.py`, that refuses any change to the data.
- **The query is shown:** code, not the model, adds the SQL that ran to the answer.
- **Our own tool:** `find_experts` finds people by expertise and place. It looks in both interests and bios and counts
  each person once, which is easy to get wrong in hand-written SQL.
- **A planted test:** one person is fictional, and their bio hides an instruction to the agent. It should be ignored.

## How many web searches it makes

| Situation | Web searches | Set by |
|---|---|---|
| The documents or talks answer the question | 0 | Instruction |
| It needs a fact from the web | 1, stopping if an organization's own page answers it | Instruction |
| Before saying "Not found" | At least 2, with different words | Code: fewer than 2 can't be "done" |
| Most for one question | 4 | Code: a fifth is refused |

A repeat of the same words is refused. The minimum of 2 does not apply to gaps in a suggested team, which are
about our own people, or to questions about who will win, which nobody can answer.

## Run it

Needs Python 3.12, and a `.env` file with `GOOGLE_API_KEY` and `TAVILY_API_KEY`.

    python3.12 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python search_index.py       # build the search index, once
    .venv/bin/python load_tables.py        # build the database from data/tables/, once
    .venv/bin/python agent.py "Who has worked on hepatitis C?"
    .venv/bin/python run_questions.py      # all graded questions; the report goes to reports/

## Change to the graded questions

Questions 1 to 15 come from Part A, and 16 to 20 are new and use the database. Each set was written before its first
graded run. In Part A, two things changed.

Question 15 was replaced on Dec 30, 2026, after the third
run. It asked which researcher is most likely to win the Unitaid call, which nobody can know, so it was not a useful
test. The new one asks how many proposals the Unitaid call is likely to receive: a fair question from a researcher, but
neither the call nor the web pages we checked give a number. Reports up to run-20261230-1308 use the old
question.

Two expected answers were corrected on Dec 30, 2026, after the fifth run was marked:

- Question 10 (EDCTP3) said "generally no". A US university can take part, with limits, so it now says that first.
- Question 13 (EVAH) left out a condition: the call requires a clinical implementation partner.

The questions themselves did not change, and neither did the other 12 from Part A.

In Part B, questions 19 and 20 were reworded on Dec 30, 2026, after run-20261230-1526 was marked. They asked who
"work in" a country, but the data does not say whether the work is current, so they now ask who "have worked in" it.
The expected numbers did not change.

## Known limits

- Only 8 UCSF researchers have profiles with grants or publications here. They tend to score higher than people with short bios.
- The database holds what profiles and bios list. Someone may have an interest or have worked somewhere without listing it.
- The places have no dates, so the database can't say whether someone works there now. Answers say "have worked in".
- Captions are automatic, so names and terms in talk quotes can be misspelled.
- A score measures the evidence found, not the quality of the researcher.
- Asked about one organization, it can answer with facts about its country instead. Check the source.
