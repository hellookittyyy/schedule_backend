from django.contrib import admin

from api.models import ClassType


@admin.register(ClassType)
class ClassTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "is_exam")
    list_editable = ("is_exam",)
    search_fields = ("name",)
