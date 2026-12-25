"""\"Show me the project\": it is started, a page that answers is opened, and nothing is left running or changed."""
import json
import os
import time

import pytest
import requests

from tools import coding_jobs, core_tools, folders, show_project, terminal_tools


@pytest.fixture
def opened(tmp_path, monkeypatch):
    monkeypatch.setattr(coding_jobs, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(coding_jobs, "_loaded", {})
    monkeypatch.setattr(show_project, "_shown", None)
    said, urls = [], []
    monkeypatch.setattr(terminal_tools, "_announce", said.append)
    monkeypatch.setattr(show_project, "_open", urls.append)
    monkeypatch.setattr(folders, "resolve", lambda name: tmp_path / name if (tmp_path / name).is_dir() else None)
    yield tmp_path, urls, said
    show_project.stop_showing()


def settled():
    end = time.time() + 30
    while time.time() < end and show_project._shown and show_project._shown["state"] == "starting":
        time.sleep(0.05)
    return show_project._shown["state"]


def page(folder, text="<h1>hello</h1>"):
    folder.mkdir(parents=True)
    (folder / "index.html").write_text(f"<!doctype html>{text}")


def test_a_page_is_served_opened_and_stopped(opened):
    root, urls, said = opened
    page(root / "Site")
    assert show_project.show_project("Site").startswith("Starting Site. It'll open")
    assert settled() == "shown" and "hello" in requests.get(urls[0], timeout=5).text
    assert "opened it again" in show_project.show_project("Site") and urls[1] == urls[0]
    assert show_project.stop_showing() == "I've stopped Site."
    with pytest.raises(requests.RequestException):
        requests.get(urls[0], timeout=2)
    assert not said


def test_claudes_changes_are_shown_from_a_copy(opened):
    root, urls, _ = opened
    page(root / "Site")
    page(root / "jobs" / "Site-1", "<h1>better</h1>")
    coding_jobs._loaded[1] = {"number": 1, "name": "Site", "project": str(root / "Site"), "copy": str(root / "jobs" / "Site-1"), "state": "done", "task": "x"}
    assert "aren't in the project yet" in show_project.show_project("")
    assert settled() == "shown" and "better" in requests.get(urls[0], timeout=5).text
    assert sorted(os.listdir(root / "Site")) == ["index.html"]
    show_project.show_project("Site", changes=False)
    assert settled() == "shown" and "hello" in requests.get(urls[1], timeout=5).text


def test_the_users_packages_survive_the_copy(opened):
    root, _, _ = opened
    for folder in (root / "App", root / "jobs" / "App-1"):
        folder.mkdir(parents=True)
        (folder / "package.json").write_text(json.dumps({"scripts": {"dev": "x"}, "dependencies": {"a": "1"}}))
    package = root / "App" / "node_modules" / "a" / "index.js"
    package.parent.mkdir(parents=True)
    package.write_text("kept")
    copy = show_project._copy_to_look_at({"number": 1, "project": str(root / "App"), "copy": str(root / "jobs" / "App-1")})
    assert (copy / "node_modules" / "a" / "index.js").read_text() == "kept"
    show_project._clear_copies()
    assert not copy.exists() and package.read_text() == "kept"


def test_one_that_does_not_start_says_so(opened, monkeypatch):
    root, urls, said = opened
    page(root / "Site")
    monkeypatch.setattr(show_project, "_command", lambda *a: ["cmd.exe", "/c", "exit 1"])
    show_project.show_project("Site")
    assert settled() == "failed" and not urls and "didn't start properly" in said[0]


@pytest.mark.parametrize("files, expected", [
    ({"package.json": {"scripts": {"dev": "vite", "start": "x"}}}, "dev"), ({"package.json": {"scripts": {"start": "node server.js"}}}, "start"),
    ({"frontend/package.json": {"scripts": {"dev": "vite"}}, "readme.md": {}}, "dev"), ({"package.json": {"scripts": {"start": "electron ."}}}, None), ({"qr.py": {}}, None)])
def test_how_a_project_is_started(tmp_path, files, expected):
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(json.dumps(content))
    way = show_project._way_to_start(tmp_path)
    assert (way[2] if way else None) == expected


def test_after_reading_a_web_page_it_asks_first():
    assert "show_project" in core_tools.TAINT_GATED_TOOLS
