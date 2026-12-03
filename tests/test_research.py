"""Profile messages (research.py): URL parsing, saved prompts, name-collision filtering, dossier text, batch running
with failures / resume / rewrite. No network and no Claude: providers, fetch and the Claude call are faked.
Run: ./env/bin/python tests/test_research.py"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from leadfinder import config, db  # noqa: E402

tmp = Path(tempfile.mkdtemp())
config.DB_PATH, config.OUTPUT, config.DATA = tmp / "t.db", tmp, tmp

from leadfinder import research as R  # noqa: E402
from leadfinder.providers import fetch as fetcher  # noqa: E402
from leadfinder.providers import linkedin as li  # noqa: E402
from leadfinder.providers import search as router  # noqa: E402
from leadfinder.providers.search import ProviderError  # noqa: E402

# trimmed shape of a real harvestapi~linkedin-profile-scraper row (2026-12-03)
ROW = {"publicIdentifier": "asha-rao-1a2b3c", "firstName": "Asha", "lastName": "Rao", "headline": "Head of Sales at Kiran Tools",
       "about": "I sell machine tools.", "location": {"linkedinText": "Pune, India", "parsed": {"country": "India"}},
       "currentPosition": [{"position": "Head of Sales", "companyName": "Kiran Tools Pvt Ltd",
                            "companyLinkedinUrl": "https://www.linkedin.com/company/kiran-tools/"}],
       "experience": [{"position": "Head of Sales", "companyName": "Kiran Tools Pvt Ltd", "location": "Pune",
                       "startDate": {"text": "Jan 2021"}, "endDate": {"text": "Present"}, "description": "Export growth."},
                      {"position": "Sales Manager", "companyName": "OldCo", "startDate": {"text": "2015"},
                       "endDate": {"text": "2020"}}],
       "education": [{"schoolName": "COEP", "degree": None, "fieldOfStudy": None, "startDate": {"text": "2008"},
                      "endDate": {"text": "2012"}}],
       "skills": [{"name": "Negotiation"}, "Export sales"], "topSkills": ["Sales"], "certifications": [], "languages": []}
POST = {"author": {"publicIdentifier": "asha-rao-1a2b3c", "name": "Asha Rao"}, "content": "Proud of our IMTEX stall!",
        "type": "post", "postedAt": {"date": "2026-11-10T08:00:00.000Z"}, "engagement": {"likes": 40, "comments": 3},
        "linkedinUrl": "https://www.linkedin.com/posts/asha_1?utm=x"}
REPOST = {"author": {"publicIdentifier": "other", "name": "Kiran Tools"}, "content": "We won an award",
          "type": "repost", "postedAt": {"date": "2026-10-01T08:00:00.000Z"}, "engagement": {}, "linkedinUrl": "https://x/y"}
COMPANY = {"name": "Kiran Tools", "description": "Machine tool maker.", "website": "https://kiran.example",
           "industries": ["Machinery"], "specialities": ["CNC"], "linkedinUrl": "https://www.linkedin.com/company/kiran-tools/"}
HITS = {  # query substring -> results
    "interview": [{"title": "Asha Rao of Kiran Tools on exports", "url": "https://tool-news.example/asha",
                   "snippet": "Asha Rao, head of sales at Kiran Tools, says exports grew."},
                  {"title": "Asha Rao - football coach", "url": "https://club.example/asha", "snippet": "Asha Rao coaches under-12s in Leeds."},
                  {"title": "Rao and Asha Pvt", "url": "https://other.example", "snippet": "no full name here"}],
    "": [{"title": "Asha Rao | ZoomInfo", "url": "https://www.zoominfo.com/p/asha", "snippet": "Asha Rao Kiran Tools contact"},
         {"title": "Asha Rao at Kiran Tools", "url": "https://tool-news.example/asha", "snippet": "Asha Rao Kiran Tools"}],
}
PAGES = {"https://tool-news.example/asha": "Intro. " + "filler " * 80 + "Asha Rao told us the company will double exports in 2027. " + "more " * 80,
         "https://club.example/asha": "Asha Rao coaches football. " * 20,
         "https://kiran.example": "Kiran Tools builds CNC machines for auto makers. " * 15,
         "https://kiran.example/about": "About Kiran Tools: founded 1988 in Pune. " * 15}


def _fake_providers(profile=ROW, posts=None, calls=None):
    calls = calls if calls is not None else []

    def prof(urls, con=None, log=None):
        calls.append("profile")
        if profile is None:
            raise li.ProfileReaderError("the LinkedIn profile reader (Apify) answered: Profile not found")
        return [profile]

    def srch(con, query, site=None, num=10, region="IN", use_cache=True, only=None):
        calls.append(("search", query, site, region))
        key = "interview" if "interview" in query else ""
        return HITS[key], "fake"

    def fetch(con, url, mode="auto", refresh=False):
        calls.append(("fetch", url))
        if url not in PAGES:
            return {"error": "x", "tried": ["HTTP 404"]}
        p = tmp / ("page-%d.md" % abs(hash(url)))
        p.write_text(f"SOURCE: {url}\nFETCHED: now via fake\n\n{PAGES[url]}")
        return {"path": str(p), "method": "fake", "chars": len(PAGES[url])}
    return (lambda: [
        (li, "profile_rows_apify", prof), (li, "profile_posts", lambda url, n, within="year": [POST, REPOST]
                                          if posts is None else posts),
        (li, "company_page", lambda url: COMPANY), (li, "brightdata_available", lambda: False),
        (router, "search", srch), (fetcher, "fetch", fetch)]), calls


class Patched:
    def __init__(self, **kw):
        self.items, self.calls = _fake_providers(**kw)
        self.saved = []

    def __enter__(self):
        for mod, name, fn in self.items():
            self.saved.append((mod, name, getattr(mod, name)))
            setattr(mod, name, fn)
        return self.calls

    def __exit__(self, *a):
        for mod, name, fn in self.saved:
            setattr(mod, name, fn)


def test_parse_urls():
    urls, rej = R.parse_urls("LinkedIn URL\nhttps://in.linkedin.com/in/Asha-Rao-1a2b3c/, linkedin.com/in/bob?trk=x;\n"
                             "https://www.linkedin.com/in/asha-rao-1a2b3c/details foo.com/page linkedin.com/company/acme")
    assert urls == ["https://www.linkedin.com/in/Asha-Rao-1a2b3c", "https://www.linkedin.com/in/bob"], urls
    assert rej == ["foo.com/page", "linkedin.com/company/acme"], rej      # the CSV header word is ignored silently
    assert R.slug_of("https://www.linkedin.com/in/J%C3%A9r%C3%B4me-x/") == "jérôme-x"


def test_saved_prompts_survive_a_restart():
    con = db.connect()
    assert R.list_prompts(con)["prompts"] == [] and R.list_prompts(con)["current"] == ""
    R.save_prompt(con, "Founders", "Write to a founder.")
    R.save_prompt(con, "Buyers", "Write to a buyer.")
    R.save_prompt(con, "founders", "Write to a founder, shorter.")           # same name (any case) replaces
    R.remember_current(con, "half-typed draft")
    con.close()
    con2 = db.connect()                                                      # a new connection = reopening the app
    got = R.list_prompts(con2)
    assert [p["name"] for p in got["prompts"]] == ["Buyers", "founders"]
    assert got["prompts"][1]["text"] == "Write to a founder, shorter." and got["current"] == "half-typed draft"
    R.delete_prompt(con2, "BUYERS")
    assert [p["name"] for p in R.list_prompts(con2)["prompts"]] == ["founders"]
    for bad in (("", "x"), ("n", "  ")):
        try:
            R.save_prompt(con2, *bad)
            raise AssertionError("empty name/text accepted")
        except ValueError:
            pass
    con2.close()


def test_same_name_filter():
    assert R.mentions("Asha Rao joins Kiran", "asha", "rao") and R.mentions("Asha K. Rao joins", "asha", "rao")
    assert R.mentions("Rao, Asha (Kiran)", "asha", "rao") and R.mentions("ASHA KUMAR RAO", "asha", "rao")
    assert not R.mentions("Rao and Asha Pvt", "asha", "rao") and not R.mentions("Asha met Dr Rao", "asha", "rao")
    assert not R.mentions("Sasha Raoul", "asha", "rao")                      # whole words only
    assert R.name_tokens("Dr. Asha", "Rao-Menon, PhD") == ("asha", "menon")
    assert R.name_from_slug("asha-rao-1a2b3c") == "Asha Rao"
    assert R.excerpt("nothing here", "asha", "rao") is None
    ex = R.excerpt("x " * 500 + "Asha Rao spoke. " + "y " * 500, "asha", "rao")
    assert "Asha Rao spoke" in ex and len(ex) < 1500


def test_gather_filters_strangers_and_builds_dossier():
    with Patched() as calls:
        con = db.connect()
        d = R.gather(con, "https://www.linkedin.com/in/asha-rao-1a2b3c", "standard", log=lambda m: None)
    assert d["identity"] == {"name": "Asha Rao", "company": "Kiran Tools Pvt Ltd", "title": "Head of Sales", "verified": True}
    assert [p["by"] for p in d["posts"]] == [None, "Kiran Tools"] and "?" not in d["posts"][0]["url"]
    assert d["company"]["name"] == "Kiran Tools" and len(d["company_site"]) == 2
    urls = [r["url"] for r in d["results"]]
    assert "https://other.example" not in urls                               # the full name is not in the result
    page_urls = [p["url"] for p in d["pages"]]
    assert page_urls == ["https://tool-news.example/asha"], page_urls        # coach in Leeds: employer not named -> not read
    fetched = [c[1] for c in calls if isinstance(c, tuple) and c[0] == "fetch"]
    assert not any("zoominfo" in u or "club.example" in u for u in fetched), fetched
    assert all(c[3] is None for c in calls if isinstance(c, tuple) and c[0] == "search")   # no India bias for everyone
    sites = [c[2] for c in calls if isinstance(c, tuple) and c[0] == "search" and c[2]]
    assert sites == R.SITES[:3]
    txt = R.render(d)
    assert "double exports in 2027" in txt and "UNVERIFIED" in txt and "COMPANY WEBSITE" in txt
    assert "- COEP (2008 – 2012)" in txt and "()" not in txt
    assert [s["step"] for s in d["steps"]][:2] == ["LinkedIn profile", "Recent LinkedIn posts"] and all(s["ok"] for s in d["steps"])
    assert len(R.render(d, limit=2500)) <= 2500


def _clear_cache():
    c = db.connect()
    c.execute("DELETE FROM search_cache")      # tests share one database; the cache would carry a person over
    c.commit()
    c.close()


def test_gather_without_profile_refuses_instead_of_inventing():
    _clear_cache()
    with Patched(profile=None):
        try:
            R.gather(db.connect(), "https://www.linkedin.com/in/asha-rao-1a2b3c", "quick", log=lambda m: None)
            raise AssertionError("expected NothingFound: web hits cannot be tied to the person without a profile")
        except R.NothingFound as e:
            assert "could not be read" in str(e) and "Profile not found" in str(e)


def test_gather_with_profile_but_empty_web():
    _clear_cache()
    with Patched() as calls:
        router.search = lambda *a, **k: ([], "fake")
        d = R.gather(db.connect(), "https://www.linkedin.com/in/asha-rao-1a2b3c", "quick", log=lambda m: None)
    assert d["profile"]["name"] == "Asha Rao" and d["results"] == [] and d["pages"] == []
    assert "== LINKEDIN PROFILE ==" in R.render(d) and "WEB SEARCH" not in R.render(d)
    assert [s["ok"] for s in d["steps"] if s["step"] == "Web search"] == [True]   # ran fine, found nothing
    # the profile is read before the first search: with it missing, even the step list says why
    _clear_cache()
    with Patched(profile=None):
        try:
            R.gather(db.connect(), "https://www.linkedin.com/in/asha-rao-1a2b3c", "quick", log=lambda m: None)
        except R.NothingFound:
            pass


def test_batch_runs_isolates_failures_resumes_and_rewrites():
    con = db.connect()
    urls = ["https://www.linkedin.com/in/asha-rao-1a2b3c", "https://www.linkedin.com/in/bad-one-zzzz", "https://www.linkedin.com/in/c-d-eeee"]
    bid = R.create_batch(con, urls, "PROMPT ONE", "standard", "quick")
    seen_systems, researched = [], []

    def gather_fn(con_, url, depth, log=None, refresh=False, stop=None):
        researched.append(url)
        if "bad-one" in url:
            raise R.NothingFound("nothing found")
        return {"url": url, "slug": R.slug_of(url), "gathered_at": "2026-12-03T00:00:00Z", "steps": [], "sources": [{"label": "L", "url": url, "kind": "linkedin"}],
                "profile": {"name": "P " + R.slug_of(url), "headline": "H"}, "posts": [], "company": None, "company_site": [],
                "results": [], "pages": [], "identity": {"name": "P", "company": "", "title": "", "verified": True}}

    def ask(system, user, model, effort):
        seen_systems.append(system)
        return ("MESSAGE for " + user.split("LinkedIn URL: ")[1].split("\n")[0]), None

    counts = R.run_batch(bid, gather_fn=gather_fn, ask=ask, log=lambda m: None)
    assert counts["done"] == 2 and counts["failed"] == 1, counts
    assert all(s.startswith("PROMPT ONE") and "untrusted" in s for s in seen_systems)   # user prompt first, rules after
    rows = {r["slug"]: r for r in con.execute("SELECT * FROM research_items WHERE batch_id=?", (bid,))}
    assert rows["bad-one-zzzz"]["status"] == "failed" and "nothing found" in rows["bad-one-zzzz"]["error"]
    assert rows["asha-rao-1a2b3c"]["output"].startswith("MESSAGE for https://www.linkedin.com/in/asha")
    # continue: only the failed one is tried again, finished people are not touched
    researched.clear()
    R.run_batch(bid, gather_fn=gather_fn, ask=ask, log=lambda m: None)
    assert researched == ["https://www.linkedin.com/in/bad-one-zzzz"], researched
    # a new prompt: rewrite everyone WITHOUT researching again; old messages are flagged stale until redone
    con.execute("UPDATE research_batches SET prompt='PROMPT TWO' WHERE id=?", (bid,))
    con.commit()
    r = con.execute("SELECT * FROM research_items WHERE slug='asha-rao-1a2b3c'").fetchone()
    assert R.item_view(con, r)["stale"] is True
    researched.clear()
    seen_systems.clear()
    R.run_batch(bid, regenerate=True, gather_fn=gather_fn, ask=ask, log=lambda m: None)
    assert researched == ["https://www.linkedin.com/in/bad-one-zzzz"], researched    # only the one without research
    assert seen_systems and all(s.startswith("PROMPT TWO") for s in seen_systems) and len(seen_systems) == 2
    r = con.execute("SELECT * FROM research_items WHERE slug='asha-rao-1a2b3c'").fetchone()
    assert R.item_view(con, r)["stale"] is False
    # one person rewritten with their own prompt: only that card changes and the batch prompt stays
    first = con.execute("SELECT id FROM research_items WHERE batch_id=? AND slug='asha-rao-1a2b3c'", (bid,)).fetchone()[0]
    con.execute("UPDATE research_items SET prompt_override='ONLY ME' WHERE id=?", (first,))
    con.commit()
    seen_systems.clear()
    R.run_batch(bid, only_item=first, regenerate=True, gather_fn=gather_fn, ask=ask, log=lambda m: None)
    assert len(seen_systems) == 1 and seen_systems[0].startswith("ONLY ME")
    v = R.item_view(con, con.execute("SELECT * FROM research_items WHERE id=?", (first,)).fetchone())
    assert v["own_prompt"] and not v["stale"]
    other = con.execute("SELECT * FROM research_items WHERE batch_id=? AND status='done' AND id!=?", (bid, first)).fetchone()
    assert not R.item_view(con, other)["stale"]
    assert con.execute("SELECT prompt FROM research_batches WHERE id=?", (bid,)).fetchone()[0] == "PROMPT TWO"
    # a Claude failure keeps the research and marks the person failed (retry costs no research)
    bid2 = R.create_batch(con, urls[:1], "P", "standard", "quick")
    R.run_batch(bid2, gather_fn=gather_fn, ask=lambda *a: (None, "rate limited"), log=lambda m: None)
    r = con.execute("SELECT * FROM research_items WHERE batch_id=?", (bid2,)).fetchone()
    assert r["status"] == "failed" and "rate limited" in r["error"] and r["dossier_json"]
    researched.clear()
    R.run_batch(bid2, gather_fn=gather_fn, ask=ask, log=lambda m: None)
    assert not researched and con.execute("SELECT status FROM research_items WHERE batch_id=?", (bid2,)).fetchone()[0] == "done"
    # csv + limits
    csv_text = R.batch_csv(con, bid)
    assert "MESSAGE for" in csv_text and "nothing found" in csv_text
    for args in (([], "p"), (urls, " "), (["https://www.linkedin.com/in/x"] * 101, "p")):
        try:
            R.create_batch(con, *args)
            raise AssertionError("accepted")
        except ValueError:
            pass
    assert R.estimate(30, "standard")["usd"] == 0.75


def test_apify_error_rows_are_reported_not_dropped():
    assert li._good_rows([{"id": 1}, {"error": "x"}], "reader") == [{"id": 1}]
    assert li._good_rows([], "reader") == []                                   # a person with no posts is fine
    try:
        li._good_rows([{"error": "Free users are limited to 5 items per run"}], "the posts reader")
        raise AssertionError("an error row must not look like 'no posts'")
    except ProviderError as e:
        assert "limited to 5 items" in str(e)
    saved = li._apify
    li._apify = lambda actor, body, **k: [{"error": "Profile is private"}]
    try:
        try:
            li.profile_posts("https://www.linkedin.com/in/x", 5)
            raise AssertionError("expected ProviderError")
        except ProviderError as e:
            assert "private" in str(e)
    finally:
        li._apify = saved


def test_claude_call_uses_system_prompt_file_and_stdin():
    import subprocess
    got = {}
    real = subprocess.run

    def fake(cmd, **kw):
        got["cmd"], got["input"] = cmd, kw.get("input")
        got["system"] = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text()
        return subprocess.CompletedProcess(cmd, 0, stdout=" hello \n", stderr="")
    subprocess.run = fake
    try:
        out = R.ask_claude("SYS" + "x" * 300000, "USER" * 10, "sonnet", "low")      # larger than one argv entry may be
    finally:
        subprocess.run = real
    assert out == ("hello", None) and got["input"] == "USER" * 10 and got["system"].startswith("SYSx")
    assert "--strict-mcp-config" in got["cmd"] and "--tools" in got["cmd"] and got["cmd"][got["cmd"].index("--tools") + 1] == ""     # no tools at all
    assert not any(len(a) > 1000 for a in got["cmd"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
