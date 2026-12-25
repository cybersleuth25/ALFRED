import os
import sys
import tempfile
import sqlite3
import math
import pytest
from unittest.mock import MagicMock

# Ensure the root directory of the project is on the Python path
root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

# 1. Create a persistent temporary database file path for the test session
test_db_fd, test_db_path = tempfile.mkstemp(suffix=".db", prefix="alfred_test_")
os.close(test_db_fd)

# 2. Redirect sqlite3.connect transparently to the test database
_original_connect = sqlite3.connect

def mock_connect(database, *args, **kwargs):
    # If it is connecting to the production database or any test database, redirect to test_db_path
    if isinstance(database, str) and ("alfred_memory.db" in database or "alfred_test" in database):
        return _original_connect(test_db_path, *args, **kwargs)
    return _original_connect(database, *args, **kwargs)

sqlite3.connect = mock_connect

# A background learner would outlive the test that started it; test_fact_learner calls it directly
os.environ["ALFRED_LEARN_FACTS"] = "false"

# Now we can safely import shared and memory_engine, knowing their on-load
# actions (like init_db() and _init_faiss()) will run on the test database.
import shared
import memory_engine

# Explicitly patch DB_PATH to point to our test database path
memory_engine.DB_PATH = test_db_path

def pytest_sessionfinish(session, exitstatus):
    """Clean up the test database file after the entire session completes."""
    try:
        if os.path.exists(test_db_path):
            os.remove(test_db_path)
    except Exception:
        pass

@pytest.fixture(autouse=True)
def setup_test_db(monkeypatch):
    """
    Fixture that runs before each test. It clears all tables in the temporary database
    and sets up deterministic mocks for vector embeddings.
    """
    # 1. Truncate all tables in the test database to start fresh
    conn = _original_connect(test_db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [row[0] for row in cursor.fetchall() if row[0] != 'sqlite_sequence']
    for table in tables:
        cursor.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()

    # The real calendar sign-in and what he has asked or offered belong to no test
    import plans_engine
    from tools import calendar_tools
    nowhere = os.path.join(tempfile.gettempdir(), "alfred_test_no_such_file.json")
    monkeypatch.setattr(calendar_tools, "TOKEN_PATH", nowhere)
    monkeypatch.setattr(calendar_tools, "SIGN_IN_ENDS", __import__("pathlib").Path(nowhere + ".ends"))
    monkeypatch.setattr(calendar_tools, "_auth_error", None)
    monkeypatch.setattr(calendar_tools, "_unreachable_at", 0.0)
    for name in ("_offer", "_asked", "_to_ask"):
        monkeypatch.setattr(plans_engine, name, None)
    monkeypatch.setattr(plans_engine, "_ready", {})

    # 2. Provide a deterministic dummy embedding generator using the active
    # embedding dimension. This keeps the fixture aligned with the FAISS index.
    # based on the content of the string to test vector similarities.
    def mock_generate_embedding(text):
        if not text:
            return []
        # Return a normalized sine wave based on length and characters
        seed = len(text) + (ord(text[0]) if len(text) > 0 else 0)
        vec = [math.sin(seed + i) for i in range(memory_engine.EMBED_DIM)]
        # Normalize the vector to unit length
        norm = math.sqrt(sum(x*x for x in vec))
        if norm > 0:
            vec = [x/norm for x in vec]
        return vec

    monkeypatch.setattr(memory_engine, "_generate_embedding", mock_generate_embedding)

    # 3. Mock the OpenAI-compatible client used by both fast and smart routes.
    mock_client = MagicMock()
    def mock_embed(model, input):
        if isinstance(input, str):
            return {"embeddings": [mock_generate_embedding(input)]}
        elif isinstance(input, list):
            return {"embeddings": [mock_generate_embedding(t) for t in input]}
        return {"embeddings": []}
    mock_client.embed = mock_embed

    def mock_chat_completion(*args, **kwargs):
        if kwargs.get("stream", False):
            return [
                MagicMock(choices=[MagicMock(delta=MagicMock(content="[MOOD: calm] Hello, I "))]),
                MagicMock(choices=[MagicMock(delta=MagicMock(content="am a mock "))]),
                MagicMock(choices=[MagicMock(delta=MagicMock(content="agent."))]),
            ]
        return MagicMock(
            choices=[MagicMock(message=MagicMock(
                content='{"thought": "Mock thought", "response": "Hello, I am a mock agent.", "tools_to_call": []}'
            ))]
        )
    mock_client.chat.completions.create.side_effect = mock_chat_completion
    monkeypatch.setattr(shared, "local_client", mock_client)
    monkeypatch.setattr(shared, "remote_client", mock_client)

    # 4. Re-initialize tables and the FAISS index for the fresh/empty database
    memory_engine.init_db()
    memory_engine._init_faiss()


@pytest.fixture(autouse=True)
def fixed_laptop(monkeypatch, tmp_path):
    """The same laptop in every test: a few apps installed, a few windows open. Without this, routing
    would depend on what the person running the tests has open. No window is ever really touched."""
    from tools import file_tools, pc_tools
    windows = [pc_tools._Win(9000001, "News - Google Chrome", "chrome", 900001), pc_tools._Win(9000002, "notes.txt - Notepad", "notepad", 900002),
               pc_tools._Win(9000003, "NetMirror - Brave", "brave", 900003)]
    apps = {n: f"Test.{n}" for n in ("google chrome", "notepad", "spotify", "visual studio code", "brave", "calculator", "whatsapp", "vlc media player")}
    monkeypatch.setattr(pc_tools, "list_windows", lambda: list(windows))
    monkeypatch.setattr(pc_tools, "_running", lambda process: process in {w.process for w in windows})
    monkeypatch.setattr(pc_tools, "_apps", apps)
    monkeypatch.setattr(file_tools, "_UNDO_FILE", tmp_path / "undo" / "changes.json")
    monkeypatch.setattr(file_tools, "_recent", {"at": 0.0, "paths": []})
    return windows
