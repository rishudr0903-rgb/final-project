import io
import os
import re
import tempfile
import unittest
from PIL import Image

from app import create_app


class BalajiAppTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.upload_dir = os.path.join(self.tmpdir.name, "uploads")

        self.app = create_app(
            {
                "TESTING": True,
                "DB_PATH": self.db_path,
                "UPLOAD_DIR": self.upload_dir,
                "SEED_SAMPLES": False,
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _get_csrf(self, html_bytes):
        match = re.search(
            rb'name="csrf_token"\s+value="([^"]+)"',
            html_bytes,
        )
        self.assertIsNotNone(match, "CSRF token should be present in form")
        return match.group(1).decode("utf-8")

    def _login_admin(self, username="admin", password="admin123"):
        resp = self.client.get("/admin/login")
        csrf = self._get_csrf(resp.data)
        return self.client.post(
            "/admin/login",
            data={"csrf_token": csrf, "username": username, "password": password},
            follow_redirects=True,
        )

    def _make_png_bytes(self):
        buf = io.BytesIO()
        Image.new("RGB", (120, 90), (20, 80, 140)).save(buf, format="PNG")
        buf.seek(0)
        return buf

    def test_public_catalog_accessible_without_login(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"BALAJI TRADING COMPANY", resp.data)
        self.assertIn(b"https://wa.me/919739397776", resp.data)

    def test_admin_routes_require_login(self):
        for path in ("/admin", "/admin/products/new", "/admin/settings"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/admin/login", resp.headers["Location"])

    def test_admin_login_and_create_product_with_image_and_prices(self):
        login_resp = self._login_admin()
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn(b"Admin Dashboard", login_resp.data)

        form_page = self.client.get("/admin/products/new")
        csrf = self._get_csrf(form_page.data)

        create_resp = self.client.post(
            "/admin/products/new",
            data={
                "csrf_token": csrf,
                "name": "Copper Wire Coil",
                "sku": "BTC-CW-01",
                "category": "Hardware",
                "unit": "1 Coil",
                "mrp_price": "1000",
                "discount_price": "750",
                "stock_status": "In Stock",
                "description": "High conductivity copper wire.",
                "is_active": "on",
                "image": (self._make_png_bytes(), "wire.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(create_resp.status_code, 200)
        self.assertIn(b"Copper Wire Coil", create_resp.data)
        self.assertIn(b"1000.00", create_resp.data)
        self.assertIn(b"750.00", create_resp.data)
        self.assertIn(b"25% OFF", create_resp.data)
        self.assertEqual(len(os.listdir(self.upload_dir)), 1)

        # Public view should show item & WhatsApp link (with direct admin link), NOT prices when show_prices_public=0
        pub_resp = self.client.get("/")
        self.assertIn(b"Copper Wire Coil", pub_resp.data)
        self.assertIn(b"Ask Price on WhatsApp", pub_resp.data)
        self.assertIn(b"/admin/products/1/edit", pub_resp.data)
        self.assertNotIn(b"750.00", pub_resp.data)
        self.assertNotIn(b"1000.00", pub_resp.data)

        # Product detail page also hides prices and links to WhatsApp with admin product link
        detail_resp = self.client.get("/product/1")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertIn(b"Copper Wire Coil", detail_resp.data)
        self.assertIn(b"/admin/products/1/edit", detail_resp.data)
        self.assertNotIn(b"750.00", detail_resp.data)

    def test_persistent_session_and_whatsapp_admin_link_redirect(self):
        # Unauthenticated tap on WhatsApp admin product link goes to login with ?next=
        anon = self.client.get("/admin/products/1/edit")
        self.assertEqual(anon.status_code, 302)
        self.assertIn("/admin/login?next=/admin/products/1/edit", anon.headers["Location"])

        # Create a product first after logging in via ?next=
        login_page = self.client.get("/admin/login?next=/admin/products/1/edit")
        csrf = self._get_csrf(login_page.data)
        login_post = self.client.post(
            "/admin/login?next=/admin/products/1/edit",
            data={"csrf_token": csrf, "username": "admin", "password": "admin123", "next": "/admin/products/1/edit"},
            follow_redirects=False,
        )
        self.assertEqual(login_post.status_code, 302)
        self.assertTrue(login_post.headers["Location"].endswith("/admin/products/1/edit"))

        # Session must be permanent (persists across browser restarts until logout)
        with self.client.session_transaction() as sess:
            self.assertTrue(sess.permanent)
            self.assertIsNotNone(sess.get("admin_id"))

        # If already logged in and clicking /admin/login?next=..., skip login and go straight there
        already_logged = self.client.get("/admin/login?next=/admin/settings", follow_redirects=False)
        self.assertEqual(already_logged.status_code, 302)
        self.assertTrue(already_logged.headers["Location"].endswith("/admin/settings"))

        # Logout clears session so admin routes ask for login again
        dash = self.client.get("/admin")
        csrf = self._get_csrf(dash.data)
        self.client.post("/admin/logout", data={"csrf_token": csrf})
        after_logout = self.client.get("/admin/settings")
        self.assertEqual(after_logout.status_code, 302)
        self.assertIn("/admin/login", after_logout.headers["Location"])

    def test_discount_cannot_exceed_mrp_and_invalid_image_rejected(self):
        self._login_admin()
        form_page = self.client.get("/admin/products/new")
        csrf = self._get_csrf(form_page.data)

        bad_price = self.client.post(
            "/admin/products/new",
            data={
                "csrf_token": csrf,
                "name": "Invalid Price Item",
                "mrp_price": "500",
                "discount_price": "600",
                "is_active": "on",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Discount price cannot be greater than MRP price", bad_price.data)

        bad_img = self.client.post(
            "/admin/products/new",
            data={
                "csrf_token": csrf,
                "name": "Fake Image Item",
                "mrp_price": "500",
                "discount_price": "400",
                "is_active": "on",
                "image": (io.BytesIO(b"not an image"), "fake.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"not a valid image", bad_img.data)

    def test_edit_delete_and_settings_update(self):
        self._login_admin()
        form_page = self.client.get("/admin/products/new")
        csrf = self._get_csrf(form_page.data)
        self.client.post(
            "/admin/products/new",
            data={
                "csrf_token": csrf,
                "name": "Steel Bolt Pack",
                "mrp_price": "200",
                "discount_price": "150",
                "is_active": "on",
                "image": (self._make_png_bytes(), "bolt.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

        # Update WhatsApp number and enable public price display
        settings_page = self.client.get("/admin/settings")
        csrf = self._get_csrf(settings_page.data)
        self.client.post(
            "/admin/settings",
            data={
                "csrf_token": csrf,
                "action": "store_settings",
                "company_name": "BALAJI TRADING COMPANY",
                "tagline": "Best Wholesale Deals",
                "whatsapp_number": "+91 99887 76655",
                "display_phone": "+91 99887 76655",
                "show_prices_public": "on",
            },
            follow_redirects=True,
        )

        pub_resp = self.client.get("/")
        self.assertIn(b"https://wa.me/919988776655", pub_resp.data)
        self.assertIn(b"150.00", pub_resp.data)
        self.assertIn(b"200.00", pub_resp.data)

        # Delete product and verify image file is removed
        dash_resp = self.client.get("/admin")
        csrf = self._get_csrf(dash_resp.data)
        del_resp = self.client.post(
            "/admin/products/1/delete",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(len(os.listdir(self.upload_dir)), 0)

    def test_change_admin_password(self):
        self._login_admin()
        settings_page = self.client.get("/admin/settings")
        csrf = self._get_csrf(settings_page.data)
        resp = self.client.post(
            "/admin/settings",
            data={
                "csrf_token": csrf,
                "action": "change_password",
                "new_username": "balaji_admin",
                "current_password": "admin123",
                "new_password": "newstrongpassword",
                "confirm_password": "newstrongpassword",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Admin credentials updated successfully", resp.data)

        # Logout and login with new credentials
        csrf = self._get_csrf(resp.data)
        self.client.post("/admin/logout", data={"csrf_token": csrf}, follow_redirects=True)
        login_new = self._login_admin("balaji_admin", "newstrongpassword")
        self.assertIn(b"Admin Dashboard", login_new.data)

    def test_uploaded_file_route_and_mobile_viewport(self):
        # Mobile viewport meta tag is rendered
        resp = self.client.get("/")
        self.assertIn(b"viewport-fit=cover", resp.data)

        # Bundled sample image is served via /uploads/<filename>
        sample_resp = self.client.get("/uploads/sample_tape.png")
        self.assertEqual(sample_resp.status_code, 200)
        sample_resp.close()

        # Non-existent file returns 404
        missing_resp = self.client.get("/uploads/does_not_exist.png")
        self.assertEqual(missing_resp.status_code, 404)

    def test_vercel_entrypoint_imports_app(self):
        from api.index import app as vercel_app

        self.assertIsNotNone(vercel_app)
        client = vercel_app.test_client()
        resp = client.get("/")
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
