from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from sqlite_sessions import SQLiteSessionMiddleware


class SQLiteSessionTests(unittest.TestCase):
    def test_session_payload_is_server_side_and_logout_invalidates(self):
        db_path = Path(tempfile.mkdtemp()) / "sessions.db"
        app = FastAPI()
        app.add_middleware(SQLiteSessionMiddleware, database_path=str(db_path), secret_key="test-secret-key")

        @app.post("/login")
        def login(request: Request):
            request.session["username"] = "alice"
            request.session["role"] = "reviewer"
            return JSONResponse({"ok": True})

        @app.get("/me")
        def me(request: Request):
            return {"username": request.session.get("username")}

        @app.post("/logout")
        def logout(request: Request):
            request.session.clear()
            return {"ok": True}

        with TestClient(app) as client:
            response = client.post("/login")
            self.assertEqual(response.status_code, 200)
            cookie = response.headers.get("set-cookie", "")
            self.assertIn("docready_session=", cookie)
            self.assertNotIn("alice", cookie)
            self.assertEqual(client.get("/me").json()["username"], "alice")
            with sqlite3.connect(db_path) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
            client.post("/logout")
            self.assertIsNone(client.get("/me").json()["username"])
            with sqlite3.connect(db_path) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
