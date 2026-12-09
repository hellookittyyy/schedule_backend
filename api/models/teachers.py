from django.conf import settings
from django.db import models
from .subjects import Subject

class Teacher(models.Model):
    name = models.CharField(max_length=150, verbose_name="ПІБ Викладача")
    subjects = models.ManyToManyField(Subject, related_name='teachers', blank=True, verbose_name="Предмети")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="teacher_profile",
        verbose_name="Обліковий запис",
    )

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Викладач"
        verbose_name_plural = "Викладачі"