"""Shared test base classes."""

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

User = get_user_model()


class StaffAPITestCase(APITestCase):
    """Authenticate every test as a staff user so writes are allowed."""

    def setUp(self):
        super().setUp()
        self.staff_user = User.objects.create_user('staff', password='pw', is_staff=True)
        self.client.force_authenticate(self.staff_user)
