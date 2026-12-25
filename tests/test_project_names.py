"""Every project of theirs lives in one folder, and they say its name the way people do: "how is Leadline going"."""
import os
import time

import pytest

import llm_engine
from tools import coding_jobs, folders

NAMES = ("ORBIS", "ORBIS-main", "LeadLens", "Hop", "Bug", "wild", "Tovo", "Muslim", "New folder (4)", "INTAZAAM", "aarohana", "Aarohana App",
         "Prtfolio", "mihir-portfolio", "FounderOS(2.0)", "Tic-Tac-Toe")
TITLES = {"Muslim": "# Hazir \u2014 Prayer Tracking App", "New folder (4)": "# AetherX trading bot (MANTHAN 2026)", "Bug": "# BugMate",
          "LeadLens": "# ResortLeadFinder\n\nA **service** that helps web agencies find resorts that need better websites."}


@pytest.fixture(autouse=True)
def desk(monkeypatch, tmp_path):
    for i, n in enumerate(NAMES):
        (tmp_path / n).mkdir()
        (tmp_path / n / "README.md").write_text(TITLES.get(n, ""), encoding="utf-8")
        old = time.time() - (i + 1) * 86400
        os.utime(tmp_path / n / "README.md", (old, old))
    monkeypatch.setattr(folders, "projects", lambda: {n.lower(): tmp_path / n for n in NAMES})
    monkeypatch.setattr(folders, "_titles", {})
    monkeypatch.setattr(folders, "_worked", {})
    monkeypatch.setattr(coding_jobs, "_loaded", {})
    monkeypatch.setenv("ALFRED_USER_NAME", "Mihir")
    return tmp_path


@pytest.mark.parametrize("ask", ["How is {} going?", "What's the status of {}", "Tell me about {}", "What's going on in {}?"])
@pytest.mark.parametrize("name, folder", [("Orbis", "ORBIS"), ("Orbis main", "ORBIS-main"), ("Leadline", "LeadLens"), ("lead lines", "LeadLens"), ("Hop", "Hop"), ("Bug", "Bug"),
                                          ("Wild", "wild"), ("Tobo", "Tovo"), ("Hazir", "Muslim"), ("AetherX", "New folder (4)"), ("Intezam", "INTAZAAM"),
                                          ("Aarohana app", "Aarohana App"), ("Founder OS", "FounderOS(2.0)"), ("my portfolio", "Prtfolio")])
def test_the_name_is_known(ask, name, folder):
    tool, args = coding_jobs.understand(ask.format(name))
    assert (tool, args["project"]) == ("project_news", folder)


@pytest.mark.parametrize("said", ["how is it going", "how is the day going", "how is mummy doing", "how is the bug going", "tell me about yourself", "tell me about the news",
                                  "tell me about wild animals", "what is love", "how is Mihir doing", "how is work going", "how's the weather looking", "what's the status of my order"])
def test_other_questions_are_left_alone(said):
    assert coding_jobs.understand(said) is None


@pytest.mark.parametrize("said", ["how are my projects going", "what projects do I have", "which project did I work on last"])
def test_all_of_them(said):
    assert coding_jobs.understand(said) == ("my_projects", {})
    assert coding_jobs.my_projects().startswith("You have 16 projects. Lately you've worked on ORBIS")


def test_what_it_is():
    said = coding_jobs.project_news("LeadLens", about=True)
    assert said.startswith("A service that helps web agencies find resorts") and "You last worked on LeadLens 3 days ago." in said


def test_he_never_searches_the_web_for_it():
    assert "Never look it up on the web" in llm_engine._own_project_section("is Leadline project any good?")
    assert llm_engine._own_project_section("what should I cook tonight") == ""


def test_a_change_to_a_misheard_name():
    assert coding_jobs.understand("add a dark mode to Leadline") == ("start_coding_job", {"project": "LeadLens", "task": "Add a dark mode to Leadline"})
    assert coding_jobs.understand("add milk to the list") is None and coding_jobs.understand("make some time for mummy") is None
