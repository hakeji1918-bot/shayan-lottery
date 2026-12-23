import importlib
import os
import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from werkzeug.security import generate_password_hash


os.environ.setdefault("SECRET_KEY", "test-secret")
app_module = importlib.import_module("app")


class LotteryAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        app_module.DB_PATH = root / "lottery.sqlite3"
        app_module.UPLOAD_DIR = root / "receipts"
        app_module.UPLOAD_DIR.mkdir(mode=0o700)
        app_module.app.config.update(
            TESTING=True,
            SECRET_KEY="test-secret",
            SESSION_COOKIE_SECURE=False,
        )
        app_module.init_db()
        self.old_env = {
            key: os.environ.get(key) for key in ("ADMIN_PASSWORD_HASH", "CAPACITY")
        }
        os.environ["ADMIN_PASSWORD_HASH"] = generate_password_hash("test-pass")
        os.environ["CAPACITY"] = "1"
        self.client = app_module.app.test_client()

    def tearDown(self):
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp_dir.cleanup()

    @staticmethod
    def token(response):
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        if not match:
            raise AssertionError("CSRF token not found")
        return match.group(1).decode()

    def submit_order(self, client):
        page = client.get("/")
        return client.post(
            "/orders",
            data={
                "csrf_token": self.token(page),
                "name": "آزمایشی",
                "phone": "09120000000",
                "city": "تهران",
                "count": "1",
                "consent": "yes",
                "receipt": (BytesIO(b"\x89PNG\r\n\x1a\nmock image"), "receipt.png"),
            },
            content_type="multipart/form-data",
        )

    def test_receipt_requires_admin_and_approval_assigns_code(self):
        self.submit_order(self.client)
        private_client = app_module.app.test_client()
        self.assertEqual(private_client.get("/admin/receipts/1").status_code, 302)

        login_page = self.client.get("/admin")
        self.client.post(
            "/admin",
            data={"csrf_token": self.token(login_page), "password": "test-pass"},
        )
        dashboard = self.client.get("/admin/dashboard")
        self.client.post(
            "/admin/orders/1/approve",
            data={"csrf_token": self.token(dashboard)},
        )

        with app_module.database() as db:
            order = db.execute("SELECT status, codes FROM orders WHERE id = 1").fetchone()
        self.assertEqual(order["status"], "approved")
        self.assertEqual(order["codes"], "1")
        receipt = self.client.get("/admin/receipts/1")
        self.assertEqual(receipt.status_code, 200)
        self.assertIn("attachment", receipt.headers["Content-Disposition"])
        receipt.close()

    def test_pending_order_reserves_capacity_and_csrf_is_required(self):
        self.submit_order(self.client)
        second = self.submit_order(self.client)
        self.assertEqual(second.status_code, 302)
        with app_module.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)

        invalid = self.client.post(
            "/orders",
            data={"name": "x", "phone": "0912", "count": "1", "consent": "yes"},
        )
        self.assertEqual(invalid.status_code, 400)


if __name__ == "__main__":
    unittest.main()
