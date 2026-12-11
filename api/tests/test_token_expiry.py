"""Tokens expire after TOKEN_TTL_HOURS and login rotates the token."""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models.query import QuerySet
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

User = get_user_model()


class TokenExpiryTests(APITestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.user = User.objects.create_user('admin', password='pw', is_staff=True)

    def login(self):
        return self.client.post(
            reverse('auth-login'),
            {'username': 'admin', 'password': 'pw'},
            format='json',
        ).json()['token']

    def me(self, token):
        return self.client.get(reverse('auth-me'), HTTP_AUTHORIZATION=f'Token {token}')

    def test_fresh_token_works(self):
        self.assertEqual(self.me(self.login()).status_code, status.HTTP_200_OK)

    def test_expired_token_is_rejected_and_deleted(self):
        token = self.login()
        Token.objects.filter(key=token).update(created=timezone.now() - timedelta(hours=169))
        response = self.me(token)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()['code'], 'token_expired')
        self.assertFalse(Token.objects.filter(key=token).exists())

    def test_second_login_invalidates_first_token(self):
        first = self.login()
        second = self.login()
        self.assertNotEqual(first, second)
        self.assertEqual(self.me(first).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.me(second).status_code, status.HTTP_200_OK)

    def test_concurrent_login_returns_existing_token(self):
        existing = Token.objects.create(user=self.user)
        # Simulate the race: delete is a no-op, so create hits the unique user.
        with mock.patch.object(QuerySet, 'delete', return_value=(0, {})):
            response = self.client.post(
                reverse('auth-login'),
                {'username': 'admin', 'password': 'pw'},
                format='json',
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['token'], existing.key)

    def test_logout_still_returns_204(self):
        token = self.login()
        response = self.client.post(reverse('auth-logout'), HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
