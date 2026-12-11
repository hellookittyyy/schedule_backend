"""Access control: public reads, staff-only writes, token login/logout, CORS."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from api.models import Room
from api.tests.factories import make_room

User = get_user_model()

PUBLIC_LIST_ROUTES = [
    'group-list',
    'teacher-list',
    'stream-list',
    'studyplan-list',
    'lesson-list',
    'room-list',
    'semester-list',
    'dashboard-stats',
]


class AccessTests(APITestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.staff_user = User.objects.create_user('staff', password='pw', is_staff=True)
        self.plain_user = User.objects.create_user('plain', password='pw', is_staff=False)
        self.room = make_room()

    def auth_header(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        return f'Token {token.key}'

    def assert_not_authenticated(self, response):
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED, response.content)
        self.assertEqual(response.json()['code'], 'not_authenticated')

    def test_anonymous_can_read_public_routes(self):
        for name in PUBLIC_LIST_ROUTES:
            with self.subTest(route=name):
                url = '/api/stats/' if name == 'dashboard-stats' else reverse(name)
                response = self.client.get(url)
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_anonymous_writes_are_rejected(self):
        room_url = reverse('room-detail', args=[self.room.pk])
        room_payload = {
            'title': '202',
            'building': '1',
            'capacity': 20,
            'room_type': self.room.room_type_id,
        }
        self.assert_not_authenticated(self.client.post('/api/rooms/', room_payload, format='json'))
        self.assert_not_authenticated(self.client.patch(room_url, {'title': '203'}, format='json'))
        self.assert_not_authenticated(self.client.delete(room_url))
        self.assert_not_authenticated(self.client.post('/api/generate-schedule/', {}, format='json'))
        self.assertTrue(Room.objects.filter(pk=self.room.pk).exists())

    def test_non_staff_write_is_forbidden(self):
        response = self.client.delete(
            reverse('room-detail', args=[self.room.pk]),
            HTTP_AUTHORIZATION=self.auth_header(self.plain_user),
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertEqual(response.json()['code'], 'permission_denied')

    def test_staff_token_write_succeeds(self):
        response = self.client.delete(
            reverse('room-detail', args=[self.room.pk]),
            HTTP_AUTHORIZATION=self.auth_header(self.staff_user),
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)

    def test_login_returns_token_that_authenticates_me(self):
        response = self.client.post(
            reverse('auth-login'),
            {'username': 'staff', 'password': 'pw'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertTrue(body['token'])
        self.assertIs(body['user']['is_staff'], True)

        me = self.client.get(
            reverse('auth-me'),
            HTTP_AUTHORIZATION=f"Token {body['token']}",
        )
        self.assertEqual(me.status_code, status.HTTP_200_OK, me.content)
        self.assertEqual(me.json()['username'], 'staff')

    def test_login_wrong_or_missing_password(self):
        wrong = self.client.post(
            reverse('auth-login'),
            {'username': 'staff', 'password': 'nope'},
            format='json',
        )
        self.assertEqual(wrong.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(wrong.json()['code'], 'invalid_credentials')

        missing = self.client.post(
            reverse('auth-login'),
            {'username': 'staff'},
            format='json',
        )
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(missing.json()['code'], 'invalid_credentials')

    def test_login_malformed_payloads_return_json_400(self):
        url = reverse('auth-login')
        cases = [
            {'data': [], 'format': 'json'},
            {'data': '"abc"', 'content_type': 'application/json'},
            {'data': {'username': 'staff', 'password': 123}, 'format': 'json'},
        ]
        for case in cases:
            with self.subTest(payload=case):
                response = self.client.post(url, **case)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
                self.assertTrue(response['Content-Type'].startswith('application/json'), response['Content-Type'])
                self.assertEqual(response.json()['code'], 'invalid_credentials')

    def test_login_non_staff_is_rejected_without_token(self):
        response = self.client.post(
            reverse('auth-login'),
            {'username': 'plain', 'password': 'pw'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.json()['code'], 'not_staff')
        self.assertFalse(Token.objects.filter(user=self.plain_user).exists())

    def test_logout_deletes_token(self):
        token, _ = Token.objects.get_or_create(user=self.staff_user)
        response = self.client.post(
            reverse('auth-logout'),
            HTTP_AUTHORIZATION=f'Token {token.key}',
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
        self.assertFalse(Token.objects.filter(user=self.staff_user).exists())

        me = self.client.get(
            reverse('auth-me'),
            HTTP_AUTHORIZATION=f'Token {token.key}',
        )
        self.assertEqual(me.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_anonymous_me_is_unauthorized(self):
        response = self.client.get(reverse('auth-me'))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_login_is_throttled_after_ten_attempts(self):
        for attempt in range(10):
            response = self.client.post(
                reverse('auth-login'),
                {'username': 'staff', 'password': 'nope'},
                format='json',
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, attempt)

        response = self.client.post(
            reverse('auth-login'),
            {'username': 'staff', 'password': 'nope'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    @override_settings(CORS_ALLOWED_ORIGINS=['http://localhost:5500'])
    def test_cors_preflight_allows_authorization_header(self):
        url = reverse('room-detail', args=[self.room.pk])
        response = self.client.options(
            url,
            HTTP_ORIGIN='http://localhost:5500',
            HTTP_ACCESS_CONTROL_REQUEST_METHOD='PATCH',
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization, content-type',
        )
        self.assertEqual(response['access-control-allow-origin'], 'http://localhost:5500')
        self.assertIn('authorization', response['access-control-allow-headers'].lower())

        evil = self.client.options(
            url,
            HTTP_ORIGIN='https://evil.example',
            HTTP_ACCESS_CONTROL_REQUEST_METHOD='PATCH',
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization, content-type',
        )
        self.assertNotIn('access-control-allow-origin', evil.headers)


class LoginThrottleProxyTests(APITestCase):
    def setUp(self):
        cache.clear()

    def _fail_login(self, forwarded_for):
        return self.client.post(
            reverse('auth-login'),
            {'username': 'staff', 'password': 'nope'},
            format='json',
            HTTP_X_FORWARDED_FOR=forwarded_for,
        )

    def test_spoofed_first_hop_does_not_bypass_login_throttle(self):
        for i in range(1, 11):
            response = self._fail_login(f"10.0.0.{i}, 203.0.113.1")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self._fail_login("10.0.0.99, 203.0.113.1")
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_distinct_client_ip_gets_its_own_bucket(self):
        for i in range(1, 11):
            response = self._fail_login(f"10.0.0.{i}, 203.0.113.1")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self._fail_login("203.0.113.2")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['code'], 'invalid_credentials')
