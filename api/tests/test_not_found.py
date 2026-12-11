from django.test import TestCase, override_settings


class NotFoundTests(TestCase):
    def test_unknown_api_route_returns_json_404(self):
        response = self.client.get("/api/nope/")
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response["Content-Type"].startswith("application/json"))
        self.assertEqual(
            response.json(), {"detail": "Не знайдено", "code": "not_found"}
        )

    def test_drf_404_matches_json_404(self):
        response = self.client.get("/api/lessons/999999/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_non_api_route_keeps_html_404(self):
        response = self.client.get("/nope/")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response["Content-Type"].startswith("application/json"))

    @override_settings(FORCE_SCRIPT_NAME="/schedule")
    def test_json_404_under_force_script_name(self):
        response = self.client.get("/api/nope/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "Не знайдено", "code": "not_found"}
        )

    def test_post_unknown_api_route_returns_json_404(self):
        response = self.client.post("/api/nope/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")
